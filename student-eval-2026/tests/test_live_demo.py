"""No-network live-demo tests: real generator + fake BigQuery and real page."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))
from live_demo_service import ReadOnlyDemoClient, check_sql, DemoError, generate_once, request_key
from psychological_ui_state import PSYCHOLOGICAL
from streamlit.testing.v1 import AppTest


class Row(dict):
    def __getattr__(self, key):
        return self[key]


class LiveTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import phase3a_prepare as prep
        cls.fixture = prep.load_cases()
        cls.case = cls.fixture['cases'][0]
        cls.data = prep.user_data(cls.case)
        cls.sql = prep.capture_query(cls.case, cls.fixture['pinned_configuration'], 1)['sql']
        cls.row = Row(json.loads((ROOT.parent/'_temp/psych_v11_phase3d/generate_A.json').read_text(encoding='utf-8')))

    def fake_client(self):
        client = Mock()
        job = Mock(total_bytes_billed=123)
        job.result.return_value = [self.row]
        client.query.return_value = job
        return client

    def test_current_teacher_query_passes_read_only_boundary(self):
        self.assertEqual(check_sql(self.sql), (True, 2))
        for sql in ['DELETE FROM `fukui-tourism.llm_dataset.embeddings_spot` WHERE TRUE',
                    'SELECT * FROM `fukui-tourism.student_eval_2026.participants`',
                    'SELECT * FROM `fukui-tourism.llm_dataset.embeddings_spot`; DROP TABLE x']:
            with self.assertRaises(DemoError):
                check_sql(sql)

    def test_real_generator_fake_cloud_and_no_second_submission(self):
        client = self.fake_client()
        with tempfile.TemporaryDirectory() as temp:
            ledger = Path(temp)/'attempt.sqlite3'
            response = generate_once(self.data, 'once', ledger=ledger, client_factory=lambda: client)
            self.assertTrue(response['text'])
            self.assertEqual(response['model_version'], 'gemini-3.8-flash')
            self.assertEqual(len(response['demo_jobs']), 1)
            with self.assertRaises(DemoError):
                generate_once(self.data, 'once', ledger=ledger, client_factory=lambda: client)
        kwargs = client.query.call_args.kwargs
        self.assertIsNone(kwargs['retry'])
        self.assertIsNone(kwargs['job_retry'])
        self.assertIsNone(kwargs['job_config'].destination)
        self.assertEqual(kwargs['job_config'].maximum_bytes_billed, 1_000_000_000)
        client.query.return_value.result.assert_called_once_with(timeout=300, retry=None, job_retry=None)

    def test_error_status_and_timeout_stop_without_retry(self):
        client = self.fake_client()
        client.query.return_value.result.return_value = [Row(self.row, generation_status='failed')]
        wrapper = ReadOnlyDemoClient(client)
        with self.assertRaises(DemoError):
            wrapper.query(self.sql)
        with self.assertRaises(DemoError):
            wrapper.query(self.sql)
        client.query.assert_called_once()

    def test_image_failure_does_not_discard_generated_plan(self):
        client = self.fake_client()
        wrapper = ReadOnlyDemoClient(client)
        wrapper.query(self.sql)
        client.query.side_effect = TimeoutError
        rows = wrapper.query('SELECT image FROM `fukui-tourism.llm_dataset.embeddings_spot`').result()
        self.assertEqual(rows, [])
        self.assertIsNotNone(wrapper.last_error)

    def test_write_destination_rejected(self):
        from google.cloud import bigquery
        client = self.fake_client()
        with self.assertRaises(DemoError):
            ReadOnlyDemoClient(client).query(self.sql, job_config=bigquery.QueryJobConfig(destination='fukui-tourism.test.out'))
        client.query.assert_not_called()

    def test_both_modes_current_input_and_cluster_disabled(self):
        import phase3a_prepare as prep
        case = dict(self.case, mode='psychological_v11', travel_style_answers=[0]*12)
        data = prep.user_data(case)
        from psychological_context import prepare_psychological_prompt
        prompt = prepare_psychological_prompt(data)
        captured = prep.capture_query(case, self.fixture['pinned_configuration'], 1)
        self.assertIn(prompt.sql_fragment(), captured['sql'])
        self.assertEqual(captured['sql'].replace(prompt.sql_fragment(), ''), self.sql)
        self.assertFalse(prompt.legacy_cluster_included)
        self.assertNotEqual(request_key('s', self.data), request_key('s', data))


class PageTests(unittest.TestCase):
    def test_explicit_consent_current_questionnaire_and_refresh_no_generation(self):
        blocked = {name: None for name in ('evaluation_db', 'recommend_core',
                   'registered_user_recommender_integrated_improved','integrated_vertical_carousel')}
        response = dict(text='今回の入力で生成したテスト用の旅行計画です。', images=[], grounding_spot_names=[], model_version='gemini-3.8-flash')
        script = f"import sys,runpy\nsys.argv=['eval_main.py','--live-demo']\nrunpy.run_path({str(ROOT/'src/eval_main.py')!r},run_name='__main__')"
        with patch.dict(sys.modules, blocked), patch('live_demo_ui.generate_once', return_value=response) as generate:
            a = AppTest.from_string(script, default_timeout=20)
            a.query_params['page'] = 'profile'
            a.run()
            a.radio(key='research_mode_widget').set_value(PSYCHOLOGICAL).run()
            for i in range(12):
                a.radio(key=f'psych_answer_{i}').set_value(0)
            a.run()
            a.button(key='complete_diagnosis').click().run()
            for widget,value in zip(a.selectbox, ('女','30代','関東','友人','10月')):
                widget.select(value)
            a.text_area[0].input('今回の新しい希望：日帰りで歴史と自然を楽しむ。')
            next(b for b in a.button if 'この内容でAIに聞く' in b.label).click().run()
            generate.assert_not_called()
            self.assertTrue(next(b for b in a.button if '新しいプランを生成' in b.label).disabled)
            a.checkbox[0].check().run()
            next(b for b in a.button if '新しいプランを生成' in b.label).click().run()
            self.assertFalse(a.exception)
            generate.assert_called_once()
            data = generate.call_args.args[0]
            self.assertEqual(data['travel_style_answers'], [0]*12)
            self.assertIn('今回の新しい希望', data['travel_preferences'])
            self.assertFalse(data['allow_unreviewed_legacy_cluster'])
            fresh = AppTest.from_string(script, default_timeout=20)
            fresh.query_params['research_session'] = a.query_params['research_session'][0]
            fresh.run()
            self.assertFalse(fresh.exception)
            generate.assert_called_once()
            self.assertTrue(any('新しい旅行プラン' in x.value for x in fresh.success))


if __name__ == '__main__':
    unittest.main()
