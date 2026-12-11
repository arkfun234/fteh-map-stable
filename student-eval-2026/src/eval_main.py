"""
福井県観光レコメンド評価実験用Webアプリケーション
メインアプリケーションファイル
"""

import streamlit as st
import streamlit.components.v1 as components  # ← 追加
import os
import sys
import datetime
import time
import uuid
import logging
import re
from typing import Dict, List, Optional

from dotenv import load_dotenv

# Explicit script flag: streamlit run src/eval_main.py -- --offline
OFFLINE_RESEARCH = "--offline" in sys.argv
LIVE_DEMO = "--live-demo" in sys.argv
SANDBOX = "--sandbox" in sys.argv or not (OFFLINE_RESEARCH or LIVE_DEMO)
LOCAL_ONLY = OFFLINE_RESEARCH or SANDBOX or LIVE_DEMO
if not LOCAL_ONLY:
    load_dotenv()

# 既存モジュールのパス設定
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from psychological_ui import render_research_controls, show_offline_research_page
from psychological_ui_state import (
    init_research_state, reset_generation,
    build_generation_user_data, is_successful_generation,
)
from psychological_session import restore_page_session, save_page_session, PROFILE_DRAFT_KEYS

# Offline mode never imports modules with BigQuery clients or database side effects.
if not LOCAL_ONLY:
    # 既存モジュールのインポート
    from integrated_vertical_carousel import create_integrated_carousel_html
    from image_loader import get_image_loader

    # registered_user_recommender_integrated_improved を使用
    try:
        from registered_user_recommender_integrated_improved import generate_personalized_recommendations
        logger = logging.getLogger(__name__)
        logger.info("Using registered_user_recommender_integrated_improved for recommendations")
    except ImportError:
        # Both modes require the same guarded FTEH generator.
        generate_personalized_recommendations = None
        logger = logging.getLogger(__name__)
        logger.warning("Shared FTEH generator is unavailable")

    # 新規モジュールのインポート
    from evaluation_db import (
        generate_user_id,
        save_user_profile,
        save_recommendation_log,
        find_similar_users_and_top_spots,
        save_user_top_spots,
        log_user_action,
        get_user_count,
        check_tables_exist
    )

if SANDBOX or LIVE_DEMO:
    from sandbox_services import (
        generate_user_id, save_user_profile, save_recommendation_log,
        find_similar_users_and_top_spots, save_user_top_spots, log_user_action,
        get_user_count, check_tables_exist, generate_personalized_recommendations,
    )

# ロギング設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# ページ設定
st.set_page_config(
    page_title="福井観光AIレコメンド体験",
    page_icon="🎌",
    layout="wide",
    initial_sidebar_state="collapsed"
)

# カスタムCSS
CUSTOM_CSS = """
<style>
    /* メインコンテナのスタイル */
    .main-header {
        background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
        color: white;
        padding: 2rem;
        border-radius: 10px;
        margin-bottom: 2rem;
        text-align: center;
    }

    /* ユーザーIDの強調表示 */
    .user-id-box {
        background-color: #fff3cd;
        border: 2px solid #ffc107;
        border-radius: 8px;
        padding: 1rem;
        margin: 1rem 0;
        font-size: 1.2em;
        font-weight: bold;
        text-align: center;
    }

    /* ボタンのスタイル */
    .stButton > button {
        width: 100%;
        height: 3rem;
        font-size: 1.1rem;
        font-weight: bold;
        border-radius: 8px;
        transition: all 0.3s;
    }

    .stButton > button:hover {
        transform: translateY(-2px);
        box-shadow: 0 5px 15px rgba(0,0,0,0.2);
    }

    /* 情報ボックス */
    .info-box {
        background-color: #e7f3ff;
        border-left: 5px solid #2196F3;
        padding: 1rem;
        margin: 1rem 0;
        border-radius: 5px;
    }

    /* カルーセル用のスタイル調整 */
    iframe {
        border: none;
        width: 100%;
    }
</style>
"""

# 環境変数から設定を読み込み
SURVEY_FORM_URL = os.getenv('SURVEY_FORM_URL', 'https://forms.gle/YOUR_FORM_ID')
SURVEY_FORM_ENTRY_ID = os.getenv('SURVEY_FORM_ENTRY_ID', '')

def scroll_to_top():
    components.html(
        """
        <script>
            // 複数の方法を試す
            window.scrollTo(0, 0);
            document.body.scrollTop = 0;
            document.documentElement.scrollTop = 0;
            
            // Streamlit特有の要素
            var main = window.parent.document.querySelector('section.main');
            if (main) main.scrollTop = 0;
            
            var stApp = window.parent.document.querySelector('.stApp');
            if (stApp) stApp.scrollTop = 0;
        </script>
        """,
        height=0
    )

