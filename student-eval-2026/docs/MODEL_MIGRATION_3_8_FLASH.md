# gemini-3-flash-preview → gemini-3.8-flash（GA）移行検証手順

作成日: 2026-10-14　対象ブランチ: `student-eval-2026`（= `feature/lodging-test` と同一内容）

**2026-10-24 本番反映済み**（§4.6）。本番 `fukui-tourism-evaluation-3flash` はリビジョン 00007-peg（`student-eval-2026` dea4745c、
`gemini_model_3_8_flash` × LOW）で稼働中。本番ソースは `evaluation-service-3flash/` から `student-eval-2026` ブランチに移行し、
`evaluation-service-3flash/` は凍結（参照のみ。デプロイ元として使わない）。

以下は検証期間（2026-10-14〜10-24）の方針として書かれている: 本番の Cloud Run サービス `fukui-tourism-evaluation-3flash` と
本番リモートモデル `fukui-tourism.llm_dataset.gemini_model_3_flash` には **一切触れない**。
新モデルは別名で作成し、テスト環境のみ環境変数で切り替えて比較する。
（本番リモートモデル `gemini_model_3_flash` は反映後も削除せず、戻し先として残す）

## 1. 現状（調査結果）

| 項目 | 内容 |
|---|---|
| モデル参照箇所 | `src/registered_user_recommender.py` の `ML.GENERATE_TEXT(MODEL ...)` 1 箇所のみ（本番経路）。`src/answer_generator_universal_carousel.py` の `gemini_model`（旧 2.0 系）は import 失敗時のフォールバック経路で、通常は到達しない（TECHNICAL_SPECIFICATION_v3 §8.1） |
| CREATE MODEL | リポジトリ内に SQL は存在しない（モデルはコンソール/bq で作成済み。2026/2/11、接続 `fukui-tourism.us.llm_connection`） |
| 生成パラメータ | `model_params` JSON: temperature 0.7 / max_output_tokens 8192 / thinking_level LOW（`97a6b11e` 2026-04-27 で導入） |
| 仕様書の記述 | `docs/TECHNICAL_SPECIFICATION_v3.md` §3.2・§5.3 は `llm_dataset.gemini_model` と書いているが、実コードは `gemini_model_3_flash` を参照している（`docs/LODGING_SPEC_v1.md` §2.1 は正しい） |
| 環境変数 | モデル名を切り替える仕組みは無かった → 本検証で追加（§3） |

## 2. Gemini 3 系の制約と BigQuery 側の対応（公式ドキュメント確認結果・2026-10-13 更新版）

- **BigQuery の対応**: 生成 AI 関数は 2026-09-21 のリリースノートで `gemini-3.8-flash` に対応。
  CREATE MODEL のドキュメントでも対応モデル一覧に `gemini-3.8-flash` が載っている。
- **エンドポイント**: gemini-3.x 系は「マルチリージョン endpoint（us / eu / global）のみ対応、リージョン endpoint は非対応」。
  本番と同じ **global の完全修飾 URL** を指定する（短縮名 `gemini-3.8-flash` だと US データセットでは us endpoint が自動選択され、本番と条件が変わる）。
  接続はデータセットと同じロケーション（US）である必要があり、既存の `us.llm_connection` をそのまま使える。
- **candidate_count**: Gemini 3.8 Flash では `candidate_count` / `frequency_penalty` / `presence_penalty` を送ると **API エラー**。
  現行コードは `model_params` に `generation_config.{temperature, max_output_tokens, thinking_config}` しか入れておらず、
  BigQuery の STRUCT 引数にも `candidate_count` は存在しない（ML.GENERATE_TEXT の引数: max_output_tokens / top_p / top_k / temperature / stop_sequences / ground_with_google_search / safety_settings / request_type / model_params / flatten_json_output）→ **適合**。
- **temperature / top_p / top_k**: Gemini 3 系では **バックエンドで無視される**（エラーにはならない）。互換のため従来どおり 0.7 を送る。
  ランダム性の制御は thinking_level に移っているため、両モデルの比較では thinking_level を揃える。
- **思考レベル**: BigQuery 側に専用の STRUCT 引数は無い。`model_params`（generateContent リクエスト本文を JSON 文字列で渡す引数）に
  `generation_config.thinking_config.thinking_level` を書く方式が公式の手段で、現行コードはすでにこの形。
  - gemini-3-flash-preview: MINIMAL / LOW / MEDIUM / HIGH（既定 **HIGH**）
  - gemini-3.8-flash: LOW / MEDIUM / HIGH（既定 **MEDIUM**。**MINIMAL は API エラー**）
  - `thinking_budget` は Gemini 3 以降で非推奨（併用するとエラー）→ 送らない。
