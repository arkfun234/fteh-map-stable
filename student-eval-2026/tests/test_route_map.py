"""Offline unit tests for the interactive 3D Fukui travel route map module.

Validates:
  - A' / B / C saved replay parsing, coordinate resolution, and distinctness
  - Day 1 / Day 2 separation and lodging_options separation (C)
  - Day trip suppression of lodging layer (A' and B)
  - Duplicate / round-trip stops preserved in chronological order
  - Unconfirmed coordinates never fabricated and never silently skipped as fake lines
  - Verified static opening hours lookup (Option B) + honest fallback when absent
  - HTML rendering safety & hover card elements without cloud/API calls
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent
SRC_DIR = APP_ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from itinerary_map_adapter import (
    build_map_plan,
    build_map_plan_from_v2,
    estimate_category_stay_minutes,
    load_coordinate_cache,
)
from route_map_view import render_route_map_html, render_v2_plan_section


class TestItineraryMapAdapter(unittest.TestCase):
    def setUp(self) -> None:
        self.aprime_path = REPO_ROOT / "_temp" / "psych_v11_phase3d" / "Aprime_final.md"
        self.b_path = REPO_ROOT / "_temp" / "psych_v11_phase3f" / "B_final.md"
        self.c_path = REPO_ROOT / "_temp" / "psych_v11_phase3g" / "C_final.md"

    def test_coordinate_cache_loaded_and_in_fukui_bounds(self) -> None:
        cache = load_coordinate_cache()
        self.assertGreater(len(cache.get("spots", {})), 800)
        self.assertGreaterEqual(len(cache.get("anchors", {})), 10)
        for sid, entry in list(cache["spots"].items())[:50]:
            self.assertTrue(35.30 <= entry["lat"] <= 36.35, f"Out-of-bounds lat for {sid}")
            self.assertTrue(135.40 <= entry["lng"] <= 136.90, f"Out-of-bounds lng for {sid}")
            self.assertEqual(entry["coordinate_source"], "gsi_address_search")

    def test_aprime_and_b_are_distinct_and_day_trip_has_no_lodging(self) -> None:
        a_text = self.aprime_path.read_text(encoding="utf-8")
        b_text = self.b_path.read_text(encoding="utf-8")

        plan_a = build_map_plan(a_text, source="replay", travel_request="5月 日帰り 公共交通機関")
        plan_b = build_map_plan(b_text, source="replay", travel_request="5月 日帰り 公共交通機関")

        self.assertNotEqual(plan_a["plan_id"], plan_b["plan_id"])
        self.assertEqual(plan_a["route_type"], "visit_order_only")
        self.assertEqual(plan_a["lodging_options"], [])
        self.assertEqual(plan_b["lodging_options"], [])
        self.assertEqual(len(plan_a["days"]), 1)
        self.assertEqual(len(plan_b["days"]), 1)

        a_names = [s["name"] for s in plan_a["days"][0]["stops"] if not s["is_transit_leg"]]
        b_names = [s["name"] for s in plan_b["days"][0]["stops"] if not s["is_transit_leg"]]

        # A' includes えい坊館; B omits it
        self.assertTrue(any("えい坊館" in n for n in a_names), f"Expected えい坊館 in A': {a_names}")
        self.assertFalse(any("えい坊館" in n for n in b_names), f"Did not expect えい坊館 in B: {b_names}")

        # Round trip to 福井駅 preserved (both departure and return present)
        self.assertGreaterEqual(sum(1 for n in a_names if "福井駅" in n), 2)
        self.assertGreaterEqual(sum(1 for n in b_names if "福井駅" in n), 2)

        # Eiheiji has verified coordinates AND verified static hours (Option B)
        eiheiji = next(s for s in plan_b["days"][0]["stops"] if s["spot_id"] == "detail_1089")
        self.assertEqual(eiheiji["coordinate_status"], "resolved")
        self.assertTrue(eiheiji["hours_verified_cache"])
        self.assertIn("8:30", eiheiji["hours_text"])
        self.assertTrue(eiheiji["official_description"])

    def test_c_multiday_and_three_lodging_options_separated(self) -> None:
        c_text = self.c_path.read_text(encoding="utf-8")
        plan_c = build_map_plan(c_text, source="replay", travel_request="5月 1泊2日 友人 公共交通機関")

        self.assertFalse(plan_c["is_day_trip"])
        self.assertEqual([d["day"] for d in plan_c["days"]], [1, 2])

        # Lodging options are separated into lodging_options (3 Awara ryokans)
        hotel_names = [h["name"] for h in plan_c["lodging_options"]]
        self.assertEqual(hotel_names, ["グランディア芳泉", "まつや千千", "べにや"])
        for h in plan_c["lodging_options"]:
            self.assertEqual(h["coordinate_status"], "resolved")
            self.assertIn("チェックイン", h["hours_text"])

        # None of the 3 alternative hotel names should be falsely inserted as itinerary visits
        all_stop_names = [
            s["name"] for d in plan_c["days"] for s in d["stops"]
        ]
        for hname in hotel_names:
            self.assertNotIn(hname, all_stop_names)

        # Day 2 includes 東尋坊 and returns to 福井駅
        day2_names = [s["name"] for s in plan_c["days"][1]["stops"] if not s["is_transit_leg"]]
        self.assertTrue(any("東尋坊" in n for n in day2_names), day2_names)
        self.assertTrue(any("福井駅" in n for n in day2_names), day2_names)

    def test_unknown_spot_marked_unconfirmed_and_breaks_fake_line(self) -> None:
        sample = """
