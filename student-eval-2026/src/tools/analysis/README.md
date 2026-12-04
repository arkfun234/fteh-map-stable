# 配信後72時間の初期分析スクリプト（2026年9月配信）

2026/9/11 18:00 JST のメール配信後 72 時間のデータを、2026/2/13 18:00 JST 配信（2月）の初動 72 時間と比較するための集計スクリプト群です。
各ファイルの冒頭コメントに **目的・入力・実行日・実行結果** を記録しているので、再実行した結果はそこと突き合わせてください。

| No | ファイル | 内容 | 入力 |
|----|----------|------|------|
| 01 | `01_basic_stats_72h.sql` | 基本統計（セッション/登録/生成数、日別・時間帯別推移）。2月との比較 | BigQuery |
| 02 | `02_lodging_usage_72h.py` | 宿泊機能の利用実態（提案節・カード枚数・施設頻度・温泉要望率） | BigQuery + `src/hotels.json` + `src/hotel_card_matching.py` |
| 03 | `03_quality_guards_72h.sql` | 品質ガード（捏造引用除去・未掲載施設名・空引用・カードfallback）の発動率 | BigQuery |
| 04 | `04_survey_topbox_72h.py` | アンケート top-box 比較（2月 vs 今回） | アンケートCSV |
| 05 | `05_nogen_users_72h.py` | 登録あり・生成なしユーザーの submit 以降ログ調査 | BigQuery |
| 06 | `06_cloudrun_logs_72h.py` | Cloud Run ログによる未生成ユーザーの原因調査 | Cloud Logging + BigQuery |
| 07 | `07_model_compare.sql` | モデル別比較（gemini-3-flash-preview vs gemini-3.8-flash）: 生成時間・トークン数・品質ガード発動率。テスト環境の `generation_meta` ログが対象（`docs/MODEL_MIGRATION_3_8_FLASH.md`） | BigQuery（student_eval_2026） |

## 前提

1. **Google Cloud 認証（ADC）**
   ```bash
   gcloud auth login
   gcloud auth application-default login
   gcloud config set project fukui-tourism
   ```
   BigQuery の `fukui-tourism.evaluation` データセットに対する **読み取り権限**（`roles/bigquery.dataViewer` + `roles/bigquery.jobUser`）が必要です。
   権限がない場合は教員に申請してください。
2. **bq コマンド**（`.sql` を直接実行する場合）: Google Cloud SDK に同梱。`gcloud components install bq` で追加できます。
3. **Python 環境**（`.py` を実行する場合）
   ```bash
   cd student-eval-2026
   python -m venv .venv
   .venv\Scripts\activate          # Windows / macOS・Linux は source .venv/bin/activate
   pip install -r requirements.txt  # google-cloud-bigquery を含む
   ```
   06 は追加で `google-auth` と `requests` を使います（`google-cloud-bigquery` の依存として入ります）。
4. **本番データへの書き込み禁止**: すべて SELECT のみです。クエリを改変する際も INSERT/UPDATE/DELETE は書かないこと。

## 実行順と実行方法

カレントディレクトリはリポジトリ直下（`fukui-tourism/`）を想定しています。01 → 06 の順に実行すると、05・06 が 01 の人数（登録 821 / 生成 777）を前提にしているため話がつながります。

### .sql（01, 03）: bq コマンドで実行

ファイルには `-- (1)`〜`-- (4)` の見出しつきで複数のクエリが `;` 区切りで入っています。bq は 1 回に 1 クエリしか受け付けないので、見出し番号でクエリを切り出して渡します。
**Windows では文字コードの落とし穴が多いので、下の「Python 経由」を推奨します**。bq を使う場合は次の 3 点を必ずセットで行ってください（省けると日本語が化けるか、クエリ自体が失敗します）。

- `Get-Content -Encoding UTF8`: .sql（UTF-8）を正しく読む
- `$OutputEncoding` を UTF-8: パイプで bq に渡すクエリ文字列（`%H時` など日本語を含む）を UTF-8 で送る
- `$env:PYTHONIOENCODING = 'utf-8'`: bq（Python 製）の出力を UTF-8 にする。これが無いと結果の施設名・要望文が化ける

#### Windows PowerShell（5.1 / 7 どちらも可）

