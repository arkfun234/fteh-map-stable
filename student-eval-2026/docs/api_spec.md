V# FTEH 福井観光レコメンド API 仕様書（Quest 3 クライアント向け）

Meta Quest 3 アプリから福井県観光プラン推薦を取得するための HTTP API 仕様です。
サーバ実装: `src/api_main.py`（FastAPI）/ 推薦ロジック: `src/recommend_core.py`

## サーバ起動方法

### 前提条件

以下が完了していること（詳細は phase2_instructions の Step 2-4〜2-6 と同じ）:

1. `git pull origin student-eval-2026` 済み（最新のコードを取得済み）
2. `pip install -r requirements.txt` 済み（fastapi / uvicorn を含む）
3. `.env` 設定済み
4. `gcloud auth application-default login` 済み（ADC 認証）

### 起動コマンド

**リポジトリルートで**以下を実行します:

```
.venv\Scripts\python.exe -m uvicorn src.api_main:app --host 0.0.0.0 --port 8000
```

> **注意**
> - `src.api_main:app` の区切りは**ドット**です（`src/api_main` や `src\api_main` ではない）。末尾の `:app` も必須です。
> - **`streamlit run` では起動しません**。Streamlit 版（`streamlit run src/eval_main.py`）とは起動方法が異なります。

### 起動確認

ブラウザで `http://localhost:8000/docs` を開き、Swagger UI が表示されれば起動成功です。

### 別端末（Quest）からのアクセス

1. サーバPCで `ipconfig` を実行し、IPv4 アドレスを確認する（例: `192.168.1.10`）
2. Quest 側からは `http://<PCのIP>:8000` を使う
3. 初回起動時に Windows ファイアウォールの許可ダイアログが出た場合は「アクセスを許可する」を選択。
   ダイアログが出ずに接続できない場合は、ファイアウォール設定でポート 8000 の受信許可を追加する

### 停止方法

起動したターミナルで `Ctrl+C` を押します。

### 補足

Streamlit 版（ポート 8080）とは別プロセス・別ポートのため、**同時起動が可能**です。
学生の評価実験（Streamlit）と Quest 実験（API）を並行して動かせます。

---

## 接続情報

| 項目 | 値 |
|---|---|
| ベースURL（ローカル実験） | `http://<サーバPCのIP>:8000` |
| プロトコル | HTTP / JSON（UTF-8） |
| 認証 | なし（学内WiFi内での実験用途のみ） |
| 推奨タイムアウト | **90秒以上**（推薦生成に30秒〜1分かかります） |

Swagger UI（対話的なAPIドキュメント）: `http://<サーバPCのIP>:8000/docs`

---

## GET /health

疎通確認用エンドポイント。Quest アプリ起動時の接続チェックに使ってください。

### レスポンス（200 OK）

```json
{"status": "ok"}
```

### curl 例

```bash
curl http://192.168.1.10:8000/health
```

---

## POST /recommend

プロフィールと旅行希望テキスト（音声書き起こし）を送信し、推薦結果を受け取ります。

### リクエストボディ（JSON）

| フィールド | 型 | 必須 | 説明 |
|---|---|---|---|
| `gender` | string | ✅ | 性別。下記の選択肢のいずれか |
| `age_group` | string | ✅ | 年代。下記の選択肢のいずれか |
| `prefecture` | string | ✅ | お住まいの地域。下記の選択肢のいずれか |
| `companions` | string | ✅ | 一緒に行く人。下記の選択肢のいずれか |
| `travel_month` | string | - | 訪問予定月。省略時 `"未定"` |
| `travel_request` | string | ✅ | 旅行の希望（自由記述）。1〜200文字。**10文字以上推奨**（短いと推薦品質が下がります） |
| `persist` | boolean | - | BigQuery への既存保存処理。省略時 `true`。`false`でも採番・類似ユーザー検索・AI生成は実行するため、オフライン指定ではない |
| `mode` | string | - | `baseline`（既定）または`psychological_v11`。省略した既存リクエストも従来どおり有効 |
| `travel_style_answers` | integer[12] または null | 心理モードのみ必須 | Q1〜Q12順の0基選択肢番号。bool・文字列・小数は不可。指定時は両モードで検証し、baselineでは生成に使わない |

