"""Exercise the actual upstream generator with captured SQL and fake responses."""
import ast
from contextlib import redirect_stdout
import hashlib
import io
import json
import logging
from pathlib import Path
import re
import sys
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
import registered_user_recommender as r
import psychological_context as context
import hotel_card_matching

REFERENCE = json.loads((ROOT / 'tests/fixtures/psych_v11_legacy_reference.json').read_text(encoding='utf-8'))
PROFILE = dict(age_group='30代', gender='女', companions='友人', preferred_travel_month='10月',
               travel_preferences="屋内観光のみ。希望の地名に 'quoted' を含む", recommended_destinations='')


class FakeRow(dict):
    def __getattr__(self, key):
        return self[key]


def capture(enabled=False, allow_legacy=False, env=None, text='オフライン模擬プラン。'):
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
                rows = [FakeRow(formatted_json=json.dumps({'answer': {'text': text}, 'reference': ''}))]
            return types.SimpleNamespace(result=lambda: rows)

    data = dict(PROFILE, use_psychological_cluster=enabled, travel_style_answers=[0] * 12,
                allow_unreviewed_legacy_cluster=allow_legacy)
    with patch.object(r.bigquery, 'Client', FakeClient), \
         patch.object(r, '_last_gemini_call', 0), \
         patch.object(r.random, 'shuffle', lambda values: None), \
         patch.object(r.os, 'getenv', lambda name, default=None: (env or {}).get(name, default)), \
         patch.object(r, 'st', types.SimpleNamespace(error=lambda *a, **k: None)), \
         redirect_stdout(io.StringIO()):
        result = r.generate_personalized_recommendations(data)
    primary = [call for call in calls if 'ML.GENERATE_TEXT' in call[0]]
    assert len(primary) == 1, 'Expected exactly one captured generation query'
    return primary[0][0], primary[0][1], result


class IntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old_log_level = logging.root.manager.disable
        logging.disable(logging.CRITICAL)

    @classmethod
    def tearDownClass(cls):
        logging.disable(cls.old_log_level)

    def test_baseline_template_is_exact_a305ca7(self):
        tree = ast.parse((ROOT / 'src/registered_user_recommender.py').read_text(encoding='utf-8'))
        template = next(n.value.value for n in ast.walk(tree) if isinstance(n, ast.Assign)
                        and any(isinstance(t, ast.Name) and t.id == 'query' for t in n.targets)
                        and isinstance(n.value, ast.Constant) and isinstance(n.value.value, str)
                        and 'WITH question_for_spot' in n.value.value)
        baseline = context.apply_psychological_prompt(template, context.PsychologicalPrompt())
        self.assertEqual(hashlib.sha256(baseline.encode()).hexdigest(), REFERENCE['upstream_template_sha256'])

    def test_baseline_sql_parameters_and_result_have_no_psych_fields(self):
        query, params, result = capture()
        self.assertNotIn('@psychological_profile', query)
        self.assertNotIn('推薦根拠の優先順位', query)
        self.assertNotIn('psychological_profile', params)
        self.assertNotIn('matched_cluster', params)
        self.assertNotIn('psychological_metadata', result)
        self.assertEqual(result['text'], 'オフライン模擬プラン。')

    def test_psychological_is_only_additive_and_parameters_are_shared(self):
        baseline, base_params, _ = capture()
        for allow in (False, True):
            with self.subTest(allow_legacy=allow):
                query, params, result = capture(True, allow)
                prompt = context.prepare_psychological_prompt(dict(use_psychological_cluster=True,
                    travel_style_answers=[0] * 12, allow_unreviewed_legacy_cluster=allow))
                self.assertEqual(query.count(prompt.sql_fragment()), 1)
                self.assertEqual(query.replace(prompt.sql_fragment(), ''), baseline)
                shared = {k: v for k, v in params.items() if k not in ('psychological_profile', 'matched_cluster')}
                self.assertEqual(shared, base_params)
                self.assertEqual(params['psychological_profile'], prompt.psychological_text)
                self.assertEqual(bool(params['matched_cluster']), allow)
                self.assertEqual(result['psychological_metadata']['legacy_cluster_included'], allow)

    def test_same_model_and_overrides_in_both_modes(self):
        for env in ({}, {'BIGQUERY_GEMINI_MODEL': 'gemini_model_3_flash', 'GEMINI_THINKING_LEVEL': 'HIGH',
                         'GEMINI_MAX_OUTPUT_TOKENS': '4096'}):
            results = [capture(flag, env=env) for flag in (False, True)]
            expected = env.get('BIGQUERY_GEMINI_MODEL', 'gemini_model_3_8_flash')
            for query, _, result in results:
                self.assertIn(f'MODEL `fukui-tourism.llm_dataset.{expected}`', query)
                self.assertEqual(result['model_name'], expected)
            self.assertEqual(results[0][2]['thinking_level'], results[1][2]['thinking_level'])

    def test_grounding_lodging_closed_filters_and_cap_remain(self):
        for flag in (False, True):
            query, params, _ = capture(flag, env={'SPOT_LODGING_CAP': '2', 'KEYWORD_MATCH_SCALE': '0.2'})
            for token in ['IFNULL(grounding_text,', '@hotels_data', '@closed_spot_ids',
                          'NOT REGEXP_CONTAINS(spot.name', 'lodging_rank > @spot_lodging_cap',
                          '【宿泊提案のルール】', '## 宿泊施設の提案', 'official_description']:
                self.assertIn(token, query)
            self.assertEqual(params['spot_lodging_cap'], 2)
            self.assertEqual(len(params['lodging_spot_ids']), 95)
            self.assertEqual(len(params['closed_spot_ids']), 3)
            self.assertEqual(len(json.loads(params['hotels_data'])), 115)
            self.assertNotIn('料理旅館 古八', params['hotels_data'])

    def test_onsen_payload_is_shared_and_unchanged(self):
        with patch.dict(PROFILE, travel_preferences='温泉を楽しみたい'):
            a, b = capture(), capture(True)
        self.assertEqual(a[1]['hotels_data'], b[1]['hotels_data'])
        self.assertEqual(len(json.loads(a[1]['hotels_data'])), 76)

    def test_output_guards_execute_after_psychological_generation(self):
        for flag in (False, True):
            with patch.object(hotel_card_matching, 'remove_fabricated_quotes',
                              return_value=('after quote guard', ['fabricated'])) as quote_guard, \
                 patch.object(hotel_card_matching, 'remove_unlisted_lodging_blocks',
                              return_value=('safe final text', ['invented'])) as lodging_guard:
                _, _, result = capture(flag)
            quote_guard.assert_called_once()
            lodging_guard.assert_called_once()
            self.assertEqual(lodging_guard.call_args.args[0], 'after quote guard')
            self.assertEqual(result['text'], 'safe final text')
            self.assertEqual(result['fabricated_quotes_removed'], ['fabricated'])
            self.assertTrue(result['unlisted_blocks_removed'])
            self.assertIn('grounding_spot_names', result)

    def test_sql_parameter_binding_and_no_internal_values(self):
        query, params, _ = capture(True, True)
        self.assertLessEqual(set(re.findall(r'@(\w+)', query)), set(params))
        self.assertNotIn(PROFILE['travel_preferences'], query)
        self.assertNotIn('cluster_10', params['matched_cluster'])
        self.assertNotIn('0.617', params['psychological_profile'])
        self.assertNotIn('__PSYCH_V11_EXTENSION__', query)
        for literal in re.findall(r"'(?:\\.|[^'\\])*'", query):
            self.assertNotIn('\n', literal)
        self.assertLess(query.index('【推薦根拠の優先順位】'), query.index('【宿泊施設情報】', query.index('【推薦根拠の優先順位】')))

    def test_invalid_psych_input_never_creates_cloud_client(self):
        with patch.object(r.bigquery, 'Client') as client:
            for data in [dict(PROFILE, use_psychological_cluster='false'),
                         dict(PROFILE, use_psychological_cluster=True, travel_style_answers=[-1] * 12)]:
                with self.assertRaises(ValueError):
                    r.generate_personalized_recommendations(data)
            client.assert_not_called()

    def test_integrated_wrapper_preserves_psychological_metadata(self):
        # Upstream constructs an image-search client at import; substitute it
        # before importing, without changing the teacher's image wrapper.
        with patch.object(r.bigquery, 'Client') as client_factory:
            import registered_user_recommender_integrated_improved as integrated
            client_factory.return_value.query.assert_not_called()
        expected = {'text': 'オフライン模擬プラン。', 'images': [],
                    'psychological_metadata': {'legacy_mapping_status': 'pending_semantic_review'},
                    'grounding_spot_names': [], 'model_name': 'gemini_model_3_8_flash'}
        with patch.object(integrated, 'original_generate_recommendations', return_value=expected) as base, \
             patch.object(integrated, 'get_carousel_images_for_spots', return_value={}):
            data = dict(PROFILE, use_psychological_cluster=True, travel_style_answers=[0] * 12)
            actual = integrated.generate_personalized_recommendations(data)
        base.assert_called_once_with(data)
        self.assertEqual(actual['psychological_metadata'], expected['psychological_metadata'])
        self.assertEqual(actual['model_name'], expected['model_name'])


if __name__ == '__main__':
    unittest.main()
