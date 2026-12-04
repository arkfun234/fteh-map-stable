"""Phase 2A pure state and real Streamlit AppTest flows. All services are fake."""
import json
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from streamlit.testing.v1 import AppTest
from psychological_ui_state import (
    BASELINE, PSYCHOLOGICAL, init_research_state, complete_diagnosis,
    invalidate_diagnosis, build_generation_user_data, is_successful_generation,
)
from psychological_context import prepare_psychological_prompt
from psychological_session import SessionRecovery, RECOVERY
from travel_style_diagnosis import TRAVEL_STYLE_QUESTIONS, calculate_psychological_profile

PROFILE = dict(age_group='30代', gender='女', companions='友人', prefecture='関東',
               travel_month='10月', travel_request='日帰りで自然と歴史を楽しみたいです。')


def page(offline=True):
    # Use the actual eval_main entry point, not a duplicate UI implementation.
    script = f"import sys, runpy\nsys.argv = ['eval_main.py'] + {['--offline'] if offline else []!r}\nrunpy.run_path({str(ROOT / 'src/eval_main.py')!r}, run_name='__main__')"
    return AppTest.from_string(script, default_timeout=15)


def finish_answers(app, value=0):
    for i in range(12):
        app.radio(key=f'psych_answer_{i}').set_value(value)
    app.run()
    app.button(key='complete_diagnosis').click().run()
    return app


def enter_profile(app):
    for widget, value in zip(app.selectbox, ('女', '30代', '関東', '友人', '10月')):
        widget.select(value)
    app.text_area[0].input(PROFILE['travel_request'])
    next(b for b in app.button if 'この内容でAIに聞く' in b.label).click().run()


