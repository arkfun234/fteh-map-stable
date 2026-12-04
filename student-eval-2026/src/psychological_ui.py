"""Shared Streamlit questionnaire for the live profile and offline preview."""
import streamlit as st
import html
from pathlib import Path
from travel_style_diagnosis import TRAVEL_STYLE_QUESTIONS, PSYCHOLOGICAL_DIMENSION_LABELS
from psychological_prompt_v11 import select_psychological_focus_v11
from psychological_context import prepare_psychological_prompt
from psychological_ui_state import (
    BASELINE, PSYCHOLOGICAL, MODES, init_research_state, complete_diagnosis,
    invalidate_diagnosis, reset_generation, build_generation_user_data,
)

AXIS_DESCRIPTIONS = {
    "planning": "行程や時間配分を事前に見通したい傾向",
    "relaxation": "滞在や休憩にゆとりを持ちたい傾向",
    "exploration_experience": "新しい発見や体験を楽しみたい傾向",
    "food_value": "地域の食や体験の価値を大切にしたい傾向",
    "nature": "自然や景観を楽しみたい傾向",
    "efficiency_touring": "移動の順序を整えて周遊したい傾向",
}


def _answer_changed(index):
    draft = list(st.session_state.travel_style_draft)
    draft[index] = st.session_state[f"psych_answer_{index}"]
    invalidate_diagnosis(st.session_state, draft)
    reset_generation(st.session_state)
    st.session_state.pop("offline_prompt_preview", None)


def _mode_changed():
    st.session_state.research_mode = st.session_state.research_mode_widget
    reset_generation(st.session_state)
    st.session_state.pop("offline_prompt_preview", None)


def render_research_controls():
    st.markdown(Path(__file__).with_name("psychological_ui.css").read_text(encoding="utf-8"), unsafe_allow_html=True)
    init_research_state(st.session_state)
    if "research_mode_widget" not in st.session_state:
        st.session_state.research_mode_widget = st.session_state.research_mode
    st.radio("テストモード", MODES, key="research_mode_widget", horizontal=True,
             on_change=_mode_changed)
    st.caption("普通FTEHは旅行条件のみ、Psychological V1.1は回答に基づく旅行傾向も利用します。")
    if st.session_state.research_mode == BASELINE:
        st.info("普通FTEH：心理指示は追加しません。")
        return True
    st.subheader("旅のスタイルを知る12問")
    st.caption("旅行の好みを整理する研究用の質問です。心理測定の有効性が確認された検査や、性格の確定診断ではありません。")
    draft = st.session_state.travel_style_draft
    tabs = st.tabs(["01 · 旅程のペース", "02 · 計画・移動・情報", "03 · 興味・体験・価値観"])
    for group, tab in enumerate(tabs):
        with tab:
            for row in range(2):
                columns = st.columns(2)
                for col in range(2):
                    i = group * 4 + row * 2 + col
                    question = TRAVEL_STYLE_QUESTIONS[i]
                    with columns[col].container(border=True):
                        st.markdown(f"<div class='diagnosis-question-number'>Q{i + 1:02}</div>", unsafe_allow_html=True)
                        key = f"psych_answer_{i}"
                        if key not in st.session_state:
                            st.session_state[key] = draft[i]
                        labels = [option["label"] for option in question["options"]]
                        st.radio(f"Q{i + 1}. {question['question']}", range(len(labels)),
                                 format_func=lambda value, labels=labels: labels[value],
                                 index=None, key=key, on_change=_answer_changed, args=(i,))
    answered = sum(value is not None for value in st.session_state.travel_style_draft)
    st.progress(answered / 12, text=f"回答済み {answered} / 12")
    if st.button("旅行スタイルを確認", key="complete_diagnosis"):
        try:
            complete_diagnosis(st.session_state, st.session_state.travel_style_draft)
        except ValueError:
            st.error("12問すべてに回答してください。")
    if st.session_state.diagnosis_status != "complete":
        st.info("診断未完了：12問に回答し、旅行スタイルを確認してください。")
        return False
    st.success("診断完了：旅行スタイルを確認しました。")
    focus, _ = select_psychological_focus_v11(st.session_state.psychological_profile)
    st.markdown("#### 6つの旅行傾向")
    columns = st.columns(2)
    for i, (axis, label) in enumerate(PSYCHOLOGICAL_DIMENSION_LABELS.items()):
        with columns[i % 2].container(border=True):
            emphasized = axis in focus
            badge = "<span class='psych-card-badge'>今回の重点</span>" if emphasized else ""
            style = "psych-card psych-card-strong" if emphasized else "psych-card"
            st.markdown(f"<div class='{style}'><div class='psych-card-label'>{html.escape(label)}{badge}</div>"
                        f"<div class='psych-card-level'>{html.escape(AXIS_DESCRIPTIONS[axis])}</div></div>", unsafe_allow_html=True)
            st.caption("今回の回答で相対的に重視" if emphasized else "明確な旅行希望に合わせて調整")
    if not focus:
        st.info("複数の傾向が近いため、一つに決めず今回の希望を優先します。")
    st.caption("数値や分類名ではなく旅行の希望として利用します。明確な希望・日数・交通条件が優先されます。")
    return True


def show_offline_research_page():
    st.title("FTEH Psychological V1.1 — オフライン確認")
    st.info("この画面は質問と心理指示の確認専用です。登録・旅行プランの生成・データベース保存は行いません。")
    ready = render_research_controls()
    st.text_area("旅行希望（任意・データベースには保存しません）", key="offline_travel_request", max_chars=200)
    if st.button("生成用の心理指示をオフライン確認", disabled=not ready, key="offline_preview"):
        profile = dict(age_group="", gender="", companions="", travel_month="",
                       travel_request=st.session_state.get("offline_travel_request", ""))
        data = build_generation_user_data("offline", profile, "", st.session_state)
        prompt = prepare_psychological_prompt(data)
        st.session_state.offline_prompt_preview = prompt.psychological_text
    if "offline_prompt_preview" in st.session_state:
        st.subheader("心理指示プレビュー（旅行プランではありません）")
        st.write(st.session_state.offline_prompt_preview or "普通FTEH：心理指示なし。")
    st.button("AIで旅行プランを生成（オフラインでは無効）", disabled=True)
