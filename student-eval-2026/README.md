# 福井県観光レコメンド評価実験サービス

## ⚠️ 学生実験参加者への重要な注意事項

このサービスは評価実験用です。以下を厳守してください:

1. **本番 BigQuery データセット (`evaluation`) には絶対に書き込まないこと**
   - 必ず `.env` の `BIGQUERY_DATASET=student_eval_2026` を設定
   - `evaluation_db.py` のデフォルトは `student_eval_2026` だが、念のため明示すること

2. **本番 Google フォームには絶対に送信しないこと**
   - `.env` の `SURVEY_FORM_URL` には自分のテストフォーム URL を設定
   - 空欄のままでも動作確認は可能

3. **サービスアカウントキーは Git に含めないこと**
   - `service-account.json` は `.gitignore` で除外済み
   - 必ずローカルにのみ保存し、コミットしないこと

詳細はセットアップ手順を参照してください。

---

## 📍 本番ソースについて（2026-10-24〜）

- **本番 Cloud Run サービス `fukui-tourism-evaluation-3flash` のソースは、このディレクトリ（ブランチ `student-eval-2026`）です。**
  2026-10-24 にリビジョン 00007-peg（コミット dea4745c、`gemini_model_3_8_flash` × thinking LOW）で切り替えました。
  旧ソースの `evaluation-service-3flash/`（リポジトリ直下の別 git リポジトリ）は**凍結・参照のみ**で、デプロイ元として使いません。
- 本番とテスト環境 `fukui-tourism-eval-lodging` はソースが同一で、違いは Cloud Run の環境変数だけです。
  本番は `BIGQUERY_DATASET=evaluation` / `BIGQUERY_LLM_DATASET=llm_dataset` / `BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash` /
  `GEMINI_THINKING_LEVEL=LOW` と `deploy/env.production.yaml` の 3 変数を `--update-env-vars` で設定します（`.env` はイメージに含めません）。
  テスト環境は `BIGQUERY_DATASET` を設定せず既定値 `student_eval_2026` で動かします。
- 本番デプロイの手順・確認・戻し先は `docs/MODEL_MIGRATION_3_8_FLASH.md` §4.4・§4.6、宿泊提案の仕様は `../docs/LODGING_SPEC_v1.md`。
- 上の「学生実験参加者への注意事項」はローカル実行・テスト環境向けのもので、引き続き有効です。

---

## 📌 概要

福井県観光連盟の会員向けに、AI観光レコメンドシステムの評価実験を実施するための簡易版Webアプリケーションです。

**主な特徴:**
- ユーザーID（S001形式）による匿名管理
- 自由記述による旅行希望の入力
- Gemini（gemini-3.8-flash、BigQuery ML.GENERATE_TEXT）によるAIレコメンド生成と、観光連盟選定116施設の宿泊提案
- 4,665枚の画像データベースから厳選表示
- Google フォームと連携したアンケート収集

## 🚀 クイックスタート

### 1. 必要なファイルをコピー

既存のchatbotディレクトリから以下のファイルをコピーしてください：

```bash
# CSVファイル（4,665枚の画像データベース）
cp ../chatbot/fukui_photos_final_title_url.csv ./

# 既存の Python モジュール（レコメンド生成に必要）
cp ../chatbot/src/registered_user_recommender_integrated_improved.py ./src/
cp ../chatbot/src/registered_user_recommender.py ./src/
cp ../chatbot/src/integrated_vertical_carousel.py ./src/
cp ../chatbot/src/image_loader.py ./src/

# バックアップ用（オプション）
cp ../chatbot/src/answer_generator_universal_carousel.py ./src/
```

### 2. BigQuery テーブルの作成

```bash
# Google Cloud CLIを使用
bq query --use_legacy_sql=false < create_tables.sql

# または Google Cloud Console で create_tables.sql の内容を実行
```

### 3. 環境変数の設定

```bash
# .env ファイルを作成
cp .env.example .env

# .env ファイルを編集して以下を設定:
# - BIGQUERY_DATASET: student_eval_2026（本番の evaluation には書き込まない）
# - SURVEY_FORM_URL: Google フォームのURL
# - SURVEY_FORM_ENTRY_ID: フォームのエントリID（オプション）
# - GOOGLE_APPLICATION_CREDENTIALS: コメントアウトのまま（サービスアカウント鍵を使う場合のみ有効化）

# BigQuery の認証は Application Default Credentials を使う（初回のみ。ブラウザでログイン）
gcloud auth application-default login
gcloud config set project fukui-tourism
```

