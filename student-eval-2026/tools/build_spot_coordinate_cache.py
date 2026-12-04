"""Offline builder for local Fukui spot coordinate cache using Japan GSI AddressSearch.

Uses only the free public Geospatial Information Authority of Japan (国土地理院)
AddressSearch API (`https://msearch.gsi.go.jp/address-search/AddressSearch`) on
static spot/station addresses. No user input or private data is ever transmitted,
and no paid API keys are required.
"""

from __future__ import annotations

import concurrent.futures
import datetime
import json
import re
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

GSI_ENDPOINT = "https://msearch.gsi.go.jp/address-search/AddressSearch?q="

# Fukui Prefecture strict WGS84 bounding box
FUKUI_LAT_MIN, FUKUI_LAT_MAX = 35.30, 36.35
FUKUI_LNG_MIN, FUKUI_LNG_MAX = 135.40, 136.90

# Verified street-address refinements ONLY where spots_from_bigquery.json has a
# town-only or multi-town string (still resolved through GSI AddressSearch).
SPOT_ADDRESS_OVERRIDES: Dict[str, str] = {
    "detail_1476": "福井県坂井市三国町安島64-1",          # 東尋坊
    "detail_5228": "福井県吉田郡永平寺町東古市11-5-2",    # えちぜん鉄道永平寺口駅
    "detail_5212": "福井県吉田郡永平寺町諏訪間",          # 永平寺参ろーど（中盤・諏訪間付近）
    "detail_1330": "福井県三方郡美浜町日向75-2-6",        # レインボーライン山頂公園
    "detail_1506": "福井県三方上中郡若狭町気山",          # 三方五湖
}

# Verified official addresses for Fukui transit hubs and landmark areas often
# cited as departure/arrival/transit anchors in itineraries.
TRANSIT_AND_AREA_ANCHORS: List[Dict[str, object]] = [
    {
        "anchor_id": "station_fukui",
        "name": "福井駅",
        "aliases": ["JR福井駅", "福井駅前", "福井駅東口", "福井駅西口"],
        "kind": "transport",
        "area": "福井市",
        "address": "福井県福井市中央1-1-1",
    },
    {
        "anchor_id": "station_eiheijiguchi",
        "name": "えちぜん鉄道永平寺口駅",
        "aliases": ["永平寺口駅", "旧京都電燈古市変電所", "レンガ館"],
        "kind": "transport",
        "area": "永平寺町",
        "address": "福井県吉田郡永平寺町東古市11-5-2",
    },
    {
        "anchor_id": "area_eiheiji_monzen",
        "name": "永平寺門前",
        "aliases": ["永平寺門前の飲食店街", "永平寺門前町", "永平寺参道"],
        "kind": "meal",
        "area": "永平寺町",
        "address": "福井県吉田郡永平寺町志比22-1",
    },
    {
        "anchor_id": "station_awara_yunomachi",
        "name": "あわら湯のまち駅",
        "aliases": ["えちぜん鉄道あわら湯のまち駅", "あわら湯のまち", "あわら温泉街"],
        "kind": "transport",
        "area": "あわら市",
        "address": "福井県あわら市温泉1-202",
    },
    {
        "anchor_id": "station_awara_onsen",
        "name": "芦原温泉駅",
        "aliases": ["JR芦原温泉駅", "北陸新幹線芦原温泉駅"],
        "kind": "transport",
        "area": "あわら市",
        "address": "福井県あわら市春宮1-12-18",
    },
    {
        "anchor_id": "area_mikuni_minato",
        "name": "三国湊",
        "aliases": ["三国湊町並み", "三国駅", "えちぜん鉄道三国駅"],
        "kind": "visit",
        "area": "坂井市",
        "address": "福井県坂井市三国町北本町2-1-20",
    },
    {
        "anchor_id": "station_mikuni_minato",
        "name": "三国港駅",
        "aliases": ["えちぜん鉄道三国港駅"],
        "kind": "transport",
        "area": "坂井市",
        "address": "福井県坂井市三国町宿1-15-5",
    },
    {
        "anchor_id": "station_tsuruga",
        "name": "敦賀駅",
        "aliases": ["JR敦賀駅", "北陸新幹線敦賀駅"],
        "kind": "transport",
        "area": "敦賀市",
        "address": "福井県敦賀市鉄輪町1-1-1",
    },
    {
        "anchor_id": "station_echizen_takefu",
        "name": "越前たけふ駅",
        "aliases": ["北陸新幹線越前たけふ駅"],
        "kind": "transport",
        "area": "越前市",
        "address": "福井県越前市大屋町38-5-1",
    },
    {
        "anchor_id": "station_takefu",
        "name": "武生駅",
        "aliases": ["ハピラインふくい武生駅"],
        "kind": "transport",
        "area": "越前市",
        "address": "福井県越前市府中1-1-1",
    },
    {
        "anchor_id": "station_sabae",
        "name": "鯖江駅",
        "aliases": ["ハピラインふくい鯖江駅"],
        "kind": "transport",
        "area": "鯖江市",
        "address": "福井県鯖江市日の出町1-2",
    },
    {
        "anchor_id": "station_katsuyama",
        "name": "勝山駅",
        "aliases": ["えちぜん鉄道勝山駅"],
        "kind": "transport",
        "area": "勝山市",
        "address": "福井県勝山市遅羽町比島34-2-7",
    },
    {
        "anchor_id": "station_echizen_ono",
        "name": "越前大野駅",
        "aliases": ["JR越前大野駅"],
        "kind": "transport",
        "area": "大野市",
        "address": "福井県大野市弥生町1-3",
    },
    {
        "anchor_id": "station_obama",
        "name": "小浜駅",
        "aliases": ["JR小浜駅"],
        "kind": "transport",
        "area": "小浜市",
        "address": "福井県小浜市駅前町1-1",
    },
    {
        "anchor_id": "station_mikata",
        "name": "三方駅",
        "aliases": ["JR三方駅"],
        "kind": "transport",
        "area": "若狭町",
        "address": "福井県三方上中郡若狭町三方31-6-1",
    },
]