```powershell
# リポジトリ直下（fukui-tourism）で実行
$OutputEncoding = [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONIOENCODING = 'utf-8'

# 01 の (1) 72h窓の基本統計 を実行する例
$sql = Get-Content student-eval-2026/src/tools/analysis/01_basic_stats_72h.sql -Raw -Encoding UTF8
$q = [regex]::Match($sql, '(?s)-- \(1\).*?;').Value     # 「-- (1)」から次の「;」までを切り出す
$q | bq query --project_id=fukui-tourism --use_legacy_sql=false --format=pretty

# 1 ファイルの (1)〜(4) をまとめて実行する例（03 も同じ）
$sql = Get-Content student-eval-2026/src/tools/analysis/03_quality_guards_72h.sql -Raw -Encoding UTF8
foreach ($n in 1..4) {
  $q = [regex]::Match($sql, "(?s)-- \($n\).*?;").Value
  Write-Host "===== ($n)"
  $q | bq query --project_id=fukui-tourism --use_legacy_sql=false --format=pretty --max_rows=50
}
```

- `--project_id=fukui-tourism` は必須です。gcloud の既定プロジェクトが別のものでも、クエリジョブを `fukui-tourism` で実行します。
- 上記は 2026-10-02 に Windows PowerShell 5.1 で 01・03 の全 8 クエリを実行し、ファイル冒頭の実行結果と一致することを確認しています。
- 結果が多い (3)(4) は `--max_rows` で行数を絞れます。CSV に落としたい場合は `--format=csv` にしてファイルへリダイレクトしてください（`| Out-File result.csv -Encoding utf8`）。

#### Mac / Linux（bash）

```bash
# 例: 01 の (1) 72h窓の基本統計
sed -n '/^-- (1)/,/;$/p' student-eval-2026/src/tools/analysis/01_basic_stats_72h.sql \
  | bq query --project_id=fukui-tourism --use_legacy_sql=false --format=pretty
```

#### Python 経由（Windows 推奨。元の集計もこの方法で実行しました）

bq の文字コード問題を踏まなくて済みます。`pip install -r requirements.txt` 済みの venv で実行してください。

```python
# run_sql.py（例）: python run_sql.py student-eval-2026/src/tools/analysis/01_basic_stats_72h.sql
import re, sys
from google.cloud import bigquery
client = bigquery.Client(project='fukui-tourism')
sql = open(sys.argv[1], encoding='utf-8').read()
for n in range(1, 5):
    m = re.search(rf'-- \({n}\).*?;', sql, re.S)
    if not m:
        break
    print(f'===== ({n})')
    for row in client.query(m.group(0)).result():
        print(dict(row))
```

### .py（02, 04, 05, 06）: python コマンドで実行

```bash
python student-eval-2026/src/tools/analysis/02_lodging_usage_72h.py
python student-eval-2026/src/tools/analysis/04_survey_topbox_72h.py
python student-eval-2026/src/tools/analysis/05_nogen_users_72h.py
python student-eval-2026/src/tools/analysis/06_cloudrun_logs_72h.py
```

- 02 は `src/hotel_card_matching.py` と `src/hotels.json` を相対パスで読むため、ファイルを別の場所にコピーすると動きません。
- 06 は Cloud Logging API を直接呼ぶため数分かかります（約 3 万件の取得上限あり）。

## 比較窓（配信開始日時）の変更箇所

タイムスタンプは BigQuery 側が **UTC**、アンケートCSVが **JST** です。窓を変えるときは両方を直してください（JST 18:00 = UTC 09:00）。

| 窓 | JST | UTC（BigQuery に書く値） |
|----|-----|------|
| 2月 | 2026-02-13 18:00 〜 02-16 18:00 | `2026-02-13 09:00:00` 〜 `2026-02-16 09:00:00` |
| 今回 | 2026-09-11 18:00 〜 09-14 18:00 | `2026-09-11 09:00:00` 〜 `2026-09-14 09:00:00` |

> 2月配信の開始は 2/13(金) 18:00 です。2/12 夜（22:45〜）のレコードは教員のテストなので窓に含めません（当初 2/12 起点で誤集計していたため 9/14 に訂正済み）。

