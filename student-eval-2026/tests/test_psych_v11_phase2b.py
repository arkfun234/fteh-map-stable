"""Real FastAPI/ASGI routes and core with fake database and model services.

Run through scripts/run_psych_v11_offline.py: no network or real BigQuery clients.
"""
from contextlib import ExitStack, redirect_stdout
import io
import json
import logging
import socket
from pathlib import Path
import sys
import types
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from fastapi.testclient import TestClient
from google.cloud import bigquery
from psychological_context import prepare_psychological_prompt
from psychological_api import psychological_generation_fields
from travel_style_diagnosis import TRAVEL_STYLE_QUESTIONS

# Avoid import-time production clients in the existing teacher modules.
db = types.ModuleType('evaluation_db')
for name in ('generate_user_id', 'save_user_profile', 'save_recommendation_log',
             'find_similar_users_and_top_spots', 'save_user_top_spots'):
    setattr(db, name, Mock())
with patch.dict(sys.modules, {'evaluation_db': db}), patch('dotenv.load_dotenv'), \
     patch.object(bigquery, 'Client', Mock()):
    import recommend_core as core
    import api_main as api
    import registered_user_recommender_integrated_improved as integrated
import registered_user_recommender as base
import hotel_card_matching

REQUEST = dict(gender='女', age_group='30代', prefecture='関東', companions='友人',
               travel_request='日帰りで自然と歴史を楽しみたいです。')
TOP = [{'rank': 1, 'spot_name': '東尋坊', 'visit_count': 3}]
SUCCESS = {'text': '合成テスト：「東尋坊」を訪問する計画です。', 'images': []}
PUBLIC_KEYS = {'user_id', 'recommendation_text', 'recommended_spots', 'top_spots',
               'images', 'response_time_ms'}


class FakeRow(dict):
    def __getattr__(self, name):
        return self[name]


