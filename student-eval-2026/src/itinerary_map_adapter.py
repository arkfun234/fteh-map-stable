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
_TIME_OF_DAY_WORDS = r"(?:早朝|朝|午前中?|お昼|昼前?|昼食|昼|ランチ|日中|午後|夕方|夕食|夜|夜間|深夜)"
_TIME_OF_DAY_PREFIX_RE = re.compile(
    rf"^{_TIME_OF_DAY_WORDS}(?:\s*[〜～~\-－・]\s*{_TIME_OF_DAY_WORDS})?$"
)
_GENERIC_TIME_MEAL_TITLE_RE = re.compile(
    rf"^(?:{_TIME_OF_DAY_WORDS}(?:\s*[〜～~\-－・]\s*{_TIME_OF_DAY_WORDS})?(?:の?(?:観光|散策|見学|食事|移動|グルメ))?|自由行動|フリータイム|自由散策|チェックイン)$"
)

_DAY_HEADING_RE = re.compile(
    r"^(?:【\s*)?(?:第?\s*(\d+)\s*日目|Day\s*(\d+))",
    re.IGNORECASE,
)

# Normalized (markdown-stripped) timed patterns:
# 1) "09:40〜11:30 大本山永平寺" / "11:00～12:30：福井駅到着"
_TIMED_PLAIN_START_RE = re.compile(
    r"^(\d{1,2}:\d{2})\s*頃?(?:\s*[〜～~\-－]\s*(\d{1,2}:\d{2})?\s*頃?)?(?:\s*[:：]|[\s　]+)\s*(.+?)\s*$"
)
# 2) "午前（11:00～12:30）：福井駅到着" / "午前 (計画上の目安: 10:00〜12:00)" / "大本山永平寺（13:30～15:30）"
_TIMED_PAREN_RE = re.compile(
    r"^([^()（）]{0,40}?)\s*[（(]\s*(?:[^()（）\d]{0,24}?[:：\s　]+)?(\d{1,2}:\d{2})\s*頃?(?:\s*[〜～~\-－]\s*(\d{1,2}:\d{2})?\s*頃?)?\s*[）)]\s*(?:[:：]|[\s　]+)?\s*(.*)$"
)
# 3) "午前 11:00～12:30：福井駅到着" (no parentheses, time-of-day word + space + time)
_TIMED_NODEC_PERIOD_RE = re.compile(
    r"^(?:早朝|朝|午前中?|お昼|昼前?|日中|午後|夕方|夜|夜間|深夜)(?:\s*[〜～~\-－・]\s*(?:早朝|朝|午前|昼|午後|夕方|夜))?[\s　]+(\d{1,2}:\d{2})\s*頃?(?:\s*[〜～~\-－]\s*(\d{1,2}:\d{2})?\s*頃?)?(?:\s*[:：]|[\s　]+)\s*(.+?)\s*$"
)
# 4) Period-only heading without explicit HH:MM clock times, e.g.:
#    "午前：福井駅到着・福井駅前散策" / "昼食：東尋坊周辺のグルメ" / "夕方：あわら温泉へ移動"
_PERIOD_HEADING_WORD_RE = r"(?:早朝|朝|午前中?|お昼|昼前?|昼食|昼|ランチ|日中|午後|夕方|夕食|夜|夜間|深夜)"
_PERIOD_ONLY_LINE_RE = re.compile(
    rf"^({_PERIOD_HEADING_WORD_RE}(?:\s*[〜～~\-－・]\s*{_PERIOD_HEADING_WORD_RE})?)\s*[:：]\s*(.+?)\s*$"
)