`GOOGLE_APPLICATION_CREDENTIALS` を `/path/to/service-account-key.json` のまま有効にすると、起動時に
`DefaultCredentialsError: File /path/to/service-account-key.json was not found.` で止まります（「学生向け：最新の取り込みと動作確認」手順 4 を参照）。

### 4. ローカルで実行

```bash
# Python 仮想環境の作成
python -m venv .venv

# Windows
.\.venv\Scripts\activate
# Mac/Linux
source .venv/bin/activate

# 依存関係のインストール
pip install -r requirements.txt

# アプリケーション起動
streamlit run src/eval_main.py
```

## 🎓 学生向け：最新の取り込みと動作確認

教員側の更新（2026-10-24 の宿泊提案ガード・廃業台帳・gemini-3.8-flash 切替など）を自分の環境に取り込み、
動作を確認する手順です。コマンドはすべて **Windows PowerShell** で、リポジトリの `student-eval-2026` ディレクトリで実行します。

### 1. 最新コードの取り込み（git）

```powershell
cd <リポジトリの場所>\fukui-tourism\student-eval-2026

git status                      # 自分の変更が残っていないか確認（残っていれば先に commit か stash）
git fetch origin                # リモートの最新を取得
git checkout student-eval-2026  # 対象ブランチへ（初回は origin/student-eval-2026 から自動作成される）
git pull --ff-only origin student-eval-2026
git log -1 --oneline            # 取り込んだコミットを確認
```

- `git pull --ff-only` が失敗する場合は、自分のコミットとリモートが分岐しています。自分の変更を別ブランチに退避してから
  `git reset --hard origin/student-eval-2026` でリモートに合わせてください（退避しないと自分の変更は消えます）。
- `hotels.json` などは Downloads に置いたファイルで上書きせず、必ず git 経由で取り込んでください。

### 2. 仮想環境の作り直しと依存関係のインストール

`requirements.txt` が更新されている可能性があるので、仮想環境は作り直します。

```powershell
deactivate 2>$null                       # 有効化中なら解除
Remove-Item -Recurse -Force .venv        # 古い仮想環境を削除
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```