class StateTests(unittest.TestCase):
    def test_all_43_options_complete_with_unchanged_ui_formula(self):
        for i, question in enumerate(TRAVEL_STYLE_QUESTIONS):
            for j in range(len(question['options'])):
                answers = [0] * 12
                answers[i] = j
                state = {}
                init_research_state(state)
                complete_diagnosis(state, answers)
                self.assertEqual(state['psychological_profile'], calculate_psychological_profile(answers))
                self.assertEqual(state['diagnosis_status'], 'complete')

    def test_empty_partial_and_invalid_answers_not_completed(self):
        for answers in (None, [], [None]*12, [True]*12, [4]*12, [0]*11):
            state = {}
            init_research_state(state)
            with self.assertRaises(ValueError):
                complete_diagnosis(state, answers)
            self.assertEqual(state['diagnosis_status'], 'incomplete')

    def test_baseline_adapter_preserves_original_fields_only(self):
        state = dict(research_mode=BASELINE, allow_unreviewed_legacy_cluster=True)
        data = build_generation_user_data('synthetic', PROFILE, 'fixture', state)
        self.assertEqual(data, dict(email_address='synthetic@example.com', age_group='30代',
            gender='女', companions='友人', preferred_travel_month='10月',
            travel_preferences=PROFILE['travel_request'], recommended_destinations='fixture'))
        self.assertFalse(prepare_psychological_prompt(data).enabled)

    def test_psych_uses_ui_answers_and_always_disables_cluster(self):
        state = dict(research_mode=PSYCHOLOGICAL, allow_unreviewed_legacy_cluster=True,
                     matched_cluster={'cluster_id': 'untrusted'})
        complete_diagnosis(state, [0]*12)
        state['psychological_profile'] = {'forged': 1}
        with patch('travel_cluster_matcher_legacy.match_travel_cluster', side_effect=AssertionError('cluster forbidden')):
            data = build_generation_user_data('synthetic', PROFILE, '', state)
            prompt = prepare_psychological_prompt(data)
        self.assertFalse(data['allow_unreviewed_legacy_cluster'])
        self.assertNotIn('psychological_profile', data)
        self.assertEqual(prompt.cluster_text, '')
        self.assertIn('計画性', prompt.psychological_text)
        self.assertIn('効率・周遊志向', prompt.psychological_text)

    def test_common_conditions_identical_between_modes(self):
        state = dict(research_mode=BASELINE)
        base = build_generation_user_data('synthetic', PROFILE, 'fixture', state)
        complete_diagnosis(state, [0]*12)
        state['research_mode'] = PSYCHOLOGICAL
        psych = build_generation_user_data('synthetic', PROFILE, 'fixture', state)
        self.assertEqual(base, {k: psych[k] for k in base})

    def test_ui_adapter_uses_shared_sql_model_grounding_and_hotel_parameters(self):
        import test_psych_v11_integration as integration
        state = dict(research_mode=BASELINE)
        base = build_generation_user_data('synthetic', PROFILE, '', state)
        with patch.object(integration, 'PROFILE', base):
            base_sql, base_params, _ = integration.capture()
        complete_diagnosis(state, [0]*12)
        state['research_mode'] = PSYCHOLOGICAL
        psych = build_generation_user_data('synthetic', PROFILE, '', state)
        with patch.object(integration, 'PROFILE', psych):
            psych_sql, psych_params, _ = integration.capture(enabled=True)
        prompt = prepare_psychological_prompt(psych)
        self.assertEqual(psych_sql.replace(prompt.sql_fragment(), ''), base_sql)
        self.assertEqual({k: v for k, v in psych_params.items()
                          if k not in ('psychological_profile', 'matched_cluster')}, base_params)
        self.assertEqual(psych_params['matched_cluster'], '')
        self.assertIn('grounding_text', psych_sql)
        self.assertIn('closed_spot_ids', psych_params)
        self.assertIn('hotels_data', psych_params)

    def test_incomplete_and_unknown_modes_fail_before_generation(self):
        for mode in (PSYCHOLOGICAL, 'bad-mode'):
            with self.assertRaises(ValueError):
                build_generation_user_data('synthetic', PROFILE, '', {'research_mode': mode})

    def test_response_failure_envelopes(self):
        for response in (None, {}, [], {'text': ''}, {'text': ' '}, {'text': 12},
                         {'text': 'x', 'error': 'failed'}, {'text': 'x', 'status': 'error'},
                         {'text': 'レコメンドの生成に失敗しました。'},
                         {'text': 'レコメンドの生成中にエラーが発生しました。'}):
            self.assertFalse(is_successful_generation(response))
        self.assertTrue(is_successful_generation({'text': 'fixture itinerary', 'images': []}))

    def test_refresh_store_isolated_expiring_bounded_and_copy_safe(self):
        now = [0]
        store = SessionRecovery(ttl=30, capacity=2, clock=lambda: now[0])
        first, second = store.create(), store.create()
        state = {'travel_style_draft': [0]*12, 'unlisted_secret': 'never store'}
        store.save(first, state)
        state['travel_style_draft'][0] = 1
        self.assertEqual(store.restore(first)['travel_style_draft'][0], 0)
        self.assertNotIn('unlisted_secret', store.restore(first))
        self.assertEqual(store.restore(second), {})
        self.assertIsNone(store.restore('unknown'))
        third = store.create()
        self.assertLessEqual(len(store.records), 2)
        now[0] = 31
        self.assertIsNone(store.restore(third))

    def test_refresh_during_generation_requires_explicit_retry(self):
        store = SessionRecovery()
        token = store.create()
        store.save(token, dict(generation_status='generating', travel_style_answers=[0]*12))
        recovered = store.restore(token)
        self.assertEqual(recovered['generation_status'], 'interrupted')
        self.assertEqual(recovered['travel_style_answers'], [0]*12)


