"""Offline preparation contracts. No ADC refresh, cloud metadata or inference."""
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
import phase3a_local_preflight as local
import phase3a_prepare as prep


class PreparationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bundle = prep.prepare_bundle()

    def test_fixed_synthetic_cases_and_shared_user_conditions(self):
        a, b, c = prep.load_cases()['cases']
        self.assertEqual(a['profile'], b['profile'])
        self.assertIn('日帰り', a['profile']['travel_request'])
        self.assertIn('一泊二日', c['profile']['travel_request'])
        self.assertEqual(b['travel_style_answers'], [0]*12)
        self.assertNotIn('use_psychological_cluster', prep.user_data(a))
        self.assertFalse(prep.user_data(b)['allow_unreviewed_legacy_cluster'])

    def test_no_db_or_cloud_import_and_submission_in_preparation(self):
        self.assertNotIn('evaluation_db', sys.modules)
        self.assertNotIn('api_main', sys.modules)
        self.assertNotIn('recommend_core', sys.modules)
        self.assertFalse(self.bundle['manifest']['has_cloud_executor'])
        self.assertEqual(self.bundle['manifest']['cloud_calls_executed'], 0)
        self.assertFalse(self.bundle['manifest']['participant_writes'])

    def test_sql_base_and_config_exactly_equal_except_psych_extension(self):
        a, b = (self.bundle['captures'][k] for k in ('A', 'B'))
        fragment = prep.prepare_psychological_prompt(prep.user_data(prep.load_cases()['cases'][1])).sql_fragment()
        self.assertEqual(b['sql'].replace(fragment, ''), a['sql'])
        self.assertEqual(a['model_config'], b['model_config'])
        self.assertEqual(a['model_params'], b['model_params'])
        self.assertIn('gemini_model_3_8_flash', a['sql'])
        self.assertNotIn('@psychological_profile', a['sql'])

    def test_shared_frozen_retrieval_and_no_extra_ml_in_preview(self):
        artifacts = self.bundle['artifacts']
        for key in ('retrieve_AB', 'retrieve_C'):
            self.assertEqual(artifacts[key]['sql'].count('ML.GENERATE_EMBEDDING'), 2)
            self.assertNotIn('ML.GENERATE_TEXT', artifacts[key]['sql'])
            self.assertIn('ORDER BY sort_key, rank', artifacts[key]['sql'])
        for key in ('preview_AB', 'preview_C'):
            self.assertNotIn('ML.GENERATE_', artifacts[key]['sql'])
            self.assertIn('@frozen_grounding_text', artifacts[key]['sql'])
            self.assertNotIn('embeddings_spot`', artifacts[key]['sql'])
        for key in ('generate_A', 'generate_B', 'generate_C'):
            self.assertEqual(artifacts[key]['sql'], artifacts['generate_A']['sql'])
            self.assertEqual(artifacts[key]['sql'].count('ML.GENERATE_TEXT'), 1)
            self.assertNotIn('ML.GENERATE_EMBEDDING', artifacts[key]['sql'])
            self.assertIn('@approved_prompt', artifacts[key]['sql'])

    def test_only_seven_select_jobs_and_no_persistent_write_statements(self):
        artifacts = self.bundle['artifacts']
        self.assertEqual(len(artifacts), 7)
        for artifact in artifacts.values():
            self.assertTrue(artifact['sql'].lstrip().startswith(('WITH ', 'SELECT ')))
            for statement in ('CREATE MODEL', 'CREATE TABLE', 'INSERT INTO', 'UPDATE `', 'DELETE FROM', 'MERGE INTO'):
                self.assertNotIn(statement, artifact['sql'].upper())
            self.assertNotIn('student_eval_2026', artifact['sql'])
        self.assertEqual(self.bundle['manifest']['planned_embedding_input_rows'], 4)
        self.assertEqual(self.bundle['manifest']['maximum_planned_logical_generation_rows'], 3)

    def test_hotels_seed_closed_filters_and_onsen_request(self):
        captures = self.bundle['captures']
        values = {key: prep.parameter_values(cap['parameters']) for key, cap in captures.items()}
        self.assertEqual(values['A']['hotels_data'], values['B']['hotels_data'])
        self.assertEqual(len(json.loads(values['A']['hotels_data'])), 115)
        hotels_c = json.loads(values['C']['hotels_data'])
        self.assertEqual(len(hotels_c), 76)
        self.assertTrue(all(hotel['onsen'] for hotel in hotels_c))
        for key in values:
            self.assertEqual(len(values[key]['closed_spot_ids']), 3)
            self.assertNotIn('料理旅館 古八', values[key]['hotels_data'])
        self.assertEqual(values['B']['matched_cluster'], '')

    def test_bundle_is_reproducible_and_rng_does_not_change_global_state(self):
        import random
        before = random.getstate()
        second = prep.prepare_bundle()
        self.assertEqual(second, self.bundle)
        self.assertEqual(random.getstate(), before)

    def test_template_drift_fails_closed(self):
        sql = self.bundle['captures']['A']['sql']
        for bad in ('SELECT 1', sql + prep.INPUT_START, sql.replace(prep.INPUT_END, '')):
            with self.assertRaises(AssertionError):
                prep.split_query(bad)

    def test_prepared_source_hashes_reject_changes(self):
        self.assertTrue(prep.verify_prepared_sources(self.bundle['manifest']))
        altered = deepcopy(self.bundle['manifest'])
        altered['source_sha256']['src/registered_user_recommender.py'] = '0'*64
        with self.assertRaises(ValueError):
            prep.verify_prepared_sources(altered)

    def previews(self):
        references = {key: {'grounding_text': 'OFFLINE_REFERENCE_' + key,
                            'reference_info': '{"data_type":"spot","spot_name":"synthetic"}'} for key in ('AB', 'C')}
        texts = {}
        for key, group in (('A', 'AB'), ('C', 'C')):
            values = prep.parameter_values(self.bundle['captures'][key]['parameters'])
            texts[key] = values['travel_preferences'] + values['hotels_data'] + references[group]['grounding_text']
        expected = prep.parameter_values(self.bundle['captures']['B']['parameters'])['psychological_profile']
        extra = '\n【心理・旅行傾向】\n' + expected
        return ({'baseline_prompt': texts['A'], 'psychological_prompt': texts['A'] + extra,
                 'psychological_extension': extra}, {'prompt': texts['C']}, references['AB'], references['C'])

    def test_materialized_prompts_require_exact_addition_and_grounding_hotels(self):
        values = self.previews()
        hashes = prep.verify_prompt_materialization(*values, self.bundle)
        self.assertNotEqual(hashes['A'], hashes['B'])
        self.assertEqual(set(hashes), {'A', 'B', 'C', 'extension'})

    def test_missing_reference_changed_base_or_missing_psych_stops_review(self):
        for scenario in ('missing_grounding', 'changed_base', 'missing_psych', 'missing_hotels'):
            ab, c, ra, rc = self.previews()
            if scenario == 'missing_grounding':
                ra['grounding_text'] = ''
            elif scenario == 'changed_base':
                ab['psychological_prompt'] += 'unapproved additional rule'
            elif scenario == 'missing_psych':
                ab['psychological_extension'] = 'wrong'
            else:
                c['prompt'] = 'missing payload'
            with self.assertRaises(AssertionError):
                prep.verify_prompt_materialization(ab, c, ra, rc, self.bundle)

    def test_raw_generation_error_and_missing_status_never_pass(self):
        for status in ('remote error', None):
            export = {'formatted_json': json.dumps({'answer': {'text': 'fixture'}, 'reference': ''}),
                      'generation_status': status}
            result = prep.audit_generation(export, '', [])
            self.assertFalse(result['passed'])
            self.assertEqual(result['reason'], 'model_error_or_empty_response')

    def test_replay_original_guards_cards_usage_and_finish_reason_offline(self):
        payload = json.loads(prep.parameter_values(self.bundle['captures']['C']['parameters'])['hotels_data'])
        hotel = payload[0]
        text = '## 宿泊施設の提案\n### ' + hotel['name'] + '\n合成テストです。'
        answer = {'text': text, 'modelVersion': 'synthetic-model-version',
                  'usageMetadata': {'promptTokenCount': 10, 'candidatesTokenCount': 20, 'totalTokenCount': 30},
                  'candidates': [{'finishReason': 'STOP'}]}
        row = {'formatted_json': json.dumps({'answer': answer, 'reference': ''}), 'generation_status': ''}
        result = prep.audit_generation(row, '', payload)
        self.assertEqual(result['model_version'], 'synthetic-model-version')
        self.assertEqual(result['finish_reason'], 'STOP')
        self.assertEqual(result['usage']['total_token_count'], 30)
        self.assertIn(hotel['name'], result['card_names'])
        self.assertTrue(result['lodging_heading_found'])
        self.assertFalse(result['cards_outside_injected_payload'])
        self.assertTrue(result['review_required'])
        self.assertFalse(result['passed'])  # never auto-claim a successful real experiment

    def test_output_cannot_be_written_to_tracked_source_directory(self):
        with self.assertRaises(ValueError):
            prep.write_bundle(self.bundle, ROOT / 'docs/should_not_exist')

    def test_metadata_exports_report_endpoint_but_never_authorize_inference(self):
        connection = 'projects/fukui-tourism/locations/us/connections/llm_connection'
        metadata = {
            'generation_model': {'modelReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset', 'modelId': 'gemini_model_3_8_flash'},
                'location': 'US', 'remoteModelInfo': {'endpoint': 'https://aiplatform.googleapis.com/v1/projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash', 'connection': connection}},
            'embedding_model': {'modelReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset', 'modelId': 'embedding'}, 'location': 'US'},
            'dataset': {'datasetReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset'}, 'location': 'US'},
            'connection': {'name': connection},
            'billing': {'name': 'projects/fukui-tourism/billingInfo', 'billingEnabled': True},
        }
        result = prep.review_metadata(metadata)
        self.assertTrue(result['export_checks_complete'])
        self.assertFalse(result['approved_for_inference'])
        self.assertEqual(result['cloud_calls_executed'], 0)
        metadata['generation_model']['location'] = 'EU'
        self.assertFalse(prep.review_metadata(metadata)['export_checks_complete'])

    def test_actual_relative_endpoint_and_numeric_connection(self):
        connection = 'fukui-tourism.us.llm_connection'
        metadata = {
            'generation_model': {'modelReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset', 'modelId': 'gemini_model_3_8_flash'},
                'location': 'US', 'remoteModelInfo': {'endpoint': 'projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash', 'connection': connection}},
            'embedding_model': {'modelReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset', 'modelId': 'embedding'}, 'location': 'US'},
            'dataset': {'datasetReference': {'projectId': 'fukui-tourism', 'datasetId': 'llm_dataset'}, 'location': 'US'},
            'connection': {'name': 'projects/274495012074/locations/us/connections/llm_connection'},
            'billing': {'name': 'projects/fukui-tourism/billingInfo', 'billingEnabled': True},
        }
        self.assertTrue(prep.review_metadata(metadata)['export_checks_complete'])
        self.assertFalse(prep.review_metadata(metadata)['approved_for_inference'])
        for bad in ('projects/999/locations/us/connections/llm_connection', 'projects/fukui-tourism/locations/eu/connections/llm_connection'):
            metadata['connection']['name'] = bad
            self.assertFalse(prep.review_metadata(metadata)['export_checks_complete'])

    def test_endpoint_wrong_project_host_location_and_suffix_rejected(self):
        for endpoint in ('projects/other/locations/global/publishers/google/models/gemini-3.8-flash',
                         'https://evil-aiplatform.googleapis.com/v1/projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash',
                         'projects/fukui-tourism/locations/us/publishers/google/models/gemini-3.8-flash',
                         'projects/fukui-tourism/locations/global/publishers/google/models/gemini-3.8-flash?secret=x'):
            result = prep.review_metadata({'generation_model': {'remoteModelInfo': {'endpoint': endpoint}}})
            self.assertFalse(result['checks']['expected_endpoint_in_export'])
            self.assertIsNone(result['remote_endpoint'])

    def test_isolated_submission_requires_approval_and_predecessor(self):
        import phase3b2_isolation as isolated
        from unittest.mock import Mock
        client = Mock()
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(PermissionError):
                isolated.submit_once(client, self.bundle, 'retrieve_AB', [], directory)
            with self.assertRaises(RuntimeError):
                isolated.submit_once(client, self.bundle, 'generate_B', [], directory, approved=True)
        client.query.assert_not_called()

    def test_isolated_submission_no_retry_or_destination_and_consumed_on_failure(self):
        import phase3b2_isolation as isolated
        from unittest.mock import Mock
        client = Mock()
        client.query.side_effect = RuntimeError('synthetic submission failure')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(RuntimeError):
                isolated.submit_once(client, self.bundle, 'retrieve_AB', [], directory, approved=True)
            with self.assertRaises(FileExistsError):
                isolated.submit_once(client, self.bundle, 'retrieve_AB', [], directory, approved=True)
        self.assertEqual(client.query.call_count, 1)
        kwargs = client.query.call_args.kwargs
        self.assertIsNone(kwargs['retry'])
        self.assertIsNone(kwargs['job_retry'])
        self.assertIsNone(kwargs['job_config'].destination)
        self.assertEqual(kwargs['location'], 'US')

    def test_missing_metadata_or_credential_like_endpoint_not_confirmed(self):
        self.assertFalse(prep.review_metadata({})['export_checks_complete'])
        metadata = {'generation_model': {'remoteModelInfo': {'endpoint': 'https://aiplatform.googleapis.com/model?key=SECRET_SENTINEL'}}}
        result = prep.review_metadata(metadata)
        self.assertIsNone(result['remote_endpoint'])
        self.assertNotIn('SECRET_SENTINEL', json.dumps(result))