class ApiTests(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        old_logging = logging.root.manager.disable
        logging.disable(logging.CRITICAL)
        self.addCleanup(logging.disable, old_logging)
        self.services = {}
        for name, result in dict(generate_user_id='S999', save_user_profile=(True, ''),
             save_recommendation_log=True, find_similar_users_and_top_spots=TOP,
             save_user_top_spots=True).items():
            self.services[name] = self.stack.enter_context(patch.object(core, name, return_value=result))
        self.generate = self.stack.enter_context(patch.object(core, 'generate_personalized_recommendations',
                                                             return_value=dict(SUCCESS)))
        self.client = self.stack.enter_context(TestClient(api.app, raise_server_exceptions=False))

    def post(self, **values):
        return self.client.post('/recommend', json=dict(REQUEST, **values))

    def assert_no_service_calls(self):
        for service in self.services.values():
            service.assert_not_called()
        self.generate.assert_not_called()

    def test_health_unchanged_and_no_services(self):
        response = self.client.get('/health')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {'status': 'ok'})
        self.assert_no_service_calls()

    def test_offline_guards_still_deny_network_dns_and_real_bigquery(self):
        with self.assertRaises(AssertionError):
            socket.getaddrinfo('example.invalid', 443)
        with socket.socket() as connection:
            with self.assertRaises(AssertionError):
                connection.connect(('127.0.0.1', 9))
        with self.assertRaises(AssertionError):
            bigquery.Client(project='offline-synthetic')

    def test_original_request_defaults_and_success_schema(self):
        response = self.post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), PUBLIC_KEYS)
        self.assertEqual(response.json()['top_spots'], TOP)
        self.assertEqual(response.json()['recommended_spots'], ['東尋坊'])
        data = self.generate.call_args.args[0]
        self.assertEqual(data, dict(email_address='S999@example.com', age_group='30代', gender='女',
            companions='友人', preferred_travel_month='未定', travel_preferences=REQUEST['travel_request'],
            recommended_destinations='東尋坊 (3回)'))
        self.services['save_user_profile'].assert_called_once()

    def test_explicit_baseline_ignores_supplied_valid_answers(self):
        with patch('psychological_context.build_psychological_prompt_v11', side_effect=AssertionError('forbidden')):
            response = self.post(mode='baseline', travel_style_answers=[0]*12, persist=False)
        self.assertEqual(response.status_code, 200)
        data = self.generate.call_args.args[0]
        self.assertNotIn('travel_style_answers', data)
        self.assertNotIn('use_psychological_cluster', data)

    def test_psychological_answers_are_validated_and_server_derives_instructions(self):
        with patch('travel_cluster_matcher_legacy.match_travel_cluster', side_effect=AssertionError('forbidden')):
            response = self.post(mode='psychological_v11', travel_style_answers=[0]*12)
            data = self.generate.call_args.args[0]
            prompt = prepare_psychological_prompt(data)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(data['travel_style_answers'], [0]*12)
        self.assertFalse(data['allow_unreviewed_legacy_cluster'])
        self.assertEqual(prompt.cluster_text, '')
        self.assertIn('計画性', prompt.psychological_text)
        self.assertIn('効率・周遊志向', prompt.psychological_text)

    def test_all_43_legal_question_options_accepted_over_http(self):
        for i, question in enumerate(TRAVEL_STYLE_QUESTIONS):
            for j in range(len(question['options'])):
                answers = [0]*12
                answers[i] = j
                response = self.post(mode='psychological_v11', travel_style_answers=answers, persist=False)
                self.assertEqual(response.status_code, 200, (i, j, response.text))
                self.assertEqual(self.generate.call_args.args[0]['travel_style_answers'], answers)

    def test_missing_or_null_answers_rejected_before_services(self):
        for fields in ({}, {'travel_style_answers': None}):
            response = self.post(mode='psychological_v11', **fields)
            self.assertEqual(response.status_code, 422)
            self.assertIsInstance(response.json()['detail'], list)
        self.assert_no_service_calls()

    def test_invalid_length_type_bool_and_range_rejected(self):
        for answers in ([], [0]*11, [0]*13, [None]*12, [True]*12, ['0']*12, [0.0]*12,
                        [-1]*12, [4]*12, '000000000000', {'q1': 0}):
            response = self.post(mode='psychological_v11', travel_style_answers=answers)
            self.assertEqual(response.status_code, 422, answers)
        for i, question in enumerate(TRAVEL_STYLE_QUESTIONS):
            answers = [0]*12
            answers[i] = len(question['options'])
            self.assertEqual(self.post(mode='psychological_v11', travel_style_answers=answers).status_code, 422)
        self.assert_no_service_calls()

    def test_unknown_null_or_wrong_type_mode_rejected(self):
        for mode in ('v2', '', None, True, 1, []):
            self.assertEqual(self.post(mode=mode).status_code, 422)
        self.assert_no_service_calls()

    def test_baseline_does_not_require_answers_but_rejects_invalid_supplied_list(self):
        self.assertEqual(self.post(travel_style_answers=[0]).status_code, 422)
        self.assert_no_service_calls()

    def test_existing_profile_validation_and_blank_request(self):
        for values in ({'gender': 'bad'}, {'travel_month': '13月'}, {'travel_request': ''},
                       {'travel_request': '   '}, {'travel_request': 'x'*201}):
            self.assertEqual(self.post(**values).status_code, 422)
        missing = dict(REQUEST)
        del missing['gender']
        self.assertEqual(self.client.post('/recommend', json=missing).status_code, 422)
        self.assert_no_service_calls()

    def test_client_scores_cluster_and_raw_prompt_never_forwarded(self):
        for mode in ('baseline', 'psychological_v11'):
            response = self.post(mode=mode, travel_style_answers=[0]*12,
                psychological_profile={'nature': 1.0}, matched_cluster={'cluster_id': 'cluster_19'},
                allow_unreviewed_legacy_cluster=True, use_psychological_cluster=True,
                psychological_prompt='CLIENT_PROMPT_SENTINEL', model='untrusted_model')
            self.assertEqual(response.status_code, 200)
            data = self.generate.call_args.args[0]
            for key in ('psychological_profile', 'matched_cluster', 'psychological_prompt', 'model'):
                self.assertNotIn(key, data)
            self.assertNotIn('CLIENT_PROMPT_SENTINEL', str(data))
            self.assertFalse(data.get('allow_unreviewed_legacy_cluster', False))

    def test_persist_false_keeps_reads_but_suppresses_existing_writes(self):
        response = self.post(persist=False, mode='psychological_v11', travel_style_answers=[0]*12)
        self.assertEqual(response.status_code, 200)
        self.services['generate_user_id'].assert_called_once()
        self.services['find_similar_users_and_top_spots'].assert_called_once()
        for name in ('save_user_profile', 'save_user_top_spots', 'save_recommendation_log'):
            self.services[name].assert_not_called()

    def test_persist_true_keeps_tables_arguments_and_source(self):
        self.post(mode='psychological_v11', travel_style_answers=[0]*12)
        stored = self.services['save_user_profile'].call_args.args[0]
        self.assertEqual(set(stored), {'user_id', 'gender', 'age_group', 'prefecture',
                                     'companions', 'travel_month', 'travel_request'})
        self.assertEqual(self.services['save_user_profile'].call_args.kwargs, {'source': 'api'})
        self.services['save_user_top_spots'].assert_called_once_with('S999', TOP)
        self.assertEqual(self.services['save_recommendation_log'].call_args.kwargs, {'source': 'api'})

    def test_success_filters_internal_metadata_and_preserves_image_fields(self):
        self.generate.return_value = dict(SUCCESS, psychological_profile={'nature': .9},
            psychological_metadata={'cluster_id': 'cluster_19'}, prompt='SERVER_PROMPT_SENTINEL',
            images=[{'url': 'https://example.invalid/image.jpg', 'title': 'fixture', 'internal': 'hidden'}])
        response = self.post(mode='psychological_v11', travel_style_answers=[0]*12)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(set(response.json()), PUBLIC_KEYS)
        self.assertEqual(set(response.json()['images'][0]), {'url', 'title', 'name'})
        self.assertNotIn('cluster_19', response.text)
        self.assertNotIn('SERVER_PROMPT_SENTINEL', response.text)

    def test_known_failures_empty_and_error_status_are_not_success(self):
        for result in (None, {}, [], {'text': ''}, {'text': '   '}, {'text': 3},
                       {'text': 'レコメンドの生成に失敗しました。'},
                       {'text': 'レコメンドの生成中にエラーが発生しました。'},
                       {'text': 'something', 'status': 'error'}, {'text': 'something', 'error': 'bad'}):
            self.generate.return_value = result
            response = self.post()
            self.assertEqual(response.status_code, 502, result)
            self.assertEqual(set(response.json()), {'detail'})
        self.services['save_recommendation_log'].assert_not_called()

    def test_profile_save_failure_is_generic_502(self):
        self.services['save_user_profile'].return_value = (False, 'SECRET_SQL_STACKTRACE')
        response = self.post()
        self.assertEqual(response.status_code, 502)
        self.assertNotIn('SECRET_SQL_STACKTRACE', response.text)
        self.generate.assert_not_called()

    def test_unexpected_exception_is_generic_500(self):
        self.generate.side_effect = RuntimeError('SECRET_PROMPT_AND_CREDENTIAL_PATH')
        response = self.post()
        self.assertEqual(response.status_code, 500)
        self.assertEqual(response.json(), {'detail': '内部エラーが発生しました。'})
        self.services['save_recommendation_log'].assert_not_called()

    def test_response_schema_errors_are_generic_500(self):
        self.generate.return_value = dict(SUCCESS, images=[{'wrong': 'SECRET_VALIDATION_DETAIL'}])
        response = self.post(persist=False)
        self.assertEqual(response.status_code, 500)
        self.assertNotIn('SECRET_VALIDATION_DETAIL', response.text)

    def test_openapi_keeps_original_fields_and_documents_optional_mode(self):
        schema = self.client.get('/openapi.json').json()['components']['schemas']
        request = schema['RecommendRequest']
        self.assertEqual(set(request['required']), {'gender', 'age_group', 'prefecture', 'companions', 'travel_request'})
        self.assertEqual(request['properties']['mode']['default'], 'baseline')
        self.assertEqual(request['properties']['mode']['enum'], ['baseline', 'psychological_v11'])
        self.assertEqual(set(schema['RecommendResponse']['properties']), PUBLIC_KEYS)
        self.assertNotIn('psychological_profile', request['properties'])

    def test_direct_core_original_signature_and_validation_before_database(self):
        result = core.generate_recommendation(REQUEST, False, 'test')
        self.assertEqual(result['user_id'], 'S999')
        for service in self.services.values():
            service.reset_mock()
        self.generate.reset_mock()
        for kwargs in ({'mode': 'invalid'}, {'mode': 'psychological_v11'},
                       {'mode': 'psychological_v11', 'travel_style_answers': [True]*12}):
            with self.assertRaises(ValueError):
                core.generate_recommendation(REQUEST, **kwargs)
        self.assert_no_service_calls()

    def test_baseline_helper_does_not_compute_scores_or_prompt(self):
        with patch('psychological_context.calculate_psychological_profile', side_effect=AssertionError('forbidden')), \
             patch('psychological_context.build_psychological_prompt_v11', side_effect=AssertionError('forbidden')):
            self.assertEqual(psychological_generation_fields(), {})
            self.assertEqual(self.post().status_code, 200)

    def test_http_to_real_generator_shared_sql_configuration_and_output_guards(self):
        calls = []
        class FakeClient:
            def __init__(self, *args, **kwargs):
                pass
            def query(self, query, job_config=None, **kwargs):
                params = {p.name: p.values if hasattr(p, 'values') else p.value
                          for p in (job_config.query_parameters if job_config else [])}
                calls.append((query, params))
                rows = []
                if 'ML.GENERATE_TEXT' in query:
                    rows = [FakeRow(formatted_json=json.dumps({'answer': {'text': '合成テストの旅行プラン。'},
                                                               'reference': ''}))]
                return types.SimpleNamespace(result=lambda: rows)
        with patch.object(core, 'generate_personalized_recommendations', integrated.generate_personalized_recommendations), \
             patch.object(bigquery, 'Client', FakeClient), patch.object(integrated, 'client', FakeClient()), \
             patch.object(base.random, 'shuffle', lambda values: None), \
             patch.object(base.os, 'getenv', lambda name, default=None: default), \
             patch.object(base, 'st', types.SimpleNamespace(error=lambda *a, **k: None)), \
             patch('travel_cluster_matcher_legacy.match_travel_cluster', side_effect=AssertionError('forbidden')), \
             patch.object(hotel_card_matching, 'remove_fabricated_quotes', wraps=hotel_card_matching.remove_fabricated_quotes) as quotes, \
             patch.object(hotel_card_matching, 'remove_unlisted_lodging_blocks', wraps=hotel_card_matching.remove_unlisted_lodging_blocks) as lodging, \
             redirect_stdout(io.StringIO()):
            with patch.object(base, '_last_gemini_call', 0), \
                 patch('psychological_context.build_psychological_prompt_v11', side_effect=AssertionError('baseline prompt forbidden')):
                baseline = self.post(persist=False)
            with patch.object(base, '_last_gemini_call', 0):
                psychological = self.post(persist=False, mode='psychological_v11', travel_style_answers=[0]*12)
        self.assertEqual(baseline.status_code, 200, baseline.text)
        self.assertEqual(psychological.status_code, 200, psychological.text)
        generated = [(q, p) for q, p in calls if 'ML.GENERATE_TEXT' in q]
        self.assertEqual(len(generated), 2)
        (base_sql, base_params), (psych_sql, psych_params) = generated
        prompt = prepare_psychological_prompt(psychological_generation_fields('psychological_v11', [0]*12))
        self.assertEqual(psych_sql.replace(prompt.sql_fragment(), ''), base_sql)
        self.assertEqual({k: v for k, v in psych_params.items() if k not in ('psychological_profile', 'matched_cluster')}, base_params)
        self.assertNotIn('@psychological_profile', base_sql)
        self.assertEqual(psych_params['matched_cluster'], '')
        self.assertIn('計画性', psych_params['psychological_profile'])
        self.assertIn('grounding_text', psych_sql)
        self.assertIn('gemini_model_3_8_flash', psych_sql)
        self.assertEqual(len(base_params['closed_spot_ids']), 3)
        self.assertTrue(base_params['hotels_data'])
        self.assertEqual(quotes.call_count, 2)
        self.assertEqual(lodging.call_count, 2)
        self.assertEqual(set(psychological.json()), PUBLIC_KEYS)


if __name__ == '__main__':
    unittest.main()