def init_session_state():
    """セッション状態の初期化"""
    if 'page' not in st.session_state:
        page_param = ('ab_experiment' if SANDBOX and st.query_params.get('ab_resume') else st.query_params.get("page", "welcome"))
        st.session_state.page = page_param
    if 'session_id' not in st.session_state:
        st.session_state.session_id = str(uuid.uuid4())
    if 'user_id' not in st.session_state:
        st.session_state.user_id = None
    if 'recommendation_generated' not in st.session_state:
        st.session_state.recommendation_generated = False


def extract_spot_name_from_title(title):
    """画像タイトルから観光地名を推定する補助関数"""
    if not title:
        return "その他"

    # 主要観光地のキーワードマッピング
    spot_keywords = {
        '東尋坊': ['東尋坊'],
        '永平寺': ['永平寺'],
        '福井県立恐竜博物館': ['恐竜', 'かつやま恐竜', 'ディノパーク'],
        '三方五湖': ['三方五湖', 'レインボーライン'],
        'あわら温泉': ['あわら', '芦原'],
        '越前松島水族館': ['越前松島', '水族館'],
        '一乗谷朝倉氏遺跡': ['一乗谷', '朝倉'],
        '越前海岸': ['越前海岸', '越前岬'],
        '越前大野城': ['大野城'],
        '丸岡城': ['丸岡城'],
        '芝政ワールド': ['芝政'],
        '気比の松原': ['気比の松原'],
        '越前がに': ['越前がに', '越前ガニ', 'かに'],
        '若狭ふぐ': ['若狭ふぐ', 'ふぐ'],
        '越前そば': ['越前そば', 'おろしそば'],
        'ソースカツ丼': ['ソースカツ', 'カツ丼'],
    }

    # キーワードマッチング
    for spot_name, keywords in spot_keywords.items():
        for keyword in keywords:
            if keyword in title:
                return spot_name

    # マッチしない場合はタイトルの最初の部分を使用
    # 例: "東尋坊_1" → "東尋坊"
    base_title = re.sub(r'[_\d]+$', '', title).strip()
    if base_title:
        return base_title[:20]  # 最大20文字

    return "その他"


def show_welcome_page():
    """①ウェルカム画面の表示"""
    # カスタムCSS適用
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

    # ヘッダー
    st.markdown("""
                <div class="main-header">
                <h1 style="font-size: 2.2rem; margin-bottom: 0.5rem; text-align: center;">
                福井の旅プラン、AIがつくります。</h1>
                <p style="font-size: 1.1rem; margin: 0;">～ 好みを教えるだけで、あなただけのおすすめコースが完成！～</p>
                <p style="font-size: 0.9rem; margin-top: 0.5rem; color: rgba(255,255,255,0.8);">Powered by FTEH（福を招く福井観光計画エンジン）β版</p>
                </div>
                """, unsafe_allow_html=True)

    # 説明セクション
    col1, col2, col3 = st.columns(3)

    with col1:
        st.markdown("""
        ### ⏱️ 所要時間
        - プロフィール入力: 1分
        - 観光プラン提案: 5分
        - アンケート回答: 3分
        """)

    with col2:
        st.markdown("""
        ### ✨ 特典
        - あなた専用の観光プラン
        - 4,665枚の写真から厳選
        - スマホでスクショOK
        """)

    with col3:
        st.markdown("""
        ### 📝 注意事項
        - メールアドレス不要
        - 自動発行IDを控えてください
        - 何度でも試せます
        """)
        
    st.caption("※iPhoneやiPadをお使いで画面スクロールができない場合は、画面の左右端をスクロールしてください")

    st.markdown("---")

    # システム紹介
    st.info("""
    📌 **このシステムについて**

    「どこに行こう？」「どんなプランがいい？」 福井県の観光に迷ったら、まずはAIに聞いてみませんか？

    福井県観光連盟が、HAPPINESSアンケートキャンペーン（https://39-fukui.com/ ）として4年間収集してきた観光客アンケートをもとに、福井工業大学と福井県観光DXコンソーシアムが共同開発した、福井県観光プラン提案生成AIです。

    簡単な質問に答えるだけで、数ある観光スポットの中からあなただけへの「おすすめ」を、これまでに実際に福井県を訪れた観光客の方々から寄せられたアンケートをもとにプランを作ります。旅の計画づくりのヒントに、ぜひお試しください。

    ※飲食店・交通手段は含まれておりません。お出かけの際は別途ご確認ください。
    ※宿泊施設の料金・空室などの最新情報は各施設の公式サイトをご確認ください。
    ※実証実験中のシステムです。AIの提案内容には誤りが含まれる場合があります。
    """)

    # 参加者数表示（オプション）
    try:
        user_count = get_user_count()
        if user_count > 0:
            st.success(f"🎉 現在までに **{user_count}名** の方にご参加いただいています！")
    except:
        pass

    st.markdown("---")

    # 開始ボタン
    col1, col2, col3 = st.columns([1, 2, 1])
    with col2:
        if st.button("🚀 開始する", type="primary", use_container_width=True):
            log_user_action(st.session_state.session_id, None, 'welcome', 'click', 'start_button')
            st.session_state.scroll_to_top = True
            st.session_state.page = 'profile'
            st.rerun()
        st.caption("※クリック後、画面上部にスクロールしてください")  # ← 追加