### 【1日目】
#### 09:00 福井駅を出発
福井駅から出発します。

#### 10:00〜11:00 存在しない架空の秘密カフェで休憩
架空のスポットです。

#### 11:30〜13:00 大本山永平寺を拝観
永平寺を参拝します。
"""
        plan = build_map_plan(sample, source="replay", is_day_trip_override=True)
        stops = [s for s in plan["days"][0]["stops"] if not s["is_transit_leg"]]
        self.assertEqual(len(stops), 3)
        self.assertEqual(stops[0]["coordinate_status"], "resolved")
        self.assertEqual(stops[1]["coordinate_status"], "unconfirmed")
        self.assertIsNone(stops[1]["lat"])
        self.assertIsNone(stops[1]["lng"])
        self.assertIsNone(stops[1]["hours_text"])
        self.assertEqual(stops[2]["coordinate_status"], "resolved")

        # The segment bridging over the unconfirmed middle stop must flag gap_unconfirmed=True
        segs = plan["days"][0]["segments"]
        self.assertEqual(len(segs), 1)
        self.assertTrue(segs[0]["gap_unconfirmed"])
        self.assertEqual(plan["analysis"]["unconfirmed_stops"], 1)

    def test_pure_transit_leg_not_plotted_as_sightseeing_stop(self) -> None:
        sample = """
#### 09:45〜11:45 大本山永平寺を拝観
拝観します。

#### 14:15〜14:45 路線バスで永平寺口駅へ移動
バスで移動します。

#### 14:45〜16:30 えちぜん鉄道永平寺口駅周辺を散策
散策します。
"""
        plan = build_map_plan(sample, source="replay", is_day_trip_override=True)
        stops = plan["days"][0]["stops"]
        self.assertEqual(len(stops), 3)
        self.assertTrue(stops[1]["is_transit_leg"])
        self.assertEqual(stops[1]["kind"], "transport")
        self.assertIsNone(stops[1]["lat"])
        self.assertEqual(plan["analysis"]["transit_minutes_estimate"], 30)

    def test_render_html_contains_hover_card_and_disclaimers(self) -> None:
        b_text = self.b_path.read_text(encoding="utf-8")
        plan_b = build_map_plan(b_text, source="replay", is_day_trip_override=True)
        markup = render_route_map_html(plan_b)
        self.assertIn("hoverCard", markup)
        self.assertIn("cyberjapandata.gsi.go.jp/xyz/seamlessphoto", markup)
        self.assertIn("地図上の線は訪問順の目安です", markup)
        self.assertIn("大本山永平寺", markup)
        self.assertIn("8:30〜16:30", markup)

    def test_live_ai_period_format_three_days_and_open_end(self) -> None:
        sample = """
