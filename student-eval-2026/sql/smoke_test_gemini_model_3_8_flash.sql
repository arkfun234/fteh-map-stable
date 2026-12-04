-- =====================================================================
-- 新モデルの疎通確認（1 行だけ生成。本番コードと同じ model_params の形で呼ぶ）
-- 実行（PowerShell。< リダイレクト不可・パイプは BOM が付くため、SQL を引数で直接渡す）:
--   bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US --format=prettyjson `
--     (Get-Content student-eval-2026/sql/smoke_test_gemini_model_3_8_flash.sql -Raw -Encoding UTF8)
-- 実行（bash）:
--   bq query --project_id=fukui-tourism --use_legacy_sql=false --location=US --format=prettyjson \
--     < student-eval-2026/sql/smoke_test_gemini_model_3_8_flash.sql
-- 確認点:
--   - ml_generate_text_status が空（エラーなし）
--   - usage_metadata.thoughts_token_count が返る（思考トークンが計上されていること）
--   - finish_reason が STOP であること（MAX_TOKENS なら思考トークンが max_output_tokens を消費している。
--     例: max_output_tokens=256・思考レベル未指定で思考241+本文11トークンで打ち切りになった）
--   - candidate_count を送っていないこと（Gemini 3 系では API エラーになる）
-- =====================================================================
-- ※ ml_generate_text_result のキーは snake_case（usage_metadata / model_version / finish_reason。2026-10 実機確認）
SELECT
  ml_generate_text_status AS status,
  JSON_VALUE(ml_generate_text_result, '$.candidates[0].content.parts[0].text') AS text,
  JSON_VALUE(ml_generate_text_result, '$.candidates[0].finish_reason') AS finish_reason,
  JSON_VALUE(ml_generate_text_result, '$.usage_metadata.prompt_token_count') AS prompt_tokens,
  JSON_VALUE(ml_generate_text_result, '$.usage_metadata.candidates_token_count') AS output_tokens,
  JSON_VALUE(ml_generate_text_result, '$.usage_metadata.thoughts_token_count') AS thought_tokens,
  JSON_VALUE(ml_generate_text_result, '$.usage_metadata.total_token_count') AS total_tokens,
  JSON_VALUE(ml_generate_text_result, '$.model_version') AS model_version
FROM ML.GENERATE_TEXT(
  MODEL `fukui-tourism.llm_dataset.gemini_model_3_8_flash`,
  (SELECT '福井県の観光名所を3つ、各1文で挙げてください。' AS prompt),
  STRUCT(
    '{"generation_config": {"temperature": 0.7, "max_output_tokens": 1024, "thinking_config": {"thinking_level": "LOW"}}}' AS model_params
  )
);
