-- =====================================================================
-- 集計7: モデル別比較（テスト環境デプロイ後の実トラフィック）
-- 入力: BigQuery fukui-tourism.<DATASET>.{session_logs, recommendations}
--       <DATASET> = テスト環境のデータセット（既定 student_eval_2026）。
--       ※本番 evaluation データセットに新モデルの行は存在しない（本番は切り替えない）
-- 前提: eval_main.py が action_type='generation_meta' を session_logs に記録していること
--       （action_detail 例:
--        model=gemini_model_3_8_flash|thinking=LOW|prompt_tokens=9123|output_tokens=2210
--        |thought_tokens=310|total_tokens=11643|model_version=gemini-3.8-flash|finish_reason=STOP
--        |gen_query_ms=28400|elapsed_ms=31200）
-- 実行日: （未実行。テスト環境で新モデルに切り替えた後に実行する）
-- 窓: 下の TIMESTAMP を比較期間（UTC）に置き換える。03 と同じく UTC で書く（JST-9h）
--
-- 実行方法: tools/analysis/README.md の「.sql（01, 03）」と同じ（-- (n) 見出しで切り出す）
-- =====================================================================

-- (1) モデル別の生成数・生成時間・トークン数・MAX_TOKENS 率（generation_meta を正規表現で分解。model×thinking 別）
WITH meta AS (
  SELECT
    session_id, user_id, timestamp,
    REGEXP_EXTRACT(action_detail, r'model=([^|]*)') AS model,
    REGEXP_EXTRACT(action_detail, r'thinking=([^|]*)') AS thinking,
    SAFE_CAST(REGEXP_EXTRACT(action_detail, r'prompt_tokens=([0-9]+)') AS INT64) AS prompt_tokens,
    SAFE_CAST(REGEXP_EXTRACT(action_detail, r'output_tokens=([0-9]+)') AS INT64) AS output_tokens,
    SAFE_CAST(REGEXP_EXTRACT(action_detail, r'thought_tokens=([0-9]+)') AS INT64) AS thought_tokens,
    REGEXP_EXTRACT(action_detail, r'model_version=([^|]*)') AS model_version,
    REGEXP_EXTRACT(action_detail, r'finish_reason=([^|]*)') AS finish_reason,
    SAFE_CAST(REGEXP_EXTRACT(action_detail, r'gen_query_ms=([0-9]+)') AS INT64) AS gen_query_ms,
    SAFE_CAST(REGEXP_EXTRACT(action_detail, r'elapsed_ms=([0-9]+)') AS INT64) AS elapsed_ms
  FROM `fukui-tourism.student_eval_2026.session_logs`
  WHERE action_type = 'generation_meta'
    AND timestamp >= TIMESTAMP('2026-10-15 00:00:00')
    AND timestamp <  TIMESTAMP('2026-10-22 00:00:00')
)
SELECT
  model, thinking,
  COUNT(*) AS generations,
  COUNT(DISTINCT session_id) AS sessions,
  ROUND(AVG(elapsed_ms) / 1000, 1) AS elapsed_sec_avg,
  ROUND(APPROX_QUANTILES(elapsed_ms, 100)[OFFSET(50)] / 1000, 1) AS elapsed_sec_p50,
  ROUND(APPROX_QUANTILES(elapsed_ms, 100)[OFFSET(90)] / 1000, 1) AS elapsed_sec_p90,
  ROUND(AVG(gen_query_ms) / 1000, 1) AS gen_query_sec_avg,
  ROUND(AVG(prompt_tokens)) AS prompt_tokens_avg,
  ROUND(AVG(output_tokens)) AS output_tokens_avg,
  APPROX_QUANTILES(output_tokens, 100)[OFFSET(50)] AS output_tokens_p50,
  ROUND(AVG(thought_tokens)) AS thought_tokens_avg,
  ROUND(SAFE_DIVIDE(SUM(thought_tokens), SUM(output_tokens)), 2) AS thought_output_ratio,
  COUNTIF(finish_reason = 'MAX_TOKENS') AS max_tokens_n,
  ROUND(COUNTIF(finish_reason = 'MAX_TOKENS') / COUNT(*) * 100, 1) AS max_tokens_rate_pct,
  STRING_AGG(DISTINCT model_version, ',') AS model_versions
FROM meta
GROUP BY model, thinking
ORDER BY model, thinking;