- **思考トークン**: 思考中に生成されたトークンは課金対象。`ml_generate_text_result` の `usage_metadata.thoughts_token_count` で取得できる
  （SQL 変更なしで読める）。**BigQuery の出力 JSON は snake_case**（`usage_metadata.{prompt_token_count, candidates_token_count, thoughts_token_count, total_token_count}`、
  `model_version`、`candidates[0].finish_reason`）。2026-10-14 に新モデルの実応答で確認済み。コードは snake_case を優先し camelCase にも対応している。
- **思考トークンは出力上限を消費する**: 実測で `max_output_tokens=256`・思考レベル未指定（既定 MEDIUM）のとき、思考 241 トークン + 本文 11 トークンで
  `finish_reason=MAX_TOKENS` になった。本番値 8192 では余裕があるが、比較指標に **MAX_TOKENS 発生率** と **思考/本文トークン比** を加え、
  LOW / MEDIUM の 2 条件で思考トークン量を比べる。
- **max_output_tokens**: BigQuery の STRUCT 引数としては上限 8192 だが、`model_params` 経由ではモデル上限（65,536）まで渡せる。既定は従来どおり 8192。

## 3. コード変更（本ブランチ、コミット済み）

| ファイル | 変更 |
|---|---|
| `src/registered_user_recommender.py` | `get_gemini_config()` / `build_model_params()` / `extract_usage_metadata()` / `extract_generation_info()` を追加。`MODEL` と `model_params` を呼び出し時に環境変数から組み立てる。戻り値に `model_name` / `thinking_level` / `usage` / `model_version` / `finish_reason` / `generation_query_ms` を追加。`finish_reason=MAX_TOKENS` は警告ログ |
| `src/eval_main.py` | 生成後に `session_logs` へ `action_type='generation_meta'`（モデル名・思考レベル・トークン数・model_version・finish_reason・所要時間）を記録 |
| `src/recommend_core.py` | API 経路の戻り値にも同じメタ情報を含める |
| `.env.example` | `BIGQUERY_GEMINI_MODEL` / `GEMINI_THINKING_LEVEL` / `GEMINI_MAX_OUTPUT_TOKENS` を追記 |
| `sql/create_gemini_model_3_8_flash.sql` | 新モデル作成 SQL（`CREATE MODEL`、OR REPLACE ではない） |
| `sql/smoke_test_gemini_model_3_8_flash.sql` | 新モデルの疎通確認 1 行 |
| `src/tools/compare_requests.json` | 比較用の固定要望セット 10 件 |
| `src/tools/compare_models.py` | 比較ハーネス（同一要望を各モデルで実生成し JSON 保存） |
| `src/tools/compare_models_summary.py` | 集計（Markdown 表 / CSV） |
| `src/tools/analysis/07_model_compare.sql` | テスト環境の実トラフィックをモデル別に集計 |
| `src/tests/test_gemini_config.py` | 設定の既定値が本番と一致すること等のテスト |

環境変数（未設定なら本番と同じ挙動）:

| 変数 | 既定値 | 用途 |
|---|---|---|
| `BIGQUERY_GEMINI_MODEL` | `gemini_model_3_8_flash`（2026-10-26 まで `gemini_model_3_flash`。§4.6「既定値の変更」） | `fukui-tourism.llm_dataset.<名前>` のリモートモデル名（英数字と `_` のみ。不正値は既定値に戻す） |
| `GEMINI_THINKING_LEVEL` | `LOW` | LOW / MEDIUM / HIGH |
| `GEMINI_MAX_OUTPUT_TOKENS` | `8192` | 最大出力トークン数 |

## 4. 手順

### 4.0 PowerShell での注意（手順 4.1〜4.5 の bq / gcloud は Windows PowerShell から実行する前提）

1. **カンマ区切りの引数は引用符で囲む**: `--update-env-vars A=x,B=y` を引用符なしで渡すと PowerShell がカンマで配列に分割し、
   スペースで連結して gcloud に渡す。1 つ目の変数の値が `gemini_model_3_8_flash GEMINI_THINKING_LEVEL=LOW` になり、コードが不正値として
   既定値（preview モデル）に戻す（2026-10-14 リビジョン 00015 で発生。引用符で囲んで `update` し直したリビジョン 00016 で解消）。
   `--update-env-vars "A=x,B=y"`、`--remove-env-vars "A,B"` のように値全体を `"..."` で囲む。
2. **`<` リダイレクトは使えない**: PowerShell には入力リダイレクト `<` が無い（`bq query ... < file.sql` は bash 用）。
3. **`Get-Content` からのパイプは BOM が付く**: `Get-Content file.sql | bq query ...` は bq に渡る文字列の先頭に BOM が入り構文エラーになることがある。
   SQL は `(Get-Content file.sql -Raw -Encoding UTF8)` を**引数として直接渡す**（本書のコマンドはすべてこの形）。
   日本語を含む SQL を bq に渡す場合は、先に次を実行して UTF-8 に揃える（`tools/analysis/README.md` と同じ）:

   ```powershell
   $OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
   $env:PYTHONIOENCODING = 'utf-8'
   ```