def show_profile_page():
    """②属性入力フォームの表示"""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    scroll_to_top()  # ← 追加

    st.title("📋 あなたの旅行プロフィール")
    st.markdown("あなたに最適な観光スポットを提案するため、以下の情報を教えてください。")

    with st.container():
        st.markdown("### 👤 あなたについて")
        
        col1, col2 = st.columns(2)

        with col1:
            gender = st.selectbox(
                "性別 *", key="profile_gender",
                options=["選択してください", "男", "女", "その他", "無回答"],
                index=0
            )
            
            age_group = st.selectbox(
                "年代 *", key="profile_age_group",
                options=["選択してください", "10歳未満", "10代", "20代", "30代", "40代", "50代", "60代", "70代", "80歳以上"],
                index=0
            )

        with col2:
            prefecture = st.selectbox(
                "お住まいの地域 *", key="profile_prefecture",
                options=["選択してください", "福井県", "石川県", "富山県", "その他北陸",
                 "関西", "中部", "関東", "その他"],
                index=0
            )
            
            companions = st.selectbox(
                "一緒に行く人 *", key="profile_companions",
                options=["選択してください", "自分ひとり", "友人", "恋人", "夫婦2人",
                 "小学生以下連れの家族", "中学生以上連れの家族", "親", "その他家族",
                 "学校関係（修学旅行・社会科見学等）", "職場の同僚"],
                index=0
            )

        travel_month = st.selectbox(
            "いつ頃訪問予定ですか？ *", key="profile_month",
            options=["未定", "1月", "2月", "3月", "4月", "5月", "6月",
             "7月", "8月", "9月", "10月", "11月", "12月"],
            index=0,
            help="訪問時期がお決まりでない場合は「未定」を選択してください"
        )

        with st.expander("交通手段・旅行日数", expanded=True):
            transportation = st.selectbox("主な交通手段", key="profile_transport", options=["未定", "公共交通機関", "自家用車", "レンタカー", "徒歩・自転車", "観光バス", "その他"])
            travel_duration = st.selectbox("旅行日数", key="profile_duration", options=["未定", "日帰り（1日）", "1泊2日", "2泊3日", "その他"])

        st.markdown("---")

        # 旅行希望の自由記述
        st.markdown("### ✏️ 旅行の希望")
        st.markdown("福井県でどんな旅行をしたいか、自由にお書きください。")

        travel_request = st.text_area(
            "旅行希望 * （10文字以上200文字以内）", key="profile_request",
            placeholder="""例:
- 露天風呂付き客室がある温泉宿を探しています
- 越前町から、バスで20人で体を動かす遠足をしたい
- 週末に恋人と温泉とグルメを楽しみたい
- 家族4人で恐竜博物館と海鮮料理を楽しみたい
- 一人でゆっくり歴史的なお寺を巡りたい""",
            max_chars=200,
            height=150
        )

        st.markdown("---")

        diagnosis_ready = render_research_controls()

        # 送信ボタン
        submitted = st.button("🎯 この内容でAIに聞く" if not SANDBOX else "🎯 この内容を確認してプレビューへ", type="primary", use_container_width=True)

        if submitted:
            # バリデーション
            errors = []
            if not diagnosis_ready:
                errors.append("先に12問の旅行スタイル確認を完了してください")
            if gender == "選択してください":
                errors.append("性別を選択してください")
            if age_group == "選択してください":
                errors.append("年代を選択してください")
            if prefecture == "選択してください":
                errors.append("お住まいの地域を選択してください")
            if companions == "選択してください":
                errors.append("一緒に行く人を選択してください")
            #if len(travel_request.strip()) < 10:
                #errors.append("旅行希望は10文字以上入力してください")

            if errors:
                for error in errors:
                    st.error(f"❌ {error}")
                # 旅行希望が短い場合は、静かに処理を停止（エラー表示なし）
            elif len(travel_request.strip()) < 10:
                st.warning("旅行希望を10文字以上入力してください。")
            else:
                # 保存処理
                with st.spinner("プロファイルを登録中..."):
                    user_id = generate_user_id()

                    user_profile = {
                        'user_id': user_id,
                        'gender': gender,
                        'age_group': age_group,
                        'prefecture': prefecture,
                        'companions': companions,
                        'travel_month': travel_month,
                        'travel_request': travel_request + (f'\n交通手段: {transportation}' if transportation != '未定' else '') + (f'\n旅行日数: {travel_duration}' if travel_duration != '未定' else '')
                    }

                    success, error_msg = save_user_profile(user_profile)

                    if success:
                        reset_generation(st.session_state)
                        st.session_state.user_id = user_id
                        st.session_state.user_profile = user_profile

                        top_spots = find_similar_users_and_top_spots(user_profile)
                        save_user_top_spots(user_id, top_spots)
                        
                        recommended_str = ""
                        if top_spots:
                            spot_texts = []
                            for spot in top_spots:
                                spot_texts.append(f"{spot['spot_name']} ({spot['visit_count']}回)")
                            recommended_str = ", ".join(spot_texts)
                        
                        st.session_state.recommended_destinations = recommended_str

                        log_user_action(st.session_state.session_id, user_id, 'profile', 'submit', 'profile_registered')

                        st.session_state.scroll_to_top = True
                        st.session_state.page = 'recommendation'
                        st.rerun()
                    else:
                        st.error(f"登録に失敗しました: {error_msg}")


