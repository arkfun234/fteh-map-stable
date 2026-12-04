"""Full shared page under denied network and unavailable production services."""
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from streamlit.testing.v1 import AppTest
from psychological_ui_state import PSYCHOLOGICAL
from travel_style_diagnosis import calculate_psychological_profile
import sandbox_services


def app():
    return AppTest.from_string(
        f"import sys,runpy\nsys.argv=['eval_main.py','--sandbox']\nrunpy.run_path({str(ROOT / 'src/eval_main.py')!r},run_name='__main__')",
        default_timeout=20)


class SandboxTests(unittest.TestCase):
    def setUp(self):
        self.block = patch.dict(sys.modules, {name: None for name in (
            'evaluation_db', 'registered_user_recommender',
            'registered_user_recommender_integrated_improved', 'image_loader',
            'integrated_vertical_carousel')})
        self.block.start()
        self.addCleanup(self.block.stop)

    def start_profile(self):
        a = app().run()
        self.assertFalse(a.exception)
        next(b for b in a.button if '開始する' in b.label).click().run()
        self.assertFalse(a.exception)
        return a

    def fill(self, a):
        for widget, value in zip(a.selectbox, ('女', '30代', '関東', '友人', '10月')):
            widget.select(value)
        a.text_area[0].input('架空旅行者の画面確認用です。自然と歴史を楽しみたい。')
        next(b for b in a.button if 'この内容を確認' in b.label).click().run()
        self.assertFalse(a.exception)

    def test_full_baseline_flow_and_three_replays(self):
        a = self.start_profile()
        self.fill(a)
        self.assertEqual(a.session_state['generation_status'], 'idle')
        for choice in sandbox_services.REPLAYS:
            a.selectbox(key='sandbox_replay_choice').select(choice).run()
            a.button(key='sandbox_load').click().run()
            self.assertFalse(a.exception)
            self.assertEqual(a.session_state['generation_status'], 'succeeded')
            if '1泊2日' in choice:
                text = '\n'.join(m.value for m in a.markdown)
                for hotel in ('グランディア芳泉', 'まつや千千', 'べにや'):
                    self.assertIn(hotel, text)
                self.assertEqual(len([x for x in a.markdown if x.value.startswith('**') and '温泉' in x.value]), 3)

    def test_psychology_cards_and_refresh(self):
        a = self.start_profile()
        a.radio(key='research_mode_widget').set_value(PSYCHOLOGICAL).run()
        self.assertEqual(len(a.tabs), 3)
        self.assertEqual(len(a.radio), 13)
        for i in range(12):
            a.radio(key=f'psych_answer_{i}').set_value(0)
        a.run()
        a.button(key='complete_diagnosis').click().run()
        self.assertFalse(a.exception)
        self.assertEqual(a.session_state['psychological_profile'], calculate_psychological_profile([0]*12))
        token = a.query_params['research_session'][0]
        fresh = app()
        fresh.query_params['research_session'] = token
        fresh.run()
        self.assertFalse(fresh.exception)
        self.assertEqual(fresh.session_state['travel_style_answers'], [0]*12)

    def test_generation_fails_closed_and_no_persistence(self):
        with self.assertRaises(RuntimeError):
            sandbox_services.generate_personalized_recommendations({})
        self.assertEqual(sandbox_services.save_user_profile({}), (True, None))
        self.assertIsNone(sandbox_services.save_recommendation_log({}))
        self.assertEqual(sandbox_services.find_similar_users_and_top_spots({}), [])

    def test_no_survey_embed_or_missing_sample_generation(self):
        a = app()
        a.query_params['page'] = 'survey'
        a.run()
        self.assertFalse(a.exception)
        self.assertTrue(any('送信は無効' in x.value for x in a.info))
        a = self.start_profile()
        self.fill(a)
        with patch.dict(sandbox_services.REPLAYS, {next(iter(sandbox_services.REPLAYS)): 'missing-example.md'}):
            a.button(key='sandbox_load').click().run()
        self.assertFalse(a.exception)
        self.assertTrue(a.error)
        self.assertFalse(a.session_state['recommendation_generated'])


if __name__ == '__main__':
    unittest.main()