### 4.1 新モデルの作成（本番モデルは上書きしない）— 2026-10-14 実行済み

`sql/create_gemini_model_3_8_flash.sql` の内容を確認してから実行する（実行済み。疎通確認も成功）。

```powershell
bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US `
  (Get-Content student-eval-2026/sql/create_gemini_model_3_8_flash.sql -Raw -Encoding UTF8)
bq show --format=prettyjson --model fukui-tourism:llm_dataset.gemini_model_3_8_flash
```

`remoteModelInfo.endpoint` が `.../locations/global/publishers/google/models/gemini-3.8-flash` になっていることを確認する。
万一 global URL で作成や生成が失敗する場合は、ENDPOINT を短縮名 `'gemini-3.8-flash'`（us マルチリージョン）に変えて再作成する（ドキュメント上は global が利用可能だが、本番の preview モデルと同じ指定方法を優先した）。

### 4.2 疎通確認（1 行生成）

```powershell
bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US --format=prettyjson `
  (Get-Content student-eval-2026/sql/smoke_test_gemini_model_3_8_flash.sql -Raw -Encoding UTF8)
```

`status` が空、`thought_tokens` に値が入ることを確認する。

### 4.3 ローカル比較（同一要望セットで両モデル × LOW / MEDIUM の 2 条件）

```powershell
cd student-eval-2026
.\.venv\Scripts\activate
cd src

# 条件1: thinking LOW（本番と同じ設定）。両モデル × 10 要望 × 2 回 = 40 生成（$2 前後）
python tools/compare_models.py --thinking LOW --runs 2
# 条件2: thinking MEDIUM（3.8 の既定値）。同じ要望セット・同じ回数
python tools/compare_models.py --thinking MEDIUM --runs 2

# 集計（4 グループ = {3_flash, 3_8_flash} × {LOW, MEDIUM} が横に並ぶ）
python tools/compare_models_summary.py --per-label --csv tools/compare_out/summary.csv
```

- 出力は `src/tools/compare_out/<モデル>__<思考レベル>/<要望>_<回>.json`（git 管理外）。既存ファイルはスキップされるので、
  やり直す場合は該当ディレクトリを退避または削除する。
- 途中で止まっても再実行すれば残りだけ生成される。要望を絞るときは `--only a_openair,b_budget`。
- 集計表の指標（モデル×思考レベル別）: 生成時間（elapsed_sec / gen_query_ms / bq_job_ms）、prompt・output・thought トークン、
  **thought/output トークン比**、本文文字数、`fabricated_quote_removed` 率、`lodging_unlisted_name` 率（in_spots=false 内訳）、
  `empty_quote`、`card_fallback`、カード枚数、**finish_reason=MAX_TOKENS 率**、finish_reason の種類、model_version。
- 見るポイント: (a) LOW→MEDIUM で thought トークンと生成時間がどれだけ増えるか、(b) MAX_TOKENS が 1 件でも出るか
  （出るなら `GEMINI_MAX_OUTPUT_TOKENS` の引き上げを検討）、(c) ガード発動率が preview 版より下がるか。
ガード判定は `eval_main.py` と同じ関数（`hotel_card_matching`）で算出しているため、本番 72h 集計（`tools/analysis/03`）の「生成比」と同じ意味で比較できる。

既存の検証ツール（`tools/verify_lodging_fixes.py` / `verify_student_issues.py` → `check_lodging_outputs.py`）も、
実行前に `$env:BIGQUERY_GEMINI_MODEL = 'gemini_model_3_8_flash'` を設定すれば新モデルで走る（出力先は同じなので退避してから実行）。

### 4.4 テスト環境（Cloud Run）だけ新モデルに切り替える

本番サービス `fukui-tourism-evaluation-3flash` には設定しない（検証期間中の方針。2026-10-24 に §4.6 の手順で本番へ反映済み）。テスト環境は `fukui-tourism-eval-lodging`（asia-northeast1）。
切替前のテスト環境の env は GOOGLE_CLOUD_PROJECT / SURVEY_FORM_URL / SURVEY_FORM_ENTRY_ID の 3 つだけで、
`BIGQUERY_DATASET` は未設定（コードの既定値 `student_eval_2026`、`src/evaluation_db.py` 20 行目）。既定値で動いているので deploy では指定しない。
**2026-10-14 リビジョン 00016（コミット ba6606a7 のイメージ）で `BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash` / `GEMINI_THINKING_LEVEL=LOW` が有効**
（ログで `model_version: gemini-3.8-flash` を確認済み）。

```powershell
# 0. 事前確認: 本番ではないこと、現在の env を控える（戻すときの参照用）
gcloud run services describe fukui-tourism-eval-lodging --region asia-northeast1 --format "yaml(spec.template.spec.containers[0].env)"

# 1. 本ブランチ（student-eval-2026）のコードをテスト環境にデプロイし、環境変数でモデルを切り替える
#    ※ --update-env-vars の値は必ず "..." で囲む（§4.0 の 1）
cd student-eval-2026
gcloud run deploy fukui-tourism-eval-lodging --source . --region asia-northeast1 `
  --update-env-vars "BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash,GEMINI_THINKING_LEVEL=LOW"