def clean_address_for_gsi(raw_address: str) -> str:
    """Normalize a Fukui address string for GSI AddressSearch."""
    if not raw_address:
        return ""
    s = unicodedata.normalize("NFKC", str(raw_address)).strip()
    # Strip parenthetical notes like "(あわら温泉湯のまち広場内)"
    s = re.sub(r"\([^)]*\)", "", s)
    # Keep first endpoint if range like "東古市～志比"
    s = re.split(r"[～〜~]", s)[0].strip()
    # Fix duplicated town prefix like "福井県永平寺町永平寺町東古市"
    s = re.sub(r"(福井県[^県市区町村]+[市区町村])\1", r"\1", s)
    s = re.sub(r"\s+", "", s)
    if s and not s.startswith("福井県"):
        s = "福井県" + s
    return s


def is_in_fukui_bounds(lat: float, lng: float) -> bool:
    return (
        FUKUI_LAT_MIN <= lat <= FUKUI_LAT_MAX
        and FUKUI_LNG_MIN <= lng <= FUKUI_LNG_MAX
    )


def query_gsi(address: str, retries: int = 2) -> Optional[Dict[str, object]]:
    """Query GSI AddressSearch and strictly validate Fukui Prefecture match."""
    cleaned = clean_address_for_gsi(address)
    if not cleaned or cleaned == "福井県":
        return None

    # Try full address first, then strip trailing street numbers if needed
    candidates = [cleaned]
    no_num = re.sub(r"\d[\d\-－]*$", "", cleaned).strip()
    if no_num and no_num != cleaned and len(no_num) > 5:
        candidates.append(no_num)

    for cand in candidates:
        url = GSI_ENDPOINT + urllib.parse.quote(cand)
        for attempt in range(retries + 1):
            try:
                req = urllib.request.Request(
                    url,
                    headers={"User-Agent": "FTEH-Fukui-Tourism-Research/1.0 (offline cache builder)"},
                )
                with urllib.request.urlopen(req, timeout=10) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                for feat in payload or []:
                    title = str(feat.get("properties", {}).get("title") or "")
                    coords = feat.get("geometry", {}).get("coordinates") or []
                    if len(coords) != 2:
                        continue
                    lng, lat = float(coords[0]), float(coords[1])
                    if title.startswith("福井県") and is_in_fukui_bounds(lat, lng):
                        return {
                            "lat": round(lat, 6),
                            "lng": round(lng, 6),
                            "coordinate_source": "gsi_address_search",
                            "query": cand,
                            "matched_title": title,
                        }
                break
            except Exception:
                if attempt < retries:
                    time.sleep(0.35 * (attempt + 1))
                else:
                    break
    return None


