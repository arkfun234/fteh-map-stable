"""
評価実験用BigQuery操作モジュール
ユーザープロファイルの保存、ID生成、類似ユーザー検索などを担当
"""

import os
from google.cloud import bigquery
import datetime
import logging
import json
from typing import Dict, List, Optional, Tuple

# ロギング設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# BigQuery設定（環境変数から取得、未設定時は学生用データセットをデフォルトに）
# 本番運用時は .env で BIGQUERY_DATASET=evaluation を明示的に設定すること
BQ_PROJECT = os.getenv('GOOGLE_CLOUD_PROJECT', 'fukui-tourism')
BQ_DATASET = os.getenv('BIGQUERY_DATASET', 'student_eval_2026')

# BigQueryクライアント初期化
client = bigquery.Client(project=BQ_PROJECT)


def generate_user_id() -> str:
    """
    ユーザーIDを生成（S001, S002, S003...の形式）

    Returns:
        str: 生成されたユーザーID（例: "S001"）
    """
    try:
        query = f"""
        SELECT MAX(CAST(SUBSTR(user_id, 2) AS INT64)) as max_id
        FROM `{BQ_PROJECT}.{BQ_DATASET}.user_profiles`
        WHERE user_id LIKE 'S%'
        """

        query_job = client.query(query)
        results = query_job.result()

        for row in results:
            max_id = row.max_id if row.max_id is not None else 0
            new_id = f"S{str(max_id + 1).zfill(3)}"
            logger.info(f"Generated new user ID: {new_id}")
            return new_id

    except Exception as e:
        # テーブルが存在しない、または空の場合
        logger.warning(f"Error getting max ID, starting from S001: {e}")
        return "S001"


