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

from itinerary_map_adapter import build_map_plan, load_coordinate_cache
from route_map_view import render_route_map_html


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


if __name__ == "__main__":
    unittest.main()