#### Psychological V1.1（Phase 2B）

Q1/Q2/Q6/Q8/Q11は`0〜2`、Q3/Q4/Q5/Q7/Q9/Q10/Q12は`0〜3`です。
選択肢の正本は`src/travel_style_diagnosis.py`の`TRAVEL_STYLE_QUESTIONS`。
サーバーが回答からUI六軸を再計算し、同じFTEH生成器にV1.1行動指示だけを追加します。
心理スコア、Cluster結果、Prompt、モデル設定をクライアントから上書きすることはできません。
未知のフィールドは従来どおり無視し、生成器やDBへ転送しません。
未監査Cluster補助PromptはHTTP APIから有効にできません。六軸の心理測定上の有効性を保証するものではありません。

```json
{
  "gender": "女",
  "age_group": "30代",
  "prefecture": "関東",
  "companions": "友人",
  "travel_month": "10月",
  "travel_request": "日帰りで自然と歴史を楽しみたいです。",
  "persist": false,
  "mode": "psychological_v11",
  "travel_style_answers": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0]
}
```

上記回答は形式の例です。実際には利用者が選択した12問の回答を送信します。
HTTP成功レスポンスの6フィールドは従来と同じで、心理スコア・内部ID・Prompt全文・内部metadataは追加しません。
本段階はMockによるオフライン検証のみで、実際のGemini/BigQuery呼び出しは未検証です。

#### 選択肢（この文字列と完全一致させること。全角括弧等に注意）

- `gender`: `男` / `女` / `その他` / `無回答`
- `age_group`: `10歳未満` / `10代` / `20代` / `30代` / `40代` / `50代` / `60代` / `70代` / `80歳以上`
- `prefecture`: `福井県` / `石川県` / `富山県` / `その他北陸` / `関西` / `中部` / `関東` / `その他`
- `companions`: `自分ひとり` / `友人` / `恋人` / `夫婦2人` / `小学生以下連れの家族` / `中学生以上連れの家族` / `親` / `その他家族` / `学校関係（修学旅行・社会科見学等）` / `職場の同僚`
- `travel_month`: `未定` / `1月` 〜 `12月`

### レスポンス（200 OK）

| フィールド | 型 | 説明 |
|---|---|---|
| `user_id` | string | 採番されたユーザーID（例: `"S012"`）。アンケート回答時に使用 |
| `recommendation_text` | string | Gemini が生成した推薦テキスト（**Markdown 形式**。見出し・箇条書きを含む） |
| `recommended_spots` | string[] | 推薦テキスト中の「」から抽出した観光地名リスト |
| `top_spots` | object[] | 類似ユーザーの人気観光地 Top5 |
| `top_spots[].rank` | int | 順位（1〜5） |
| `top_spots[].spot_name` | string | 観光地名 |
| `top_spots[].visit_count` | int | 類似ユーザーの訪問回数（`0` はデータ不足時のデフォルト補完） |
| `images` | object[] | カルーセル用画像（最大20枚）。0枚の場合もある |
| `images[].url` | string | 画像URL（https。そのままテクスチャとしてロード可能） |
| `images[].title` | string \| null | 画像タイトル（例: `"東尋坊_1"`） |
| `images[].name` | string \| null | 画像名（title と同内容の場合あり） |
| `response_time_ms` | int | サーバ側での推薦生成所要時間（ミリ秒） |

### エラーレスポンス

| ステータス | 意味 | ボディ例 |
|---|---|---|
| 422 | 入力不正（選択肢・文字数・空白だけの希望・不明モード・心理モードの不完全な12問など）。登録/生成前に拒否 | FastAPI 標準の `{"detail": [...]}` 形式 |
| 502 | 推薦生成の既知失敗またはプロフィール保存失敗。失敗文を旅行プランとして返さない | `{"detail": "レコメンドの生成に失敗しました。"}` |
| 500 | 予期しない内部例外または出力構造不正。例外詳細/SQL/スタックを公開しない | `{"detail": "内部エラーが発生しました。"}` |

### curl 例

