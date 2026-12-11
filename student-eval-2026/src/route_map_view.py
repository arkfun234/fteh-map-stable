"""Interactive 3D / 2D Fukui travel route map renderer for Streamlit.

Bridges FTEH itinerary plans (`build_map_plan(...)`) cleanly into the standalone V5
interactive recommendation map (`standalone_map_demo/fukui_3d_route_map.html`),
featuring:
  - Editorial Light / Midnight Dark / Japan GSI Aerial Satellite + 3D terrain
  - Automatic OSRM real-road routing + dynamic cascading schedule & stay-time edits
  - Opening-hours / weather / season feasibility checks
  - Smart Swap alternatives from the verified 932-spot index, Skip/Restore, custom add,
    manual reorder, TSP shortest-route optimization, Food Radar, & Printable Shiori QR
  - Graceful fallback when coordinates are unconfirmed (never invents coordinates)
"""

from __future__ import annotations

import json
import logging
import re
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

import streamlit as st
import streamlit.components.v1 as components

from itinerary_map_adapter import REPO_ROOT, build_map_plan, build_map_plan_from_v2

logger = logging.getLogger(__name__)


def _load_v5_map_template() -> str:
    template_path = REPO_ROOT / "standalone_map_demo" / "fukui_3d_route_map.html"
    if not template_path.is_file():
        raise FileNotFoundError(f"Interactive map template not found: {template_path}")
    return template_path.read_text(encoding="utf-8")


def render_route_map_html(map_plan: Dict[str, Any], *, height_px: int = 840) -> str:
    """Inject an arbitrary FTEH `map_plan` JSON into the V5 interactive map template."""
    template = _load_v5_map_template()
    payload_json = json.dumps(map_plan, ensure_ascii=False).replace("</", "<\\/")
    # Escape supplementary-plane emojis as JS \uXXXX pairs so large srcdoc attributes never split surrogates
    payload_json = re.sub(r"[\U00010000-\U0010ffff]", lambda m: json.dumps(m.group(0))[1:-1], payload_json)

    start_mk = "// __FTEH_DEMO_ROUTES_START__"
    end_mk = "// __FTEH_DEMO_ROUTES_END__"
    if start_mk in template and end_mk in template:
        s_idx = template.index(start_mk)
        e_idx = template.index(end_mk, s_idx) + len(end_mk)
        template = template[:s_idx] + "const ROUTES = {};" + template[e_idx:]

    marker = "const FTEH_EXTERNAL_PLAN = null;"
    if marker not in template:
        raise RuntimeError("Missing FTEH_EXTERNAL_PLAN injection hook in map template")

    html = template.replace(marker, f"const FTEH_EXTERNAL_PLAN = {payload_json};", 1)
    # Lock html/body height cleanly to Streamlit iframe container height
    html = html.replace(
        "html, body {\n      width: 100%;\n      height: 100%;",
        f"html, body {{\n      width: 100%;\n      height: {int(height_px)}px;",
        1,
    )
    # Escape ALL supplementary-plane characters across script & HTML body so large
    # Streamlit iframe srcdoc attributes never split UTF-16 surrogate pairs.
    parts = re.split(r"(<script\b[^>]*>.*?</script>)", html, flags=re.IGNORECASE | re.DOTALL)
    for i, seg in enumerate(parts):
        if i % 2 == 1:
            parts[i] = re.sub(
                r"[\U00010000-\U0010ffff]",
                lambda m: json.dumps(m.group(0))[1:-1],
                seg,
            )
        else:
            parts[i] = re.sub(
                r"[\U00010000-\U0010ffff]",
                lambda m: f"&#x{ord(m.group(0)):x};",
                seg,
            )
    return "".join(parts)


def render_route_map_section(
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
) -> Optional[Dict[str, Any]]:
    """Safely render the interactive 3D travel route map section in Streamlit.

    Never triggers LLM calls or DB writes. Any rendering exception is caught so
    the main itinerary text, photos, and hotel cards remain completely intact.
    """