【1日目：福井タウンと永平寺の歴史】
午前（11:00～12:30）：福井駅到着・名物ランチ
福井駅に到着後、名物を楽しみます。
午後（12:45～13:30）：永平寺へ移動（計画上の目安：約30分～45分）
京福バスで向かいます。
午後（13:30～15:30）：大本山永平寺を参拝
禅の修行道場を拝観します。
夕方（16:30～17:30）：移動とチェックイン（計画上の目安：約45分）
バスで福井駅方面へ戻り、駅周辺の宿へチェックイン。

【2日目：勝山で恐竜体験】
午前（09:00～10:30）：えちぜん鉄道で勝山へ移動（計画上の目安：約1時間）
勝山駅へ向かいます。
午前～午後（10:30～13:30）：福井県立恐竜博物館・かつやま恐竜の森
恐竜の世界を鑑賞します。
午後（13:45～15:15）：道の駅 恐竜渓谷かつやまでランチ＆お土産選び
地元ランチを楽しみます。
午後～夕方（15:30～17:00）：あわら温泉へ移動（計画上の目安：約1時間15分～1時間30分）
あわら温泉にチェックインし、疲れを癒やします。

【3日目：東尋坊と海】
午前（10:15～12:00）：世界三大奇勝・東尋坊の絶景散策
断崖絶壁を散策します。
午後（13:45～15:00）：越前松島水族館へ（移動の目安：バスで約10分）
イルカショーやペンギンの散歩を見学します。
夕方（15:30～）：帰路へ
バスでJR芦原温泉駅へ向かい帰路につきます。

宿泊施設の提案
まつや千千
"""
        plan = build_map_plan(sample, source="live", travel_request="4月 2泊3日 公共交通機関")
        self.assertEqual([d["day"] for d in plan["days"]], [1, 2, 3])
        self.assertFalse(plan["is_day_trip"])
        all_stops = [s for d in plan["days"] for s in d["stops"] if not s["is_transit_leg"]]
        names = [s["name"] for s in all_stops]
        self.assertTrue(any("越前松島水族館" in n for n in names), names)
        self.assertTrue(any("道の駅" in n and "恐竜渓谷かつやま" in n for n in names), names)
        self.assertTrue(any("芦原温泉駅" in n for n in names), names)
        self.assertGreaterEqual(plan["analysis"]["resolved_map_stops"], 9)
        markup = render_route_map_html(plan)
        self.assertIn("day3", markup)

    def test_raw_gemini_markdown_bullet_bold_period_headings(self) -> None:
        raw_md = """
### **【1日目：福井タウンと永平寺】**
*   **午前（11:00～12:30）**：福井駅到着・名物ランチ
福井駅周辺でランチ。
*   **午後（13:30～15:30）**：大本山永平寺を参拝
永平寺を拝観します。

### **【2日目：勝山とあわら】**
1. **午前～午後（10:30～13:30）**：福井県立恐竜博物館
恐竜博物館を鑑賞します。
*   **午後～夕方（15:30～17:00）**：あわら温泉へ移動（目安：約1時間15分）
あわら温泉にチェックイン。

## 宿泊施設の提案
### まつや千千
"""
        plan = build_map_plan(raw_md, source="live", travel_request="4月 1泊2日 公共交通機関")
        self.assertEqual(plan["default_transport_profile"], "transit")
        car_plan = build_map_plan(raw_md, source="live", travel_request="4月 1泊2日 レンタカー・車")
        self.assertEqual(car_plan["default_transport_profile"], "car")
        self.assertEqual([d["day"] for d in plan["days"]], [1, 2])
        stops = [s for d in plan["days"] for s in d["stops"] if not s["is_transit_leg"]]
        self.assertEqual(len(stops), 4)
        self.assertEqual(plan["analysis"]["resolved_map_stops"], 4)
        markup = render_route_map_html(plan)
        self.assertIn("leg-gmaps-link", markup)
        self.assertIn("setStayHotelForNight", markup)

    def test_period_only_live_gemini_format_and_no_non_bmp_in_html(self) -> None:
        raw_live = """
