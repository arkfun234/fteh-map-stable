"""
推薦生成コアロジック（UI非依存）

eval_main.py (Streamlit) に埋め込まれている推薦生成フローを、
FastAPI (api_main.py) 等の非Streamlit環境から呼び出せるように切り出したモジュール。

【二重管理についての注意】
本モジュールの generate_recommendation() は eval_main.py の
show_profile_page() / show_recommendation_page() 内の処理を再実装したもの。
将来は eval_main.py 側をこの関数呼び出しに統合予定。
eval_main.py 側のロジックを変更した場合は、本モジュールの対応箇所
（各所のコメント参照）も合わせて更新すること。
"""

import os
import sys
import re
import time
import logging
from typing import Dict, List, Optional

from dotenv import load_dotenv

# .env ファイルを読み込む（eval_main.py:17-20 と同じ）
load_dotenv()

# 既存モジュールのパス設定（eval_main.py:23 と同じ。src/ 内のフラットな import を可能にする）
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from evaluation_db import (
    generate_user_id,
    save_user_profile,
    save_recommendation_log,
    find_similar_users_and_top_spots,
    save_user_top_spots,
)
from registered_user_recommender_integrated_improved import (
    generate_personalized_recommendations,
)
from psychological_api import psychological_generation_fields
from psychological_ui_state import is_successful_generation

logger = logging.getLogger(__name__)

class RecommendationError(Exception):
    """推薦生成またはプロフィール保存に失敗した場合に送出"""


def format_top_spots_text(top_spots: List[Dict]) -> str:
    """
    Top5 リストを「スポット名 (n回), ...」形式の文字列に整形する。
    ※ eval_main.py 398-405行の処理と対応。将来は eval_main 側をこの関数呼び出しに統合予定。
    """
    if not top_spots:
        return ""
    spot_texts = [f"{spot['spot_name']} ({spot['visit_count']}回)" for spot in top_spots]
    return ", ".join(spot_texts)


def generate_recommendation(profile: Dict,
                            persist: bool = True,
                            source: Optional[str] = "api", *,
                            mode: str = "baseline",
                            travel_style_answers: Optional[List[int]] = None) -> Dict:
    """
    プロフィールを受け取り、推薦テキスト・観光地リスト・Top5・画像を返す。

    Streamlit を介さずに eval_main.py と同じ推薦フローを実行する。
    処理の流れ（eval_main.py との対応は各ステップのコメント参照）:
      1. ユーザーID採番 + プロフィール保存
      2. 類似ユーザーの人気観光地 Top5 の取得・保存
      3. Gemini（BigQuery ML.GENERATE_TEXT 経由）による推薦生成
      4. 推薦観光地名の抽出とログ保存

    Args:
        profile: 以下のキーを持つ辞書
            - gender, age_group, prefecture, companions, travel_month, travel_request
        persist: True の場合、student_eval_2026 データセットへ
                 user_profiles / user_top_spots / recommendations を保存する
        source: BigQuery 保存時の source カラム値（API 経由は 'api'）。
                persist=False の場合は未使用。
        mode: baseline（既定）またはpsychological_v11。両者とも同じ生成器を使用。
        travel_style_answers: Q1〜Q12の0基番号。心理モードのみ生成器へ渡す。

    Returns:
        Dict:
            - user_id: 採番されたユーザーID（S### 形式）
            - recommendation_text: 推薦テキスト
            - recommended_spots: 推薦テキストから抽出した観光地名リスト
            - top_spots: 類似ユーザー人気観光地 Top5
            - images: カルーセル用画像リスト [{'url', 'title', 'name'}, ...]
            - response_time_ms: 生成にかかった時間（ミリ秒）

    Raises:
        ValueError: modeまたは12問の入力が不正な場合（DB操作前）
        RecommendationError: プロフィール保存失敗または推薦生成失敗時
    """
    # Validate before any per-request database operation, including ID allocation.
    psychological_fields = psychological_generation_fields(mode, travel_style_answers)

    # --- 1. ユーザーID採番 + プロフィール保存 ---
    # ※ eval_main.py 377-393行（show_profile_page 内の保存処理）と対応。
    #    将来は eval_main 側をこの関数呼び出しに統合予定。
    user_id = generate_user_id()

    user_profile = {
        'user_id': user_id,
        'gender': profile['gender'],
        'age_group': profile['age_group'],
        'prefecture': profile['prefecture'],
        'companions': profile['companions'],
        'travel_month': profile.get('travel_month', '未定'),
        'travel_request': profile.get('travel_request', ''),
    }

    if persist:
        success, error_msg = save_user_profile(user_profile, source=source)
        if not success:
            raise RecommendationError(f"プロフィールの保存に失敗しました: {error_msg}")

    # --- 2. 類似ユーザーの人気観光地 Top5 ---
    # ※ eval_main.py 395-405行と対応。将来は eval_main 側をこの関数呼び出しに統合予定。
    top_spots = find_similar_users_and_top_spots(user_profile)
    if persist:
        save_user_top_spots(user_id, top_spots)
    recommended_destinations = format_top_spots_text(top_spots)

    # --- 3. Gemini による推薦生成 ---
    # ※ eval_main.py 457-473行（show_recommendation_page 内の user_data 構築と
    #    generate_personalized_recommendations 呼び出し）と対応。
    #    将来は eval_main 側をこの関数呼び出しに統合予定。
    start_time = time.time()

    user_data = {
        'email_address': f"{user_id}@example.com",  # ダミーのメールアドレス（eval_main.py:463 と同じ）
        'age_group': user_profile['age_group'],
        'gender': user_profile['gender'],
        'companions': user_profile['companions'],
        'preferred_travel_month': user_profile.get('travel_month', ''),
        'travel_preferences': user_profile['travel_request'],
        'recommended_destinations': recommended_destinations,
    }
    user_data.update(psychological_fields)

    response = generate_personalized_recommendations(user_data)
    response_time_ms = int((time.time() - start_time) * 1000)

    if not is_successful_generation(response):
        raise RecommendationError("レコメンドの生成に失敗しました。")

    recommendation_text = response['text']
    images = response.get('images', []) or []

    # --- 4. 推薦観光地名の抽出 + ログ保存 ---
    # ※ eval_main.py 500-509行（「」抽出と save_recommendation_log 呼び出し）と対応。
    #    将来は eval_main 側をこの関数呼び出しに統合予定。
    recommended_spots = re.findall(r'「([^」]+)」', recommendation_text)

    if persist:
        save_recommendation_log(
            user_id,
            recommendation_text,
            recommended_spots,
            response_time_ms,
            source=source,
        )

    logger.info(
        f"Recommendation generated for {user_id}: "
        f"{len(recommended_spots)} spots, {len(images)} images, {response_time_ms}ms"
    )

    return {
        'user_id': user_id,
        'recommendation_text': recommendation_text,
        'recommended_spots': recommended_spots,
        'top_spots': top_spots,
        'images': images,
        'response_time_ms': response_time_ms,
        # 生成メタ情報（モデル比較用。registered_user_recommender が返す）
        'model_name': response.get('model_name'),
        'thinking_level': response.get('thinking_level'),
        'usage': response.get('usage') or {},
        'model_version': response.get('model_version'),
        'finish_reason': response.get('finish_reason'),
        'generation_query_ms': response.get('generation_query_ms'),
    }
