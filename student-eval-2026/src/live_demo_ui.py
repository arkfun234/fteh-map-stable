"""Live recommendation screen: explicit paid consent, no historical fallback."""
import html
import json
from pathlib import Path
from urllib.parse import urlparse
import streamlit as st
from psychological_ui_state import build_generation_user_data
from live_demo_service import generate_once, request_key, DemoError
from hotel_card_matching import normalize_name, match_hotels
from closed_spots import closed_hotel_names, exclude_closed_hotels
from trip_constraints import is_day_trip


def image_html(url, caption):
    if urlparse(str(url)).scheme not in ('https', 'http'):
        return ''
    return (f'<figure><img src="{html.escape(url, quote=True)}" alt="{html.escape(caption, quote=True)}" '
            'style="width:100%;max-height:360px;object-fit:cover" loading="lazy" '
            'onerror="this.style.display=\'none\';this.nextElementSibling.textContent=\'画像を読み込めませんでした。旅行プランはそのまま利用できます。\'">'
            f'<figcaption>{html.escape(caption)}</figcaption></figure>')


def render_live_result(result, profile):
    st.success('今回の入力から新しい旅行プランを生成しました。')
    st.markdown(result['text'])
    body = normalize_name(result['text'])
    names = list(dict.fromkeys(n for n in result.get('grounding_spot_names', []) if n and normalize_name(n) in body))
    if names:
        st.subheader('📍 プラン内で紹介された観光スポット')
        for name in names:
            with st.container(border=True):
                st.markdown('**' + name + '**')
                st.caption('参照資料にある名称です。訪問順・推薦理由は上のプラン本文を確認してください。')
                for image in result.get('images', []):
                    title = image.get('name') or image.get('title', '')
                    if normalize_name(name) in normalize_name(title):
                        markup = image_html(image.get('url', ''), name)
                        if markup:
                            st.components.v1.html(markup, height=390, scrolling=False)
                            break
    hotels = json.loads(Path(__file__).with_name('hotels.json').read_text(encoding='utf-8'))
    hotels, _ = exclude_closed_hotels(hotels, closed_hotel_names())
    matched = [] if is_day_trip(profile['travel_request']) else match_hotels(result['text'], hotels)[0]
    if matched:
        st.subheader('🏨 おすすめ宿泊施設')
    for hotel in matched:
        with st.container(border=True):
            st.markdown('**' + hotel['name'] + '**')
            st.caption(f"{hotel['city']} · {hotel['area']} · チェックイン {hotel['checkin']} / チェックアウト {hotel['checkout']}")
            markup = image_html(hotel.get('imageUrl', ''), hotel['name'])
            if markup:
                st.components.v1.html(markup, height=390)
            if urlparse(hotel.get('homepage', '')).scheme in ('http', 'https'):
                st.link_button('公式サイト', hotel['homepage'])
    if st.toggle("旅行ルートマップを表示（地図タイルを読み込みます）", key="map_stable_live_map"):
        from route_map_view import render_route_map_section
        render_route_map_section(
            result["text"], source="live", travel_request=profile["travel_request"],
            matched_hotels=matched, grounding_spot_names=result.get("grounding_spot_names", []),
            live_images=result.get("images", []),
        )
    if not result.get('images') or result.get('demo_image_warning'):
        st.caption('一部の画像が取得できない場合も、上の旅行プランを利用できます。')
    with st.expander('今回の生成情報'):
        st.write('モデル: ' + str(result.get('model_version', '')))
        st.write('終了状態: ' + str(result.get('finish_reason', '')))
        st.write('使用量: ', result.get('usage', {}))
        st.write('BigQuery作業: ', result.get('demo_jobs', []))


def show_live_recommendation(user_id, profile):
    try:
        data = build_generation_user_data(user_id, profile, '', st.session_state)
    except ValueError:
        st.error('旅行条件と12問の回答を確認してください。')
        return
    key = request_key(st.session_state.research_session_token, data)
    previous = st.session_state.get('live_demo_result')
    if previous and previous['request_key'] == key:
        render_live_result(previous['result'], profile)
        return
    if st.session_state.generation_status in ('failed', 'interrupted', 'generating'):
        st.error(st.session_state.get('live_demo_error') or
                 '生成に失敗したか、処理中・状態不明です。重複課金防止のため自動再試行しません。')
        st.info('旅行条件は保持されています。ブラウザーの更新では再生成されません。')
        return
    st.info('本当に新しいプランを生成します。通常1件のBigQuery作業に資料検索・Embedding 2式・Gemini 1回を含みます。画像補足で最大1件追加します。数分かかる場合があります。')
    st.caption('各作業のスキャン上限は1 GBです。Gemini・Embedding料金はこの上限とは別です。正式DBへの登録・評価・ログ保存は行いません。')
    consent = st.checkbox('クラウド送信と費用発生を確認し、今回の入力で1回生成することに同意します', key='live_consent_' + key)
    if st.button('✨ 今回の条件で新しいプランを生成', disabled=not consent, key='live_generate_' + key, type='primary'):
        st.session_state.pop('live_demo_error', None)
        st.session_state.generation_status = 'generating'
        from psychological_session import save_page_session
        save_page_session(st, 'live_demo')
        with st.spinner('観光資料を検索し、Geminiが旅行プランを作成しています。再度クリックせずお待ちください。'):
            try:
                result = generate_once(data, key)
                st.session_state.live_demo_result = dict(request_key=key, result=result)
                st.session_state.generation_status = 'succeeded'
                st.session_state.recommendation_generated = True
            except DemoError as exc:
                st.session_state.generation_status = 'failed'
                st.session_state.live_demo_error = str(exc)
                st.error(st.session_state.live_demo_error)
            except Exception as exc:
                st.session_state.generation_status = 'failed'
                st.session_state.live_demo_error = (
                    '生成に失敗しました（' + type(exc).__name__ +
                    '）。認証・権限・通信状態を確認してください。自動再試行は行いません。')
                st.error(st.session_state.live_demo_error)
        if st.session_state.generation_status == 'succeeded':
            st.rerun()