### 【1日目：恐竜の世界を体感し、あわら温泉へ】
*   **午前：福井駅到着・福井駅前散策**
福井駅に到着後、ハピリン周辺を散策します。
昼食は福井駅前ハピリン周辺で越前おろしそばを楽しみましょう。
*   **午後：福井県立恐竜博物館へ移動**
えちぜん鉄道とバスを乗り継ぎます。
*   **午後：福井県立恐竜博物館・野外恐竜博物館の見学**
圧巻の恐竜骨格標本を見学します。
*   **夕方：あわら温泉へ移動**
あわら温泉街へ移動し、チェックインして温泉を満喫します。

### 【2日目：名勝・東尋坊の雄大な自然を満喫】
*   **午前：東尋坊へ移動・散策**
柱状節理の断崖絶壁を散策します。
*   **昼食：東尋坊周辺のグルメ**
新鮮な日本海の海の幸を味わいます。
*   **午後：越前松島水族館または三国湊エリア散策**
イルカショーや海の生き物を楽しみます。

### おすすめ宿泊施設
- 花の宿 福寿
- 清風荘
"""
        plan = build_map_plan(raw_live, source="live", travel_request="4月 1泊2日 公共交通機関")
        self.assertEqual([d["day"] for d in plan["days"]], [1, 2])
        stops = [s for d in plan["days"] for s in d["stops"] if not s["is_transit_leg"]]
        self.assertEqual(len(stops), 6)
        self.assertEqual(plan["analysis"]["resolved_map_stops"], 6)
        self.assertEqual(plan["analysis"]["unconfirmed_stops"], 0)
        kinds = [s["kind"] for s in stops]
        self.assertEqual(kinds, ["transport", "visit", "lodging", "visit", "meal", "visit"])
        markup = render_route_map_html(plan)
        # Ensure zero non-BMP surrogate pairs remain anywhere in emitted srcdoc HTML
        non_bmp = [ch for ch in markup if ord(ch) > 0xFFFF]
        self.assertEqual(non_bmp, [])
        self.assertIn("height: 840px;", markup)
        self.assertIn("btnExpandFrame", markup)
        self.assertIn("toggleIframeExpand", markup)
        self.assertIn("btnPopoutTab", markup)
        self.assertIn("openMapInNewTab", markup)

    def test_labeled_paren_time_period_only_headers_resolve_from_body(self) -> None:
        raw_live = """
### 【1日目：坂井・あわらの絶景と海の幸、名湯をめぐる旅路】
午前 (計画上の目安: 10:00〜12:00)
福井駅から車で北上し、東尋坊の迫力ある断崖絶壁を散策します。
昼食 (計画上の目安: 12:00〜13:00)
お昼は東尋坊周辺の飲食店街で名物の海の幸を堪能しましょう。春の鮮やかな魚介を使った海鮮丼が味わえます。
午後 (計画上の目安: 13:30〜15:30)
続いて越前松島水族館へ向かい、海の生き物たちを見学します。
夕方 (計画上の目安: 16:30〜18:00)
あわら温泉にチェックインし、温泉街でゆっくり過ごします。