def _render_map_plan_widget(
    map_plan: dict,
    *,
    source: str,
    raw_text_for_diag: str = "",
) -> dict | None:
    """Shared Streamlit renderer for both v1 parsed plans and Common API v2 payloads."""
    st.markdown("---")
    st.markdown(
        "<style>div.block-container{padding-left:1.5rem;padding-right:1.5rem;max-width:100%;}</style>",
        unsafe_allow_html=True,
    )
    st.markdown("### 🗺️ 旅行ルートマップ（3D・インタラクティブ）")
    if map_plan.get("source_label"):
        st.caption(
            f"表示対象：{map_plan['source_label']} ｜ 各地点の確認・天気/時間シミュレーション・入替・しおり出力が可能です。右上の「⛶ 全画面」「↗ 別タブ」で100%大画面表示できます。"
        )
    else:
        st.caption(
            "今回の生成プランをインタラクティブ地図へ連動表示しています。右上の「⛶ 全画面」「↗ 別タブ」で100%大画面表示できます。"
        )

    analysis = map_plan["analysis"]
    map_html = render_route_map_html(map_plan, height_px=840)
    components.html(map_html, height=850, scrolling=False)

    # Compact transparent spatial & schedule analysis metrics
    col1, col2, col3, col4 = st.columns(4)
    col1.metric("地図表示スポット", f"{analysis['resolved_map_stops']} 箇所")
    col2.metric("座標未確認", f"{analysis['unconfirmed_stops']} 箇所")
    col3.metric("直線移動距離（目安）", f"{analysis['total_straight_distance_km']} km")
    col4.metric(
        "宿泊候補（別レイヤー）",
        f"{len(map_plan['lodging_options'])} 件" if not map_plan["is_day_trip"] else "日帰り（なし）",
    )
    st.caption(f"※{map_plan['route_disclaimer']} ／ {analysis['distance_note']}")

    if analysis.get("backtrack_notes"):
        st.info("ルート空間分析メモ：" + " ／ ".join(analysis["backtrack_notes"]))

    if analysis["total_items"] == 0 and raw_text_for_diag:
        candidate_lines = [
            ln.strip() for ln in raw_text_for_diag.splitlines()
            if any(k in ln for k in ("日目", "午前", "午後", "夕方", "昼", ":"))
        ][:8]
        st.warning(
            "生成プランから時間帯付きスポット行を自動抽出できませんでした。"
            + ("（候補行: " + " / ".join(candidate_lines[:4]) + "）" if candidate_lines else "")
        )

    # Full chronological itinerary list (always preserves unconfirmed stops!)
    with st.expander("📋 マップ対応スポット一覧・営業時間（目安）", expanded=False):
        for day_block in map_plan["days"]:
            st.markdown(f"**{day_block['day']}日目**")
            for s in day_block["stops"]:
                time_txt = (
                    f"{s['arrival']}〜{s['departure']}"
                    if s.get("arrival") and s.get("departure")
                    else (s.get("arrival") or "時間目安")
                )
                if s.get("is_transit_leg"):
                    st.markdown(f"- 🚌 `{time_txt}` {s['title']}（移動区間）")
                    continue
                status_tag = (
                    "" if s["coordinate_status"] == "resolved" else " ⚠️ **座標未確認**"
                )
                hours_txt = (
                    f" ｜ 🕐 {s['hours_text']}"
                    if s.get("hours_text")
                    else " ｜ 🕐 公式サイト要確認"
                )
                stay_tag = (
                    f" ｜ ⏱️ {s['stay_estimate_label']}"
                    if s.get("stay_estimate_label")
                    else ""
                )
                st.markdown(
                    f"- **#{s['order']}** `{time_txt}` **{s['name']}**{status_tag}{stay_tag}{hours_txt}"
                )
        if map_plan["lodging_options"]:
            st.markdown("**🏨 宿泊候補（ルートとは別レイヤー表示）**")
            for h in map_plan["lodging_options"]:
                status_tag = (
                    "" if h["coordinate_status"] == "resolved" else " ⚠️ **座標未確認**"
                )
                st.markdown(
                    f"- **{h['name']}**（{h['city']} {h['area']}）{status_tag} ｜ 🕐 {h['hours_text']}"
                )
        st.caption(map_plan["hours_disclaimer"])

    return map_plan


def render_route_map_section(
    recommendation_text: str,
    *,
    source: str,
    plan_id: str | None = None,
    travel_request: str = "",
    is_day_trip_override: bool | None = None,
    matched_hotels: list[dict] | None = None,
    grounding_spot_names: list[str] | None = None,
    live_images: list[dict] | None = None,
    image_groups: list[dict] | None = None,
    source_label: str = "",
) -> dict | None:
    """Safely parse the generated itinerary and render the interactive route map."""
    if not recommendation_text or not recommendation_text.strip():
        return None

    try:
        map_plan = build_map_plan(
            recommendation_text,
            source=source,
            plan_id=plan_id,
            travel_request=travel_request,
            is_day_trip_override=is_day_trip_override,
            matched_hotels=matched_hotels,
            grounding_spot_names=grounding_spot_names,
            live_images=live_images,
            image_groups=image_groups,
            source_label=source_label,
        )
        return _render_map_plan_widget(
            map_plan,
            source=source,
            raw_text_for_diag=recommendation_text,
        )
    except Exception as exc:
        logger.error("Route map rendering failed safely: %s", exc, exc_info=True)
        st.warning("旅行ルートマップの表示中に問題が発生しました。上の旅行プラン本文・写真・宿泊情報はそのままご利用いただけます。")
        return None


def render_v2_plan_section(
    v2_payload: dict,
    *,
    travel_request: str = "",
    source_label: str = "共通API v2 プラン",
) -> dict | None:
    """Render the interactive route map directly from a Common API v2 POST /v2/plan response."""
    if not isinstance(v2_payload, dict) or not v2_payload:
        return None

    try:
        map_plan = build_map_plan_from_v2(
            v2_payload,
            travel_request=travel_request,
            source_label=source_label,
        )
        raw_md = str(((v2_payload.get("plan") or {}).get("markdown")) or "")
        return _render_map_plan_widget(
            map_plan,
            source="v2_api",
            raw_text_for_diag=raw_md,
        )
    except Exception as exc:
        logger.error("v2 API route map rendering failed safely: %s", exc, exc_info=True)
        st.warning("共通API v2 ルートマップの表示中に問題が発生しました。プラン本文・宿泊情報はそのままご利用いただけます。")
        return None