def save_user_profile(user_profile: Dict, source: Optional[str] = None) -> Tuple[bool, Optional[str]]:
    """
    ユーザープロファイルをBigQueryに保存

    Args:
        user_profile: ユーザー情報の辞書
            - user_id: ユーザーID
            - gender: 性別
            - age_group: 年代
            - prefecture: 都道府県
            - companions: 同行者
            - travel_request: 旅行希望（自由記述）
        source: 登録経路（例: 'api'）。None の場合は source キー自体を送らない
                （Streamlit からの既存呼び出しは無指定のため動作不変）

    Returns:
        Tuple[bool, Optional[str]]: (成功フラグ, エラーメッセージ)
    """
    try:
        table_id = f"{BQ_PROJECT}.{BQ_DATASET}.user_profiles"

        # データを整形
        rows_to_insert = [{
            'user_id': user_profile['user_id'],
            'gender': user_profile['gender'],
            'age_group': user_profile['age_group'],
            'prefecture': user_profile['prefecture'],
            'companions': user_profile['companions'],
            'travel_month': user_profile.get('travel_month', '未定'),
            'travel_request': user_profile.get('travel_request', ''),
            'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }]

        # source が指定された場合のみカラムを付与
        # （source カラムは ALTER TABLE で追加された NULL 許容カラム）
        if source is not None:
            rows_to_insert[0]['source'] = source

        # BigQueryに挿入
        errors = client.insert_rows_json(table_id, rows_to_insert)

        if errors:
            error_msg = f"Failed to insert user profile: {errors}"
            logger.error(error_msg)
            return False, error_msg

        logger.info(f"Successfully saved user profile for {user_profile['user_id']}")
        return True, None

    except Exception as e:
        error_msg = f"Error saving user profile: {str(e)}"
        logger.error(error_msg)
        return False, error_msg


def save_recommendation_log(user_id: str, recommendation_text: str,
                           recommended_spots: List[str],
                           response_time_ms: Optional[int] = None,
                           source: Optional[str] = None) -> bool:
    """
    レコメンド結果をログに保存

    Args:
        user_id: ユーザーID
        recommendation_text: Geminiが生成した説明文
        recommended_spots: 推薦された観光地のリスト
        response_time_ms: レスポンスタイム（ミリ秒）
        source: 登録経路（例: 'api'）。None の場合は source キー自体を送らない
                （Streamlit からの既存呼び出しは無指定のため動作不変）

    Returns:
        bool: 保存成功フラグ
    """
    try:
        table_id = f"{BQ_PROJECT}.{BQ_DATASET}.recommendations"

        rows_to_insert = [{
            'user_id': user_id,
            'recommendation_text': recommendation_text[:10000],  # 長すぎる場合は切り詰め
            'recommended_spots': recommended_spots,
            'recommendation_type': 'initial',
            'response_time_ms': response_time_ms,
            'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }]

        # source が指定された場合のみカラムを付与
        if source is not None:
            rows_to_insert[0]['source'] = source

        errors = client.insert_rows_json(table_id, rows_to_insert)

        if errors:
            logger.error(f"Failed to save recommendation log: {errors}")
            return False

        logger.info(f"Successfully saved recommendation log for {user_id}")
        return True

    except Exception as e:
        logger.error(f"Error saving recommendation log: {e}")
        return False


def get_seasonal_default_spots(travel_month: str) -> List[str]:
    """
    訪問月に応じた季節のおすすめ観光地を返す

    Args:
        travel_month: 訪問月（"1月"～"12月" または "未定"）

    Returns:
        List[str]: 季節のおすすめ観光地リスト（5件）
    """
    # 月を数値に変換
    month_num = None
    if travel_month and travel_month != '未定':
        try:
            month_num = int(travel_month.replace('月', ''))
        except:
            pass

    # 未定または変換失敗の場合は年間人気スポット
    if month_num is None:
        return [
            '福井県立恐竜博物館',
            '東尋坊',
            '永平寺',
            '三方五湖',
            'あわら温泉'
        ]

    # 冬（12, 1, 2月）
    if month_num in [12, 1, 2]:
        return [
            'スキージャム勝山',
            '越前がに',
            'あわら温泉',
            '福井県立恐竜博物館',
            '永平寺'
        ]

    # 春（3, 4, 5月）
    elif month_num in [3, 4, 5]:
        return [
            '足羽川の桜',
            '丸岡城',
            '福井県立恐竜博物館',
            '永平寺',
            '東尋坊'
        ]

    # 夏（6, 7, 8月）
    elif month_num in [6, 7, 8]:
        return [
            '水島',
            '越前海岸',
            '越前松島水族館',
            '三方五湖',
            '東尋坊'
        ]

    # 秋（9, 10, 11月）
    elif month_num in [9, 10, 11]:
        return [
            '永平寺',
            '越前おろしそば',
            '福井県立恐竜博物館',
            '一乗谷朝倉氏遺跡',
            '東尋坊'
        ]

    # デフォルト
    return [
        '福井県立恐竜博物館',
        '東尋坊',
        '永平寺',
        '三方五湖',
        'あわら温泉'
    ]


def find_similar_users_and_top_spots(user_profile: Dict) -> List[Dict]:
    """
    類似ユーザーを検索し、人気観光地Top5を取得
    chatbotと同じロジックを使用
    """
    try:
        # 訪問月から前後1ヶ月の範囲を計算
        travel_month = user_profile.get('travel_month', '未定')
        target_months = []
        if travel_month and travel_month != '未定':
            try:
                month_num = int(travel_month.replace('月', ''))
                prev_month = 12 if month_num == 1 else month_num - 1
                next_month = 1 if month_num == 12 else month_num + 1
                # STRING型の配列
                target_months = [f"{prev_month}月", f"{month_num}月", f"{next_month}月"]
            except:
                pass

        # 【修正】chatbotと同じシンプルなクエリ
        if target_months:
            similar_users_query = """
            SELECT
                response_area as spot_name,
                COUNT(*) as visit_count,
                STRING_AGG(DISTINCT response_month ORDER BY response_month) as months
            FROM `fukui-tourism.llm_dataset.daily_survey_embeddings`
            WHERE age_group = @age_group
              AND gender = @gender
              AND companions = @companions
              AND response_month IN UNNEST(@target_months)
              AND response_area IS NOT NULL
            GROUP BY response_area
            ORDER BY visit_count DESC
            LIMIT 5
            """
            
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("age_group", "STRING", user_profile['age_group']),
                    bigquery.ScalarQueryParameter("gender", "STRING", user_profile['gender']),
                    bigquery.ScalarQueryParameter("companions", "STRING", user_profile['companions']),
                    bigquery.ArrayQueryParameter("target_months", "STRING", target_months)
                ]
            )
        else:
            # 月指定なしの場合
            similar_users_query = """
            SELECT
                response_area as spot_name,
                COUNT(*) as visit_count
            FROM `fukui-tourism.llm_dataset.daily_survey_embeddings`
            WHERE age_group = @age_group
              AND gender = @gender
              AND companions = @companions
              AND response_area IS NOT NULL
            GROUP BY response_area
            ORDER BY visit_count DESC
            LIMIT 5
            """
            
            job_config = bigquery.QueryJobConfig(
                query_parameters=[
                    bigquery.ScalarQueryParameter("age_group", "STRING", user_profile['age_group']),
                    bigquery.ScalarQueryParameter("gender", "STRING", user_profile['gender']),
                    bigquery.ScalarQueryParameter("companions", "STRING", user_profile['companions'])
                ]
            )

        # クエリ実行
        query_job = client.query(similar_users_query, job_config=job_config)
        results = query_job.result()

        # 結果を整形
        top_spots = []
        rank = 1
        for row in results:
            top_spots.append({
                'rank': rank,
                'spot_name': row.spot_name,
                'visit_count': row.visit_count
            })
            rank += 1

        # デフォルト追加（5件未満の場合）
        default_spots = get_seasonal_default_spots(user_profile.get('travel_month', '未定'))
        existing_spots = [spot['spot_name'] for spot in top_spots]
        for spot_name in default_spots:
            if len(top_spots) >= 5:
                break
            if spot_name not in existing_spots:
                top_spots.append({
                    'rank': len(top_spots) + 1,
                    'spot_name': spot_name,
                    'visit_count': 0
                })

        logger.info(f"Found {len(top_spots)} popular spots for similar users")
        return top_spots

    except Exception as e:
        logger.error(f"Error finding similar users: {e}")
        default_spots = get_seasonal_default_spots(user_profile.get('travel_month', '未定'))
        return [
            {'rank': i+1, 'spot_name': spot, 'visit_count': 100 - i*10}
            for i, spot in enumerate(default_spots[:5])
        ]


def save_user_top_spots(user_id: str, top_spots: List[Dict]) -> bool:
    """
    ユーザーの類似ユーザー人気観光地Top5を保存

    Args:
        user_id: ユーザーID
        top_spots: 人気観光地のリスト

    Returns:
        bool: 保存成功フラグ
    """
    try:
        table_id = f"{BQ_PROJECT}.{BQ_DATASET}.user_top_spots"

        rows_to_insert = []
        for spot in top_spots:
            rows_to_insert.append({
                'user_id': user_id,
                'spot_rank': spot['rank'],
                'spot_name': spot['spot_name'],
                'visit_count': spot.get('visit_count', 0),
                'similarity_score': spot.get('similarity_score', 0.0),
                'created_at': datetime.datetime.now(datetime.timezone.utc).isoformat()
            })

        if rows_to_insert:
            errors = client.insert_rows_json(table_id, rows_to_insert)

            if errors:
                logger.error(f"Failed to save top spots: {errors}")
                return False

            logger.info(f"Successfully saved {len(rows_to_insert)} top spots for {user_id}")
            return True

        return True

    except Exception as e:
        logger.error(f"Error saving top spots: {e}")
        return False


def log_user_action(session_id: str, user_id: Optional[str],
                    page_name: str, action_type: str,
                    action_detail: Optional[str] = None) -> bool:
    """
    ユーザーのアクションをログに記録

    Args:
        session_id: セッションID
        user_id: ユーザーID（生成前はNone）
        page_name: ページ名（welcome/profile/recommendation/survey）
        action_type: アクションタイプ（view/click/submit等）
        action_detail: アクション詳細（オプション）

    Returns:
        bool: 保存成功フラグ
    """
    try:
        table_id = f"{BQ_PROJECT}.{BQ_DATASET}.session_logs"

        rows_to_insert = [{
            'session_id': session_id,
            'user_id': user_id,
            'page_name': page_name,
            'action_type': action_type,
            'action_detail': action_detail,
            'timestamp': datetime.datetime.now(datetime.timezone.utc).isoformat()
        }]

        errors = client.insert_rows_json(table_id, rows_to_insert)

        if errors:
            logger.warning(f"Failed to log user action: {errors}")
            return False

        return True

    except Exception as e:
        logger.warning(f"Error logging user action: {e}")
        return False


def get_user_count() -> int:
    """
    現在の登録ユーザー数を取得

    Returns:
        int: ユーザー数
    """
    try:
        query = f"""
        SELECT COUNT(*) as count
        FROM `{BQ_PROJECT}.{BQ_DATASET}.user_profiles`
        """

        query_job = client.query(query)
        results = query_job.result()

        for row in results:
            return row.count or 0

        return 0

    except Exception as e:
        logger.error(f"Error getting user count: {e}")
        return 0


def check_tables_exist() -> Dict[str, bool]:
    """
    必要なテーブルの存在確認

    Returns:
        Dict[str, bool]: テーブル名と存在フラグの辞書
    """
    try:
        query = f"""
        SELECT table_name
        FROM `{BQ_PROJECT}.{BQ_DATASET}.INFORMATION_SCHEMA.TABLES`
        WHERE table_name IN ('user_profiles', 'user_top_spots', 'recommendations', 'session_logs')
        """

        query_job = client.query(query)
        results = query_job.result()

        existing_tables = set()
        for row in results:
            existing_tables.add(row.table_name)

        return {
            'user_profiles': 'user_profiles' in existing_tables,
            'user_top_spots': 'user_top_spots' in existing_tables,
            'recommendations': 'recommendations' in existing_tables,
            'session_logs': 'session_logs' in existing_tables
        }

    except Exception as e:
        logger.error(f"Error checking tables: {e}")
        return {
            'user_profiles': False,
            'user_top_spots': False,
            'recommendations': False,
            'session_logs': False
        }