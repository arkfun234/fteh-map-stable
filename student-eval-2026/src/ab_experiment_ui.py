"""Blind comparison UI; only available through the local Sandbox route."""
import json
import sqlite3
from pathlib import Path
import streamlit as st

from ab_frozen_pair import load_replay_pair
from ab_local_store import LocalExperimentStore, ready, FIELDS
from web_ab_experiment import EVALUATION_ITEMS, CHOICES, FINAL_CHOICES
from hotel_card_matching import match_hotels
from closed_spots import closed_hotel_names, exclude_closed_hotels
from trip_constraints import is_day_trip


def matching_cards(text, travel_request):
    if is_day_trip(travel_request):
        return []
    hotels = json.loads(Path(__file__).with_name('hotels.json').read_text(encoding='utf-8'))
    hotels, _ = exclude_closed_hotels(hotels, closed_hotel_names())
    return match_hotels(text, hotels)[0]


def render_blind_plan(label, result, shared_input):
    with st.container(border=True):
        st.subheader(label)
        st.markdown(result['text'])
        for hotel in matching_cards(result['text'], shared_input['travel_request']):
            with st.container(border=True):
                st.markdown('**' + hotel['name'] + '**')
                st.caption(f"{hotel['city']} · {hotel['area']} · チェックイン {hotel['checkin']} / チェックアウト {hotel['checkout']}")
        # No invented image associations or outside image calls in this replay.


def _draft_changed(store, token, prefix):
    store.save_draft(token, {key: st.session_state.get(prefix + key) for key in FIELDS})


def show_ab_experiment_page():
    st.title('📝 2つのプランを比較してください')
    st.info('保存済みの同一条件による固定プランを使う操作確認です。新規生成や正式な受試者実験ではありません。回答はこのPCの独立した実験用DBに保存します。')
    try:
        store = LocalExperimentStore()
        token = st.query_params.get('ab_resume')
        record = store.restore(token) if token else None
        if not record:
            if token:
                st.warning('復元先が見つかりません。新しい操作確認は下のボタンから開始してください。')
            if st.button('固定プランの盲検比較を開始', key='ab_start'):
                pair = load_replay_pair()
                token, record = store.create(pair)
                st.query_params['ab_resume'] = token
                st.rerun()
            return
        st.caption('このページのURLで再開できます。URLは他の人に共有しないでください。')
        if record['evaluation']:
            st.success('評価は保存済みです。同じ比較への重複送信は行いません。')
            return
        if record['status'] != 'ready' or not ready(record['pair'].get('results', {})):
            st.error('2つのプランが正常に準備されていないため、評価できません。自動再生成は行いません。')
            return
        shared = record['pair']['shared']
        with st.expander('両プラン共通の固定旅行条件'):
            profile = shared['input']
            st.write(f"年代: {profile['age_group']} · 同行者: {profile['companions']} · 月: {profile['travel_month']}")
            st.write(profile['travel_request'])
        columns = st.columns(2)
        for column, label, key in zip(columns, ('プランA', 'プランB'), ('plan_a_mode', 'plan_b_mode')):
            with column:
                render_blind_plan(label, record['pair']['results'][record[key]], shared['input'])
        st.markdown('### 評価')
        st.info('2つのプランを読み比べ、より良いと思う方を選んでください。')
        prefix = 'ab_' + record['assignment_id'] + '_'
        choices = {}
        columns = st.columns(2)
        for index, (key, label) in enumerate(EVALUATION_ITEMS):
            widget_key = prefix + key
            options = list(CHOICES)
            if widget_key not in st.session_state:
                st.session_state[widget_key] = {'plan_a': options[0], 'plan_b': options[1], 'tie': options[2]}.get(record['draft'].get(key))
            with columns[index % 2]:
                choices[key] = st.radio(label, options, index=None, horizontal=True, key=widget_key,
                                        on_change=_draft_changed, args=(store, token, prefix))
        key = prefix + 'overall_choice'
        if key not in st.session_state:
            st.session_state[key] = dict(zip(('plan_a', 'plan_b', 'tie'), FINAL_CHOICES)).get(record['draft'].get('overall_choice'))
        choices['overall_choice'] = st.radio('総合選択', FINAL_CHOICES, index=None, horizontal=True, key=key,
                                             on_change=_draft_changed, args=(store, token, prefix))
        if st.button('評価を保存', type='primary', key='ab_submit'):
            if any(value is None for value in choices.values()):
                st.warning('すべての評価項目と総合選択に回答してください。')
            else:
                store.submit(token, choices)
                st.rerun()
    except (OSError, ValueError, KeyError, RuntimeError, sqlite3.Error) as exc:
        # Do not display modes, prompts, paths or stack traces to participants.
        st.error('ローカル実験データを確認・保存できませんでした。評価を停止しました。管理者に確認してください。')
        st.session_state['ab_error_type'] = type(exc).__name__
