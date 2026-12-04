"""Explicit local-only ports for the full page. Never imports production services.

No profile/log writes, cloud clients, credential loading or network calls.
Historical plans are read-only examples, never responses to new user inputs.
"""
from pathlib import Path
from uuid import uuid4
import base64
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]
REPLAYS = {
    "日帰り · Baseline A′（固定サンプル）": "_temp/psych_v11_phase3d/Aprime_final.md",
    "日帰り · Psychological B（固定サンプル）": "_temp/psych_v11_phase3f/B_final.md",
    "1泊2日 · C（固定サンプル）": "_temp/psych_v11_phase3g/C_final.md",
}


def generate_user_id():
    return "sandbox-" + uuid4().hex[:8]


def save_user_profile(*args, **kwargs):
    return True, None  # The page retains its own session profile, never a DB record.


def discard(*args, **kwargs):
    return None


save_recommendation_log = save_user_top_spots = log_user_action = discard


def find_similar_users_and_top_spots(*args, **kwargs):
    return []


def get_user_count():
    return 0


def check_tables_exist():
    return {}


def generate_personalized_recommendations(*args, **kwargs):
    raise RuntimeError("Sandbox forbids generation. Select a saved example explicitly.")


def render_replay_controls():
    st.info("入力した条件は確認用です。以下は過去の固定テスト結果であり、今回の回答から生成されたプランではありません。")
    choice = st.selectbox("表示する保存済みプラン", list(REPLAYS), key="sandbox_replay_choice")
    if st.button("保存済みプランを表示", key="sandbox_load"):
        path = ROOT / REPLAYS[choice]
        if not path.is_file():
            st.error("保存済みサンプルがありません。新しい生成は行いません。")
            return False
        st.session_state.update(recommendation_text=path.read_text(encoding="utf-8"),
                                recommendation_generated=True, generation_status="succeeded",
                                image_groups={}, grounding_spot_names=[], sandbox_loaded_label=choice)
    if st.session_state.get("recommendation_generated"):
        st.caption("表示中: " + st.session_state.get("sandbox_loaded_label", "保存済み固定サンプル"))
        return True
    st.button("新しいAIプランを生成（Sandboxでは無効）", disabled=True)
    return False


def render_gallery_preview():
    from carousel_view import render_carousel_html
    st.markdown("### 📸 観光スポットギャラリー")
    st.caption("正式ページと共通の輪播レイアウト。オフラインのため写真は読み込まず、配置確認用のプレースホルダーを表示します。")
    svg = '<svg xmlns="http://www.w3.org/2000/svg" width="800" height="450"><rect width="800" height="450" fill="#e8eef9"/><text x="400" y="225" text-anchor="middle" font-size="32" fill="#667eea">OFFLINE IMAGE PREVIEW</text></svg>'
    url = "data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode()
    groups = {"写真配置サンプル（実際の推薦とは無関係）": [dict(url=url, caption=f"配置確認 {i+1}") for i in range(3)]}
    st.components.v1.html(render_carousel_html(groups), height=600, scrolling=True)