### 【2日目：禅の心と恐竜】
午前 (計画上の目安: 09:30〜11:30)
大本山永平寺を参拝します。
午後 (計画上の目安: 13:00〜15:30)
福井県立恐竜博物館を見学して帰路につきます。
"""
        plan = build_map_plan(raw_live, source="live", travel_request="4月 1泊2日 自家用車")
        self.assertEqual([d["day"] for d in plan["days"]], [1, 2])
        self.assertEqual(plan["default_transport_profile"], "car")
        stops = [s for d in plan["days"] for s in d["stops"] if not s["is_transit_leg"]]
        self.assertEqual(len(stops), 6)
        self.assertEqual(plan["analysis"]["resolved_map_stops"], 6)
        self.assertEqual(plan["analysis"]["unconfirmed_stops"], 0)
        names = [s["name"] for s in stops]
        self.assertEqual(
            names,
            [
                "東尋坊",
                "東尋坊",
                "越前松島水族館",
                "あわら温泉「芦湯」",
                "大本山永平寺",
                "福井県立恐竜博物館",
            ],
        )
        kinds = [s["kind"] for s in stops]
        self.assertEqual(kinds, ["visit", "meal", "visit", "lodging", "visit", "visit"])
        self.assertEqual(stops[0]["arrival"], "10:00")
        self.assertEqual(stops[1]["arrival"], "12:00")

    def test_poetic_subheadings_resolve_body_spots_while_fake_stays_unconfirmed(self) -> None:
        raw_live = """
### 【1日目】
* **午前：大本山永平寺を参拝**
永平寺をじっくり見学します。
* **午後：永平寺町の文化体験から日本海方面へ**
永平寺町魅力発信交流施設えい坊館で体験を楽しみます。
* **夕方：あわら温泉へ移動**
あわら温泉にチェックイン。