_NON_ITINERARY_SECTION_RE = re.compile(
    r"^(?:【)?(?:旅のポイント|旅行のポイント|注意事項|観光スポット|ギャラリー|アンケート|おすすめ宿泊施設|宿泊施設の提案|宿泊施設)(?:】)?\s*[:：]?\s*$"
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
    ("あわら温泉", "spot", "detail_1589"),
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


def _strip_md_line(s: str) -> Tuple[str, bool]:
    """Strip Markdown heading/bullet/bold wrappers and return (plain_line, is_formatted_item)."""
    is_formatted = bool(re.match(r"^(?:#{1,6}\s+|[\*\-・•]\s+|\d+[.)]\s+|\*\*)", s))
    p = re.sub(r"^#{1,6}\s*", "", s)
    p = re.sub(r"^(?:[\*\-・•]\s+|\d+[.)]\s+)", "", p)
    p = p.replace("**", "").replace("__", "").strip()
    return p, is_formatted


def _strip_lodging_and_footer(text: str) -> str:
    """Return only the itinerary body before lodging recommendations / footer."""
    lines = text.splitlines()
    kept: List[str] = []
    for line in lines:
        s = line.strip()
        plain, _ = _strip_md_line(s)
        if is_lodging_heading(s) or _NON_ITINERARY_SECTION_RE.match(plain):
            break
        kept.append(line)
    return "\n".join(kept)


_METADATA_PREFIX_RE = re.compile(
    r"^(?:営業時間|最終受付|受付時間|拝観時間|開館時間|利用時間|定休|休館|料金|費用|予算|アクセス|住所|公式|備考)"
)


def _match_timed_line(plain: str, is_formatted: bool) -> Optional[Tuple[Optional[str], Optional[str], str]]:
    """Parse (arrival, departure, title) from a markdown-normalized line."""
    m = _TIMED_PLAIN_START_RE.match(plain)
    if m and (is_formatted or "：" in plain[:25] or ":" in plain[:25]):
        title = m.group(3).strip()
        if title and not title.endswith("。"):
            return _format_hhmm(m.group(1)), _format_hhmm(m.group(2)), title

    m2 = _TIMED_PAREN_RE.match(plain)
    if m2:
        prefix = m2.group(1).strip()
        if _METADATA_PREFIX_RE.match(prefix):
            return None
        arr = _format_hhmm(m2.group(2))
        dep = _format_hhmm(m2.group(3))
        rest = m2.group(4).strip()
        # Reject prose notes that happen to contain parentheses unless formatted or period-prefixed
        is_period = bool(_TIME_OF_DAY_PREFIX_RE.match(prefix))
        has_colon = bool(re.search(r"[）)]\s*[:：]", plain))
        if is_period or is_formatted or has_colon:
            if is_period:
                title = rest if rest else prefix
            elif prefix and not rest:
                title = prefix
            elif prefix and rest:
                title = f"{prefix} {rest}".strip()
            else:
                title = rest
            if title and not (not is_formatted and title.endswith("。")):
                return arr, dep, title

    m3 = _TIMED_NODEC_PERIOD_RE.match(plain)
    if m3:
        title = m3.group(3).strip()
        if title and (is_formatted or not title.endswith("。")):
            return _format_hhmm(m3.group(1)), _format_hhmm(m3.group(2)), title

    m4 = _PERIOD_ONLY_LINE_RE.match(plain)
    if m4:
        period_prefix = m4.group(1).strip()
        rest = m4.group(2).strip()
        if rest and not rest.endswith("。") and not _METADATA_PREFIX_RE.match(rest):
            if any(w in period_prefix for w in ("朝食", "昼食", "夕食", "ランチ")):
                title = f"{period_prefix}：{rest}"
            else:
                title = rest
            return None, None, title

    return None


def _extract_raw_timed_blocks(itinerary_text: str) -> List[Dict[str, Any]]:
    """Extract day-ordered timed blocks from Japanese itinerary markdown/text."""
    lines = itinerary_text.splitlines()
    blocks: List[Dict[str, Any]] = []
    current_day = 1
    current_block: Optional[Dict[str, Any]] = None

    for raw_line in lines:
        s = raw_line.strip()
        if not s:
            continue
        if s.startswith("---") or s.startswith("※"):
            continue

        plain, is_formatted = _strip_md_line(s)
        if not plain:
            continue

        dm = _DAY_HEADING_RE.match(plain)
        if dm:
            day_num = int(dm.group(1) or dm.group(2))
            if day_num >= 1:
                current_day = day_num
            current_block = None
            continue

        parsed = _match_timed_line(plain, is_formatted)
        if parsed:
            arrival, departure, title = parsed
            current_block = {
                "day": current_day,
                "arrival": arrival,
                "departure": departure,
                "title": title.strip("* ").strip(),
                "body_lines": [],
            }
            blocks.append(current_block)
        elif current_block is not None:
            if re.match(r"^#{1,3}\s+", s):
                current_block = None
            else:
                current_block["body_lines"].append(s)

    return blocks


def _classify_kind(title: str, body: str, matched_kind: Optional[str]) -> Tuple[str, bool]:
    """Classify stop kind and whether it is purely an in-between transit leg."""
    t_norm = normalize_name(title)
    # Strip parenthetical notes like "（移動の目安：バスで約10分）" before checking transit keywords
    t_core = re.sub(r"\([^()]*\)", "", t_norm)
    b_norm = normalize_name(body)
    has_sightseeing_verb = any(
        w in t_core for w in ("散策", "見学", "拝観", "参拝", "巡り", "鑑賞", "体験", "観光", "お買い物")
    )
    has_meal_word = any(w in t_core for w in ("昼食", "ランチ", "夕食", "朝食", "グルメ", "そば", "食事", "カフェ"))
    has_rest_word = any(w in t_core for w in ("休憩", "ひと休み"))
    has_lodging_depart = any(
        w in t_core for w in ("宿泊施設を出発", "宿を出発", "ホテルを出発", "チェックアウト", "チェックイン")
    ) or (
        any(w in b_norm for w in ("チェックイン", "宿泊", "一泊", "泊ま", "旅館", "温泉街へ"))
        and any(k in t_core for k in ("あわら", "福井", "宿", "ホテル", "温泉"))
    ) or ("あわら温泉へ移動" in t_core)
    has_station_depart_or_arrive = any(
        w in t_core for w in ("を出発", "へ到着", "に到着", "帰着", "解散", "帰路")
    )
    has_transit_move = any(
        w in t_core for w in ("へ移動", "で移動", "に乗車し", "バスで", "鉄道で", "電車で")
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

    # 4. Special conservative body fallback ONLY for lodging arrival/departure or帰路
    # where the first sentence names a verified station/area (e.g. "あわら湯のまち駅から...")
    if any(w in t_norm for w in ("宿泊施設を出発", "宿を出発", "ホテルを出発", "チェックイン")):
        first_sentence = re.split(r"[。！？\n]", body)[0] if body else ""
        fs_norm = normalize_name(first_sentence)
        for kw, target_type, target_id in _EXPLICIT_ALIASES:
            if normalize_name(kw) in fs_norm:
                res = _from_spot(target_id) if target_type == "spot" else _from_anchor(target_id)
                res["name"] = f"宿泊施設周辺（{res['name']}）"
                res["kind_hint"] = "lodging"
                return res
    if any(w in t_norm for w in ("帰路", "帰着", "解散")):
        first_sentence = re.split(r"[。！？\n]", body)[0] if body else ""
        fs_norm = normalize_name(first_sentence)
        for kw, target_type, target_id in _EXPLICIT_ALIASES:
            if target_type == "anchor" and normalize_name(kw) in fs_norm:
                res = _from_anchor(target_id)
                res["kind_hint"] = "transport"
                return res

    # 4b. When the timed heading is generic ("午前", "昼食") OR is a poetic/descriptive
    # subheading that omits the venue name ("永平寺町の文化体験から...", "海の生きものとふれあう...")
    # while naming a verified Fukui spot in the body right below it, resolve from body.
    _is_explicit_fictional = any(w in t_norm for w in ("存在しない", "架空", "謎の", "未知の"))
    _is_generic_header = bool(_GENERIC_TIME_MEAL_TITLE_RE.match(t_norm))
    if b_norm and not _is_explicit_fictional:
        spot_alias_hits: List[Tuple[int, int, str]] = []
        anchor_alias_hits: List[Tuple[int, int, str]] = []
        for kw, target_type, target_id in _EXPLICIT_ALIASES:
            kwn = normalize_name(kw)
            pos = b_norm.find(kwn)
            if pos >= 0:
                if target_type == "spot":
                    spot_alias_hits.append((pos, -len(kwn), target_id))
                else:
                    anchor_alias_hits.append((pos, -len(kwn), target_id))
        if spot_alias_hits:
            spot_alias_hits.sort()
            t_id = spot_alias_hits[0][2]
            res = _from_spot(t_id)
            if t_id == "detail_1589" and any(w in b_norm for w in ("宿泊", "チェックイン", "一泊", "旅館")):
                res["kind_hint"] = "lodging"
            return res

        body_spot_hits: List[Tuple[int, int, int, str]] = []
        for sid, spot in spots_catalog.items():
            sn = normalize_name(spot.get("name") or "")
            if len(sn) < (3 if sn in grounding_norms else 4):
                continue
            pos = b_norm.find(sn)
            if pos >= 0:
                boost = 0 if sn in grounding_norms else 1
                body_spot_hits.append((pos, boost, -len(sn), sid))
        if body_spot_hits:
            body_spot_hits.sort()
            return _from_spot(body_spot_hits[0][3])

        if _is_generic_header:
            if anchor_alias_hits:
                anchor_alias_hits.sort()
                return _from_anchor(anchor_alias_hits[0][2])

            anchor_hits: List[Tuple[int, int, str]] = []
            for aid, anchor in anchors_coords.items():
                names = [anchor.get("name", "")] + list(anchor.get("aliases") or [])
                for nm in names:
                    nn = normalize_name(str(nm))
                    if len(nn) >= 3:
                        pos = b_norm.find(nn)
                        if pos >= 0:
                            anchor_hits.append((pos, -len(nn), aid))
            if anchor_hits:
                anchor_hits.sort()
                return _from_anchor(anchor_hits[0][2])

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

        cat_str = resolved.get("category") or ""
        cat_stay_min, cat_stay_label = estimate_category_stay_minutes(
            cat_str, resolved["name"], kind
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
            "category_stay_minutes": cat_stay_min,
            "stay_estimate_label": cat_stay_label,
            "reason": _clean_reason(block["body_lines"]),
            "official_description": resolved.get("official_description") or "",
            "address": resolved.get("address") or "",
            "area": resolved.get("area") or "",
            "category": cat_str,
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

    req_norm = normalize_name(travel_request or "")
    has_car_req = any(k in req_norm for k in ("車", "レンタカー", "マイカー", "ドライブ"))
    has_transit_req = any(k in req_norm for k in ("公共交通", "電車", "鉄道", "バス", "新幹線"))
    default_transport_profile = "car" if (has_car_req and not has_transit_req) else "transit"

    return {
        "plan_id": fingerprint,
        "source": source,
        "source_label": source_label
        or ("保存済みサンプル（履歴回放）" if source == "replay" else "今回の生成プラン"),
        "is_day_trip": day_trip_flag,
        "default_transport_profile": default_transport_profile,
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


def estimate_category_stay_minutes(
    category: str = "",
    name: str = "",
    kind: str = "visit",
) -> Tuple[int, str]:
    """Return conservative category-based stay estimate in minutes + explicit '目安' label."""
    if kind == "transport":
        return 0, "交通拠点"
    txt = f"{category} {name}"
    if any(k in txt for k in ("広場", "案内所", "モニュメント", "オブジェ")) and not any(
        k in txt for k in ("博物館", "美術館", "水族館", "公園")
    ):
        return 30, "立ち寄り・案内・広場目安（約30分）"
    if any(k in txt for k in ("博物館", "美術館", "資料館", "水族館", "テーマパーク", "恐竜")):
        return 90, "博物館・体験施設目安（約90分）"
    if any(k in txt for k in ("寺社", "神社", "仏閣", "永平寺", "城", "歴史", "史跡", "伝統工芸")):
        return 60, "歴史・寺社・施設目安（約60分）"
    if kind == "meal" or any(k in txt for k in ("食事", "グルメ", "道の駅", "お土産", "商業施設", "カフェ")):
        return 60, "食事・立ち寄り目安（約60分）"
    if any(k in txt for k in ("自然", "公園", "山", "川", "湖", "海", "海岸", "東尋坊", "足湯", "温泉", "展望")):
        return 45, "自然・景勝・温泉目安（約45分）"
    if kind == "lodging":
        return 45, "宿泊エリア到着目安（約45分）"
    return 60, "標準観光目安（約60分）"


def _resolve_anchor_for_v2_area(
    area_name: str,
    coord_cache: Dict[str, Any],
) -> Optional[Dict[str, Any]]:
    """Complement null-coord v2 `kind='area'` hubs using verified local Fukui station/area anchors."""
    anchors = coord_cache.get("anchors", {})
    norm = normalize_name(area_name)
    if not norm:
        return None
    for kw, target_type, target_id in _EXPLICIT_ALIASES:
        if target_type == "anchor" and normalize_name(kw) in norm:
            a = anchors.get(target_id)
            if a and _is_valid_fukui_coord(a.get("lat"), a.get("lng")):
                return {
                    "spot_id": target_id,
                    "name": a.get("name") or area_name,
                    "lat": float(a["lat"]),
                    "lng": float(a["lng"]),
                    "coordinate_source": a.get("coordinate_source") or "anchor_cache",
                    "address": a.get("address") or "",
                    "area": a.get("area") or "",
                    "kind": a.get("kind") or "transport",
                }
    for aid, a in anchors.items():
        names = [a.get("name", "")] + list(a.get("aliases") or [])
        for nm in names:
            nn = normalize_name(str(nm))
            if len(nn) >= 3 and nn in norm and _is_valid_fukui_coord(a.get("lat"), a.get("lng")):
                return {
                    "spot_id": aid,
                    "name": a.get("name") or area_name,
                    "lat": float(a["lat"]),
                    "lng": float(a["lng"]),
                    "coordinate_source": a.get("coordinate_source") or "anchor_cache",
                    "address": a.get("address") or "",
                    "area": a.get("area") or "",
                    "kind": a.get("kind") or "transport",
                }
    return None


def build_map_plan_from_v2(
    v2_payload: Dict[str, Any],
    *,
    travel_request: str = "",
    source_label: str = "共通API v2 プラン",
) -> Dict[str, Any]:
    """Build standardized map_plan JSON from Common API v2 (`/v2/plan`) response.

    Consumes structured `spots[]`, `hotels[]`, `destinations[]`, and optional
    `opening_hours` / `closed` / `category` / period / transport fields without
    fabricating coordinates or treating `candidate_group` hotels as linear route stops.
    """
    spots_catalog = load_spots_catalog()
    coord_cache = load_coordinate_cache()
    hours_cache = load_hours_cache()
    hours_spots = hours_cache.get("spots", {})

    plan_obj = v2_payload.get("plan") or {}
    raw_spots = v2_payload.get("spots") or []
    raw_hotels = v2_payload.get("hotels") or []
    raw_dests = v2_payload.get("destinations") or []

    spots_by_id: Dict[str, Dict[str, Any]] = {
        str(sp["id"]): sp for sp in raw_spots if isinstance(sp, dict) and sp.get("id")
    }
    hotels_by_id: Dict[str, Dict[str, Any]] = {
        str(h["id"]): h for h in raw_hotels if isinstance(h, dict) and h.get("id")
    }

    plan_days_hint = plan_obj.get("days")
    is_day_trip_flag = (
        bool(plan_days_hint <= 1)
        if isinstance(plan_days_hint, int) and plan_days_hint >= 1
        else (is_day_trip(travel_request) if travel_request else False)
    )

    days_map: Dict[int, List[Dict[str, Any]]] = {}
    cand_group_map: Dict[str, Dict[str, Any]] = {}
    order_seq = 0

    def _pick_first_photo(sp: Dict[str, Any]) -> Optional[str]:
        if sp.get("image_url"):
            return str(sp["image_url"])
        imgs = sp.get("images") or []
        if imgs and isinstance(imgs[0], dict) and imgs[0].get("url"):
            return str(imgs[0]["url"])
        return _find_photo_url(str(sp.get("name") or ""))

    if raw_dests:
        ordered_dests = sorted(
            enumerate(raw_dests),
            key=lambda pair: (
                pair[1].get("day") if isinstance(pair[1].get("day"), int) else 999,
                pair[1].get("index") if isinstance(pair[1].get("index"), int) else pair[0],
            ),
        )
        for _, dest in ordered_dests:
            dkind = str(dest.get("kind") or "spot")
            day_num = dest.get("day") if isinstance(dest.get("day"), int) and dest.get("day") >= 1 else 1
            if dkind == "hotel":
                hid = str(dest.get("hotel_id") or "")
                if hid:
                    cand_group_map[hid] = {
                        "candidate_group": dest.get("candidate_group"),
                        "candidate_no": dest.get("candidate_no"),
                        "candidate_count": dest.get("candidate_count"),
                        "day": day_num,
                    }
                if dest.get("candidate_group"):
                    # Per API_SPEC_v2 §8.7(3): candidate hotels belong in separate lodging layer
                    continue

            order_seq += 1
            if dkind == "spot":
                sid = str(dest.get("spot_id") or "")
                sp = spots_by_id.get(sid, {})
                cat_info = spots_catalog.get(sid, {})
                name = str(sp.get("name") or dest.get("name") or "")
                lat = dest.get("lat") if dest.get("lat") is not None else sp.get("lat")
                lng = dest.get("lng") if dest.get("lng") is not None else sp.get("lng")
                if not _is_valid_fukui_coord(lat, lng):
                    lat, lng = None, None
                geo_src = dest.get("geo_source") or sp.get("geo_source")
                category = str(sp.get("category") or dest.get("category") or cat_info.get("category") or "")
                raw_slot = str(dest.get("time_slot") or sp.get("time_slot") or "").strip().lower()
                _slot_labels = {"morning": "午前", "noon": "昼", "afternoon": "午後", "evening": "夕方"}
                period = _slot_labels.get(raw_slot) or str(dest.get("period") or sp.get("period") or dest.get("time_period") or "").strip()

                raw_hours = sp.get("opening_hours") or dest.get("opening_hours")
                raw_closed = (
                    sp.get("closed_days")
                    or sp.get("closed")
                    or sp.get("regular_holiday")
                    or dest.get("closed_days")
                    or dest.get("closed")
                )
                hc_entry = hours_spots.get(sid) if sid else None
                hours_text = str(raw_hours) if raw_hours else (hc_entry.get("hours") if hc_entry else None)
                hours_closed = str(raw_closed) if raw_closed else (hc_entry.get("closed") if hc_entry else None)
                hours_verified = bool(hours_text)
                official_url = str(sp.get("official_url") or cat_info.get("url") or "")
                kind = "meal" if any(k in category for k in ("食事", "グルメ")) else "visit"
                cat_stay_min, cat_stay_label = estimate_category_stay_minutes(category, name, kind)

                days_map.setdefault(day_num, []).append(
                    {
                        "order": order_seq,
                        "day": day_num,
                        "spot_id": sid or None,
                        "name": name,
                        "title": f"{period}：{name}" if period else name,
                        "kind": kind,
                        "is_transit_leg": False,
                        "lat": float(lat) if lat is not None else None,
                        "lng": float(lng) if lng is not None else None,
                        "coordinate_source": geo_src if lat is not None else None,
                        "coordinate_status": "resolved" if lat is not None else "unconfirmed",
                        "arrival": dest.get("arrival") or sp.get("arrival"),
                        "departure": dest.get("departure") or sp.get("departure"),
                        "period_label": period or None,
                        "stay_minutes": None,
                        "category_stay_minutes": cat_stay_min,
                        "stay_estimate_label": cat_stay_label,
                        "reason": str(sp.get("mention") or dest.get("guide") or sp.get("summary") or ""),
                        "official_description": str(cat_info.get("description") or sp.get("summary") or ""),
                        "address": str(sp.get("address") or cat_info.get("address") or ""),
                        "area": str(sp.get("area") or cat_info.get("area") or ""),
                        "category": category,
                        "official_url": official_url,
                        "hours_text": hours_text,
                        "hours_closed": hours_closed,
                        "hours_source": official_url or (hc_entry.get("source") if hc_entry else None),
                        "hours_verified_cache": hours_verified,
                        "photo_url": _pick_first_photo(sp) if sp else _find_photo_url(name),
                    }
                )
            else:
                # `kind == "area"` (e.g. "福井駅周辺"): complement null coords from local 15 anchors ONLY
                area_name = str(dest.get("name") or "")
                raw_slot = str(dest.get("time_slot") or "").strip().lower()
                _slot_labels = {"morning": "午前", "noon": "昼", "afternoon": "午後", "evening": "夕方"}
                period = _slot_labels.get(raw_slot) or str(dest.get("period") or dest.get("time_period") or "").strip()
                lat, lng = dest.get("lat"), dest.get("lng")
                coord_src = dest.get("geo_source")
                anchor_hit = None
                if not _is_valid_fukui_coord(lat, lng):
                    anchor_hit = _resolve_anchor_for_v2_area(area_name, coord_cache)
                    if anchor_hit:
                        lat, lng = anchor_hit["lat"], anchor_hit["lng"]
                        coord_src = anchor_hit["coordinate_source"]
                    else:
                        lat, lng = None, None
                        coord_src = None
                stop_kind = (anchor_hit["kind"] if anchor_hit else "transport") if "駅" in area_name else "visit"
                cat_stay_min, cat_stay_label = estimate_category_stay_minutes("", area_name, stop_kind)
                days_map.setdefault(day_num, []).append(
                    {
                        "order": order_seq,
                        "day": day_num,
                        "spot_id": anchor_hit["spot_id"] if anchor_hit else None,
                        "name": area_name,
                        "title": f"{period}：{area_name}" if period else area_name,
                        "kind": stop_kind,
                        "is_transit_leg": False,
                        "lat": float(lat) if lat is not None else None,
                        "lng": float(lng) if lng is not None else None,
                        "coordinate_source": coord_src,
                        "coordinate_status": "resolved" if lat is not None else "unconfirmed",
                        "arrival": dest.get("arrival"),
                        "departure": dest.get("departure"),
                        "period_label": period or None,
                        "stay_minutes": None,
                        "category_stay_minutes": cat_stay_min,
                        "stay_estimate_label": cat_stay_label,
                        "reason": str(dest.get("guide") or ""),
                        "official_description": "",
                        "address": anchor_hit["address"] if anchor_hit else "",
                        "area": anchor_hit["area"] if anchor_hit else area_name,
                        "category": "交通・エリア拠点" if stop_kind == "transport" else "エリア",
                        "official_url": "",
                        "hours_text": None,
                        "hours_closed": None,
                        "hours_source": None,
                        "hours_verified_cache": False,
                        "photo_url": _find_photo_url(anchor_hit["name"] if anchor_hit else area_name),
                    }
                )
    elif raw_spots:
        for sp in sorted(raw_spots, key=lambda x: (x.get("day") or 1, x.get("order") or 999)):
            order_seq += 1
            day_num = sp.get("day") if isinstance(sp.get("day"), int) and sp.get("day") >= 1 else 1
            sid = str(sp.get("id") or "")
            cat_info = spots_catalog.get(sid, {})
            name = str(sp.get("name") or "")
            lat, lng = sp.get("lat"), sp.get("lng")
            if not _is_valid_fukui_coord(lat, lng):
                lat, lng = None, None
            category = str(sp.get("category") or cat_info.get("category") or "")
            hc_entry = hours_spots.get(sid) if sid else None
            hours_text = str(sp.get("opening_hours")) if sp.get("opening_hours") else (hc_entry.get("hours") if hc_entry else None)
            hours_closed = (
                str(sp.get("closed_days") or sp.get("closed") or sp.get("regular_holiday") or "")
                or (hc_entry.get("closed") if hc_entry else None)
            )
            cat_stay_min, cat_stay_label = estimate_category_stay_minutes(category, name, "visit")
            days_map.setdefault(day_num, []).append(
                {
                    "order": order_seq,
                    "day": day_num,
                    "spot_id": sid or None,
                    "name": name,
                    "title": name,
                    "kind": "visit",
                    "is_transit_leg": False,
                    "lat": float(lat) if lat is not None else None,
                    "lng": float(lng) if lng is not None else None,
                    "coordinate_source": sp.get("geo_source") if lat is not None else None,
                    "coordinate_status": "resolved" if lat is not None else "unconfirmed",
                    "arrival": None,
                    "departure": None,
                    "stay_minutes": None,
                    "category_stay_minutes": cat_stay_min,
                    "stay_estimate_label": cat_stay_label,
                    "reason": str(sp.get("mention") or sp.get("summary") or ""),
                    "official_description": str(cat_info.get("description") or sp.get("summary") or ""),
                    "address": str(sp.get("address") or cat_info.get("address") or ""),
                    "area": str(sp.get("area") or cat_info.get("area") or ""),
                    "category": category,
                    "official_url": str(sp.get("official_url") or cat_info.get("url") or ""),
                    "hours_text": hours_text,
                    "hours_closed": hours_closed,
                    "hours_source": str(sp.get("official_url") or "") or (hc_entry.get("source") if hc_entry else None),
                    "hours_verified_cache": bool(hours_text),
                    "photo_url": _pick_first_photo(sp),
                }
            )
    elif plan_obj.get("markdown"):
        return build_map_plan(
            str(plan_obj["markdown"]),
            source="v2_api",
            plan_id=str(v2_payload.get("plan_id") or "") or None,
            travel_request=travel_request,
            source_label=source_label,
        )

    days_list = [{"day": d_num, "stops": days_map[d_num]} for d_num in sorted(days_map.keys())]
    if len(days_list) > 1:
        is_day_trip_flag = False

    spots_coords = coord_cache.get("spots", {})
    lodging_options: List[Dict[str, Any]] = []
    if not is_day_trip_flag:
        for idx, h in enumerate(raw_hotels, start=1):
            hid = str(h.get("id") or "")
            sid = h.get("spot_id")
            lat, lng, coord_src = h.get("lat"), h.get("lng"), h.get("geo_source")
            if not _is_valid_fukui_coord(lat, lng):
                lat, lng, coord_src = None, None, None
                if sid and sid in spots_coords:
                    c = spots_coords[sid]
                    if _is_valid_fukui_coord(c.get("lat"), c.get("lng")):
                        lat, lng = c["lat"], c["lng"]
                        coord_src = c.get("coordinate_source")
            checkin = h.get("checkin") or "要確認"
            checkout = h.get("checkout") or "要確認"
            cg = cand_group_map.get(hid, {})
            lodging_options.append(
                {
                    "order": idx,
                    "hotel_id": hid,
                    "spot_id": sid,
                    "name": str(h.get("name") or ""),
                    "kind": "lodging_option",
                    "city": str(h.get("city") or ""),
                    "area": str(h.get("area") or ""),
                    "type": str(h.get("type") or "宿泊施設"),
                    "onsen": bool(h.get("onsen")),
                    "checkin": checkin,
                    "checkout": checkout,
                    "hours_text": f"チェックイン {checkin} ／ チェックアウト {checkout}",
                    "homepage": h.get("homepage") or "",
                    "maps_url": h.get("maps_url") or "",
                    "lat": float(lat) if lat is not None else None,
                    "lng": float(lng) if lng is not None else None,
                    "coordinate_source": coord_src,
                    "coordinate_status": "resolved" if lat is not None else "unconfirmed",
                    "candidate_group": cg.get("candidate_group"),
                    "candidate_no": cg.get("candidate_no"),
                    "candidate_count": cg.get("candidate_count"),
                }
            )

    analysis = _compute_analysis(days_list)

    v2_transport = str(
        v2_payload.get("transport_hint")
        or v2_payload.get("transport_mode")
        or (v2_payload.get("meta") or {}).get("transport_mode")
        or ""
    ).lower()
    req_norm = normalize_name(travel_request or "")
    if v2_transport in ("car", "driving", "drive", "自家用車", "レンタカー"):
        default_transport_profile = "car"
    elif v2_transport in ("transit", "public", "rail", "bus", "公共交通機関"):
        default_transport_profile = "transit"
    else:
        has_car_req = any(k in req_norm for k in ("車", "レンタカー", "マイカー", "ドライブ"))
        has_transit_req = any(k in req_norm for k in ("公共交通", "電車", "鉄道", "バス", "新幹線"))
        default_transport_profile = "car" if (has_car_req and not has_transit_req) else "transit"

    return {
        "plan_id": str(v2_payload.get("plan_id") or v2_payload.get("request_id") or "v2"),
        "source": "v2_api",
        "source_label": source_label,
        "is_day_trip": is_day_trip_flag,
        "default_transport_profile": default_transport_profile,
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