```bash
curl -X POST http://192.168.1.10:8000/recommend \
  -H "Content-Type: application/json" \
  -d '{
    "gender": "女",
    "age_group": "20代",
    "prefecture": "関東",
    "companions": "友人",
    "travel_month": "8月",
    "travel_request": "友達と海で遊んで、新鮮な海鮮グルメを楽しみたい",
    "persist": false
  }'
```

Windows (PowerShell) の場合:

```powershell
$body = @{
  gender = "女"; age_group = "20代"; prefecture = "関東"
  companions = "友人"; travel_month = "8月"
  travel_request = "友達と海で遊んで、新鮮な海鮮グルメを楽しみたい"
  persist = $false
} | ConvertTo-Json
Invoke-RestMethod -Uri "http://192.168.1.10:8000/recommend" -Method Post -Body ([System.Text.Encoding]::UTF8.GetBytes($body)) -ContentType "application/json"
```

### レスポンス例（抜粋）

```json
{
  "user_id": "S013",
  "recommendation_text": "## 夏の福井 海と海鮮満喫プラン\n\n「東尋坊」は…",
  "recommended_spots": ["東尋坊", "越前松島水族館", "日本海さかな街"],
  "top_spots": [
    {"rank": 1, "spot_name": "東尋坊", "visit_count": 12},
    {"rank": 2, "spot_name": "越前松島水族館", "visit_count": 8},
    {"rank": 3, "spot_name": "三方五湖", "visit_count": 5},
    {"rank": 4, "spot_name": "福井県立恐竜博物館", "visit_count": 0},
    {"rank": 5, "spot_name": "永平寺", "visit_count": 0}
  ],
  "images": [
    {"url": "https://.../tojinbo_1.jpg", "title": "東尋坊_1", "name": "東尋坊_1"}
  ],
  "response_time_ms": 42137
}
```

---

## Quest 側実装の注意事項

1. **タイムアウト**: 必ず 90秒以上に設定。ローディング表示（「AIがプラン作成中…約30秒〜1分」）を推奨。
2. **文字コード**: リクエスト/レスポンスとも UTF-8。日本語をそのまま送信してください。
3. **選択肢の文字列**: UI の選択肢は上記の文字列と**完全一致**させること（`夫婦2人` の `2` は半角、`学校関係（…）` の括弧は全角）。不一致だと 422 エラー。
4. **音声書き起こし**: `travel_request` にそのまま入れて OK。200文字を超える場合はクライアント側で切り詰めること。
5. **recommendation_text は Markdown**: `##` 見出し、`*` 箇条書き、`「」` 付き観光地名を含みます。プレーン表示する場合は記号の除去を検討してください。
6. **動作テスト時は `persist: false`**: 本番の実験データ（BigQuery）に混入させないため。実験本番では `persist: true`（省略可）で呼び出すと、Streamlit 版と同じテーブルに `source='api'` として記録されます。
7. **同時リクエスト**: サーバ側で Gemini 呼び出しは直列化（最低2秒間隔）されるため、複数 Quest から同時に叩くと待ち時間が伸びます。連打防止のため、レスポンス受信までボタンを無効化してください。
8. **user_id の表示**: レスポンスの `user_id` を画面に表示し、アンケート回答時に入力してもらう運用は Streamlit 版と同じです。

---

## サーバ起動手順（サーバ担当者向け）

冒頭の「[サーバ起動方法](#サーバ起動方法)」セクションを参照してください。

## 事前準備（BigQuery、初回のみ）

`persist: true` を使う前に、BigQuery コンソールで以下を実行して
`source` カラムを追加しておくこと（未実行だと API 経由の保存が失敗します）:

```sql
ALTER TABLE `fukui-tourism.student_eval_2026.user_profiles`
ADD COLUMN IF NOT EXISTS source STRING OPTIONS(description="登録経路: NULL=Streamlit, 'api'=Quest API経由");

ALTER TABLE `fukui-tourism.student_eval_2026.recommendations`
ADD COLUMN IF NOT EXISTS source STRING OPTIONS(description="登録経路: NULL=Streamlit, 'api'=Quest API経由");
```
