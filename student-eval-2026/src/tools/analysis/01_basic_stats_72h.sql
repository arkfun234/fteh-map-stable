-- =====================================================================
-- 集計1: 基本統計 — 9月配信後72h vs 2月配信初動72h
-- 入力: BigQuery fukui-tourism.evaluation.{session_logs, user_profiles, recommendations}
-- 実行日: 2026-09-14（python google-cloud-bigquery 経由で実行。bq CLI でも実行可）
-- 窓の定義（テーブルのタイムスタンプは全てUTC。JST=UTC+9）:
--   今回: 2026-09-11 18:00 JST 〜 09-14 18:00 JST = UTC 09-11 09:00 〜 09-14 09:00
--   2月 : 2026-02-13 18:00 JST 〜 02-16 18:00 JST = UTC 02-13 09:00 〜 02-16 09:00
--   ※2月配信の開始は 2/13(金) 18:00 JST。2/12 夜の記録（22:45〜）は教員のテスト
--     のため窓に含めない（2026-09-14 訂正: 当初 2/12 起点で誤集計していた）
--
-- 実行結果（2026-09-14・訂正窓で再実行）:
--   win         sessions distinct_users profiles profile_users generations generation_users
--   now_202609  1250     802            899      821           829         777
--   feb_202602  882      528            596      543           566         515
--
-- 日別（JST・セッション/プロフィール登録submit）:
--   now: 9/11=629/410, 9/12=442/292, 9/13=124/80, 9/14(〜18時)=56/36
--   feb: 2/13=485/294, 2/14=258/154, 2/15=95/59, 2/16(〜18時)=45/26
-- 生成の日別: now: 410/301/81/37, feb: 306/163/64/33
-- 時間帯ピーク（今回）: 9/11 18時=204セッション、以降単調減衰。深夜も少数継続
--
-- 運用フェーズ系列（利用者数・回答数）への暫定追記:
--   実証実験      2025/11/14〜12/19      968名・225件
--   サイト公開    2025/12/22〜2026/2/12  479名・16件
--   メール配信    2026/2/12〜4/11        1,138名・111件
--   メール配信2   2026/9/11〜(72h時点)   821名（暫定）・回答149件（72h窓・参考値。
--                 累積比較は同程度の運用期間到達時に実施）
-- =====================================================================

-- (1) 72h窓の基本統計
WITH windows AS (
  SELECT 'now_202609' AS win, TIMESTAMP('2026-09-11 09:00:00') AS s, TIMESTAMP('2026-09-14 09:00:00') AS e
  UNION ALL
  SELECT 'feb_202602', TIMESTAMP('2026-02-13 09:00:00'), TIMESTAMP('2026-02-16 09:00:00')
)
SELECT
  w.win,
  (SELECT COUNT(DISTINCT session_id) FROM `fukui-tourism.evaluation.session_logs` l
    WHERE l.timestamp >= w.s AND l.timestamp < w.e) AS sessions,
  (SELECT COUNT(DISTINCT user_id) FROM `fukui-tourism.evaluation.session_logs` l
    WHERE l.timestamp >= w.s AND l.timestamp < w.e) AS distinct_users_in_logs,
  (SELECT COUNT(*) FROM `fukui-tourism.evaluation.user_profiles` p
    WHERE p.created_at >= w.s AND p.created_at < w.e) AS profiles,
  (SELECT COUNT(DISTINCT user_id) FROM `fukui-tourism.evaluation.user_profiles` p
    WHERE p.created_at >= w.s AND p.created_at < w.e) AS profile_users,
  (SELECT COUNT(*) FROM `fukui-tourism.evaluation.recommendations` r
    WHERE r.created_at >= w.s AND r.created_at < w.e) AS generations,
  (SELECT COUNT(DISTINCT user_id) FROM `fukui-tourism.evaluation.recommendations` r
    WHERE r.created_at >= w.s AND r.created_at < w.e) AS generation_users
FROM windows w ORDER BY win DESC;

-- (2) 日別推移（JST）
SELECT
  CASE WHEN timestamp >= TIMESTAMP('2026-09-11 09:00:00') THEN 'now' ELSE 'feb' END AS win,
  DATE(timestamp, 'Asia/Tokyo') AS jst_date,
  COUNT(DISTINCT session_id) AS sessions,
  COUNTIF(action_type='submit' AND action_detail='profile_registered') AS profile_submits
FROM `fukui-tourism.evaluation.session_logs`
WHERE (timestamp >= TIMESTAMP('2026-09-11 09:00:00') AND timestamp < TIMESTAMP('2026-09-14 09:00:00'))
   OR (timestamp >= TIMESTAMP('2026-02-13 09:00:00') AND timestamp < TIMESTAMP('2026-02-16 09:00:00'))
GROUP BY win, jst_date ORDER BY win DESC, jst_date;

-- (3) 時間帯別推移（JST・今回72h）
SELECT
  FORMAT_TIMESTAMP('%m-%d %H時', timestamp, 'Asia/Tokyo') AS jst_hour,
  COUNT(DISTINCT session_id) AS sessions,
  COUNTIF(action_type='submit' AND action_detail='profile_registered') AS profile_submits
FROM `fukui-tourism.evaluation.session_logs`
WHERE timestamp >= TIMESTAMP('2026-09-11 09:00:00') AND timestamp < TIMESTAMP('2026-09-14 09:00:00')
GROUP BY jst_hour ORDER BY jst_hour;

-- (4) 生成数の日別（JST・両窓）
SELECT
  CASE WHEN created_at >= TIMESTAMP('2026-09-11 09:00:00') THEN 'now' ELSE 'feb' END AS win,
  DATE(created_at, 'Asia/Tokyo') AS jst_date,
  COUNT(*) AS generations
FROM `fukui-tourism.evaluation.recommendations`
WHERE (created_at >= TIMESTAMP('2026-09-11 09:00:00') AND created_at < TIMESTAMP('2026-09-14 09:00:00'))
   OR (created_at >= TIMESTAMP('2026-02-13 09:00:00') AND created_at < TIMESTAMP('2026-02-16 09:00:00'))
GROUP BY win, jst_date ORDER BY win DESC, jst_date;
