"""Itinerary-to-map adapter for FTEH travel plans.

Parses a generated or replayed Japanese travel itinerary into a structured,
day-ordered, coordinate-verified map payload without calling any LLM or paid
external API. Strictly distinguishes:
  - verified physical coordinates (from local GSI cache) vs unconfirmed spots
  - active visit/meal/transport stops vs alternative lodging_options
  - visit-order straight/arc lines vs real road/transit routing
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import re
import unicodedata
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from closed_spots import closed_hotel_names, exclude_closed_hotels
from hotel_card_matching import is_lodging_heading, match_hotels, normalize_name
from trip_constraints import is_day_trip

APP_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = APP_ROOT.parent

FUKUI_LAT_MIN, FUKUI_LAT_MAX = 35.30, 36.35
FUKUI_LNG_MIN, FUKUI_LNG_MAX = 135.40, 136.90

# Day section headings such as:
#   ### 【1日目：荘厳な歴史に触れ、名湯あわら温泉へ】
#   ## 2日目
#   **Day 2**
_DAY_HEADING_RE = re.compile(
    r"^(?:#{1,6}\s*|\*\*)?(?:【\s*)?(?:第?\s*(\d+)\s*日目|Day\s*(\d+))",
    re.IGNORECASE,
)

# Timed item headings in generated plans:
#   #### 09:40～11:30 大本山永平寺
#   #### 9:00　福井駅を出発
#   **10:45〜13:00 大本山永平寺を参拝**
_TIMED_HEADING_RE = re.compile(
    r"^(?:#{2,6}\s+|\*\*)(\d{1,2}:\d{2})(?:\s*[〜～~\-－]\s*(\d{1,2}:\d{2}))?[\s　]+(.+?)(?:\*\*)?\s*$"
)

# Fallback timed bullets if a plan has no detailed timed headings:
#   * 09:40～11:30　大本山永平寺を参拝
_TIMED_BULLET_RE = re.compile(
    r"^[\*\-・]\s+(\d{1,2}:\d{2})(?:\s*[〜～~\-－]\s*(\d{1,2}:\d{2}))?[\s　]+(.+?)\s*$"
)

_NON_ITINERARY_SECTION_RE = re.compile(
    r"^(?:#{1,6}\s*|【)(?:旅のポイント|旅行のポイント|注意事項|観光スポット|ギャラリー|アンケート|おすすめ宿泊|宿泊施設)"
)

# Well-known alias phrases -> canonical spot id or anchor id
_EXPLICIT_ALIASES: List[Tuple[str, str, str]] = [
    # (normalized_keyword, target_type: 'spot'|'anchor', target_id)
    ("大本山永平寺", "spot", "detail_1089"),
    ("永平寺参ろーど", "spot", "detail_5212"),
    ("永平寺町魅力発信交流施設えい坊館", "spot", "detail_5127"),
    ("えい坊館", "spot", "detail_5127"),
    ("永平寺門前", "anchor", "area_eiheiji_monzen"),
    ("えちぜん鉄道永平寺口駅", "spot", "detail_5228"),
    ("永平寺口駅", "spot", "detail_5228"),
    ("旧京都電燈古市変電所", "spot", "detail_5228"),
    ("レンガ館", "spot", "detail_5228"),
    ("越前松島水族館", "spot", "detail_1459"),
    ("あわら温泉「芦湯」", "spot", "detail_1589"),
    ("芦湯", "spot", "detail_1589"),
    ("あわら湯のまち駅", "anchor", "station_awara_yunomachi"),
    ("あわら湯のまち", "anchor", "station_awara_yunomachi"),
    ("芦原温泉駅", "anchor", "station_awara_onsen"),
    ("東尋坊", "spot", "detail_1476"),
    ("三国港駅", "anchor", "station_mikuni_minato"),
    ("三国湊", "anchor", "area_mikuni_minato"),
    ("三国駅", "anchor", "area_mikuni_minato"),
    ("福井県立恐竜博物館", "spot", "detail_1193"),
    ("恐竜博物館", "spot", "detail_1193"),
    ("一乗谷朝倉氏遺跡", "spot", "detail_1002"),
    ("越前大野城", "spot", "detail_1004"),
    ("丸岡城", "spot", "detail_1018"),
    ("レインボーライン山頂公園", "spot", "detail_1330"),
    ("三方五湖レインボーライン", "spot", "detail_1330"),
    ("三方五湖", "spot", "detail_1506"),
    ("氣比神宮", "spot", "detail_1062"),
    ("気比神宮", "spot", "detail_1062"),
    ("気比の松原", "spot", "detail_1471"),
    ("日本海さかな街", "spot", "detail_1408"),
    ("敦賀駅", "anchor", "station_tsuruga"),
    ("越前たけふ駅", "anchor", "station_echizen_takefu"),
    ("武生駅", "anchor", "station_takefu"),
    ("鯖江駅", "anchor", "station_sabae"),
    ("勝山駅", "anchor", "station_katsuyama"),
    ("越前大野駅", "anchor", "station_echizen_ono"),
    ("小浜駅", "anchor", "station_obama"),
    ("三方駅", "anchor", "station_mikata"),
    ("福井駅前", "anchor", "station_fukui"),
    ("福井駅", "anchor", "station_fukui"),
]


def _is_valid_fukui_coord(lat: Any, lng: Any) -> bool:
    try:
        la = float(lat)
        lo = float(lng)
    except (TypeError, ValueError):
        return False
    if not (math.isfinite(la) and math.isfinite(lo)):
        return False
    return (FUKUI_LAT_MIN <= la <= FUKUI_LAT_MAX) and (FUKUI_LNG_MIN <= lo <= FUKUI_LNG_MAX)


def _haversine_km(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(min(1.0, math.sqrt(a)))


def _bearing_deg(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lng2 - lng1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    return (math.degrees(math.atan2(y, x)) + 360.0) % 360.0


def _parse_minutes(hhmm: Optional[str]) -> Optional[int]:
    if not hhmm:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm.strip())
    if not m:
        return None
    h, mi = int(m.group(1)), int(m.group(2))
    if 0 <= h <= 29 and 0 <= mi <= 59:
        return h * 60 + mi
    return None


def _format_hhmm(hhmm: Optional[str]) -> Optional[str]:
    if not hhmm:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", hhmm.strip())
    if not m:
        return None
    return f"{int(m.group(1)):02d}:{int(m.group(2)):02d}"


@lru_cache(maxsize=1)
def load_spots_catalog() -> Dict[str, Dict[str, Any]]:
    path = APP_ROOT / "data" / "spots_from_bigquery.json"
    if not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8"))
    return {row["id"]: row for row in rows if row.get("id")}


@lru_cache(maxsize=1)
def load_coordinate_cache() -> Dict[str, Any]:
    path = APP_ROOT / "data" / "spot_coordinates_cache.json"
    if not path.is_file():
        return {"spots": {}, "anchors": {}}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_hours_cache() -> Dict[str, Any]:
    path = APP_ROOT / "data" / "spot_hours_cache.json"
    if not path.is_file():
        return {"spots": {}, "disclaimer": ""}
    return json.loads(path.read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def load_photo_index() -> List[Tuple[str, str]]:
    """Load official Fukui photo title -> URL index from repo root CSV."""
    candidates = [
        REPO_ROOT / "fukui_photos_final_title_url.csv",
        APP_ROOT / "data" / "fukui_photos_final_title_url.csv",
    ]
    rows: List[Tuple[str, str]] = []
    for path in candidates:
        if path.is_file():
            with path.open("r", encoding="utf-8-sig", newline="") as f:
                reader = csv.DictReader(f)
                for row in reader:
                    title = (row.get("title") or "").strip()
                    url = (row.get("image_url") or "").strip()
                    if title and url.startswith(("https://", "http://")):
                        rows.append((normalize_name(title), url))
            break
    return rows


def _find_photo_url(
    spot_name: str,
    live_images: Optional[Sequence[Dict[str, Any]]] = None,
    image_groups: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Optional[str]:
    norm = normalize_name(spot_name)
    if not norm:
        return None
    # Remove common prefix like 大本山 / えちぜん鉄道 / 福井県立 for flexible photo lookup
    short_norm = re.sub(r"^(?:大本山|福井県立|えちぜん鉄道|JR|北陸新幹線)", "", norm)
    search_keys = [k for k in dict.fromkeys([norm, short_norm]) if len(k) >= 2]

    # 1. Prefer images returned by the current live generation
    if live_images:
        for img in live_images:
            if not isinstance(img, dict):
                continue
            title = normalize_name(str(img.get("name") or img.get("title") or ""))
            url = str(img.get("url") or "")
            if url.startswith(("https://", "http://")) and any(k in title for k in search_keys):
                return url

    if image_groups:
        for group_name, items in image_groups.items():
            gn = normalize_name(str(group_name))
            for item in items or []:
                url = str(item.get("url") or "")
                cap = normalize_name(str(item.get("caption") or ""))
                if url.startswith(("https://", "http://")) and any(
                    (k in gn or k in cap) for k in search_keys
                ):
                    return url

    # 2. Local official fuku-e.com photo index (4,665 photos)
    photo_rows = load_photo_index()
    for key in search_keys:
        for p_title, p_url in photo_rows:
            if p_title == key or key in p_title:
                return p_url
    return None


def _strip_lodging_and_footer(text: str) -> str:
    """Return only the itinerary body before lodging recommendations / footer."""
    lines = text.splitlines()
    kept: List[str] = []
    for line in lines:
        s = line.strip()
        if is_lodging_heading(s):
            break
        if _NON_ITINERARY_SECTION_RE.match(s):
            break
        kept.append(line)
    return "\n".join(kept)


def _extract_raw_timed_blocks(itinerary_text: str) -> List[Dict[str, Any]]:
    """Extract day-ordered timed blocks from Japanese itinerary markdown."""
    lines = itinerary_text.splitlines()

    def _scan(pattern: re.Pattern) -> List[Dict[str, Any]]:
        blocks: List[Dict[str, Any]] = []
        current_day = 1
        current_block: Optional[Dict[str, Any]] = None

        for raw_line in lines:
            s = raw_line.strip()
            if not s:
                continue

            dm = _DAY_HEADING_RE.match(s)
            if dm:
                day_num = int(dm.group(1) or dm.group(2))
                if day_num >= 1:
                    current_day = day_num
                current_block = None
                continue

            if s.startswith("---") or s.startswith("※"):
                continue

            tm = pattern.match(s)
            if tm:
                arrival = _format_hhmm(tm.group(1))
                departure = _format_hhmm(tm.group(2))
                title = tm.group(3).strip().strip("*").strip()
                current_block = {
                    "day": current_day,
                    "arrival": arrival,
                    "departure": departure,
                    "title": title,
                    "body_lines": [],
                }
                blocks.append(current_block)
            elif current_block is not None:
                # Stop appending to current block if a new top-level heading appears
                if re.match(r"^#{1,3}\s+", s):
                    current_block = None
                else:
                    current_block["body_lines"].append(s)
        return blocks

    blocks = _scan(_TIMED_HEADING_RE)
    if len(blocks) < 2:
        blocks = _scan(_TIMED_BULLET_RE)
    return blocks


def _classify_kind(title: str, body: str, matched_kind: Optional[str]) -> Tuple[str, bool]:
    """Classify stop kind and whether it is purely an in-between transit leg."""
    t_norm = normalize_name(title)
    has_sightseeing_verb = any(
        w in t_norm for w in ("散策", "見学", "拝観", "参拝", "巡り", "鑑賞", "体験", "観光", "お買い物")
    )
    has_meal_word = any(w in t_norm for w in ("昼食", "ランチ", "夕食", "朝食", "グルメ", "そば", "食事", "カフェ"))
    has_rest_word = any(w in t_norm for w in ("休憩", "ひと休み"))
    has_lodging_depart = any(w in t_norm for w in ("宿泊施設を出発", "宿を出発", "ホテルを出発", "チェックアウト"))
    has_station_depart_or_arrive = any(
        w in t_norm for w in ("を出発", "へ到着", "に到着", "帰着", "解散")
    )
    has_transit_move = any(
        w in t_norm for w in ("へ移動", "で移動", "に乗車し", "バスで", "鉄道で", "電車で")
    )

    if has_lodging_depart:
        return "lodging", False
    if has_meal_word and not has_sightseeing_verb:
        return "meal", False
    if has_transit_move and not has_sightseeing_verb and not has_meal_word:
        return "transport", True
    if has_station_depart_or_arrive and not has_sightseeing_verb and not has_meal_word:
        return "transport", False
    if has_rest_word and not has_sightseeing_verb:
        return "rest", False
    if matched_kind in ("visit", "meal", "rest", "transport", "lodging"):
        return matched_kind, False
    return "visit", False


def _resolve_place(
    title: str,
    body: str,
    spots_catalog: Dict[str, Dict[str, Any]],
    coord_cache: Dict[str, Any],
    grounding_spot_names: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Conservatively match a timed stop title/body to a verified Fukui spot or anchor."""
    t_norm = normalize_name(title)
    b_norm = normalize_name(body)
    spots_coords = coord_cache.get("spots", {})
    anchors_coords = coord_cache.get("anchors", {})
    grounding_norms = {normalize_name(n) for n in (grounding_spot_names or []) if n}

    def _from_spot(sid: str) -> Dict[str, Any]:
        spot = spots_catalog.get(sid, {})
        c = spots_coords.get(sid)
        lat = c.get("lat") if c else None
        lng = c.get("lng") if c else None
        if not _is_valid_fukui_coord(lat, lng):
            lat, lng = None, None
        return {
            "spot_id": sid,
            "name": spot.get("name") or title,
            "kind_hint": "visit",
            "lat": lat,
            "lng": lng,
            "coordinate_source": c.get("coordinate_source") if (c and lat is not None) else None,
            "address": spot.get("address"),
            "area": spot.get("area"),
            "category": spot.get("category"),
            "official_description": spot.get("description"),
            "official_url": spot.get("url") or (spot.get("website") or "").split(",")[0] or None,
        }

    def _from_anchor(aid: str) -> Dict[str, Any]:
        a = anchors_coords.get(aid)
        if not a:
            return {
                "spot_id": aid,
                "name": title,
                "kind_hint": "transport",
                "lat": None,
                "lng": None,
                "coordinate_source": None,
                "address": None,
                "area": None,
                "category": None,
                "official_description": None,
                "official_url": None,
            }
        lat = a.get("lat")
        lng = a.get("lng")
        if not _is_valid_fukui_coord(lat, lng):
            lat, lng = None, None
        return {
            "spot_id": aid,
            "name": a.get("name") or title,
            "kind_hint": a.get("kind") or "transport",
            "lat": lat,
            "lng": lng,
            "coordinate_source": a.get("coordinate_source") if lat is not None else None,
            "address": a.get("address"),
            "area": a.get("area"),
            "category": "交通・エリア拠点" if a.get("kind") == "transport" else "エリア",
            "official_description": None,
            "official_url": None,
        }

    # 1. Explicit curated aliases in title (longest-first deterministic priority)
    for kw, target_type, target_id in _EXPLICIT_ALIASES:
        if normalize_name(kw) in t_norm:
            return _from_spot(target_id) if target_type == "spot" else _from_anchor(target_id)

    # 2. Exact / substring match in official 932-spot catalog (title only, length >= 3)
    title_candidates: List[Tuple[int, int, str]] = []
    for sid, spot in spots_catalog.items():
        sname = spot.get("name") or ""
        sn = normalize_name(sname)
        if len(sn) < 3:
            continue
        if sn in t_norm:
            boost = 1 if sn in grounding_norms else 0
            title_candidates.append((boost, len(sn), sid))
    if title_candidates:
        title_candidates.sort(reverse=True)
        return _from_spot(title_candidates[0][2])

    # 3. Check anchors aliases in title
    for aid, anchor in anchors_coords.items():
        names = [anchor.get("name", "")] + list(anchor.get("aliases") or [])
        for nm in names:
            nn = normalize_name(str(nm))
            if len(nn) >= 3 and nn in t_norm:
                return _from_anchor(aid)

    # 4. Special conservative body fallback ONLY for "宿泊施設を出発" where the
    # departure sentence names a verified station/area (e.g. "あわら湯のまち駅から...")
    if any(w in t_norm for w in ("宿泊施設を出発", "宿を出発", "ホテルを出発")):
        first_sentence = re.split(r"[。！？\n]", body)[0] if body else ""
        fs_norm = normalize_name(first_sentence)
        for kw, target_type, target_id in _EXPLICIT_ALIASES:
            if normalize_name(kw) in fs_norm:
                res = _from_spot(target_id) if target_type == "spot" else _from_anchor(target_id)
                res["name"] = f"宿泊施設周辺（{res['name']}）"
                res["kind_hint"] = "lodging"
                return res

    # 5. Conservative unconfirmed fallback (never invent coordinates!)
    cleaned_title = re.sub(
        r"(?:を拝観|を参拝|を散策|でのんびり.*|で昼食.*|で海の幸.*|を出発|へ到着|に到着|へ移動|で移動)$",
        "",
        title,
    ).strip()
    return {
        "spot_id": None,
        "name": cleaned_title or title,
        "kind_hint": "visit",
        "lat": None,
        "lng": None,
        "coordinate_source": None,
        "address": None,
        "area": None,
        "category": None,
        "official_description": None,
        "official_url": None,
    }