# 2. 設定値とログで実際に使われたモデルを確認（value が gemini_model_3_8_flash だけになっていること）
gcloud run services describe fukui-tourism-eval-lodging --region asia-northeast1 --format "yaml(spec.template.spec.containers[0].env)"
gcloud run services logs read fukui-tourism-eval-lodging --region asia-northeast1 --limit 200 | Select-String "Gemini model:|BIGQUERY_GEMINI_MODEL"

# 思考レベルだけ変える（MEDIUM 条件の実トラフィック比較をする場合）
gcloud run services update fukui-tourism-eval-lodging --region asia-northeast1 --update-env-vars "GEMINI_THINKING_LEVEL=MEDIUM"

# 戻す（環境変数を外せば既定 = 本番と同じ preview モデル / LOW）
gcloud run services update fukui-tourism-eval-lodging --region asia-northeast1 --remove-env-vars "BIGQUERY_GEMINI_MODEL,GEMINI_THINKING_LEVEL"
```

ログに `BIGQUERY_GEMINI_MODEL が不正です（英数字と_のみ）: ... -> 既定値 gemini_model_3_flash（値にスペースまたは = が含まれています…）`
が出た場合は §4.0 の 1 の症状。値全体を引用符で囲んで `update` し直す（再デプロイは不要）:

```powershell
gcloud run services update fukui-tourism-eval-lodging --region asia-northeast1 `
  --update-env-vars "BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash,GEMINI_THINKING_LEVEL=LOW"
```

- 生成ごとのログに `Gemini model: fukui-tourism.llm_dataset.gemini_model_3_8_flash / thinking_level=LOW` と
  `Gemini usage: {...} / {'model_version': 'gemini-3.8-flash', 'finish_reason': 'STOP'}` が出る。
- `BIGQUERY_DATASET` は未設定のまま（既定値 `student_eval_2026`）にし、本番 `evaluation` には書き込まない。
  `tools/analysis/07_model_compare.sql` もこの `fukui-tourism.student_eval_2026.session_logs` を参照している。

### 4.5 テスト環境の実トラフィックを集計

`tools/analysis/07_model_compare.sql` の `TIMESTAMP(...)` を比較期間（UTC）に書き換え、`tools/analysis/README.md` の方法で (1)〜(4) を実行する。
`generation_meta` のある生成のみが対象（本変更のデプロイ後に生成された分）。
(1) 生成時間・トークン・MAX_TOKENS 率（model × thinking 別）、(2) ガード発動率、(3) 日別、(4) 名称別。

### 4.6 判断と本番反映 — 2026-10-24 実施済み

**実施記録（2026-10-24）**

| 項目 | 内容 |
|---|---|
| 対象 | 本番 Cloud Run サービス `fukui-tourism-evaluation-3flash`（asia-northeast1、プロジェクト fukui-tourism） |
| 新リビジョン | **00007-peg**（`student-eval-2026` ブランチ コミット dea4745c のソース。`--source .` で `student-eval-2026/` からビルド） |
| 戻し先 | **00006-6c6**（旧ソース `evaluation-service-3flash/`、gemini_model_3_flash = gemini-3-flash-preview） |
| 手順 | `gcloud run deploy fukui-tourism-evaluation-3flash --project "fukui-tourism" --source . --region "asia-northeast1" --no-traffic --tag "v38" --update-env-vars "..."` で無トラフィックの新リビジョンを作成 → タグ URL（`https://v38---...run.app`）で生成を確認 → `gcloud run services update-traffic fukui-tourism-evaluation-3flash --project "fukui-tourism" --region "asia-northeast1" --to-latest` で全トラフィックを切替 |
| 環境変数（`--update-env-vars`。切替時点ではコードの既定値が `gemini_model_3_flash` だったため環境変数で指定。下記「既定値の変更」も参照） | `BIGQUERY_DATASET=evaluation`（本番データセット。`evaluation_db.py` の既定値は `student_eval_2026` なので必須）/ `BIGQUERY_LLM_DATASET=llm_dataset` / `BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash` / `GEMINI_THINKING_LEVEL=LOW`。本番フォーム等の既存 3 変数（`GOOGLE_CLOUD_PROJECT` / `SURVEY_FORM_URL` / `SURVEY_FORM_ENTRY_ID`）は `student-eval-2026/deploy/env.production.yaml` に記録（旧 `evaluation-service-3flash/env.yaml` の値そのまま）。`.env` はイメージに含めない（`.gcloudignore` が `.gitignore` を取り込む。§3b） |
| 確認（Cloud Run ログ） | 生成ごとに `Gemini model: fukui-tourism.llm_dataset.gemini_model_3_8_flash / thinking_level=LOW / max_output_tokens=8192`、`Hotels injected: 115 (official_description: 44, closed excluded: 1 ['料理旅館 古八'])`、`Closed/defunct spots excluded from search candidates: 0 (name matches 廃業|閉店|閉館)`、`Closed spots excluded by id list (data/closed_spots.json): 3 registered, 3 present in embeddings_spot: [...]`、`Gemini usage: ... 'model_version': 'gemini-3.8-flash', 'finish_reason': 'STOP'`。`BIGQUERY_GEMINI_MODEL が不正です` が出ていないこと（§4.0 の引用符の症状） |
| 確認（BigQuery `evaluation.session_logs`、2026-10-24） | 切替後の生成 3 件（17:35・17:41・17:42 JST）の `generation_meta` が `model=gemini_model_3_8_flash\|thinking=LOW\|model_version=gemini-3.8-flash\|finish_reason=STOP`（prompt_tokens 約 34,970〜34,980、output_tokens 975〜1,273、thought_tokens None）。同時刻に `lodging_unlisted_name` = `レインボーマリン\|in_spots=true`（▼公式スポット由来の宿が一覧外表示つきで提案された。LODGING_SPEC §0.4 のとおり仕様） |
| 書き込み先の分離 | `evaluation` に本番の生成が記録され、`student_eval_2026` はテスト環境の生成のみ（同日 6 件）。混在なし |
| 戻す手順 | `gcloud run services update-traffic fukui-tourism-evaluation-3flash --project "fukui-tourism" --region "asia-northeast1" --to-revisions "fukui-tourism-evaluation-3flash-00006-6c6=100"`（旧リビジョンは旧ソースの `.env` 焼き込みで `evaluation` に書く。環境変数は旧リビジョンに影響しない） |

