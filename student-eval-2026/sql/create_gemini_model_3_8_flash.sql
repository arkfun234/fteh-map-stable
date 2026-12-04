-- =====================================================================
-- gemini-3.8-flash（GA）用リモートモデルの新規作成（本番モデルは上書きしない）
--
-- 目的: 本番の `fukui-tourism.llm_dataset.gemini_model_3_flash`
--       （endpoint = .../locations/global/publishers/google/models/gemini-3-flash-preview、
--        接続 fukui-tourism.us.llm_connection、2026/2/11 作成）はそのまま残し、
--       GA 版 gemini-3.8-flash を向く別名モデルを追加する。
--
-- 根拠（公式ドキュメント、2026-10-13 更新版で確認）:
--   - BigQuery の生成 AI 関数は 2026-09-21 から gemini-3.8-flash に対応（リリースノート）
--   - gemini-3.x 系は「マルチリージョン endpoint（us / eu / global）のみ対応、リージョン endpoint は非対応」
--     → 本番と同じ global endpoint の完全修飾 URL を指定する
--       https://aiplatform.googleapis.com/v1/projects/PROJECT_ID/locations/global/publishers/google/models/MODEL_ID
--   - 短縮名 'gemini-3.8-flash' を指定した場合、US のデータセットでは us マルチリージョン endpoint が
--     自動選択される（global ではない）。本番と条件を揃えるため完全修飾 URL を使う。
--   - 接続はモデルを作るデータセットと同じロケーションである必要がある（llm_dataset は US、llm_connection も us）
--
-- 実行方法（本番用ブランチ・本番モデルには影響しない。実行前に内容を確認すること）:
--   PowerShell（< リダイレクト不可・パイプは BOM が付くため、SQL を引数で直接渡す）:
--     bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US `
--       (Get-Content student-eval-2026/sql/create_gemini_model_3_8_flash.sql -Raw -Encoding UTF8)
--   bash:
--     bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US < student-eval-2026/sql/create_gemini_model_3_8_flash.sql
--   ※ 2026-10-14 実行済み（疎通確認も成功）
--   ※ CREATE OR REPLACE ではなく CREATE MODEL にしてあるため、同名モデルが既にあればエラーで止まる
--
-- 事後確認:
--   bq show --format=prettyjson --model fukui-tourism:llm_dataset.gemini_model_3_8_flash
--   （remoteModelInfo.endpoint が gemini-3.8-flash を指していること）
--
-- 戻し方（検証をやめる場合。本番モデルには触らない）:
--   bq rm --model fukui-tourism:llm_dataset.gemini_model_3_8_flash
-- =====================================================================

CREATE MODEL `fukui-tourism.llm_dataset.gemini_model_3_8_flash`
REMOTE WITH CONNECTION `fukui-tourism.us.llm_connection`
OPTIONS (
  ENDPOINT = 'https://aiplatform.googleapis.com/v1/projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash'
);