- `Activate.ps1` が「スクリプトの実行が無効」で止まる場合は、一度だけ
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` を実行してからやり直してください。
- `.env` は仮想環境とは別のファイルなので消えません。無い場合は `cp .env.example .env` で作り、`BIGQUERY_DATASET=student_eval_2026` を
  確認します（上の「学生実験参加者への重要な注意事項」を参照）。BigQuery の認証は手順 4 の `gcloud auth application-default login` で行い、
  `GOOGLE_APPLICATION_CREDENTIALS` はサービスアカウント鍵を使う場合以外はコメントアウトのままにします。

### 3. 既存テスト 4 本の実行（1 行）

ネットワークも BigQuery も使わないテストです。`src` 配下のモジュールだけで動きます。

```powershell
foreach ($t in "gemini_config","hotel_card_matching","hotel_spot_join","closed_spots") { Write-Host "== test_$t"; python -X utf8 src\tests\test_$t.py; if ($LASTEXITCODE -ne 0) { Write-Host "NG: test_$t" -ForegroundColor Red; break } }
```

**成功時の出力の見方**（4 本とも最後まで走り、赤い `NG:` 行が出なければ成功）:

| テスト | 内容 | 成功時の最終行 |
|---|---|---|
| `test_gemini_config.py` | モデル名・thinking_level の環境変数解釈、ML.GENERATE_TEXT の応答解析 | `test_...: OK` が並び、最後に `all passed` |
| `test_hotel_card_matching.py` | 宿泊施設カード照合（表記揺れ 580 件）、創作引用・リスト外施設ブロックの削除ガード（テスト 1〜14） | `1.` 〜 `14.` の各行が `OK`、最後に `ALL PASS（表記揺れ 580件 + 節外非検出 116件 + 機能テスト）` |
| `test_hotel_spot_join.py` | hotels.json と公式スポットの名寄せ・official_description の注入ペイロード | `ALL PASS（… + 実データ 44/116 件に紹介文）` |
| `test_closed_spots.py` | 廃業・休業台帳 `data/closed_spots.json` の検証と除外ヘルパー | `1.` 〜 `6.` が `OK`、最後に `ALL PASS（closed_spots.json 3 件: detail_4112 こはち(廃業), …）` |

失敗すると、後ろ 3 本は `FAIL: [番号] 理由` の行と `合計 N 件の失敗` を出して終了コード 1 になり、上のコマンドはそこで止まります。
成功時に `WARNING` / `INFO` のログは出ません。`test_gemini_config.py`（不正な環境変数値を与えて既定値に戻ることを確認）と
`test_closed_spots.py`（存在しない台帳パスを与えて空リストが返ることを確認）はコード側が WARNING を出す状況をわざと作りますが、
期待どおりの動作なのでテスト側でそのログを抑止しています。`WARNING` が出たら抑止していない箇所からのもので、内容を確認してください。
`test_gemini_config.py` は `AssertionError` のトレースバックが失敗です。`ModuleNotFoundError` は仮想環境が有効化されていないか、
手順 2 の `pip install` が終わっていないことが原因です。

### 4. ローカル起動と生成ログの確認（streamlit）

`.env` で次を確認してから起動します（2026-10-26 からコードも `.env.example` も既定で 3.8 Flash なので、`.env.example` をそのまま使ってよい。
`BIGQUERY_GEMINI_MODEL` を書かなくても `gemini_model_3_8_flash` になる）:

```
BIGQUERY_DATASET=student_eval_2026
BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash
GEMINI_THINKING_LEVEL=LOW
```

**BigQuery の認証（初回のみ）**: ローカル実行は Google Cloud SDK の Application Default Credentials を使います。
初回、または認証の期限切れで `google.auth.exceptions.DefaultCredentialsError` / `RefreshError` が出たときは、次を実行してブラウザで
自分の Google アカウント（`fukui-tourism` プロジェクトに BigQuery の権限があるもの）でログインします。

```powershell
gcloud auth application-default login
gcloud config set project fukui-tourism
```

`.env` の `GOOGLE_APPLICATION_CREDENTIALS` は **コメントアウトのまま**にしてください（`.env.example` は既定でコメントアウト済み）。
この行を `/path/to/service-account-key.json` のまま有効にして起動すると、次のエラーで止まります。

```
google.auth.exceptions.DefaultCredentialsError: File /path/to/service-account-key.json was not found.
```

サービスアカウント鍵を教員から渡された場合だけ、この行を鍵ファイルの実際のパスに書き換えて有効化します（鍵は Git に含めないこと）。

```powershell
$env:PYTHONUTF8 = "1"            # ログの日本語が文字化けしないように
streamlit run src/eval_main.py
```

ブラウザで開いたら、ユーザー登録 → 旅行の希望（例: 「ペットがいるためペットも泊まれる宿を使用したい」）を入力して**レコメンドを 1 回生成**します。
生成中に、`streamlit` を起動したターミナルへ次の 2 行が出ることを確認してください（`INFO:registered_user_recommender:` の接頭辞付き）:

```
INFO:registered_user_recommender:Hotels injected: 115 (official_description: 44, closed excluded: 1 ['料理旅館 古八'])
INFO:registered_user_recommender:Gemini model: fukui-tourism.llm_dataset.gemini_model_3_8_flash / thinking_level=LOW / max_output_tokens=8192
```

`Hotels injected:` の件数は要望文で変わります。要望に **温泉・露天風呂・源泉・湯** のいずれかを含む場合（温泉系の要望）は、
温泉なしの 39 施設を注入前に除外するため次のようになります。その直前に `Onsen request detected: excluded 39 non-onsen hotels from prompt: [...]` も出ます。

```
INFO:registered_user_recommender:Onsen request detected: excluded 39 non-onsen hotels from prompt: ['ホテルエコノ福井駅前', ...]
INFO:registered_user_recommender:Hotels injected: 76 (official_description: 39, closed excluded: 1 ['料理旅館 古八'])
```

| 確認項目 | 期待値 | 違っていたら |
|---|---|---|
| `Hotels injected:` の件数 | 温泉系以外の要望: `115`（hotels.json 116 件から台帳の `hotel_name`＝料理旅館 古八 を除いた数）。温泉系の要望（温泉・露天風呂・源泉・湯を含む）: `76`（115 から温泉なし 39 施設を除いた数） | `116` なら `data/closed_spots.json` が読めていない（起動時に `closed_spots.json not found` の WARNING が出る）。`git pull` が完了しているか確認。温泉系以外の要望で `76` なら要望文に「湯」などが含まれていないか確認 |
| `official_description:` | 温泉系以外: `44`。温泉系: `39` | hotels.json が古い（Downloads の版で上書きしていないか） |
| `closed excluded:` | `1 ['料理旅館 古八']` | 台帳が古い。手順 1 からやり直し |
| `Gemini model:` | `...gemini_model_3_8_flash / thinking_level=LOW` | `gemini_model_3_flash` なら、古い `.env` に `BIGQUERY_GEMINI_MODEL=gemini_model_3_flash` が残っている（行を消すか 3_8_flash に直して streamlit を再起動）。`.env` を直しても変わらなければ `git pull` 前のコード |

あわせて `Closed spots excluded by id list (data/closed_spots.json): 3 registered, ...` と、生成後の
`session_logs` 書き込み（`generation_meta` に `model_version=gemini-3.8-flash`）が出ていれば正常です。

**ログが流れて見づらい場合**は、ターミナルに出さずファイルに落とし、別のターミナルで検索します。

```powershell
# ターミナル A: すべての出力を local_run.log へ（*.log は .gitignore 済み。画面には何も出ない）
$env:PYTHONUTF8 = "1"
cmd /c "streamlit run src/eval_main.py > local_run.log 2>&1"