class PageTests(unittest.TestCase):
    def setUp(self):
        RECOVERY[True].records.clear()
        RECOVERY[False].records.clear()
        self.db = types.ModuleType('evaluation_db')
        for name, result in dict(generate_user_id='synthetic-user', save_user_profile=(True, ''),
            save_recommendation_log=True, find_similar_users_and_top_spots=[], save_user_top_spots=True,
            log_user_action=None, get_user_count=0, check_tables_exist={}).items():
            setattr(self.db, name, Mock(return_value=result))
        self.generator = Mock(return_value={'text': 'オフライン合成テストの旅行プラン。', 'images': []})
        self.integrated = types.ModuleType('registered_user_recommender_integrated_improved')
        self.integrated.generate_personalized_recommendations = self.generator
        carousel = types.ModuleType('integrated_vertical_carousel')
        carousel.create_integrated_carousel_html = Mock(side_effect=AssertionError('no image fixture'))
        self.modules = patch.dict(sys.modules, {'evaluation_db': self.db,
            'integrated_vertical_carousel': carousel,
            'registered_user_recommender_integrated_improved': self.integrated})
        self.modules.start()
        self.dotenv = patch('dotenv.load_dotenv')
        self.dotenv.start()

    def tearDown(self):
        self.dotenv.stop()
        self.modules.stop()

    def assert_no_exception(self, app):
        self.assertEqual(list(app.exception), [])

    def psych_page(self, offline=True):
        app = page(offline)
        if not offline:
            app.query_params['page'] = 'profile'
        app.run()
        app.radio(key='research_mode_widget').set_value(PSYCHOLOGICAL).run()
        return app

    def test_offline_default_never_calls_registration_or_generator(self):
        app = page().run()
        app.button(key='offline_preview').click().run()
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['offline_prompt_preview'], '')
        self.generator.assert_not_called()
        self.db.generate_user_id.assert_not_called()
        self.assertTrue(next(b for b in app.button if 'AIで旅行' in b.label).disabled)

    def test_offline_entry_works_with_cloud_modules_unimportable(self):
        with patch.dict(sys.modules, {name: None for name in (
            'evaluation_db', 'registered_user_recommender_integrated_improved',
            'registered_user_recommender', 'integrated_vertical_carousel')}):
            app = finish_answers(self.psych_page())
            app.button(key='offline_preview').click().run()
            self.assert_no_exception(app)

    def test_every_option_can_be_selected_in_real_widgets(self):
        app = self.psych_page()
        for i, question in enumerate(TRAVEL_STYLE_QUESTIONS):
            for j in range(len(question['options'])):
                app.radio(key=f'psych_answer_{i}').set_value(j).run()
                self.assertEqual(app.session_state['travel_style_draft'][i], j)
                self.assert_no_exception(app)

    def test_questionnaire_labels_options_and_no_default_answers(self):
        app = self.psych_page()
        self.assertEqual(len(app.radio), 13)
        for i, question in enumerate(TRAVEL_STYLE_QUESTIONS):
            widget = app.radio(key=f'psych_answer_{i}')
            self.assertIsNone(widget.value)
            self.assertEqual(widget.options, [o['label'] for o in question['options']])
            self.assertIn(question['question'], widget.label)
        app.button(key='complete_diagnosis').click().run()
        self.assertTrue(app.error)
        self.assertEqual(app.session_state['diagnosis_status'], 'incomplete')

    def test_complete_six_axes_without_internal_scores_and_prompt_preview(self):
        app = finish_answers(self.psych_page())
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['diagnosis_status'], 'complete')
        self.assertEqual(app.session_state['psychological_profile'], calculate_psychological_profile([0]*12))
        visible = '\n'.join(str(e.value) for elements in (app.markdown, app.caption, app.info, app.success) for e in elements)
        self.assertNotIn('0.617', visible)
        self.assertNotIn('cluster_10', visible)
        self.assertIn('心理測定の有効性が確認された検査', visible)
        app.button(key='offline_preview').click().run()
        self.assertIn('計画性', app.session_state['offline_prompt_preview'])
        self.assertNotIn('20分類', app.session_state['offline_prompt_preview'])

    def test_answer_edit_invalidates_completed_diagnosis_and_preview(self):
        app = finish_answers(self.psych_page())
        app.button(key='offline_preview').click().run()
        app.radio(key='psych_answer_0').set_value(1).run()
        self.assertEqual(app.session_state['diagnosis_status'], 'incomplete')
        self.assertIsNone(app.session_state['psychological_profile'])
        self.assertNotIn('offline_prompt_preview', app.session_state)
        self.assertTrue(app.button(key='offline_preview').disabled)

    def test_mode_switch_and_rerun_preserve_answers(self):
        app = finish_answers(self.psych_page())
        app.radio(key='research_mode_widget').set_value(BASELINE).run()
        app.run()
        app.radio(key='research_mode_widget').set_value(PSYCHOLOGICAL).run()
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['travel_style_answers'], [0]*12)
        self.assertTrue(all(app.radio(key=f'psych_answer_{i}').value == 0 for i in range(12)))

    def test_new_streamlit_session_restores_after_refresh(self):
        app = finish_answers(self.psych_page())
        token = app.query_params['research_session'][0]
        refreshed = page()
        refreshed.query_params['research_session'] = token
        refreshed.run()
        self.assert_no_exception(refreshed)
        self.assertEqual(refreshed.session_state['diagnosis_status'], 'complete')
        self.assertEqual(refreshed.session_state['travel_style_answers'], [0]*12)
        self.assertNotIn('0,0,0', token)

    def test_expired_recovery_shows_notice_and_starts_empty(self):
        app = page()
        app.query_params['research_session'] = 'expired-synthetic-token'
        app.run()
        self.assertTrue(app.warning)
        self.assertEqual(app.session_state['diagnosis_status'], 'incomplete')
        self.assertNotEqual(app.query_params['research_session'][0], 'expired-synthetic-token')

    def test_live_incomplete_psych_blocks_registration(self):
        app = self.psych_page(False)
        enter_profile(app)
        self.assert_no_exception(app)
        self.db.save_user_profile.assert_not_called()
        self.generator.assert_not_called()

    def test_live_baseline_registration_and_success_keep_original_payload(self):
        app = page(False)
        app.query_params['page'] = 'profile'
        app.run()
        enter_profile(app)
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['generation_status'], 'succeeded')
        data = self.generator.call_args.args[0]
        self.assertNotIn('use_psychological_cluster', data)
        self.db.save_user_profile.assert_called_once()
        self.db.save_recommendation_log.assert_called_once()
        app.run()
        self.generator.assert_called_once()

    def test_live_psych_registration_passes_answers_not_unreviewed_cluster(self):
        app = finish_answers(self.psych_page(False))
        enter_profile(app)
        self.assert_no_exception(app)
        data = self.generator.call_args.args[0]
        self.assertEqual(data['travel_style_answers'], [0]*12)
        self.assertTrue(data['use_psychological_cluster'])
        self.assertFalse(data['allow_unreviewed_legacy_cluster'])
        self.assertNotIn('psychological_profile', data)
        stored = self.db.save_user_profile.call_args.args[0]
        self.assertNotIn('travel_style_answers', stored)

    def test_generation_failure_does_not_auto_retry_on_rerun(self):
        self.generator.return_value = {'text': 'レコメンドの生成に失敗しました。', 'images': []}
        app = finish_answers(self.psych_page(False))
        enter_profile(app)
        self.assertEqual(app.session_state['generation_status'], 'failed')
        self.db.save_recommendation_log.assert_not_called()
        # Streamlit 1.40 AppTest retains stale radio nodes after a form's rerun
        # into a shorter page. Start a new browser session via the real recovery
        # token, then exercise normal reruns and the retry button on that page.
        token = app.query_params['research_session'][0]
        app = page(False)
        app.query_params['research_session'] = token
        app.run()
        app.run()
        self.generator.assert_called_once()
        self.generator.return_value = {'text': '成功した合成テストです。', 'images': []}
        app.button(key='retry_failed_generation').click().run()
        self.assertEqual(app.session_state['generation_status'], 'succeeded')
        self.assertEqual(self.generator.call_count, 2)
        self.assertEqual(app.session_state['travel_style_answers'], [0]*12)

    def test_exception_and_empty_response_show_failure(self):
        app = page(False)
        app.query_params['page'] = 'profile'
        app.run()
        self.generator.side_effect = RuntimeError('synthetic failure')
        enter_profile(app)
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['generation_status'], 'failed')
        self.generator.side_effect = None
        self.generator.return_value = None
        app.button(key='retry_failed_generation').click().run()
        self.assertEqual(app.session_state['generation_status'], 'failed')

    def test_successful_refresh_does_not_regenerate_or_register(self):
        app = page(False)
        app.query_params['page'] = 'profile'
        app.run()
        enter_profile(app)
        refreshed = page(False)
        refreshed.query_params['research_session'] = app.query_params['research_session'][0]
        refreshed.run()
        self.assert_no_exception(refreshed)
        self.assertEqual(refreshed.session_state['generation_status'], 'succeeded')
        self.generator.assert_called_once()
        self.db.save_user_profile.assert_called_once()

    def test_missing_profile_route_is_recoverable(self):
        app = page(False)
        app.query_params['page'] = 'recommendation'
        app.run()
        self.assert_no_exception(app)
        self.assertTrue(app.warning)
        self.generator.assert_not_called()

    def test_missing_common_generator_never_falls_back_in_either_mode(self):
        self.integrated.generate_personalized_recommendations = None
        for mode in (BASELINE, PSYCHOLOGICAL):
            app = page(False)
            app.query_params['page'] = 'profile'
            app.run()
            if mode == PSYCHOLOGICAL:
                app.radio(key='research_mode_widget').set_value(mode).run()
                finish_answers(app)
            enter_profile(app)
            self.assert_no_exception(app)
            self.assertEqual(app.session_state['generation_status'], 'failed')
        self.generator.assert_not_called()
        self.db.save_recommendation_log.assert_not_called()

    def test_partial_draft_recovers_without_becoming_complete(self):
        app = self.psych_page()
        app.radio(key='psych_answer_0').set_value(2).run()
        refreshed = page()
        refreshed.query_params['research_session'] = app.query_params['research_session'][0]
        refreshed.run()
        self.assertEqual(refreshed.radio(key='psych_answer_0').value, 2)
        self.assertIsNone(refreshed.radio(key='psych_answer_1').value)
        self.assertEqual(refreshed.session_state['diagnosis_status'], 'incomplete')

    def test_interrupted_generation_refresh_never_calls_generator(self):
        token = RECOVERY[False].create()
        RECOVERY[False].save(token, dict(page='recommendation', user_id='synthetic',
            user_profile=PROFILE, generation_status='generating', recommendation_generated=False))
        app = page(False)
        app.query_params['research_session'] = token
        app.run()
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['generation_status'], 'interrupted')
        self.generator.assert_not_called()
        self.assertTrue(app.button(key='retry_failed_generation'))

    def test_generation_state_and_original_lodging_display(self):
        import streamlit as st
        hotel = json.loads((ROOT / 'src/hotels.json').read_text(encoding='utf-8'))[0]
        def generated(data):
            self.assertEqual(st.session_state.generation_status, 'generating')
            return {'text': '## 宿泊施設の提案\n### ' + hotel['name'] + '\n合成テストです。',
                    'images': [], 'grounding_spot_names': [hotel['name']]}
        self.generator.side_effect = generated
        app = page(False)
        app.query_params['page'] = 'profile'
        app.run()
        enter_profile(app)
        self.assert_no_exception(app)
        self.assertEqual(app.session_state['generation_status'], 'succeeded')
        self.assertTrue(any('おすすめ宿泊施設' in str(e.value) for e in app.markdown))
        self.assertFalse(any('生成中：' in str(e.value) for e in app.info))


if __name__ == '__main__':
    unittest.main()
