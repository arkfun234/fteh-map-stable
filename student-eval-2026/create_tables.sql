-- =====================================================
-- 福井県観光レコメンド評価実験用 BigQueryテーブル作成
-- =====================================================

-- =====================================================
-- ⚠️ 学生用データセット
-- ※ 本番の "evaluation" データセットには絶対に書き込まないこと
-- =====================================================

CREATE SCHEMA IF NOT EXISTS `fukui-tourism.student_eval_2026`
OPTIONS (location='US');

-- 1. データセット作成（必要に応じて実行）
-- CREATE SCHEMA IF NOT EXISTS `fukui-tourism.student_eval_2026`;

-- =====================================================
-- 2. ユーザープロファイルテーブル
-- =====================================================
CREATE TABLE IF NOT EXISTS `fukui-tourism.student_eval_2026.user_profiles` (
  user_id STRING NOT NULL,        -- S001, S002, S003形式のユーザーID
  gender STRING,                   -- 性別: 男性/女性/回答しない
  age_group STRING,                -- 年代: 10代/20代/30代/40代/50代/60代以上
  prefecture STRING,               -- 都道府県: 福井県/石川県/富山県/その他北陸/関西/中部/関東/その他
  companions STRING,               -- 同行者: 一人/友人/恋人・パートナー/家族（子供あり）/家族（大人のみ）
  travel_month STRING,             -- 訪問月: 未定/1月/2月/3月/4月/5月/6月/7月/8月/9月/10月/11月/12月
  travel_request STRING,           -- 旅行希望（自由記述、200文字以内）
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
OPTIONS(
  description="評価実験参加者のプロファイル情報"
);

-- =====================================================
-- 3. ユーザー別人気観光地テーブル
-- =====================================================
CREATE TABLE IF NOT EXISTS `fukui-tourism.student_eval_2026.user_top_spots` (
  user_id STRING NOT NULL,         -- ユーザーID（S001形式）
  spot_rank INT64,                 -- ランキング（1-5）
  spot_name STRING,                -- 観光地名
  visit_count INT64,               -- 類似ユーザーの訪問回数
  similarity_score FLOAT64,        -- 類似度スコア（オプション）
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
OPTIONS(
  description="類似ユーザーから算出した人気観光地Top5"
);

-- =====================================================
-- 4. レコメンド結果テーブル（オプション）
-- =====================================================
CREATE TABLE IF NOT EXISTS `fukui-tourism.student_eval_2026.recommendations` (
  user_id STRING NOT NULL,              -- ユーザーID
  recommendation_text STRING,           -- Geminiが生成した説明文
  recommended_spots ARRAY<STRING>,      -- 推薦された観光地名のリスト
  recommendation_type STRING,           -- レコメンドタイプ（initial/retry等）
  response_time_ms INT64,               -- レスポンスタイム（ミリ秒）
  created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
OPTIONS(
  description="生成されたレコメンド内容の記録"
);

-- =====================================================
-- 5. セッションログテーブル（オプション）
-- =====================================================
CREATE TABLE IF NOT EXISTS `fukui-tourism.student_eval_2026.session_logs` (
  session_id STRING NOT NULL,           -- セッションID
  user_id STRING,                       -- ユーザーID（生成後）
  page_name STRING,                     -- ページ名（welcome/profile/recommendation/survey）
  action_type STRING,                   -- アクション（view/click/submit等）
  action_detail STRING,                 -- アクション詳細
  timestamp TIMESTAMP DEFAULT CURRENT_TIMESTAMP()
)
OPTIONS(
  description="ユーザーの操作ログ"
);

-- =====================================================
-- インデックス作成（パフォーマンス向上用）
-- =====================================================
-- BigQueryでは明示的なインデックス作成は不要
-- パーティショニングとクラスタリングを使用する場合は以下を参考

-- パーティショニング例（日付でパーティション）
-- CREATE TABLE IF NOT EXISTS `fukui-tourism.student_eval_2026.user_profiles_partitioned`
-- PARTITION BY DATE(created_at)
-- CLUSTER BY user_id
-- AS SELECT * FROM `fukui-tourism.student_eval_2026.user_profiles`;

-- =====================================================
-- 初期データ確認クエリ
-- =====================================================

-- ユーザーID最大値確認（次のIDを決定するため）
-- SELECT MAX(CAST(SUBSTR(user_id, 2) AS INT64)) as max_id
-- FROM `fukui-tourism.student_eval_2026.user_profiles`;

-- テーブル存在確認
-- SELECT table_name
-- FROM `fukui-tourism.student_eval_2026.INFORMATION_SCHEMA.TABLES`
-- WHERE table_name IN ('user_profiles', 'user_top_spots', 'recommendations', 'session_logs');

-- =====================================================
-- 権限設定（必要に応じて）
-- =====================================================
-- GRANT `roles/bigquery.dataViewer` ON TABLE `fukui-tourism.student_eval_2026.user_profiles` TO "serviceAccount:your-service-account@project.iam.gserviceaccount.com";
-- GRANT `roles/bigquery.dataEditor` ON TABLE `fukui-tourism.student_eval_2026.user_profiles` TO "serviceAccount:your-service-account@project.iam.gserviceaccount.com";

-- =====================================================
-- 実行方法
-- =====================================================
-- 1. Google Cloud Console の BigQuery エディタで実行
-- 2. または bq コマンドラインツールで実行:
--    bq query --use_legacy_sql=false < create_tables.sql