# ターミナル B: 目的の行だけ取り出す（生成後に実行）
Select-String -Path local_run.log -Pattern "Hotels injected|Gemini model|Closed spots excluded|unlisted|fabricated" -Encoding utf8

# 流れるログを追いかけたい場合（Ctrl+C で止める）
Get-Content local_run.log -Wait -Tail 20 -Encoding utf8
```

- `cmd /c` を挟むのは、PowerShell 5.1 で `2>` を使うと標準エラー出力がエラーレコードとして装飾され読みにくくなるためです。
- ファイルに落とした場合、ブラウザの URL（`Local URL: http://localhost:8501`）もファイル側に出ます。`local_run.log` の先頭を見るか、
  直接 `http://localhost:8501` を開いてください。
- `Unlisted lodging block removed from section:` の WARNING は、一覧にも公式スポットにも無い宿名（創作名）を削除した記録です。
  出た場合は要望文と一緒に教員へ報告してください。

---

## 📦 Cloud Run へのデプロイ

### 前提条件

- Google Cloud CLI がインストール済み
- プロジェクトが `fukui-tourism` に設定済み

```bash
# 認証
gcloud auth login
gcloud config set project fukui-tourism
```

### デプロイ手順

```bash
# 1. サービス名を決定（例: eval-service）
SERVICE_NAME=fukui-tourism-eval

# 2. Cloud Run にデプロイ
gcloud run deploy $SERVICE_NAME \
  --source . \
  --region asia-northeast1 \
  --memory 2Gi \
  --cpu 2 \
  --timeout 60 \
  --max-instances 10 \
  --allow-unauthenticated \
  --set-env-vars "SURVEY_FORM_URL=https://forms.gle/YOUR_FORM_ID"

# 3. デプロイ完了後、表示されるURLにアクセス
```

### 環境変数の設定（Cloud Run）

```bash
gcloud run services update $SERVICE_NAME \
  --update-env-vars \
    SURVEY_FORM_URL=https://forms.gle/YOUR_FORM_ID,\
    SURVEY_FORM_ENTRY_ID=123456789,\
    DEBUG=false
```

## 📊 データベース構成

### BigQuery テーブル

1. **evaluation.user_profiles**
   - ユーザープロファイル情報
   - ID形式: S001, S002, S003...

2. **evaluation.user_top_spots**
   - 類似ユーザーの人気観光地Top5

3. **evaluation.recommendations**
   - 生成されたレコメンドのログ

4. **evaluation.session_logs**
   - ユーザー操作のログ

## 🔧 システム構成

```
evaluation-service/
├── create_tables.sql                # BigQueryテーブル作成SQL
├── Dockerfile                        # Dockerコンテナ設定
├── requirements.txt                  # Python依存関係
├── .env.example                      # 環境変数テンプレート
├── fukui_photos_final_title_url.csv # 画像データベース（要コピー）
└── src/
    ├── eval_main.py                  # メインアプリケーション
    ├── evaluation_db.py              # BigQuery操作モジュール
    ├── answer_generator_universal_carousel.py  # 既存（要コピー）
    ├── integrated_vertical_carousel.py         # 既存（要コピー）
    ├── image_loader.py                         # 既存（要コピー）
    └── registered_user_recommender.py          # 既存（要コピー）
```

