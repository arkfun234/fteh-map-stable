-- =====================================================================
-- 集計3: 品質ガード発動率（今回72h窓: 2026-09-11 18:00〜09-14 18:00 JST）
-- 入力: BigQuery fukui-tourism.evaluation.{session_logs, user_profiles, recommendations}
-- 実行日: 2026-09-14（python google-cloud-bigquery 経由で実行。bq CLI でも実行可）
-- 分母: 生成 829 件 / 生成ユーザー 777 人（recommendations・同窓）
--
-- 実行結果（2026-09-14）:
--   fabricated_quote_removed: 281イベント / 222セッション（生成比 26.8%）
--     施設別上位: べにや182, グランディア芳泉20, 休暇村越前三国11, まつや千千9,
--                 灰屋7, せくみ屋7, 若狭佳日5, 野乃福井4
--     ※べにや集中: 出典で「明治17年創業…」等を要約・改変した引用が生成され
--       ガードが除去（利用者には非表示のため実害なし・除去後本文を表示）
--   lodging_unlisted_name: 158イベント / 93セッション（生成比 11.2%）
--     in_spots=true 137（スポットには存在=捏造でない・観測のみ）
--     in_spots=false 21（うち「旅行のアドバイス」9・「宿泊に関するご案内」3 等の
--       見出し誤検出が大半。実在しない施設名らしきものは「グンディディア芳泉」2 等）
--   empty_quote: 12イベント / 8セッション（生成比 1.0%）
--   card_fallback: 3イベント / 2セッション（生成比 0.2%）
--     要望文: 「露天風呂付き客室を希望します」×2 / 「日本酒と美味しいご飯 温泉宿」
-- =====================================================================

-- (1) ガード種別の発動数（イベント/セッション/ユーザー・in_spots内訳）
SELECT
  action_type,
  COUNT(*) AS events,
  COUNT(DISTINCT session_id) AS sessions,
  COUNT(DISTINCT user_id) AS users,
  COUNTIF(action_detail LIKE '%in_spots=true%') AS in_spots_true,
  COUNTIF(action_detail LIKE '%in_spots=false%') AS in_spots_false
FROM `fukui-tourism.evaluation.session_logs`
WHERE timestamp >= TIMESTAMP('2026-09-11 09:00:00')
  AND timestamp < TIMESTAMP('2026-09-14 09:00:00')
  AND action_type IN ('lodging_unlisted_name', 'empty_quote', 'card_fallback', 'fabricated_quote_removed')
GROUP BY action_type ORDER BY events DESC;

-- (2) 分母（同窓の生成数）
SELECT COUNT(*) AS generations, COUNT(DISTINCT user_id) AS generation_users
FROM `fukui-tourism.evaluation.recommendations`
WHERE created_at >= TIMESTAMP('2026-09-11 09:00:00')
  AND created_at < TIMESTAMP('2026-09-14 09:00:00');

-- (3) 発動対象の名称/施設（action_detail 先頭フィールド）別の件数
SELECT
  action_type,
  SPLIT(action_detail, '|')[SAFE_OFFSET(0)] AS target_name,
  COUNT(*) AS n
FROM `fukui-tourism.evaluation.session_logs`
WHERE timestamp >= TIMESTAMP('2026-09-11 09:00:00')
  AND timestamp < TIMESTAMP('2026-09-14 09:00:00')
  AND action_type IN ('lodging_unlisted_name', 'fabricated_quote_removed')
GROUP BY action_type, target_name ORDER BY action_type, n DESC;

-- (4) 発動セッションの要望文（ユーザー最新プロフィールを結合）
SELECT
  l.action_type,
  p.travel_request,
  COUNT(*) AS n
FROM `fukui-tourism.evaluation.session_logs` l
LEFT JOIN (
  SELECT user_id, travel_request,
         ROW_NUMBER() OVER (PARTITION BY user_id ORDER BY created_at DESC) AS rn
  FROM `fukui-tourism.evaluation.user_profiles`
) p ON p.user_id = l.user_id AND p.rn = 1
WHERE l.timestamp >= TIMESTAMP('2026-09-11 09:00:00')
  AND l.timestamp < TIMESTAMP('2026-09-14 09:00:00')
  AND l.action_type IN ('lodging_unlisted_name', 'empty_quote', 'card_fallback', 'fabricated_quote_removed')
GROUP BY l.action_type, p.travel_request
ORDER BY l.action_type, n DESC;