def build_cache(app_root: Path) -> Dict[str, object]:
    spots_path = app_root / "data" / "spots_from_bigquery.json"
    spots = json.loads(spots_path.read_text(encoding="utf-8"))

    # Deduplicate address queries
    address_to_query: Dict[str, str] = {}
    for spot in spots:
        sid = spot["id"]
        addr = SPOT_ADDRESS_OVERRIDES.get(sid) or spot.get("address") or ""
        cleaned = clean_address_for_gsi(addr)
        if cleaned and cleaned != "福井県":
            address_to_query[cleaned] = cleaned

    for anchor in TRANSIT_AND_AREA_ANCHORS:
        cleaned = clean_address_for_gsi(str(anchor["address"]))
        if cleaned:
            address_to_query[cleaned] = cleaned

    unique_addrs = sorted(address_to_query.keys())
    resolved_by_addr: Dict[str, Optional[Dict[str, object]]] = {}

    def _worker(addr: str) -> Tuple[str, Optional[Dict[str, object]]]:
        return addr, query_gsi(addr)

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        for addr, res in pool.map(_worker, unique_addrs):
            resolved_by_addr[addr] = res

    spots_map: Dict[str, Dict[str, object]] = {}
    resolved_count = 0
    for spot in spots:
        sid = spot["id"]
        raw_addr = SPOT_ADDRESS_OVERRIDES.get(sid) or spot.get("address") or ""
        cleaned = clean_address_for_gsi(raw_addr)
        hit = resolved_by_addr.get(cleaned)
        if hit:
            resolved_count += 1
            spots_map[sid] = {
                "id": sid,
                "name": spot.get("name"),
                "lat": hit["lat"],
                "lng": hit["lng"],
                "coordinate_source": hit["coordinate_source"],
                "query": hit["query"],
                "matched_title": hit["matched_title"],
            }

    anchors_map: Dict[str, Dict[str, object]] = {}
    for anchor in TRANSIT_AND_AREA_ANCHORS:
        cleaned = clean_address_for_gsi(str(anchor["address"]))
        hit = resolved_by_addr.get(cleaned)
        if hit:
            anchors_map[str(anchor["anchor_id"])] = {
                "anchor_id": anchor["anchor_id"],
                "name": anchor["name"],
                "aliases": anchor["aliases"],
                "kind": anchor["kind"],
                "area": anchor["area"],
                "address": anchor["address"],
                "lat": hit["lat"],
                "lng": hit["lng"],
                "coordinate_source": hit["coordinate_source"],
                "matched_title": hit["matched_title"],
            }

    return {
        "schema_version": 1,
        "generated_at": datetime.date.today().isoformat(),
        "source_provider": "Geospatial Information Authority of Japan (国土地理院 AddressSearch API)",
        "bounds": {
            "lat_min": FUKUI_LAT_MIN,
            "lat_max": FUKUI_LAT_MAX,
            "lng_min": FUKUI_LNG_MIN,
            "lng_max": FUKUI_LNG_MAX,
        },
        "stats": {
            "total_spots_in_source": len(spots),
            "unique_addresses_queried": len(unique_addrs),
            "spots_resolved": resolved_count,
            "anchors_resolved": len(anchors_map),
        },
        "spots": spots_map,
        "anchors": anchors_map,
    }


def main() -> None:
    app_root = Path(__file__).resolve().parents[1]
    out_path = app_root / "data" / "spot_coordinates_cache.json"
    cache = build_cache(app_root)
    out_path.write_text(json.dumps(cache, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(cache["stats"], ensure_ascii=False))


if __name__ == "__main__":
    main()