def show_recommendation_page():
    """③レコメンド表示画面"""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    # リトライ中なら即座にメッセージ表示
    if st.session_state.get('is_retrying', False):
        scroll_to_top()  # ← 追加
        st.info("🔄 AIがプランを再作成中です... (約30秒-1分)")
    if not st.session_state.get('user_profile') or not st.session_state.get('user_id'):
        st.warning("プロフィールがありません。プロフィール入力から開始してください。")
        if st.button("プロフィール入力へ"):
            st.session_state.page = 'profile'
            st.rerun()
        return
    user_id = st.session_state.user_id
    user_profile = st.session_state.user_profile

    # ユーザーID表示（目立つように）
    st.markdown(f"""
    <div class="user-id-box">
        🆔 あなたのID: {user_id}
    </div>
    """, unsafe_allow_html=True)

    st.title("🎯 あなたにおすすめの福井観光スポット")

    # プロファイル表示
    with st.expander("📋 あなたのプロファイル", expanded=False):
        col1, col2 = st.columns(2)
        with col1:
            st.write(f"**性別**: {user_profile['gender']}")
            st.write(f"**年代**: {user_profile['age_group']}")
            st.write(f"**訪問時期**: {user_profile.get('travel_month', '未定')}")
        with col2:
            st.write(f"**お住まい**: {user_profile['prefecture']}")
            st.write(f"**同行者**: {user_profile['companions']}")
        st.write(f"**旅行希望**: {user_profile['travel_request']}")
        
        # 類似ユーザーの人気訪問先を表示
        if st.session_state.get('recommended_destinations'):
            st.write("")  # 空行
            st.write("### あなたと同じ属性の人気訪問先")
            st.info(st.session_state.recommended_destinations)

    if LIVE_DEMO:
        from live_demo_ui import show_live_recommendation
        show_live_recommendation(user_id, user_profile)
        return

    if SANDBOX:
        from sandbox_services import render_replay_controls
        if not render_replay_controls():
            return

    # レコメンド生成
    if st.session_state.generation_status in ('failed', 'interrupted'):
        st.error("生成失敗・中断：回答とプロフィールは保持されています。")
        if st.button("生成を再試行", key="retry_failed_generation"):
            reset_generation(st.session_state)
            st.rerun()
        return
    if not st.session_state.recommendation_generated:
        st.session_state.generation_status = 'generating'
        save_page_session(st, "live_demo" if LIVE_DEMO else ("sandbox" if SANDBOX else OFFLINE_RESEARCH))
        generation_notice = st.empty()
        generation_notice.info("生成中：共通のFTEH生成器で旅行プランを作成しています。")
        with st.spinner("AIがあなたに最適な観光スポットを探しています... (約30秒-1分)"):
            try:
                start_time = time.time()

                # generate_personalized_recommendations を使用
                if generate_personalized_recommendations:
                    # registered_user_recommender_integrated_improved の形式に合わせる
                    user_data = build_generation_user_data(
                        user_id, user_profile,
                        st.session_state.get('recommended_destinations', ''), st.session_state)

                    # レコメンド生成
                    response = generate_personalized_recommendations(user_data)

                    # レスポンスタイム計算
                    response_time_ms = int((time.time() - start_time) * 1000)

                    # レコメンド結果を処理
                    if is_successful_generation(response):
                        st.session_state.recommendation_text = response['text']
                        # 出力バリデーション用: grounding の公式スポット名一覧（in_spots 判定に使用）
                        st.session_state.grounding_spot_names = response.get('grounding_spot_names', [])

                        # 生成メタ情報の記録（モデル比較用）: モデル名・思考レベル・トークン数・所要時間を
                        # session_logs に action_type='generation_meta' で残す（tools/analysis/07 で集計）
                        try:
                            _u = response.get('usage') or {}
                            _meta = (
                                f"model={response.get('model_name', '')}"
                                f"|thinking={response.get('thinking_level', '')}"
                                f"|prompt_tokens={_u.get('prompt_token_count')}"
                                f"|output_tokens={_u.get('candidates_token_count')}"
                                f"|thought_tokens={_u.get('thoughts_token_count')}"
                                f"|total_tokens={_u.get('total_token_count')}"
                                f"|model_version={response.get('model_version') or ''}"
                                f"|finish_reason={response.get('finish_reason') or ''}"
                                f"|gen_query_ms={response.get('generation_query_ms')}"
                                f"|elapsed_ms={response_time_ms}"
                            )
                            log_user_action(st.session_state.session_id, user_id, 'recommendation', 'generation_meta', _meta[:500])
                        except Exception as _e:
                            logger.error(f"generation_meta logging failed: {_e}")

                        # 出力ガード発動の記録: 創作引用の一文削除（表示はブロックしない）
                        for _d in response.get('fabricated_quotes_removed', []):
                            logger.warning(f"Fabricated official quote removed: {_d}")
                            try:
                                log_user_action(st.session_state.session_id, user_id, 'recommendation', 'fabricated_quote_removed', str(_d)[:180])
                            except Exception as _e:
                                logger.error(f"fabricated_quote_removed logging failed: {_e}")
                        # 出力ガード発動の記録: 宿泊提案節のリスト外施設ブロック削除（名称|in_spots。表示はブロックしない）
                        for _d in response.get('unlisted_blocks_removed', []):
                            logger.warning(f"Unlisted lodging block removed: {_d}")
                            try:
                                log_user_action(st.session_state.session_id, user_id, 'recommendation', 'unlisted_block_removed', str(_d)[:180])
                            except Exception as _e:
                                logger.error(f"unlisted_block_removed logging failed: {_e}")

                        # image_groups の生成（画像がある場合）
                        st.session_state.image_groups = {}
                        if 'images' in response and response['images']:
                            # 画像から観光地を推定してグループ化
                            for img in response['images']:
                                if isinstance(img, dict):
                                    # 観光地名を画像タイトルから推定
                                    title = img.get('title', img.get('name', ''))
                                    spot_name = extract_spot_name_from_title(title)

                                    if spot_name not in st.session_state.image_groups:
                                        st.session_state.image_groups[spot_name] = []

                                    st.session_state.image_groups[spot_name].append({
                                        'url': img.get('url', ''),
                                        'caption': title
                                    })

                        # 推薦された観光地名を抽出
                        recommended_spots = re.findall(r'「([^」]+)」', response['text'])

                        # ログ保存
                        save_recommendation_log(
                            user_id,
                            response['text'],
                            recommended_spots,
                            response_time_ms
                        )

                        st.session_state.generation_status = "succeeded"
                        st.session_state.recommendation_generated = True
                        st.session_state.is_retrying = False  # ← 追加
                    else:
                        st.session_state.generation_status = "failed"
                        st.error("レコメンドの生成に失敗しました。もう一度お試しください。")

                else:
                    raise RuntimeError("共通FTEH生成器を読み込めません。管理者にご連絡ください。")

            except Exception as e:
                st.session_state.generation_status = "failed"
                logger.error(f"Recommendation generation error: {e}")
                st.error(f"エラーが発生しました: {str(e)}")
                st.info("もう一度お試しください。")

        generation_notice.empty()

    if st.session_state.generation_status == 'failed':
        st.error("生成失敗：回答とプロフィールは保持されています。")
        if st.button("生成を再試行", key="retry_failed_generation"):
            reset_generation(st.session_state)
            st.rerun()

    # レコメンド表示
    if st.session_state.recommendation_generated:
        st.success("保存済み計画の表示：新しい生成は行っていません。" if SANDBOX else "生成成功：旅行プランを作成しました。")
        # AIの推薦文を表示
        #st.markdown("### 💬 AIからの提案")
        st.markdown(st.session_state.recommendation_text)
        if SANDBOX and st.toggle("旅行ルートマップを表示（地図タイルを読み込みます）", key="map_stable_replay_map"):
            from route_map_view import render_route_map_section
            render_route_map_section(
                st.session_state.recommendation_text, source="replay",
                source_label=st.session_state.get("sandbox_loaded_label", ""),
            )
        # 宿泊施設ボタンを表示（照合は「宿泊施設の提案」節に限定・本文の登場順。
        # NFKC 正規化+空白除去の比較は hotel_card_matching.match_hotels 内で実施）
        import json, os
        from hotel_card_matching import match_hotels, find_unlisted_section_names, name_in_spot_names, EMPTY_QUOTE_RE
        json_path = os.path.join(os.path.dirname(__file__), 'hotels.json')
        if os.path.exists(json_path):
            with open(json_path, encoding='utf-8') as f:
                hotels = json.load(f)
            matched, section_fallback = match_hotels(st.session_state.recommendation_text, hotels)
            if section_fallback:
                # 宿泊提案節の見出しが検出できず本文全体で照合した（発生頻度を後で集計できるようログ）
                logger.warning("Lodging section heading not found; card matching fell back to full text")
                try:
                    log_user_action(st.session_state.session_id, user_id, 'recommendation', 'card_fallback', 'lodging_section_not_found')
                except Exception as _e:
                    logger.error(f"card_fallback logging failed: {_e}")
            # 出力バリデーション: 宿泊提案節の施設見出しにリスト外の名称が無いか機械検出
            # （表示はブロックせず、発生頻度と名称を後で集計できるようログのみ記録）
            unlisted_names = find_unlisted_section_names(st.session_state.recommendation_text, hotels)
            _spot_names = st.session_state.get('grounding_spot_names', [])
            for _name in unlisted_names:
                # in_spots=true: リスト外だが▼公式スポットに実在（民宿型・データギャップ、仕様として許容）
                # in_spots=false: grounding のどこにも無い（亀の井型・真の捏造の疑い）
                _in_spots = 'true' if name_in_spot_names(_name, _spot_names) else 'false'
                _detail = f"{_name[:180]}|in_spots={_in_spots}"
                logger.warning(f"Unlisted lodging name in section: {_detail}")
                try:
                    log_user_action(st.session_state.session_id, user_id, 'recommendation', 'lodging_unlisted_name', _detail)
                except Exception as _e:
                    logger.error(f"lodging_unlisted_name logging failed: {_e}")
            # 出力バリデーション: 空引用（公式の紹介では「」）の検出
            if EMPTY_QUOTE_RE.search(st.session_state.recommendation_text):
                logger.warning("Empty official-introduction quote detected")
                try:
                    log_user_action(st.session_state.session_id, user_id, 'recommendation', 'empty_quote', 'official_intro_empty_brackets')
                except Exception as _e:
                    logger.error(f"empty_quote logging failed: {_e}")
            if matched:
                st.markdown("---")
                st.markdown("### 🏨 おすすめ宿泊施設")
                for h in matched:
                    # 画像表示
                    if h.get("imageUrl") and not SANDBOX:
                        st.image(h["imageUrl"], use_column_width=True)
                    
                    st.markdown(f"**{h['name']}**　{'♨️ 温泉あり' if h['onsen'] else ''}")
                    st.markdown(f"📍 {h['city']}　{h['area']}　｜　チェックイン {h['checkin']}　チェックアウト {h['checkout']}")
                    col_a, col_b, _ = st.columns([2, 2, 4])
                    with col_a:
                        if h.get("homepage"):
                            st.link_button("🌐 ホームページを見る", h["homepage"])
                        else:
                            st.button("🌐 HP情報なし", disabled=True, key=h["name"]+"_rec_hp")
                    with col_b:
                        st.link_button("🗺️ 地図で見る", h["mapsUrl"])
                    st.markdown("---")

        if SANDBOX:
            from sandbox_services import render_gallery_preview
            render_gallery_preview()

        # 画像カルーセル表示
        if st.session_state.image_groups:
            st.markdown("### 📸 観光スポットギャラリー")

            # HTMLカルーセル生成（既存モジュール使用）
            try:
                carousel_html = create_integrated_carousel_html(st.session_state.image_groups)

                # HTMLファイルの内容を読み込んで表示
                with open(carousel_html, 'r', encoding='utf-8') as f:
                    html_content = f.read()

                # iframe内に表示
                st.components.v1.html(html_content, height=800, scrolling=True)

            except Exception as e:
                logger.error(f"Carousel display error: {e}")
                st.warning("画像の表示に問題が発生しました。")

        st.markdown("---")

        # アクションボタン
        col1, col2 = st.columns(2)

        with col1:
            if st.button("🔄 もう一度試す", use_container_width=True):
                # レコメンドをリセット
                reset_generation(st.session_state)
                st.session_state.recommendation_generated = False
                st.session_state.recommendation_text = None
                st.session_state.image_groups = None
                st.session_state.is_retrying = True  # ← 追加
                log_user_action(st.session_state.session_id, user_id, 'recommendation', 'click', 'retry')
                st.session_state.scroll_to_top = True
                st.rerun()
            st.caption("※クリック後、画面上部にスクロールしてください")  # ← 追加

        with col2:
            if st.button(f"📝 アンケートに回答する (ID: {user_id})", type="primary", use_container_width=True):
                log_user_action(st.session_state.session_id, user_id, 'recommendation', 'click', 'go_to_survey')
                st.session_state.scroll_to_top = True
                st.session_state.page = 'survey'
                st.rerun()