class LocalPreflightTests(unittest.TestCase):
    def test_credentials_are_redacted_not_refreshed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'synthetic_adc.json'
            path.write_text(json.dumps({'type': 'authorized_user', 'refresh_token': 'DO_NOT_PRINT_TOKEN',
                'client_secret': 'DO_NOT_PRINT_SECRET', 'client_email': 'PRIVATE_EMAIL_SENTINEL',
                'quota_project_id': 'synthetic-project'}), encoding='utf-8')
            report = local.credential_summary(path)
            self.assertTrue(report['refresh_token_present'])
            self.assertEqual(report['token_validity'], 'not_checked')
            for value in ('DO_NOT_PRINT_TOKEN', 'DO_NOT_PRINT_SECRET', 'PRIVATE_EMAIL_SENTINEL'):
                self.assertNotIn(value, json.dumps(report))

    def test_missing_corrupt_and_unknown_credentials(self):
        self.assertEqual(local.credential_summary(None), {'exists': False})
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'bad.json'
            path.write_text('invalid', encoding='utf-8')
            self.assertFalse(local.credential_summary(path)['json_readable'])

    def test_environment_allowlist_never_exposes_secret_values(self):
        values = {'SECRET_TOKEN': 'PRIVATE', 'GOOGLE_APPLICATION_CREDENTIALS': 'PRIVATE_PATH',
                  'GEMINI_MAX_OUTPUT_TOKENS': 'PRIVATE_BAD_VALUE', 'GEMINI_THINKING_LEVEL': 'LOW'}
        report = local.public_config(values)
        self.assertEqual(report['GEMINI_THINKING_LEVEL'], 'LOW')
        self.assertNotIn('PRIVATE', json.dumps(report))
        self.assertNotIn('GOOGLE_APPLICATION_CREDENTIALS', report)


if __name__ == '__main__':
    unittest.main()
