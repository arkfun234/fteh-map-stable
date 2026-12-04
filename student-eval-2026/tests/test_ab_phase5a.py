"""Offline experiment migration: actual replay, SQLite and real Streamlit UI."""
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import json
from pathlib import Path
import sqlite3
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from ab_frozen_pair import load_replay_pair, freeze_pair, render_extension
from ab_local_store import LocalExperimentStore, execute_mock_pair_once, FIELDS
from ab_experiment_ui import matching_cards, render_blind_plan
from web_ab_experiment import (EXPERIMENT_VERSION, EVALUATION_ITEMS, PLAN_MODES,
                               create_ab_assignment, get_or_create_ab_assignment)
from streamlit.testing.v1 import AppTest


class PairTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pair = load_replay_pair()

    def test_reviewed_replay_exact_prompt_parity_and_model(self):
        pair = self.pair
        self.assertEqual(len(pair['extension']), 651)
        self.assertEqual(pair['prompts']['psychological_v11'].replace(pair['extension'], '', 1), pair['prompts']['baseline'])
        self.assertEqual(pair['answers'], [0] * 12)
        self.assertFalse(pair['cluster_included'])
        for result in pair['results'].values():
            self.assertEqual(result['status'], 'success')
            self.assertEqual(result['model_version'], 'gemini-3.8-flash')
            self.assertEqual(result['finish_reason'], 'STOP')

    def test_snapshot_missing_grounding_or_changed_settings_rejected(self):
        for key, value in [('grounding_text', 'not in prompt'), ('hotels_data', ''),
                           ('model_params', '{"generation_config": {"temperature": 0.2}}')]:
            shared = deepcopy(self.pair['shared'])
            shared[key] = value
            with self.assertRaises((ValueError, KeyError)):
                freeze_pair(shared, [0] * 12)

    def test_invalid_answers_and_nonbaseline_prompt_rejected(self):
        for answers in ([0] * 11, [99] * 12):
            with self.assertRaises(ValueError):
                render_extension(answers)
        shared = deepcopy(self.pair['shared'])
        shared['baseline_prompt'] = self.pair['prompts']['psychological_v11']
        with self.assertRaises(ValueError):
            freeze_pair(shared, [0] * 12)

    def test_legacy_randomization_both_orientations_and_orders(self):
        assignments = [create_ab_assignment('formal', assignment_seed=f'seed-{i}') for i in range(100)]
        self.assertEqual({a['plan_a_mode'] for a in assignments}, set(PLAN_MODES))
        self.assertEqual({tuple(a['generation_order']) for a in assignments}, {PLAN_MODES, PLAN_MODES[::-1]})
        self.assertIs(get_or_create_ab_assignment(assignments[0], 'formal'), assignments[0])

    def test_original_six_items_not_numeric_scales(self):
        self.assertEqual([label for _, label in EVALUATION_ITEMS], ['自分の旅行スタイルに合う', '観光地の選択が良い',
            'ルートが合理的', '日程の密度が適切', '推薦理由に納得できる', '総合的に良い'])
        self.assertEqual(len(FIELDS), 7)

    def test_daytrip_no_cards_and_actual_overnight_three_in_order(self):
        for result in self.pair['results'].values():
            self.assertEqual(matching_cards(result['text'], '日帰り'), [])
        text = (ROOT.parent / '_temp/psych_v11_phase3g/C_final.md').read_text(encoding='utf-8')
        self.assertEqual([h['name'] for h in matching_cards(text, '1泊2日')], ['グランディア芳泉', 'まつや千千', 'べにや'])

    def test_closed_hotel_excluded(self):
        from closed_spots import closed_hotel_names
        for name in closed_hotel_names():
            self.assertEqual(matching_cards('## 宿泊施設の提案\n### ' + name, '1泊2日'), [])


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name) / 'test.sqlite3'
        self.store = LocalExperimentStore(self.path)
        self.pair = load_replay_pair()
        self.choices = {key: 'プランA' for key in FIELDS}

    def test_durable_restore_version_mapping_and_idempotency(self):
        token, record = self.store.create(self.pair)
        reopened = LocalExperimentStore(self.path)
        self.assertEqual(reopened.restore(token), record)
        self.assertEqual(record['experiment_version'], EXPERIMENT_VERSION)
        token2, record2 = reopened.create(self.pair, token=token)
        self.assertEqual(record['assignment_id'], record2['assignment_id'])
        self.assertEqual(self.store.submit(token, self.choices), 'inserted')
        self.assertEqual(reopened.submit(token, self.choices), 'duplicate')
        saved = reopened.restore(token)
        self.assertEqual(saved['status'], 'submitted')
        self.assertEqual(saved['evaluation']['resolved_modes']['overall_choice'], record['plan_a_mode'])
        self.assertEqual(saved['evaluation']['overall_choice'], 'plan_a')
        self.assertEqual(saved['data_origin'], 'historical_replay_not_new_generation')

    def test_draft_restore_and_tie_semantics(self):
        token, _ = self.store.create(self.pair)
        self.store.save_draft(token, {'style_fit': 'ほぼ同じ', 'route': 'プランB'})
        self.assertEqual(LocalExperimentStore(self.path).restore(token)['draft'], {'style_fit': 'tie', 'route': 'plan_b'})
        choices = dict(self.choices, overall_choice='ほぼ同じ')
        self.store.submit(token, choices)
        self.assertEqual(self.store.restore(token)['evaluation']['resolved_modes']['overall_choice'], 'tie')

    def test_incomplete_invalid_and_failed_pair_cannot_submit(self):
        token, _ = self.store.create(self.pair)
        for choices in ({}, {**self.choices, 'route': 5}):
            with self.assertRaises(ValueError):
                self.store.submit(token, choices)
        pair = deepcopy(self.pair)
        pair['results']['baseline']['status'] = 'error'
        failed, record = self.store.create(pair)
        self.assertEqual(record['status'], 'failed')
        with self.assertRaises(ValueError):
            self.store.submit(failed, self.choices)

    def test_concurrent_submission_exactly_once(self):
        token, _ = self.store.create(self.pair)
        with ThreadPoolExecutor(max_workers=2) as pool:
            statuses = list(pool.map(lambda _: LocalExperimentStore(self.path).submit(token, self.choices), range(2)))
        self.assertEqual(sorted(statuses), ['duplicate', 'inserted'])

    def test_invalid_resume_and_cross_version_rejected(self):
        self.assertIsNone(self.store.restore('unknown'))
        token, _ = self.store.create(self.pair)
        with self.store.connect() as db:
            db.execute("UPDATE assignments SET experiment_version='legacy_web_ab_v1'")
        self.assertIsNone(self.store.restore(token))

    def test_changed_prompt_rejected_before_save(self):
        self.pair['prompts']['baseline'] += 'modified'
        with self.assertRaises(ValueError):
            self.store.create(self.pair)

    def test_mock_generation_same_snapshot_and_no_repeat(self):
        self.pair.pop('results')
        token, _ = self.store.create(self.pair, seed='mock-pair')
        backend = Mock(return_value=dict(status='success', text='## 旅程\n09:30 観光を楽しむ'))
        result = execute_mock_pair_once(self.store, token, backend)
        self.assertEqual(result['status'], 'ready')
        self.assertEqual(backend.call_count, 2)
        self.assertEqual([call.args[0]['mode'] for call in backend.call_args_list], result['generation_order'])
        self.assertEqual(result['data_origin'], 'mock_only')
        first, second = [call.args[0] for call in backend.call_args_list]
        self.assertEqual(first['shared'], second['shared'])
        self.assertEqual(first['snapshot_sha256'], second['snapshot_sha256'])
        execute_mock_pair_once(self.store, token, backend)
        self.assertEqual(backend.call_count, 2)

    def test_mock_failure_stops_pair_and_never_retries(self):
        self.pair.pop('results')
        token, _ = self.store.create(self.pair)
        backend = Mock(side_effect=TimeoutError)
        result = execute_mock_pair_once(self.store, token, backend)
        self.assertEqual(result['status'], 'failed')
        execute_mock_pair_once(self.store, token, backend)
        backend.assert_called_once()

    def test_interrupted_claim_survives_restart(self):
        self.pair.pop('results')
        token, _ = self.store.create(self.pair)
        self.assertTrue(self.store.claim(token))
        backend = Mock()
        result = execute_mock_pair_once(LocalExperimentStore(self.path), token, backend)
        self.assertEqual(result['status'], 'generating')
        backend.assert_not_called()


class PageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = LocalExperimentStore(Path(self.temp.name) / 'ui.sqlite3')
        self.replace_store = patch('ab_experiment_ui.LocalExperimentStore', return_value=self.store)
        self.replace_store.start()
        self.addCleanup(self.replace_store.stop)
        self.no_cloud = patch.dict(sys.modules, {key: None for key in (
            'evaluation_db', 'registered_user_recommender', 'recommend_core',
            'registered_user_recommender_integrated_improved', 'integrated_vertical_carousel')})
        self.no_cloud.start()
        self.addCleanup(self.no_cloud.stop)

    def page(self, token=None):
        script = f"import sys,runpy\nsys.argv=['eval_main.py','--sandbox']\nrunpy.run_path({str(ROOT / 'src/eval_main.py')!r},run_name='__main__')"
        a = AppTest.from_string(script, default_timeout=20)
        a.query_params['page'] = 'ab_experiment'
        if token:
            a.query_params['ab_resume'] = token
        return a.run()

    def test_full_blind_ui_submit_refresh_and_no_modes(self):
        a = self.page()
        a.button(key='ab_start').click().run()
        self.assertFalse(a.exception)
        self.assertEqual(len(a.radio), 7)
        visible = '\n'.join(str(x.value) for elements in (a.markdown, a.info, a.caption, a.subheader) for x in elements)
        for forbidden in ('baseline', 'psychological_v11', 'Psychological', 'Cluster', '651', 'gemini-3.8'):
            self.assertNotIn(forbidden, visible)
        token = a.query_params['ab_resume'][0]
        a.radio[0].set_value('プランB').run()
        refreshed = self.page(token)
        self.assertEqual(refreshed.radio[0].value, 'プランB')
        refreshed.button(key='ab_submit').click().run()
        self.assertTrue(refreshed.warning)
        for widget in refreshed.radio[:-1]:
            widget.set_value('プランA')
        refreshed.radio[-1].set_value('ほぼ同じ')
        refreshed.run()
        refreshed.button(key='ab_submit').click().run()
        self.assertFalse(refreshed.exception)
        again = self.page(token)
        self.assertTrue(again.success)
        self.assertEqual(len(again.radio), 0)
        self.assertEqual(self.store.restore(token)['status'], 'submitted')

    def test_failed_plan_has_no_rating_controls(self):
        pair = load_replay_pair()
        pair['results']['baseline']['status'] = 'error'
        token, _ = self.store.create(pair)
        a = self.page(token)
        self.assertFalse(a.exception)
        self.assertTrue(a.error)
        self.assertEqual(len(a.radio), 0)

    def test_missing_replay_is_safe_error_no_submission(self):
        with patch('ab_experiment_ui.load_replay_pair', side_effect=FileNotFoundError):
            a = self.page()
            a.button(key='ab_start').click().run()
        self.assertFalse(a.exception)
        self.assertTrue(a.error)
        self.assertEqual(len(a.radio), 0)


if __name__ == '__main__':
    unittest.main()