def show_hotels_page():
    import json, os
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)
    st.title("🏨 宿泊施設一覧")

    json_path = os.path.join(os.path.dirname(__file__), 'hotels.json')
    if not os.path.exists(json_path):
        st.error("hotels.json が見つかりません。convert.py を実行してください。")
        return

    with open(json_path, encoding='utf-8') as f:
        hotels = json.load(f)

    cities = ["すべて"] + sorted(set(h["city"] for h in hotels))
    col1, col2, col3 = st.columns(3)
    with col1:
        city = st.selectbox("市町村", cities)
    with col2:
        onsen = st.selectbox("温泉", ["すべて", "温泉あり", "温泉なし"])
    with col3:
        keyword = st.text_input("施設名で検索")

    filtered = [
        h for h in hotels
        if (city == "すべて" or h["city"] == city)
        and (onsen == "すべて" or (onsen == "温泉あり") == h["onsen"])
        and (not keyword or keyword in h["name"])
    ]

    st.markdown(f"**{len(filtered)}件** を表示中")
    st.markdown("---")

    for h in filtered:
        with st.container():
            tag = "♨️ 温泉あり" if h["onsen"] else ""
            st.markdown(f"### {h['name']}　{tag}")
            st.markdown(f"📍 {h['city']}　{h['area']}　｜　{h['type']}")
            st.markdown(f"🕐 チェックイン {h['checkin']}　🕙 チェックアウト {h['checkout']}")
            col_a, col_b, _ = st.columns([2, 2, 4])
            with col_a:
                if h.get("homepage"):
                    st.link_button("🌐 ホームページを見る", h["homepage"])
                else:
                    st.button("🌐 HP情報なし", disabled=True, key=h["name"]+"_hp")
            with col_b:
                st.link_button("🗺️ 地図で見る", h["mapsUrl"])
            st.markdown("---")