### 【2日目】
* **午前：海の生きものとふれあう楽しい時間**
越前松島水族館でイルカショーを見学します。
* **午後：東尋坊の絶景**
東尋坊の断崖を散策。
"""
        plan = build_map_plan(raw_live, source="live", travel_request="4月 1泊2日 自家用車")
        stops = [s for d in plan["days"] for s in d["stops"] if not s["is_transit_leg"]]
        self.assertEqual(len(stops), 5)
        self.assertEqual(plan["analysis"]["unconfirmed_stops"], 0)
        names = [s["name"] for s in stops]
        self.assertEqual(names[1], "永平寺町魅力発信交流施設えい坊館")
        self.assertEqual(names[3], "越前松島水族館")

    def test_v2_api_response_adapts_anchors_candidates_hours_and_category_stays(self) -> None:
        v2_payload = {
            "plan_id": "v2-test-001",
            "transport_hint": "car",
            "plan": {"days": 2, "markdown": "2日間の旅"},
            "spots": [
                {
                    "id": "detail_1193",
                    "name": "福井県立恐竜博物館",
                    "lat": 36.082583,
                    "lng": 136.507124,
                    "category": "博物館・体験",
                    "opening_hours": "９：００〜１７：００（最終入館 16:30）",
                    "closed_days": "第2・4水曜",
                    "images": [{"url": "https://www.fuku-e.com/lsc/api/photo/?src=625"}],
                },
                {
                    "id": "detail_1476",
                    "name": "東尋坊",
                    "lat": 36.238192,
                    "lng": 136.125736,
                    "category": "自然・名勝",
                    "opening_hours": "終日散策可",
                    "closed_days": "年中無休",
                },
            ],
            "hotels": [
                {
                    "id": "hotel_hosen",
                    "name": "グランディア芳泉",
                    "city": "あわら市",
                    "area": "あわら湯のまち",
                    "onsen": True,
                    "lat": 36.2248,
                    "lng": 136.1912,
                    "checkin": "15:00",
                    "checkout": "10:00",
                },
                {
                    "id": "hotel_beniya",
                    "name": "べにや",
                    "city": "あわら市",
                    "area": "あわら湯のまち",
                    "onsen": True,
                    "lat": 36.2255,
                    "lng": 136.1920,
                    "checkin": "15:00",
                    "checkout": "11:00",
                },
            ],
            "destinations": [
                {"day": 1, "index": 0, "kind": "area", "name": "福井駅周辺", "time_slot": "morning", "lat": None, "lng": None},
                {"day": 1, "index": 1, "kind": "spot", "spot_id": "detail_1193", "name": "福井県立恐竜博物館", "time_slot": "afternoon"},
                {"day": 1, "index": 2, "kind": "hotel", "hotel_id": "hotel_hosen", "name": "グランディア芳泉", "candidate_group": "lodging_day1", "candidate_no": 1, "candidate_count": 2},
                {"day": 1, "index": 3, "kind": "hotel", "hotel_id": "hotel_beniya", "name": "べにや", "candidate_group": "lodging_day1", "candidate_no": 2, "candidate_count": 2},
                {"day": 2, "index": 0, "kind": "spot", "spot_id": "detail_1476", "name": "東尋坊", "time_slot": "morning"},
            ],
        }
        plan = build_map_plan_from_v2(v2_payload, travel_request="1泊2日")
        self.assertEqual(plan["source"], "v2_api")
        self.assertEqual(plan["default_transport_profile"], "car")
        self.assertFalse(plan["is_day_trip"])
        stops = [s for d in plan["days"] for s in d["stops"]]
        self.assertEqual([s["name"] for s in stops], ["福井駅周辺", "福井県立恐竜博物館", "東尋坊"])
        self.assertEqual(stops[0]["period_label"], "午前")
        self.assertEqual(stops[1]["period_label"], "午後")
        # Null area coordinates for 福井駅周辺 complemented via local 15 anchors
        self.assertEqual(stops[0]["coordinate_status"], "resolved")
        self.assertAlmostEqual(stops[0]["lat"], 36.061726, places=4)
        self.assertAlmostEqual(stops[0]["lng"], 136.222382, places=4)
        # Category-based default stays explicitly labeled 目安
        self.assertEqual(stops[1]["category_stay_minutes"], 90)
        self.assertIn("目安", stops[1]["stay_estimate_label"])
        self.assertEqual(stops[2]["category_stay_minutes"], 45)
        self.assertIn("目安", stops[2]["stay_estimate_label"])
        self.assertEqual(stops[1]["hours_closed"], "第2・4水曜")
        # candidate_group hotels separated into lodging_options, never linear stops
        self.assertEqual(len(plan["lodging_options"]), 2)
        self.assertEqual(plan["lodging_options"][0]["candidate_group"], "lodging_day1")
        # Rendered HTML contains v2 client hooks, quickstart profile fields, zero non-BMP chars, and zero hardcoded secrets
        markup = render_route_map_html(plan)
        self.assertEqual([ch for ch in markup if ord(ch) > 0xFFFF], [])
        self.assertNotIn('id="actV2Btn"', markup)
        self.assertIn("v2ApiBackdrop", markup)
        self.assertIn("v2GenderSel", markup)
        self.assertIn("v2HealthBtn", markup)
        self.assertIn("closed_days", markup)
        self.assertIn("time_slot", markup)
        self.assertIn("transport_hint", markup)
        self.assertIn("buildRouteFromV2Response", markup)
        self.assertIn("estimateCategoryStayMin", markup)
        self.assertIn('id="v2ApiKeyInp"', markup)
        self.assertNotIn('id="v2ApiKeyInp" class="v2-inp" type="password" value=', markup)
        self.assertTrue(callable(render_v2_plan_section))
        mins, lbl = estimate_category_stay_minutes("博物館", "恐竜博物館", "visit")
        self.assertEqual(mins, 90)
        self.assertIn("目安", lbl)
        plaza_mins, _ = estimate_category_stay_minutes("恐竜", "福井駅西口広場（恐竜広場）", "visit")
        self.assertEqual(plaza_mins, 30)
        info_mins, _ = estimate_category_stay_minutes("観光", "福井市観光案内所", "visit")
        self.assertEqual(info_mins, 30)
        self.assertIn("_parseJpClockToken", markup)
        self.assertIn("見学自由", markup)
        self.assertIn("isMidTransit", markup)
        self.assertIn("unmappedHotels", markup)
        self.assertIn("heroV2CtaBtn", markup)
        self.assertIn("guideToggleBtn", markup)
        self.assertIn("voicePlayBtn", markup)
        self.assertIn("initPlanGuideAndVoice", markup)


if __name__ == "__main__":
    unittest.main()
