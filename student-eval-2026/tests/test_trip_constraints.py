import sys, unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'scripts'))
from trip_constraints import is_day_trip, validate_generated_text, TRANSPORT_NOTICE
import phase3a_prepare as prep

class TripTests(unittest.TestCase):
    def test_day_trip_text(self):
        for value in ('日帰り旅行', '日归', '宿泊はしません'):
            self.assertTrue(is_day_trip(value))
    def test_overnight_and_ambiguous_preserved(self):
        for value in ('1泊2日', '２泊３日', '一泊二日', '日帰りではなく一泊二日', '', '日帰りではない'):
            self.assertFalse(is_day_trip(value))
    def test_day_section_removed_without_losing_following_sections(self):
        text='旅程\n## 宿泊施設の提案\n### 宿名\n宿説明\n## 注意事項\n残す'
        result=validate_generated_text(text,'日帰り')
        self.assertNotIn('宿名',result);self.assertIn('注意事項',result)
    def test_day_inline_lodging_and_empty_message_removed(self):
        self.assertEqual(validate_generated_text('旅程\nホテルに宿泊します。\n一覧に該当する宿はありません。','日帰り'),'旅程')
    def test_overnight_section_unchanged(self):
        text='## 宿泊施設の提案\n### ホテル\n属性'
        for request in ('1泊2日','2泊3日'):
            self.assertEqual(validate_generated_text(text,request),text)
    def test_unverified_service_clock_removed_and_route_retained(self):
        result=validate_generated_text('9:20頃発 特急永平寺ライナー バス\n9:50頃着 永平寺\n乗車約30分','日帰り')
        self.assertNotIn('9:20',result);self.assertNotIn('9:50',result)
        self.assertIn('永平寺ライナー',result);self.assertIn(TRANSPORT_NOTICE,result)
    def test_itinerary_clock_labelled_not_deleted(self):
        result=validate_generated_text('### 9:00 福井駅出発\nバスで移動','日帰り')
        self.assertIn('9:00',result);self.assertIn(TRANSPORT_NOTICE,result)
        self.assertEqual(validate_generated_text(result,'日帰り'),result)
    def test_shared_prompt_and_retrieval_contract(self):
        bundle=prep.prepare_bundle();a,b,c=(bundle['captures'][k] for k in 'ABC')
        ext=prep.prepare_psychological_prompt(prep.user_data(prep.load_cases()['cases'][1])).sql_fragment()
        self.assertEqual(a['sql'],b['sql'].replace(ext,''))
        self.assertIn('日帰り・宿泊不要',a['sql']);self.assertIn('交通事業者の時刻表',a['sql'])
        self.assertEqual(a['model_config'],b['model_config'])
        for cap in (a,b,c):
            self.assertIn('@closed_spot_ids',cap['sql']);self.assertIn('grounding_text',cap['sql'])
        self.assertEqual(prep.load_cases()['cases'][0]['profile'],prep.load_cases()['cases'][1]['profile'])
    def test_saved_a_replay_when_available(self):
        import json
        folder=ROOT.parent/'_temp/psych_v11_phase3b2a'
        if not (folder/'generate_A.json').exists():self.skipTest('Private local evidence unavailable')
        original=json.loads((folder/'generate_A.json').read_text(encoding='utf-8'))
        reference=json.loads((folder/'retrieve_AB.json').read_text(encoding='utf-8'))['reference_info']
        bundle=prep.prepare_bundle();payload=json.loads(prep.parameter_values(bundle['captures']['A']['parameters'])['hotels_data'])
        audit=prep.audit_generation(original,reference,payload,'A')
        self.assertNotIn('## 宿泊施設の提案',audit['text_after_guards'])
        self.assertNotIn('9:20',audit['text_after_guards'])
        self.assertEqual(audit['card_names'],[])

if __name__=='__main__':unittest.main()