def show_survey_page():
    if SANDBOX or LIVE_DEMO:
        st.info("Sandboxでは正式アンケートへの送信は無効です。サイドバーから旅行条件に戻れます。")
        return
    """④アンケート画面"""
    st.markdown(CUSTOM_CSS, unsafe_allow_html=True)

    user_id = st.session_state.user_id

    st.title("📝 アンケートにご協力ください")

    # ユーザーID表示（大きく目立つように）
    st.markdown(f"""
    <div class="user-id-box" style="font-size: 1.5em;">
        🆔 あなたのID: <span style="color: #ff6b6b; font-size: 1.3em;">{user_id}</span>
        <br>
        <small style="font-size: 0.6em;">このIDをアンケートの最初の質問に入力してください</small>
    </div>
    """, unsafe_allow_html=True)

    st.info("""
    📌 **アンケートについて**
    - 所要時間: 約3分（5問）
    - 最初の質問に上記のIDを入力してください
    - 皆様の声をもとに、より良いサービスに改善します
    """)

    st.markdown("---")

    # Google フォーム埋め込み
    st.markdown("### 📋 アンケートフォーム")

    # URLパラメータでIDを事前入力（可能な場合）
    if SURVEY_FORM_ENTRY_ID:
        form_url = f"{SURVEY_FORM_URL}?entry.{SURVEY_FORM_ENTRY_ID}={user_id}"
    else:
        form_url = SURVEY_FORM_URL

    # iframeで埋め込み
    iframe_html = f"""
    <iframe
        src="{form_url}"
        width="100%"
        height="1200"
        frameborder="0"
        marginheight="0"
        marginwidth="0">
        読み込み中...
    </iframe>
    """

    st.components.v1.html(iframe_html, height=1200)

    st.markdown("---")

    # 完了メッセージ
    with st.expander("✅ アンケート回答後はこちらをクリック", expanded=False):
        st.success("""
        🎉 **ご協力ありがとうございました！**

        福井県の観光がより魅力的になるよう、皆様のご意見を参考に改善を進めてまいります。
        """)

        if st.button("🏠 最初に戻る", use_container_width=True):
            # セッションをリセット
            for key in ['user_id', 'user_profile', 'recommendation_generated',
                       'recommendation_text', 'image_groups']:
                if key in st.session_state:
                    del st.session_state[key]
            st.session_state.scroll_to_top = True
            st.session_state.page = 'welcome'
            st.rerun()