def _clean_reason(body_lines: Sequence[str], max_chars: int = 180) -> str:
    joined = " ".join(
        re.sub(r"^\*\s+", "", ln).replace("**", "").strip()
        for ln in body_lines
        if ln.strip() and not ln.strip().startswith("※")
    )
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) > max_chars:
        return joined[: max_chars - 1].rstrip() + "…"
    return joined


def _build_lodging_options(
    recommendation_text: str,
    is_day_trip_flag: bool,
    matched_hotels: Optional[Sequence[Dict[str, Any]]],
    coord_cache: Dict[str, Any],
    spots_catalog: Dict[str, Dict[str, Any]],
) -> List[Dict[str, Any]]:
    if is_day_trip_flag:
        return []

    if matched_hotels is None:
        hotels_path = APP_ROOT / "src" / "hotels.json"
        if not hotels_path.is_file():
            return []
        hotels = json.loads(hotels_path.read_text(encoding="utf-8"))
        hotels, _ = exclude_closed_hotels(hotels, closed_hotel_names())
        matched_hotels, _ = match_hotels(recommendation_text, hotels)

    spots_coords = coord_cache.get("spots", {})
    anchors_coords = coord_cache.get("anchors", {})
    options: List[Dict[str, Any]] = []

    for idx, h in enumerate(matched_hotels or [], start=1):
        sid = h.get("spot_id")
        lat, lng, coord_source = None, None, None
        address = None

        if sid and sid in spots_coords:
            c = spots_coords[sid]
            if _is_valid_fukui_coord(c.get("lat"), c.get("lng")):
                lat, lng = c["lat"], c["lng"]
                coord_source = c.get("coordinate_source")
            if sid in spots_catalog:
                address = spots_catalog[sid].get("address")

        # Do NOT invent coordinates if hotel has no verified spot_id match
        checkin = h.get("checkin") or "要確認"
        checkout = h.get("checkout") or "要確認"
        options.append(
            {
                "order": idx,
                "spot_id": sid,
                "name": h.get("name") or "",
                "kind": "lodging_option",
                "city": h.get("city") or "",
                "area": h.get("area") or "",
                "type": h.get("type") or "宿泊施設",
                "onsen": bool(h.get("onsen")),
                "checkin": checkin,
                "checkout": checkout,
                "hours_text": f"チェックイン {checkin} ／ チェックアウト {checkout}",
                "hours_closed": "最新料金・空室は公式サイトをご確認ください",
                "hours_source": h.get("homepage") or None,
                "official_description": h.get("official_description") or "",
                "address": address or f"{h.get('city', '')} {h.get('area', '')}".strip(),
                "homepage": h.get("homepage") or "",
                "maps_url": h.get("mapsUrl") or "",
                "photo_url": h.get("imageUrl") or _find_photo_url(h.get("name") or ""),
                "lat": lat,
                "lng": lng,
                "coordinate_source": coord_source,
                "coordinate_status": "resolved" if lat is not None else "unconfirmed",
            }
        )
    return options