**既定値の変更（2026-10-26）**: コードの `DEFAULT_GEMINI_MODEL` と `.env.example` の `BIGQUERY_GEMINI_MODEL` を `gemini_model_3_8_flash` に変更した（本番・テスト環境・ローカルとも既定で 3.8 Flash。旧 3 Flash に戻す場合のみ `BIGQUERY_GEMINI_MODEL=gemini_model_3_flash` を明示指定。本番の `--update-env-vars` の `BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash` は既定値と同じ値になり、設定したままで問題ない。`tests/test_gemini_config.py` の既定値テストも更新）。

**本番ソースの移行**: 本日以降、本番のソースは `student-eval-2026` ブランチ（ディレクトリ `student-eval-2026/`）であり、
`evaluation-service-3flash/`（別 git リポジトリ、最終コミット 9f2cbb6 2026-08-26）は**凍結・参照のみ**とする（アブレーション実験の記録 `ablation/` と旧仕様書の置き場。
コード面では `student-eval-2026` が全修正を含むことを 2026-10-24 の全差分比較で確認済み。デプロイ元として使わない）。
今後の本番デプロイは `student-eval-2026/` から `--source .` ＋ `--update-env-vars`（環境変数は上表と `deploy/env.production.yaml`）で行う。
テスト環境 `fukui-tourism-eval-lodging` との違いは環境変数（`BIGQUERY_DATASET` 未設定＝`student_eval_2026`、フォームはテスト用）だけで、ソースは同一。

**周辺ドキュメント**: `docs/TECHNICAL_SPECIFICATION_v3.md` §1.3・§3.2・§3.5・§5.3 のモデル名・リビジョン・ソースを更新（v3.5）。
`student-eval-2026/README.md` に本番ソース移行の注記。宿泊提案の仕様は `docs/LODGING_SPEC_v1.md`。

## 5. 比較結果（2026-10-14 ローカル比較・summary.csv）

`tools/compare_models.py --runs 2` を LOW / MEDIUM の 2 条件で実行（要望 10 件 × 2 回 = 各条件 20 生成、合計 80 生成、失敗 0）。
集計は `tools/compare_models_summary.py --csv tools/compare_out/summary.csv` の出力を再集計したもの。
prompt トークンは 4 条件とも同一（平均 26,965）で、要望セット・grounding が揃っていることを確認している。