def check_access_period():
    """アクセス期間制限チェック（管理者モード対応）"""
    import streamlit as st
    from datetime import datetime
    import pytz
    
    # 管理者モード確認
    if st.query_params.get("mode") == "admin":
        st.sidebar.success("🔧 管理者モード（制限なし）")
        return True, "管理者アクセス"
    
    # 日本時間で現在日時を取得
    jst = pytz.timezone('Asia/Tokyo')
    now = datetime.now(jst)
    
    # テスト期間：2025年11月8日～15日
    allowed_dates = [
        datetime(2025, 11, 1).date(),
        datetime(2025, 11, 9).date(),
        datetime(2025, 11, 10).date(),
        datetime(2025, 11, 11).date(),
        datetime(2025, 11, 12).date(),
        datetime(2025, 11, 13).date(),
        datetime(2025, 11, 14).date(),
        datetime(2025, 11, 15).date(),
    ]
    
    if now.date() not in allowed_dates:
        return False, "🚫 評価実験期間外です（2025年11月8日～15日のみ利用可能）"
    
    return True, "✅ 評価実験期間中です"


def _main_pages():
    """メイン関数"""
    if LIVE_DEMO:
        st.warning("LIVE DEMO · 現在の入力から新規AI生成。正式DBへの登録・評価・操作ログ保存なし。確認ボタンを押すまでクラウド通信しません。")
        if st.sidebar.button("旅行条件・診断を編集"):
            st.session_state.page = "profile"
    if SANDBOX:
        st.warning("SANDBOX · クラウド通信・正式DB保存なし。旅行入力は一時メモリ、A/B操作確認の回答はこのPCの独立DBに保存します。計画は過去の固定サンプルです。")
        with st.sidebar:
            st.title("FTEH · 安全プレビュー")
            for label, page in [("ホーム", "welcome"), ("旅行条件・12問", "profile"), ("宿泊施設一覧", "hotels"), ("A/B盲検比較", "ab_experiment")]:
                if st.button(label):
                    st.session_state.page = page

    #access_allowed, message = check_access_period()
    #if not access_allowed:
    #    st.error(message)
    #    st.info("評価実験は2025年11月8日（金）～15日（金）の期間中のみご利用いただけます。")
    #    st.stop()
    
    # 正常時のメッセージ（管理者モード以外）
    #if "管理者" not in message:
    #    st.sidebar.info(message)
        
    # セッション状態初期化
    # Preserve form drafts across page navigation and Streamlit widget cleanup.
    for key in PROFILE_DRAFT_KEYS + ("research_mode_widget",) + tuple(f"psych_answer_{i}" for i in range(12)):
        if key in st.session_state:
            st.session_state[key] = st.session_state[key]
    init_session_state()
    init_research_state(st.session_state)
    if st.session_state.generation_status == 'generating':
        st.session_state.generation_status = 'interrupted'
    if st.session_state.pop('research_recovery_expired', False):
        st.warning("保存期間の終了またはサーバー再起動により、入力を再開してください。")
    st.sidebar.caption("入力状態はこのサーバーのメモリに30分間保持します。再読み込みで復元できます。復元用URLは共有しないでください。")
    if OFFLINE_RESEARCH:
        show_offline_research_page()
        return

    # スクロール処理
    if st.session_state.get('scroll_to_top', False):
        st.markdown(
            """
            <script>
                // 複数の方法でスクロールを試みる
                setTimeout(function() {
                    // 方法1: window.scrollTo
                    window.scrollTo({top: 0, behavior: 'instant'});
                
                    // 方法2: documentElement
                    document.documentElement.scrollTop = 0;
                
                    // 方法3: body
                    document.body.scrollTop = 0;
                
                    // 方法4: Streamlitのメインコンテナ
                    var mainElement = window.parent.document.querySelector('section.main');
                    if (mainElement) {
                        mainElement.scrollTop = 0;
                    }
                
                    // 方法5: iframe内のスクロール
                    var iframeDoc = window.parent.document;
                    if (iframeDoc) {
                        iframeDoc.documentElement.scrollTop = 0;
                        iframeDoc.body.scrollTop = 0;
                    }
                }, 100);
            </script>
            """,
            unsafe_allow_html=True
        )
        st.session_state.scroll_to_top = False

    # デバッグ情報（開発環境のみ）
    if os.getenv('DEBUG', '').lower() == 'true':
        with st.sidebar:
            st.write("Debug Info")
            st.write(f"Session ID: {st.session_state.session_id}")
            st.write(f"User ID: {st.session_state.user_id}")
            st.write(f"Current Page: {st.session_state.page}")

            # テーブル存在確認
            tables = check_tables_exist()
            st.write("Tables:")
            for table, exists in tables.items():
                st.write(f"- {table}: {'✅' if exists else '❌'}")

    # ページルーティング
    if st.session_state.page == 'welcome':
        show_welcome_page()
    elif st.session_state.page == 'profile':
        show_profile_page()
    elif st.session_state.page == 'recommendation':
        show_recommendation_page()
    elif st.session_state.page == 'survey':
        show_survey_page()
    elif st.session_state.page == 'ab_experiment' and SANDBOX:
        from ab_experiment_ui import show_ab_experiment_page
        show_ab_experiment_page()
    elif st.session_state.page == 'hotels':
        show_hotels_page()    
    else:
        st.error("不明なページです")
        if st.button("最初に戻る"):
            st.session_state.page = 'welcome'
            st.rerun()


def main():
    import importlib
    import pathlib
    import sys

    for _mod_name in ("itinerary_map_adapter", "route_map_view", "live_demo_ui"):
        _mod = sys.modules.get(_mod_name)
        if _mod is not None and getattr(_mod, "__file__", None):
            _cur_mt = pathlib.Path(_mod.__file__).stat().st_mtime
            if getattr(_mod, "_fteh_loaded_mtime", None) != _cur_mt:
                _mod = importlib.reload(_mod)
                _mod._fteh_loaded_mtime = _cur_mt
    restore_page_session(st, "live_demo" if LIVE_DEMO else ("sandbox" if SANDBOX else OFFLINE_RESEARCH))
    try:
        _main_pages()
    finally:
        # Also runs on st.rerun(), including navigation and form submission.
        save_page_session(st, "live_demo" if LIVE_DEMO else ("sandbox" if SANDBOX else OFFLINE_RESEARCH))


if __name__ == "__main__":
    main()