def _compute_analysis(days: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Compute transparent spatial & schedule summary metrics (straight-line only)."""
    total_stops = 0
    resolved_stops = 0
    unconfirmed_stops = 0
    stay_minutes_total = 0
    transit_minutes_total = 0
    day_summaries: List[Dict[str, Any]] = []
    total_straight_km = 0.0
    backtrack_warnings: List[str] = []

    for d in days:
        stops = d["stops"]
        day_num = d["day"]
        day_resolved_pts: List[Dict[str, Any]] = []
        day_segments: List[Dict[str, Any]] = []
        day_km = 0.0

        prev_resolved: Optional[Dict[str, Any]] = None
        had_unconfirmed_between = False

        for s in stops:
            total_stops += 1
            mins = s.get("stay_minutes") or 0
            if s.get("is_transit_leg"):
                transit_minutes_total += mins
                continue

            if s.get("coordinate_status") == "resolved":
                resolved_stops += 1
                stay_minutes_total += mins
                day_resolved_pts.append(s)
                if prev_resolved is not None:
                    # Skip zero-length segment if consecutive stop is at identical coord
                    dist = _haversine_km(
                        prev_resolved["lat"], prev_resolved["lng"], s["lat"], s["lng"]
                    )
                    if not had_unconfirmed_between:
                        day_km += dist
                    day_segments.append(
                        {
                            "from_order": prev_resolved["order"],
                            "to_order": s["order"],
                            "from_name": prev_resolved["name"],
                            "to_name": s["name"],
                            "from_coord": [prev_resolved["lng"], prev_resolved["lat"]],
                            "to_coord": [s["lng"], s["lat"]],
                            "straight_km": round(dist, 2),
                            "gap_unconfirmed": had_unconfirmed_between,
                        }
                    )
                prev_resolved = s
                had_unconfirmed_between = False
            else:
                unconfirmed_stops += 1
                stay_minutes_total += mins
                had_unconfirmed_between = True

        # Check sharp backtracking (>135 deg reversal across >1.5 km segments)
        valid_segs = [seg for seg in day_segments if not seg["gap_unconfirmed"] and seg["straight_km"] >= 1.5]
        for i in range(len(valid_segs) - 1):
            s1, s2 = valid_segs[i], valid_segs[i + 1]
            b1 = _bearing_deg(s1["from_coord"][1], s1["from_coord"][0], s1["to_coord"][1], s1["to_coord"][0])
            b2 = _bearing_deg(s2["from_coord"][1], s2["from_coord"][0], s2["to_coord"][1], s2["to_coord"][0])
            diff = abs(b1 - b2)
            angle = min(diff, 360.0 - diff)
            # Exclude final return to departure station from backtrack warning
            is_return_home = (i == len(valid_segs) - 2) and (s2["to_name"] == valid_segs[0]["from_name"])
            if angle >= 135.0 and not is_return_home:
                backtrack_warnings.append(
                    f"{day_num}日目：{s1['to_name']}→{s2['to_name']}付近に折り返し傾向（直線方向ベース）"
                )

        d["segments"] = day_segments
        total_straight_km += day_km
        day_summaries.append(
            {
                "day": day_num,
                "stop_count": len([s for s in stops if not s.get("is_transit_leg")]),
                "resolved_count": len(day_resolved_pts),
                "straight_distance_km": round(day_km, 2),
            }
        )

    return {
        "total_items": total_stops,
        "resolved_map_stops": resolved_stops,
        "unconfirmed_stops": unconfirmed_stops,
        "total_straight_distance_km": round(total_straight_km, 2),
        "stay_minutes_estimate": stay_minutes_total,
        "transit_minutes_estimate": transit_minutes_total,
        "distance_note": "直線距離ベース（空間分布の参考指標であり、実際の道路距離・公共交通所要時間ではありません）",
        "backtrack_notes": backtrack_warnings,
        "days": day_summaries,
    }


def build_map_plan(
    recommendation_text: str,
    *,
    source: str = "replay",
    plan_id: Optional[str] = None,
    travel_request: str = "",
    is_day_trip_override: Optional[bool] = None,
    matched_hotels: Optional[Sequence[Dict[str, Any]]] = None,
    grounding_spot_names: Optional[Sequence[str]] = None,
    live_images: Optional[Sequence[Dict[str, Any]]] = None,
    image_groups: Optional[Dict[str, List[Dict[str, Any]]]] = None,
    source_label: str = "",
) -> Dict[str, Any]:
    """Build the standardized itinerary map payload from a recommendation result."""
    text = recommendation_text or ""
    fingerprint = plan_id or hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    day_trip_flag = (
        bool(is_day_trip_override)
        if is_day_trip_override is not None
        else (is_day_trip(travel_request) if travel_request else ("日帰り" in text[:400] and "1泊" not in text[:400] and "2日目" not in text))
    )

    spots_catalog = load_spots_catalog()
    coord_cache = load_coordinate_cache()
    hours_cache = load_hours_cache()
    hours_spots = hours_cache.get("spots", {})

    itinerary_body = _strip_lodging_and_footer(text)
    raw_blocks = _extract_raw_timed_blocks(itinerary_body)

    days_map: Dict[int, List[Dict[str, Any]]] = {}
    global_map_order = 0

    for block in raw_blocks:
        day_num = block["day"]
        title = block["title"]
        body_text = "\n".join(block["body_lines"])
        resolved = _resolve_place(
            title,
            body_text,
            spots_catalog,
            coord_cache,
            grounding_spot_names=grounding_spot_names,
        )
        kind, is_transit_leg = _classify_kind(title, body_text, resolved.get("kind_hint"))

        arr_m = _parse_minutes(block["arrival"])
        dep_m = _parse_minutes(block["departure"])
        stay_minutes = (dep_m - arr_m) if (arr_m is not None and dep_m is not None and dep_m > arr_m) else None

        sid = resolved.get("spot_id")
        hours_entry = hours_spots.get(sid) if sid else None
        if hours_entry:
            hours_text = hours_entry.get("hours")
            hours_closed = hours_entry.get("closed")
            hours_source = hours_entry.get("source")
            hours_verified = True
        else:
            hours_text = None
            hours_closed = None
            hours_source = resolved.get("official_url")
            hours_verified = False

        if not is_transit_leg:
            global_map_order += 1

        lat = resolved.get("lat")
        lng = resolved.get("lng")
        coord_status = (
            "transit_segment"
            if is_transit_leg
            else ("resolved" if (lat is not None and lng is not None) else "unconfirmed")
        )

        photo_url = None
        if not is_transit_leg:
            photo_url = _find_photo_url(
                resolved["name"], live_images=live_images, image_groups=image_groups
            )

        stop_obj = {
            "order": global_map_order if not is_transit_leg else None,
            "day": day_num,
            "spot_id": sid,
            "name": resolved["name"],
            "title": title,
            "kind": kind,
            "is_transit_leg": is_transit_leg,
            "lat": lat if not is_transit_leg else None,
            "lng": lng if not is_transit_leg else None,
            "coordinate_source": resolved.get("coordinate_source") if not is_transit_leg else None,
            "coordinate_status": coord_status,
            "arrival": block["arrival"],
            "departure": block["departure"],
            "stay_minutes": stay_minutes,
            "reason": _clean_reason(block["body_lines"]),
            "official_description": resolved.get("official_description") or "",
            "address": resolved.get("address") or "",
            "area": resolved.get("area") or "",
            "category": resolved.get("category") or "",
            "official_url": resolved.get("official_url") or "",
            "hours_text": hours_text,
            "hours_closed": hours_closed,
            "hours_source": hours_source,
            "hours_verified_cache": hours_verified,
            "photo_url": photo_url,
        }
        days_map.setdefault(day_num, []).append(stop_obj)

    days_list = [{"day": d_num, "stops": days_map[d_num]} for d_num in sorted(days_map.keys())]

    lodging_options = _build_lodging_options(
        text,
        is_day_trip_flag=day_trip_flag,
        matched_hotels=matched_hotels,
        coord_cache=coord_cache,
        spots_catalog=spots_catalog,
    )

    analysis = _compute_analysis(days_list)

    return {
        "plan_id": fingerprint,
        "source": source,
        "source_label": source_label
        or ("保存済みサンプル（履歴回放）" if source == "replay" else "今回の生成プラン"),
        "is_day_trip": day_trip_flag,
        "days": days_list,
        "lodging_options": lodging_options,
        "route_geometry": None,
        "route_type": "visit_order_only",
        "route_disclaimer": "地図上の線は訪問順の目安です（実道路ルート・運行時刻表ではありません）",
        "hours_disclaimer": hours_cache.get(
            "disclaimer",
            "営業時間・拝観時間は季節や行事により変動します。必ず公式サイトで最新情報をご確認ください。",
        ),
        "analysis": analysis,
    }