| 指標 | 3.8 Flash LOW | 3.8 Flash MEDIUM | 3 Flash Preview LOW（現行） | 3 Flash Preview MEDIUM |
|---|---|---|---|---|
| model_version | gemini-3.8-flash | gemini-3.8-flash | gemini-3-flash-preview | gemini-3-flash-preview |
| 生成クエリ gen_query 平均 / 中央値（秒） | **26.7 / 25.1** | 47.0 / 47.6 | 28.2 / 30.3 | 35.0 / 34.4 |
| 関数全体 elapsed 平均 / 中央値（秒） | **36.3 / 35.0** | 56.8 / 57.3 | 37.8 / 39.5 | 44.5 / 44.0 |
| BigQuery ジョブ bq_job 平均（秒） | 22.5 | 42.3 | 24.3 | 30.1 |
| 思考トークン 平均 | **0**（20 件すべて未報告 = 未使用） | 1,677（20/20 件で使用） | 1,321（14/20 件で使用） | 2,093（20/20 件で使用） |
| 出力トークン 平均 / 中央値 | 1,328 / 1,323 | 1,866 / 1,853 | 1,471 / 1,496 | 1,664 / 1,624 |
| 本文文字数 平均 / 中央値 | 2,115 / 2,147 | 2,957 / 2,937 | 2,403 / 2,453 | 2,711 / 2,659 |
| fabricated_quote_removed（生成数 / イベント） | **0 / 0** | 0 / 0 | 3 / 3（15.0%） | 2 / 2（10.0%） |
| lodging_unlisted_name 全体（生成数 / イベント） | 6 / 7 | 5 / 5 | 7 / 11 | 6 / 8 |
| 　うち in_spots=false（生成数 / イベント） | **0 / 0** | 0 / 0 | 1 / 1 | 1 / 1 |
| empty_quote | 0 | 0 | 1（5.0%） | 0 |
| card_fallback | 0 | 0 | 0 | 0 |
| カード枚数 平均 | 2.6 | 2.8 | 2.9 | 3.1 |
| finish_reason=MAX_TOKENS | 0 | 0 | 0 | 0 |

ガード発動の内訳（現行モデルのみ発動）:

- fabricated_quote_removed: 3 Flash LOW は e_pet / g_seafood_solo / i_sea_friends の各 1 件、MEDIUM は f_dino_family / g_seafood_solo の各 1 件。
  うち 3 件は「べにや」の創業由来文を要約・改変した引用（best_ratio 0.15〜0.19）で、本番 72h 集計（`tools/analysis/03`、べにや 182 件）と同じパターン。
- lodging_unlisted_name in_spots=false: 両条件とも 1 件で、いずれも「旅行の（際の）アドバイス」という見出しの誤検出（施設名の捏造ではない）。
  in_spots=true（公式スポットには実在する民宿型）は 4 条件とも 5〜7 生成で発生しており、モデル差ではなく hotels.json のデータギャップ。
- empty_quote: 3 Flash LOW の f_dino_family 1 件。

### 5.1 読み取れること

1. **3.8 Flash の LOW は思考トークンをまったく使っていない**（`thoughts_token_count` が 20 件すべて未報告）。それでも創作引用削除ゼロ・リスト外（in_spots=false）ゼロ・空引用ゼロで、
   現行モデルより品質ガードの発動が減っている。3.8 の LOW は実質「思考なし」として動いており、それが速度（生成クエリ 26.7 秒、現行比 −1.5 秒、MEDIUM 比 −20 秒）の要因。
2. **MEDIUM にする理由がない**。3.8 Flash の MEDIUM は LOW の倍近く遅く（47.0 秒）、品質ガードは LOW と同じゼロ。本文は長くなる（2,957 字）が、思考 1,677 トークン分の時間とコストを払う価値は本比較では見えない。
3. **3.8 LOW の本文はやや短い**（平均 2,115 字。現行 LOW 2,403 字、−12%）。これまでの運用で情報不足が満足度低下の一因と見られてきた経緯からすると、
   学生検証で「宿の説明が薄くなっていないか」「スポット紹介の数が減っていないか」を見ておく価値がある。カード枚数も 2.6 枚と 4 条件で最少。
4. MAX_TOKENS は 4 条件とも 0 件。本番値 max_output_tokens=8192 に対し、思考+本文の最大でも 4,000 トークン程度で余裕がある。

### 5.2 判断

**gemini_model_3_8_flash × thinking LOW を採用候補とする**（2026-10-14）。テスト環境 `fukui-tourism-eval-lodging` を §4.4 の手順で LOW のまま切り替え、
実トラフィックで §4.5（`07_model_compare.sql`）の指標と、本文の短さの影響（学生検証・アンケート top-box）を確認したうえで本番反映を判断する。
本番反映の手順は §4.6。環境変数 `GEMINI_THINKING_LEVEL` は既定の LOW のまま変更しない。

### 5.3 学生検証結果とプロンプト修正（2026-10-20）

テスト環境 `fukui-tourism-eval-lodging`（§4.4 の設定: `gemini_model_3_8_flash` × LOW）での学生検証 60 行の結果は **重大 0・軽微 11**。
軽微 11 件のうち 8 件が「提案した宿の説明が薄い／ないに等しい」で、駅前ビジネスホテル系（ホテル リバージュアケボノ・コートヤード・バイ・マリオット福井・アズイン福井 等）と、
▼公式スポットに紹介文が無い（検索に入らなかった）施設に集中した。§5.1 の 3 で懸念した「本文の短さ・宿の説明の薄さ」が、実トラフィックで顕在化した形。

#### 原因の切り分け