| ファイル | 変更箇所 |
|----------|----------|
| 01 | 冒頭 `WITH windows AS (...)` の 2 行。さらに (2)〜(4) の各クエリの `WHERE` 句にも同じ値がベタ書きされているので全箇所を置換する |
| 02 | `S, E = "TIMESTAMP('2026-09-11 09:00:00')", "TIMESTAMP('2026-09-14 09:00:00')"` の 1 行 |
| 03 | 各クエリ (1)〜(4) の `WHERE timestamp >= ... AND timestamp < ...`（4 箇所） |
| 04 | `FEB = (datetime(2026, 2, 13, 18), datetime(2026, 2, 16, 18))` と `NOW = (...)`（JST で書く） |
| 05 | `S, E = ...` の 1 行（`gen_after` の `>= {E}` も連動する） |
| 06 | `SVC` 文字列内の `timestamp>="2026-09-11T09:00:00Z" AND timestamp<"2026-09-14T09:00:00Z"`（Logging フィルタ）と、`Q` 内の BigQuery 用 `TIMESTAMP(...)`（4 箇所） |

## アンケートCSVの置き場所と git 管理

- **置き場所**: `student-eval-2026/data/survey_responses_YYYYMMDD.csv`
  04 は `survey_responses_20260914.csv` をファイル名固定で読みます。新しいエクスポートを使うときは `path = ...` の行のファイル名を変えてください。
- **取得方法**: Google フォームの回答スプレッドシートを「CSV としてダウンロード」（全期間・UTF-8）。タイムスタンプ列は `M/D/YYYY H:MM:SS` 形式の JST です。
- **git 管理の扱い**: ユーザーIDと自由記述コメントを含むため **git にはコミットしません**。`.gitignore` で `student-eval-2026/data/*.csv` を除外しています（ディレクトリだけ `.gitkeep` で残しています）。教員から共有ドライブ経由で受け取り、ローカルに置いてください。
- 列の順番（Timestamp, ユーザーID, 間違い, 満足度, 興味一致, 画像有用性, 新発見, 訪問意向, 紹介意向, コメント）に依存しているので、フォームの設問を変えた場合は `C_TS, C_ID, ... = COLS` の行を見直してください。

## top-box の定義（04）

「top-box」は選択肢の上位 2 段階を選んだ回答の割合です。分母は各群の有効回答数（空欄は除外）。

| 指標 | 尺度 | top-box に数える回答 |
|------|------|------|
| 満足度 | 5件法 | 4+5 = 「非常に満足」「満足」 |
| 興味一致 | 5件法 | 4+5 = 「とても合っていた」「合っていた」 |
| 画像有用性 | 5件法 | 4+5 = 「とても役立った」「役立った」 |
| 紹介意向 | 5件法 | 4+5 = 「強く紹介したい」「紹介したい」 |
| 訪問意向 | **4件法** | **3+4** = 「ぜひ訪問したい」「機会があれば訪問したい」 |
| 新発見あり | 2件法 | 「はい」 |
| 間違いはなかった | 単一選択 | 「間違いはなかった」 |

訪問意向だけ 4 件法なので 3+4 になります。スクリプトは実行時に全設問の回答値一覧（インベントリ）も出力するので、ラベル表記が変わっていないか毎回確認してください。

## 06 の注意（Cloud Logging の権限）

06 は BigQuery に加えて **Cloud Logging の閲覧権限**（`roles/logging.viewer`）が必要です。
Cloud Run サービス `fukui-tourism-evaluation-3flash` のログを Logging REST API（`v2/entries:list`）で直接取得します。権限がない場合は `HTTP 403` と表示されて 0 件になるので、結果を「エラー 0 件」と誤読しないよう注意してください。
ログの保持期間は既定 30 日のため、9/11〜9/14 窓のログは 2026/10/14 頃以降は取得できません。それ以降はファイル冒頭に記録した実行結果を正とします。

## 結果の扱い

- 各ファイル冒頭の「実行結果」が正式な数値です。再実行で数値が変わった場合は、窓の設定ミスか、テーブルへの後追い書き込み（アンケートの遅れ回答など）を疑ってください。
- 本ディレクトリに分析を追加する場合は `07_xxx_72h.sql|py` のように番号を続け、冒頭に **目的・入力・実行日・実行結果** を同じ形式で書いてください。
