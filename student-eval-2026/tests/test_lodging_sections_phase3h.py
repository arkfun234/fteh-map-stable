import json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'src'));sys.path.insert(0,str(ROOT/'scripts'))
import hotel_card_matching as h
class LodgingRegression(unittest.TestCase):
    hotels=[{'name':'テスト宿甲'},{'name':'テスト宿乙'}]
    def test_title_variants(self):
        for title in ('## 宿泊施設の提案','### 宿泊施設のご提案','■ 宿泊施設','【宿泊施設の提案】','**宿泊施設の提案**','#### 🏨 おすすめ宿泊施設','## 宿泊先の紹介 ##'):
            self.assertTrue(h.is_lodging_heading(title),title)
    def test_actions_never_titles(self):
        for text in ('09:30 宿泊施設を出発','宿泊施設に到着','ホテルへ移動','宿泊施設から帰る'):
            for style in ('## {}','**{}**','【{}】'):
                self.assertFalse(h.is_lodging_heading(style.format(text)))
    def test_multiple_days_and_section_boundary(self):
        text='## 1日目\n**宿泊施設に到着**\nテスト宿乙\n## 2日目\n**09:30 宿泊施設を出発**\n## 宿泊施設の提案\n### テスト宿甲\n紹介\n## 注意事項\nテスト宿乙'
        self.assertEqual([x['name'] for x in h.match_hotels(text,self.hotels)[0]],['テスト宿甲'])
    def test_no_section_no_incidental_cards(self):
        for text in ('## 日帰り\nテスト宿甲の前を通ります','**09:30 宿泊施設を出発**\nテスト宿乙','## ホテルへ移動\nテスト宿甲'):
            self.assertEqual(h.match_hotels(text,self.hotels)[0],[])
    def test_order_and_normalization(self):
        text='## 宿泊施設の提案\n### テスト 宿乙\n### テスト宿甲'
        self.assertEqual([x['name'] for x in h.match_hotels(text,self.hotels)[0]],['テスト宿乙','テスト宿甲'])
    def test_shared_unlisted_guard_ignores_itinerary(self):
        text='**09:30 宿泊施設を出発**\n## 観光\n説明\n## 宿泊施設の提案\n### 存在しない合成旅館\n誤情報\n### テスト宿甲\n紹介'
        self.assertEqual(h.find_unlisted_section_names(text,self.hotels),['存在しない合成旅館'])
        cleaned,removed=h.remove_unlisted_lodging_blocks(text,self.hotels)
        self.assertEqual(removed,['存在しない合成旅館']);self.assertIn('09:30',cleaned);self.assertIn('テスト宿甲',cleaned)
    def test_closed_filter_still_applies_before_matching(self):
        from closed_spots import exclude_closed_hotels
        allowed,_=exclude_closed_hotels(self.hotels,['テスト宿乙'])
        self.assertEqual([x['name'] for x in h.match_hotels('## 宿泊施設の提案\n### テスト宿乙\n### テスト宿甲',allowed)[0]],['テスト宿甲'])
    def saved(self,name):
        path=ROOT.parent/'_temp/psych_v11_phase3g'/name
        if not path.exists():self.skipTest('Local historical evidence unavailable')
        return path.read_text(encoding='utf-8')
    def test_complete_c_raw_and_final(self):
        hotels=json.loads((ROOT/'src/hotels.json').read_text(encoding='utf-8'))
        for name in ('C_raw.md','C_final.md'):
            found,fb=h.match_hotels(self.saved(name),hotels)
            self.assertEqual([x['name'] for x in found],['グランディア芳泉','まつや千千','べにや']);self.assertFalse(fb)
    def test_streamlit_actual_cards_from_saved_complete_c(self):
        import test_psych_v11_phase2a as ui
        context=ui.PageTests();context.setUp()
        try:
            context.generator.return_value={'text':self.saved('C_final.md'),'images':[]}
            app=ui.page(False);app.query_params['page']='profile';app.run();ui.enter_profile(app)
            self.assertFalse(list(app.exception))
            cards=[str(e.value) for e in app.markdown if str(e.value).startswith('**') and '♨️ 温泉あり' in str(e.value)]
            self.assertEqual([v.split('**')[1] for v in cards],['グランディア芳泉','まつや千千','べにや'])
        finally:context.tearDown()
if __name__=='__main__':unittest.main()