- 修正前のプロンプトは、宿の紹介を「属性（エリア・施設タイプ・温泉の有無）＋公式の紹介文（あれば）」の 2 要素と定めていたが、
  (1) 説明文があっても引用を省略してよいと読める、(2) 属性のうち本文に出す項目が 3 行に固定され、持っているチェックイン/チェックアウトを使っていない、
  (3) 何も書けない施設でどう締めるかが未定義で、モデルが「ビジネスにも観光にも便利」のような一般論で埋めるか（創作寄り）、属性 3 行だけで終えるか（薄い）に分かれていた。
  修正前の 3.8 LOW ローカル出力 20 件でも、一般論フレーズ（「便利な立地」「拠点として」等）が 8 件、説明があるのに引用しない施設が散見された。
- 3.8 Flash の LOW は思考トークンを使わない（§5.1 の 1）ため、プロンプトで書式を明示しない部分は現行モデルより簡素に出る傾向がある。

#### プロンプト修正（`src/registered_user_recommender.py` 【宿泊提案のルール】。`docs/LODGING_SPEC_v1.md` §2.2.1 に転記）

各施設の紹介に次の (a)(b)(c) を明示した。既存の禁止規則（料金非言及・格上げ禁止・リスト外施設名禁止・観光客の声はエリア主語）は変更していない。

| 項目 | 内容 |
|---|---|
| (a) 公式の紹介の引用 | ▼公式スポットに同一名称の項目と説明があれば、**必ず**説明文から連続する 1〜2 文を「公式の紹介では「…」とのことです。」で原文引用（省略・要約・言い換えでの代替は禁止） |
| (b) 属性の箇条書き | エリア・施設タイプ・温泉・チェックイン/チェックアウトの 4 行（リストの値のとおり）。その施設の説明文に食事・設備の記載がある場合に限り「食事:」「設備:」行を説明文の語のまま追加可 |
| (c) 情報が無い項目は書かない | リストにも説明文にも無い事柄（食事・設備・眺望・客室・雰囲気・料金）は欄も文も書かない。「食事: 情報なし」や一般論（「ビジネスにも観光にも便利」等）での水増しは創作として禁止。属性だけの施設は箇条書き＋公式サイト案内で終えてよい |
| 書く順序・記載例 | ### 施設名 → (b) → (a) → 同エリアの声 → 公式サイト案内。記載例をプロンプトに同梱 |
| 分量の目安 | 「宿の描写を膨らませない」を「(a)(b) で具体性を出し、それ以外の文で膨らませない」に変更 |

プロンプト静的部分: 前コミット比 **+1,162 字**（`tools/prompt_delta.py`）。prompt トークン平均 26,965 → 27,628（+663）。

#### ローカル比較（`tools/compare_requests.json` の 10 要望 × 3.8 Flash × LOW × 1 回。出力は `tools/compare_out_promptv2/`、git 管理外）

修正前の値は §5 の 3.8 Flash LOW 列（同じ 10 要望 × 2 回 = 20 生成）。修正後は同じ要望を 1 回ずつ生成（10 生成、失敗 0）。

| 指標 | 修正前 3.8 LOW（§5、20 生成） | 修正後 3.8 LOW（10 生成） |
|---|---|---|
| 本文文字数 平均 / 中央値 | 2,115 / 2,147 | 2,130 / 2,184 |
| 宿泊提案節の文字数 平均 / 中央値 | 618 / 599 | 662 / 619 |
| 出力トークン 平均 / 中央値 | 1,328 / 1,323 | 1,346 / 1,363 |
| prompt トークン 平均 | 26,965 | 27,628 |
| fabricated_quote_removed（生成数 / イベント） | 0 / 0 | 0 / 0 |
| lodging_unlisted_name 全体（生成数 / イベント） | 6 / 7 | 3 / 4 |
| 　うち in_spots=false（生成数 / イベント） | 0 / 0 | 0 / 0 |
| 「公式の紹介では」引用 合計（1 生成あたり） | 26（1.3） | 16（1.6） |
| 3 文以上の引用がある生成数 | 7 | 1 |
| チェックイン/チェックアウト行 合計 | 0 | 26 |
| 食事:/設備: 行 合計 | 0 | 5（お部屋食・朝食・大浴場・駐車場・足湯。すべて説明文の語と一致） |
| 一般論フレーズ（便利な立地・拠点として・落ち着いた雰囲気 等）合計 | 8 | 0 |
| カード枚数 平均 | 2.6 | 2.6 |
| empty_quote / card_fallback / MAX_TOKENS | 0 / 0 / 0 | 0 / 0 / 0 |
| elapsed 平均 / 中央値（秒） | 36.3 / 35.0 | 34.3 / 32.3 |

要望別（本文字数 / 出力トークン / 創作引用削除 / リスト外(うち in_spots=false)。修正前は 2 回分）:

| 要望 | 修正前 1 回目 | 修正前 2 回目 | 修正後 |
|---|---|---|---|
| a_openair | 2064 / 1288 / 0 / 0(0) | 2260 / 1431 / 0 / 0(0) | 2182 / 1388 / 0 / 0(0) |
| b_budget | 1940 / 1215 / 0 / 0(0) | 2300 / 1472 / 0 / 0(0) | 2222 / 1411 / 0 / 0(0) |
| c_barrierfree | 2176 / 1299 / 0 / 0(0) | 2344 / 1439 / 0 / 0(0) | 2271 / 1440 / 0 / 0(0) |
| d_villa | 2077 / 1353 / 0 / 1(0) | 1764 / 1076 / 0 / 1(0) | 2225 / 1422 / 0 / 1(0) |
| e_pet | 2068 / 1243 / 0 / 2(0) | 2305 / 1393 / 0 / 1(0) | 2186 / 1337 / 0 / 2(0) |
| f_dino_family | 1736 / 1078 / 0 / 0(0) | 2118 / 1284 / 0 / 0(0) | 2088 / 1292 / 0 / 0(0) |
| g_seafood_solo | 2237 / 1452 / 0 / 0(0) | 2564 / 1733 / 0 / 0(0) | 1760 / 1136 / 0 / 0(0) |
| h_history | 2250 / 1454 / 0 / 1(0) | 1996 / 1318 / 0 / 1(0) | 1907 / 1248 / 0 / 1(0) |
| i_sea_friends | 2185 / 1328 / 0 / 0(0) | 1749 / 1049 / 0 / 0(0) | 2156 / 1326 / 0 / 0(0) |
| j_awara_gourmet | 2189 / 1453 / 0 / 0(0) | 1977 / 1201 / 0 / 0(0) | 2301 / 1463 / 0 / 0(0) |

lodging_unlisted_name はすべて in_spots=true（民宿 陣屋・レインボーマリン・こはち = ▼公式スポットには実在し hotels.json に無い民宿型。§5 と同じデータギャップ）。

#### 施設ブロック単位の照合（修正後 10 生成・30 施設ブロック。prompt の▼公式スポットと突き合わせ）

- (a) 同一名称の▼公式スポットに説明がある施設 16 ブロックはすべて引用あり（省略 0）。説明が無い 14 ブロックはすべて引用なし（創作引用 0）。
  （i_sea_friends の「東尋坊温泉　三国オーシャンリゾート＆ホテル」は、観光スポット「東尋坊」の項目があるだけで同名の宿の項目は無く、引用しないのが正しい）
- (b) 「食事:」「設備:」行 5 件はいずれもその施設の説明文に同じ語がある（べにや=お部屋食、福井マンテンホテル駅前=朝食・大浴場、アズイン福井=駐車場、あわら温泉グランドホテル=足湯）。
- (c) 説明が無い施設（例: f_dino_family の 3 軒、g_seafood_solo の 3 軒）は属性 4 行＋エリアの声（あれば）＋公式サイト案内で終わり、一般論での水増しは 0。
  **ビジネスホテル系で検索に説明が入った場合**（c_barrierfree の福井マンテンホテル駅前・アズイン福井）は、属性 4 行＋食事/設備行＋引用の形になり、学生検証で指摘された「説明が薄い」状態は解消する。
  検索に説明が入らなかった場合は属性 4 行だけになる点は本修正後も変わらない（根本対策は `docs/LODGING_SPEC_v1.md` §6.6 の公式説明の事前結合）。

#### 読み取れること・次の確認

1. 本文字数・出力トークンはほぼ変わらず（+15 字 / +18 トークン）、宿泊提案節だけが +44 字。引用 1〜2 文の制限で長い引用が減り、その分を属性行と食事/設備行が埋めた。生成時間も変わらない。
2. 品質ガードの発動（創作引用削除・リスト外 in_spots=false・空引用・MAX_TOKENS）は修正前後とも 0。prompt が 663 トークン増えても MAX_TOKENS の余裕は十分。
3. 修正後は 1 回ずつの生成なので、ばらつきは §4.5 の実トラフィック集計と次回の学生検証で確認する。見るポイントは「説明がある施設で引用が落ちる率」（上記 0/16）と「ビジネスホテル系の説明の薄さ」の指摘が減るか。
4. テスト環境への反映は §4.4 と同じ deploy コマンド（環境変数は設定済みなので `--source .` の再デプロイのみ）。本番は未変更。

## 6. 参照

- BigQuery リリースノート 2026-09-21: generative AI functions now support `gemini-3.8-flash`
- The CREATE MODEL statement for remote models over LLMs（ENDPOINT、global endpoint、gemini-3.x はマルチリージョンのみ）
- The ML.GENERATE_TEXT function（STRUCT 引数一覧、`model_params`、出力列）
- Developer's guide to Gemini 3.8 Flash（thinking_level LOW/MEDIUM/HIGH、MINIMAL 不可、candidate_count 等は API エラー、temperature 等は無視）
- Thinking（Gemini Enterprise Agent Platform）: モデル別の thinking_level 対応表、`thinking_budget` 非推奨、思考トークンの課金