## 📱 画面フロー

1. **ウェルカム画面** → 実験説明と開始ボタン
2. **プロファイル入力** → 属性選択と旅行希望の自由記述
3. **レコメンド表示** → AI生成の観光地提案と画像カルーセル
4. **アンケート** → Google フォーム埋め込み（ユーザーID連携）

## 🔍 デバッグ

### ローカル開発時のデバッグモード

```bash
# .env ファイルで設定
DEBUG=true

# または実行時に環境変数で指定
DEBUG=true streamlit run src/eval_main.py
```

デバッグモードでは、サイドバーに以下が表示されます：
- セッションID
- ユーザーID
- 現在のページ
- テーブル存在確認

### ログの確認（Cloud Run）

```bash
# ログを表示
gcloud run services logs read $SERVICE_NAME --limit=50

# リアルタイムでログを監視
gcloud run services logs tail $SERVICE_NAME
```

## 📈 モニタリング

### ユーザー数の確認

```sql
-- BigQuery Console で実行
SELECT COUNT(*) as user_count
FROM `fukui-tourism.student_eval_2026.user_profiles`;
```

### レコメンド生成状況

```sql
SELECT
  DATE(created_at) as date,
  COUNT(*) as recommendation_count,
  AVG(response_time_ms) as avg_response_time_ms
FROM `fukui-tourism.student_eval_2026.recommendations`
GROUP BY date
ORDER BY date DESC;
```

## ⚠️ 注意事項

1. **既存サービスとの独立性**
   - 認証付きの本番サービス（main.py）とは完全に独立
   - 別のCloud Runサービスとしてデプロイ

2. **データ保護**
   - メールアドレスは収集しない
   - ユーザーIDで匿名管理

3. **スケーリング**
   - 想定参加者: 120名以下
   - max-instances を適切に設定

4. **Google フォーム連携**
   - フォームURLとエントリIDを正しく設定
   - ユーザーIDの手動入力が必要（自動入力は補助機能）

## 🛠️ トラブルシューティング

### エラー: "CSV file not found"

```bash
# CSVファイルが正しい場所にあるか確認
ls -la fukui_photos_final_title_url.csv

# ファイルをコピー
cp ../chatbot/fukui_photos_final_title_url.csv ./
```

### エラー: "Table not found"

```bash
# BigQueryテーブルを作成
bq query --use_legacy_sql=false < create_tables.sql
```

### エラー: "Permission denied"

```bash
# サービスアカウントの権限を確認
gcloud projects get-iam-policy fukui-tourism

# 必要な権限を付与
gcloud projects add-iam-policy-binding fukui-tourism \
  --member="serviceAccount:YOUR_SERVICE_ACCOUNT@fukui-tourism.iam.gserviceaccount.com" \
  --role="roles/bigquery.dataEditor"
```

## 📝 更新履歴

- **2026-10-26**: 既定モデルを `gemini_model_3_8_flash` に変更（`DEFAULT_GEMINI_MODEL` と `.env.example`。旧 3 Flash は `BIGQUERY_GEMINI_MODEL=gemini_model_3_flash` で明示指定）
- **2026-10-26**: README に「学生向け：最新の取り込みと動作確認」（git 取り込み・仮想環境の作り直し・テスト 4 本の一括実行・ローカル生成ログの確認）を追加
- **2026-10-24**: 本番 `fukui-tourism-evaluation-3flash` のソースをこのブランチに移行（リビジョン 00007-peg、gemini-3.8-flash × LOW、宿泊提案対応）。`evaluation-service-3flash/` は凍結。`.gcloudignore` を `.gitignore` 取り込み方式に変更、`deploy/env.production.yaml` を追加
- **v1.0.0** (2024-10-15): 初回リリース
  - ユーザーID管理システム実装
  - 旅行希望の自由記述対応
  - Gemini 2.0によるレコメンド生成
  - Google フォーム連携

## 📞 サポート

問題が発生した場合は、以下を確認してください：
1. ログファイル（Cloud Run のログ）
2. BigQuery のクエリ履歴
3. 環境変数の設定

---

*このディレクトリは 2026-10-24 以降、本番 `fukui-tourism-evaluation-3flash` とテスト環境 `fukui-tourism-eval-lodging` の共通ソースです。本番への反映は `docs/MODEL_MIGRATION_3_8_FLASH.md` §4.6 の手順で行い、ローカル・テスト環境では `evaluation` データセットに書き込まないでください。*