-- (2) モデル別の品質ガード発動率（同一セッションの generation_meta と各ガードを突き合わせ）
--     分母 = そのモデルで generation_meta を記録したセッション数（03 の「生成比」に相当）
WITH meta AS (
  SELECT
    session_id,
    REGEXP_EXTRACT(action_detail, r'model=([^|]*)') AS model,
    MIN(timestamp) AS first_gen
  FROM `fukui-tourism.student_eval_2026.session_logs`
  WHERE action_type = 'generation_meta'
    AND timestamp >= TIMESTAMP('2026-10-15 00:00:00')
    AND timestamp <  TIMESTAMP('2026-10-22 00:00:00')
  GROUP BY session_id, model
),
guards AS (
  SELECT session_id, action_type, action_detail
  FROM `fukui-tourism.student_eval_2026.session_logs`
  WHERE action_type IN ('fabricated_quote_removed', 'lodging_unlisted_name', 'empty_quote', 'card_fallback')
    AND timestamp >= TIMESTAMP('2026-10-15 00:00:00')
    AND timestamp <  TIMESTAMP('2026-10-22 00:00:00')
)
SELECT
  m.model,
  COUNT(DISTINCT m.session_id) AS gen_sessions,
  COUNTIF(g.action_type = 'fabricated_quote_removed') AS fabricated_quote_events,
  COUNT(DISTINCT IF(g.action_type = 'fabricated_quote_removed', m.session_id, NULL)) AS fabricated_quote_sessions,
  ROUND(COUNT(DISTINCT IF(g.action_type = 'fabricated_quote_removed', m.session_id, NULL))
        / COUNT(DISTINCT m.session_id) * 100, 1) AS fabricated_quote_rate_pct,
  COUNTIF(g.action_type = 'lodging_unlisted_name') AS unlisted_events,
  COUNT(DISTINCT IF(g.action_type = 'lodging_unlisted_name', m.session_id, NULL)) AS unlisted_sessions,
  ROUND(COUNT(DISTINCT IF(g.action_type = 'lodging_unlisted_name', m.session_id, NULL))
        / COUNT(DISTINCT m.session_id) * 100, 1) AS unlisted_rate_pct,
  COUNTIF(g.action_type = 'lodging_unlisted_name' AND g.action_detail LIKE '%in_spots=false%') AS unlisted_in_spots_false_events,
  COUNTIF(g.action_type = 'empty_quote') AS empty_quote_events,
  COUNTIF(g.action_type = 'card_fallback') AS card_fallback_events
FROM meta m
LEFT JOIN guards g ON g.session_id = m.session_id
GROUP BY m.model
ORDER BY m.model;

-- (3) モデル別・日別の生成数（切替日の確認用、JST）
SELECT
  REGEXP_EXTRACT(action_detail, r'model=([^|]*)') AS model,
  DATE(timestamp, 'Asia/Tokyo') AS jst_date,
  COUNT(*) AS generations
FROM `fukui-tourism.student_eval_2026.session_logs`
WHERE action_type = 'generation_meta'
  AND timestamp >= TIMESTAMP('2026-10-15 00:00:00')
  AND timestamp <  TIMESTAMP('2026-10-22 00:00:00')
GROUP BY model, jst_date
ORDER BY jst_date, model;

-- (4) ガード発動対象の名称別件数（モデル別。03 の (3) に対応）
WITH meta AS (
  SELECT session_id, REGEXP_EXTRACT(action_detail, r'model=([^|]*)') AS model
  FROM `fukui-tourism.student_eval_2026.session_logs`
  WHERE action_type = 'generation_meta'
    AND timestamp >= TIMESTAMP('2026-10-15 00:00:00')
    AND timestamp <  TIMESTAMP('2026-10-22 00:00:00')
  GROUP BY session_id, model
)
SELECT
  m.model,
  l.action_type,
  SPLIT(l.action_detail, '|')[SAFE_OFFSET(0)] AS target_name,
  COUNT(*) AS n
FROM `fukui-tourism.student_eval_2026.session_logs` l
JOIN meta m ON m.session_id = l.session_id
WHERE l.action_type IN ('lodging_unlisted_name', 'fabricated_quote_removed')
  AND l.timestamp >= TIMESTAMP('2026-10-15 00:00:00')
  AND l.timestamp <  TIMESTAMP('2026-10-22 00:00:00')
GROUP BY m.model, l.action_type, target_name
ORDER BY m.model, l.action_type, n DESC;
