"""Interactive 3D / 2D Fukui travel route map renderer for Streamlit.

Renders a self-contained MapLibre GL JS component featuring:
  - Free Japan GSI aerial satellite tiles + 3D terrain elevation (zero API key/billing)
  - Smooth glowing visit-order route lines by day + optional playback HUD
  - Circular photo markers that automatically reveal a floating hover card
    (description, scheduled time, verified opening hours or official link)
    on mouseover and disappear cleanly on mouseout
  - Separate toggleable lodging layer (never chained into visit sequence)
  - Graceful fallback when offline or when coordinates are unconfirmed
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional, Sequence

import streamlit as st
import streamlit.components.v1 as components

from itinerary_map_adapter import build_map_plan

logger = logging.getLogger(__name__)


def render_route_map_html(map_plan: Dict[str, Any], *, height_px: int = 560) -> str:
    """Generate standalone HTML/JS for the MapLibre 3D interactive route map."""
    payload_json = json.dumps(map_plan, ensure_ascii=False).replace("</", "<\\/")

    return f"""<!DOCTYPE html>
<html lang="ja">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <link href="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.css" rel="stylesheet" />
  <script src="https://unpkg.com/maplibre-gl@4.7.1/dist/maplibre-gl.js"></script>
  <style>
    * {{ box-sizing: border-box; margin: 0; padding: 0; }}
    html, body {{
      width: 100%;
      height: {height_px}px;
      overflow: hidden;
      font-family: -apple-system, BlinkMacSystemFont, "Hiragino Kaku Gothic ProN", "Yu Gothic", "Meiryo", sans-serif;
      background: #0b1623;
      color: #f8fafc;
    }}
    #app {{
      position: relative;
      width: 100%;
      height: 100%;
      border-radius: 14px;
      overflow: hidden;
      border: 1px solid rgba(148, 163, 184, 0.28);
      box-shadow: 0 12px 32px rgba(2, 6, 23, 0.35);
    }}
    #map {{
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
    }}

    /* Top-left HUD */
    .hud-top-left {{
      position: absolute;
      top: 12px;
      left: 12px;
      z-index: 20;
      display: flex;
      flex-direction: column;
      gap: 7px;
      max-width: calc(100% - 210px);
      pointer-events: none;
    }}
    .hud-row {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
      pointer-events: auto;
    }}
    .glass {{
      background: rgba(10, 18, 30, 0.78);
      backdrop-filter: blur(10px);
      -webkit-backdrop-filter: blur(10px);
      border: 1px solid rgba(255, 255, 255, 0.14);
      border-radius: 10px;
      color: #f1f5f9;
      box-shadow: 0 6px 20px rgba(0, 0, 0, 0.28);
    }}
    .pill-btn {{
      border: 1px solid rgba(255, 255, 255, 0.16);
      background: rgba(15, 23, 42, 0.76);
      color: #cbd5e1;
      padding: 5px 11px;
      border-radius: 999px;
      font-size: 12px;
      font-weight: 600;
      cursor: pointer;
      transition: all 0.2s ease;
      backdrop-filter: blur(8px);
    }}
    .pill-btn:hover {{
      color: #ffffff;
      border-color: rgba(251, 191, 36, 0.65);
      transform: translateY(-1px);
    }}
    .pill-btn.active {{
      background: linear-gradient(135deg, #f59e0b, #ea580c);
      color: #ffffff;
      border-color: rgba(254, 215, 170, 0.6);
      box-shadow: 0 4px 12px rgba(245, 158, 11, 0.35);
    }}
    .pill-btn.day2.active {{
      background: linear-gradient(135deg, #0ea5e9, #2563eb);
      box-shadow: 0 4px 12px rgba(14, 165, 233, 0.35);
    }}
    .pill-btn.hotel-btn.active {{
      background: linear-gradient(135deg, #8b5cf6, #6d28d9);
      box-shadow: 0 4px 12px rgba(139, 92, 246, 0.35);
    }}
    .disclaimer-bar {{
      font-size: 11px;
      color: #cbd5e1;
      padding: 4px 10px;
      border-radius: 999px;
      display: inline-flex;
      align-items: center;
      gap: 6px;
      width: fit-content;
    }}

    /* Top-right controls */
    .hud-top-right {{
      position: absolute;
      top: 12px;
      right: 12px;
      z-index: 20;
      display: flex;
      flex-direction: column;
      gap: 6px;
      align-items: flex-end;
    }}
    .seg-group {{
      display: inline-flex;
      padding: 3px;
      border-radius: 999px;
      gap: 2px;
    }}
    .seg-btn {{
      border: none;
      background: transparent;
      color: #cbd5e1;
      font-size: 11.5px;
      font-weight: 600;
      padding: 4px 10px;
      border-radius: 999px;
      cursor: pointer;
      transition: all 0.2s ease;
    }}
    .seg-btn.active {{
      background: rgba(255, 255, 255, 0.18);
      color: #ffffff;
    }}

    /* Bottom-left playback HUD (matching sleek dark timeline bar) */
    .hud-bottom-left {{
      position: absolute;
      bottom: 14px;
      left: 12px;
      z-index: 20;
      width: min(360px, calc(100% - 24px));
      padding: 10px 12px;
      display: flex;
      flex-direction: column;
      gap: 7px;
    }}
    .play-header {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      font-size: 12px;
    }}
    .play-controls {{
      display: flex;
      align-items: center;
      gap: 8px;
    }}
    .play-btn {{
      width: 28px;
      height: 28px;
      border-radius: 50%;
      border: none;
      background: linear-gradient(135deg, #fbbf24, #f59e0b);
      color: #0f172a;
      font-size: 12px;
      font-weight: 800;
      cursor: pointer;
      display: inline-flex;
      align-items: center;
      justify-content: center;
      flex-shrink: 0;
      box-shadow: 0 3px 10px rgba(245, 158, 11, 0.4);
      transition: transform 0.18s ease;
    }}
    .play-btn:hover {{ transform: scale(1.08); }}
    .progress-track {{
      flex: 1;
      height: 6px;
      background: rgba(148, 163, 184, 0.28);
      border-radius: 999px;
      cursor: pointer;
      position: relative;
      overflow: hidden;
    }}
    .progress-fill {{
      height: 100%;
      width: 0%;
      background: linear-gradient(90deg, #fbbf24, #f97316);
      border-radius: 999px;
      transition: width 0.08s linear;
    }}
    .speed-btn {{
      border: 1px solid rgba(255, 255, 255, 0.16);
      background: rgba(255, 255, 255, 0.08);
      color: #e2e8f0;
      font-size: 11px;
      font-weight: 600;
      padding: 2px 7px;
      border-radius: 6px;
      cursor: pointer;
    }}
    .now-label {{
      font-size: 11.5px;
      color: #fde68a;
      white-space: nowrap;
      overflow: hidden;
      text-overflow: ellipsis;
    }}

    /* Circular Photo Spot Marker */
    .spot-marker {{
      position: relative;
      display: flex;
      flex-direction: column;
      align-items: center;
      cursor: pointer;
      user-select: none;
      transform-origin: bottom center;
      transition: transform 0.28s cubic-bezier(0.34, 1.56, 0.64, 1), filter 0.2s ease;
    }}
    .spot-marker:hover,
    .spot-marker.is-active {{
      transform: scale(1.18) translateY(-4px);
      z-index: 40 !important;
    }}
    .spot-ring {{
      position: relative;
      width: 48px;
      height: 48px;
      border-radius: 50%;
      padding: 2.5px;
      background: linear-gradient(135deg, #fde68a, #f59e0b);
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.48), 0 0 0 3px rgba(245, 158, 11, 0.25);
      transition: box-shadow 0.25s ease;
    }}
    .spot-marker.day-2 .spot-ring {{
      background: linear-gradient(135deg, #7dd3fc, #0ea5e9);
      box-shadow: 0 6px 18px rgba(0, 0, 0, 0.48), 0 0 0 3px rgba(14, 165, 233, 0.25);
    }}
    .spot-marker.hotel-marker .spot-ring {{
      width: 40px;
      height: 40px;
      background: linear-gradient(135deg, #c4b5fd, #8b5cf6);
      box-shadow: 0 6px 16px rgba(0, 0, 0, 0.45), 0 0 0 3px rgba(139, 92, 246, 0.24);
    }}
    .spot-marker:hover .spot-ring,
    .spot-marker.is-active .spot-ring {{
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.6), 0 0 0 6px rgba(251, 191, 36, 0.42);
    }}
    .spot-photo-wrap {{
      width: 100%;
      height: 100%;
      border-radius: 50%;
      overflow: hidden;
      background: #1e293b;
      display: flex;
      align-items: center;
      justify-content: center;
      font-size: 20px;
    }}
    .spot-photo-wrap img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .spot-order-badge {{
      position: absolute;
      top: -5px;
      right: -5px;
      min-width: 20px;
      height: 20px;
      padding: 0 5px;
      border-radius: 999px;
      background: #ea580c;
      color: #ffffff;
      font-size: 11px;
      font-weight: 800;
      border: 2px solid #fffbeb;
      display: flex;
      align-items: center;
      justify-content: center;
      box-shadow: 0 2px 6px rgba(0, 0, 0, 0.4);
    }}
    .spot-marker.day-2 .spot-order-badge {{
      background: #0284c7;
      border-color: #f0f9ff;
    }}
    .spot-stem {{
      width: 2px;
      height: 10px;
      background: linear-gradient(to bottom, #fbbf24, rgba(251, 191, 36, 0.1));
    }}
    .spot-marker.day-2 .spot-stem {{
      background: linear-gradient(to bottom, #38bdf8, rgba(56, 189, 248, 0.1));
    }}
    .spot-label {{
      margin-top: 2px;
      padding: 2px 7px;
      border-radius: 6px;
      background: rgba(15, 23, 42, 0.85);
      border: 1px solid rgba(255, 255, 255, 0.15);
      color: #f8fafc;
      font-size: 11px;
      font-weight: 600;
      white-space: nowrap;
      max-width: 138px;
      overflow: hidden;
      text-overflow: ellipsis;
      box-shadow: 0 2px 8px rgba(0, 0, 0, 0.35);
    }}

    /* Floating Hover Card (appears on hover, disappears on leave) */
    #hoverCard {{
      position: absolute;
      z-index: 60;
      width: 315px;
      max-width: calc(100% - 24px);
      background: rgba(12, 20, 34, 0.94);
      backdrop-filter: blur(14px);
      -webkit-backdrop-filter: blur(14px);
      border: 1px solid rgba(251, 191, 36, 0.42);
      border-radius: 14px;
      overflow: hidden;
      box-shadow: 0 18px 42px rgba(0, 0, 0, 0.58);
      opacity: 0;
      transform: translateY(8px) scale(0.97);
      pointer-events: none;
      transition: opacity 0.2s ease, transform 0.22s cubic-bezier(0.22, 1, 0.36, 1);
    }}
    #hoverCard.visible {{
      opacity: 1;
      transform: translateY(0) scale(1);
      pointer-events: auto;
    }}
    .hc-hero {{
      position: relative;
      height: 112px;
      background: linear-gradient(135deg, #1e3a5f, #0f172a);
      overflow: hidden;
    }}
    .hc-hero img {{
      width: 100%;
      height: 100%;
      object-fit: cover;
      display: block;
    }}
    .hc-hero-overlay {{
      position: absolute;
      inset: 0;
      background: linear-gradient(to top, rgba(12, 20, 34, 0.95) 0%, rgba(12, 20, 34, 0.18) 65%);
      display: flex;
      flex-direction: column;
      justify-content: flex-end;
      padding: 10px 12px 8px;
    }}
    .hc-badges {{
      display: flex;
      align-items: center;
      gap: 6px;
      flex-wrap: wrap;
      margin-bottom: 4px;
    }}
    .hc-badge {{
      font-size: 10.5px;
      font-weight: 700;
      padding: 2px 7px;
      border-radius: 999px;
      background: #f59e0b;
      color: #0f172a;
    }}
    .hc-badge.day2 {{ background: #38bdf8; color: #082f49; }}
    .hc-badge.hotel {{ background: #a78bfa; color: #1e1b4b; }}
    .hc-time {{
      font-size: 11px;
      color: #fde68a;
      font-weight: 600;
    }}
    .hc-title {{
      font-size: 15px;
      font-weight: 800;
      color: #ffffff;
      line-height: 1.25;
    }}
    .hc-body {{
      padding: 10px 12px 12px;
      display: flex;
      flex-direction: column;
      gap: 8px;
      font-size: 12px;
      line-height: 1.5;
    }}
    .hc-hours-box {{
      background: rgba(251, 191, 36, 0.1);
      border: 1px solid rgba(251, 191, 36, 0.28);
      border-radius: 9px;
      padding: 7px 9px;
      display: flex;
      flex-direction: column;
      gap: 2px;
    }}
    .hc-hours-title {{
      font-size: 11px;
      font-weight: 700;
      color: #fcd34d;
    }}
    .hc-hours-val {{
      font-size: 11.5px;
      color: #f8fafc;
    }}
    .hc-hours-sub {{
      font-size: 10.5px;
      color: #94a3b8;
    }}
    .hc-desc {{
      color: #e2e8f0;
      font-size: 11.8px;
      display: -webkit-box;
      -webkit-line-clamp: 3;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .hc-plan-note {{
      font-size: 11px;
      color: #cbd5e1;
      border-left: 2.5px solid #38bdf8;
      padding-left: 8px;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
      overflow: hidden;
    }}
    .hc-footer {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 8px;
      padding-top: 4px;
      border-top: 1px solid rgba(255, 255, 255, 0.08);
      font-size: 11px;
      color: #94a3b8;
    }}
    .hc-link {{
      color: #38bdf8;
      text-decoration: none;
      font-weight: 600;
      white-space: nowrap;
    }}
    .hc-link:hover {{ text-decoration: underline; }}

    /* Offline / Fallback Banner */
    #fallbackBox {{
      display: none;
      position: absolute;
      inset: 0;
      z-index: 80;
      background: linear-gradient(135deg, #0f172a, #1e293b);
      padding: 28px;
      align-items: center;
      justify-content: center;
      text-align: center;
      flex-direction: column;
      gap: 10px;
    }}
    .maplibregl-ctrl-attrib {{
      background: rgba(15, 23, 42, 0.72) !important;
      color: #94a3b8 !important;
      font-size: 10px !important;
    }}
    .maplibregl-ctrl-attrib a {{ color: #cbd5e1 !important; }}
  </style>
</head>
<body>
  <div id="app">
    <div id="map"></div>

    <!-- Top-left Day & Layer Controls -->
    <div class="hud-top-left">
      <div class="hud-row" id="dayControls"></div>
      <div class="disclaimer-bar glass">
        <span>🧭</span>
        <span id="disclaimerText">地図上の線は訪問順の目安です</span>
      </div>
    </div>

    <!-- Top-right Style & 3D Pitch Toggle -->
    <div class="hud-top-right">
      <div class="seg-group glass">
        <button id="btnSat" class="seg-btn active">🛰️ 3D衛星</button>
        <button id="btnStd" class="seg-btn">🗺️ 標準</button>
      </div>
      <div class="seg-group glass">
        <button id="btn3D" class="seg-btn active">3D俯瞰</button>
        <button id="btn2D" class="seg-btn">2D平面</button>
      </div>
    </div>

    <!-- Bottom-left Dynamic Route Playback HUD -->
    <div class="hud-bottom-left glass" id="playbackHud">
      <div class="play-header">
        <span class="now-label" id="nowLabel">地点にマウスを重ねると詳細・営業時間が表示されます</span>
        <button id="speedBtn" class="speed-btn" title="再生速度切替">1x</button>
      </div>
      <div class="play-controls">
        <button id="playBtn" class="play-btn" title="ルート動態再生">▶</button>
        <div class="progress-track" id="progressTrack">
          <div class="progress-fill" id="progressFill"></div>
        </div>
        <button id="fitBtn" class="speed-btn" title="全体表示に戻す">全体</button>
      </div>
    </div>

    <!-- Floating Hover Detail Card -->
    <div id="hoverCard" aria-live="polite">
      <div class="hc-hero">
        <img id="hcImg" alt="" />
        <div class="hc-hero-overlay">
          <div class="hc-badges">
            <span id="hcBadge" class="hc-badge"></span>
            <span id="hcTime" class="hc-time"></span>
          </div>
          <div id="hcTitle" class="hc-title"></div>
        </div>
      </div>
      <div class="hc-body">
        <div class="hc-hours-box">
          <div class="hc-hours-title" id="hcHoursLabel">🕐 営業時間・拝観時間（目安）</div>
          <div class="hc-hours-val" id="hcHoursVal"></div>
          <div class="hc-hours-sub" id="hcHoursSub"></div>
        </div>
        <div class="hc-desc" id="hcDesc"></div>
        <div class="hc-plan-note" id="hcPlanNote"></div>
        <div class="hc-footer">
          <span id="hcAddr" style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap;"></span>
          <a id="hcLink" class="hc-link" target="_blank" rel="noopener noreferrer">公式サイト ↗</a>
        </div>
      </div>
    </div>

    <!-- Offline / Error Fallback -->
    <div id="fallbackBox">
      <div style="font-size:28px;">🗺️</div>
      <div style="font-size:15px;font-weight:700;">地図を表示できませんでした</div>
      <div id="fallbackMsg" style="font-size:12.5px;color:#cbd5e1;max-width:440px;line-height:1.6;">
        オフライン環境または座標未確認のため地図タイルを読み込めません。下の旅行プラン本文・行程リストはそのままご利用いただけます。
      </div>
    </div>
  </div>

  <script>
    const PLAN = {payload_json};

    const appEl = document.getElementById('app');
    const hoverCard = document.getElementById('hoverCard');
    const fallbackBox = document.getElementById('fallbackBox');
    const fallbackMsg = document.getElementById('fallbackMsg');

    document.getElementById('disclaimerText').textContent =
      PLAN.route_disclaimer || '地図上の線は訪問順の目安です';

    // Collect all resolved visit stops
    const allResolvedStops = [];
    (PLAN.days || []).forEach(d => {{
      (d.stops || []).forEach(s => {{
        if (!s.is_transit_leg && s.coordinate_status === 'resolved' && s.lat != null && s.lng != null) {{
          allResolvedStops.push(s);
        }}
      }});
    }});

    const lodgingOptions = (PLAN.lodging_options || []).filter(
      h => h.coordinate_status === 'resolved' && h.lat != null && h.lng != null
    );

    if (typeof maplibregl === 'undefined') {{
      fallbackBox.style.display = 'flex';
      fallbackMsg.textContent =
        'MapLibre GL JS を読み込めませんでした（オフラインまたはネットワーク制限）。旅行プラン本文と行程リストはそのままご利用いただけます。';
    }} else if (allResolvedStops.length === 0 && lodgingOptions.length === 0) {{
      fallbackBox.style.display = 'flex';
      fallbackMsg.textContent =
        '今回のプランから座標を確認できたスポットがありませんでした（座標未確認）。下の行程リストをご確認ください。';
    }} else {{
      initMap();
    }}

    function kindIcon(kind) {{
      const map = {{
        visit: '📍',
        meal: '🍜',
        rest: '☕',
        transport: '🚉',
        lodging: '🏨',
        lodging_option: '♨️'
      }};
      return map[kind] || '📍';
    }}

    function createGsiStyle(mode) {{
      const tileUrl = mode === 'std'
        ? 'https://cyberjapandata.gsi.go.jp/xyz/std/{{z}}/{{x}}/{{y}}.png'
        : 'https://cyberjapandata.gsi.go.jp/xyz/seamlessphoto/{{z}}/{{x}}/{{y}}.jpg';

      return {{
        version: 8,
        sources: {{
          basemap: {{
            type: 'raster',
            tiles: [tileUrl],
            tileSize: 256,
            maxzoom: 18,
            attribution: '地図・航空写真: <a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank">国土地理院</a>'
          }},
          terrainDem: {{
            type: 'raster-dem',
            tiles: ['https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{{z}}/{{x}}/{{y}}.png'],
            encoding: 'terrarium',
            tileSize: 256,
            maxzoom: 15
          }}
        }},
        layers: [
          {{
            id: 'basemap-layer',
            type: 'raster',
            source: 'basemap',
            paint: {{
              'raster-brightness-max': mode === 'std' ? 0.96 : 0.92,
              'raster-contrast': mode === 'std' ? 0.02 : 0.08
            }}
          }}
        ]
      }};
    }}

    // Interpolate gentle curved arc between two [lng, lat] points for visual polish
    function makeArcPoints(a, b, steps = 28) {{
      const pts = [];
      const dx = b[0] - a[0];
      const dy = b[1] - a[1];
      const dist = Math.hypot(dx, dy);
      const lift = Math.min(dist * 0.14, 0.025);
      // Perpendicular offset slightly northward/outward
      const nx = dist > 0 ? -dy / dist : 0;
      const ny = dist > 0 ? dx / dist : 0;
      const mx = (a[0] + b[0]) / 2 + nx * lift;
      const my = (a[1] + b[1]) / 2 + ny * lift;

      for (let i = 0; i <= steps; i++) {{
        const t = i / steps;
        const u = 1 - t;
        const x = u * u * a[0] + 2 * u * t * mx + t * t * b[0];
        const y = u * u * a[1] + 2 * u * t * my + t * t * b[1];
        pts.push([x, y]);
      }}
      return pts;
    }}

    function initMap() {{
      let activeDay = 'all';
      let showHotels = lodgingOptions.length > 0;
      let baseMode = 'sat';
      let is3D = true;

      let hideTimer = null;
      let cardPinned = false;
      let hoveredItemId = null;

      let spotMarkers = [];
      let hotelMarkers = [];

      // Playback state
      let isPlaying = false;
      let playProgress = 0;
      let playSpeed = 1;
      let animFrameId = null;
      let activeRouteCoords = [];
      let activeRouteStopIndices = [];
      let activeStopsList = [];

      const map = new maplibregl.Map({{
        container: 'map',
        style: createGsiStyle('sat'),
        center: [136.22, 36.06],
        zoom: 10.5,
        pitch: 56,
        bearing: -14,
        maxPitch: 72,
        antialias: true
      }});

      map.addControl(new maplibregl.NavigationControl({{ visualizePitch: true }}), 'bottom-right');

      function applyTerrain() {{
        try {{
          if (is3D && map.getSource('terrainDem')) {{
            map.setTerrain({{ source: 'terrainDem', exaggeration: 1.45 }});
          }} else {{
            map.setTerrain(null);
          }}
        }} catch (e) {{
          // Graceful degradation if DEM tiles fail
        }}
      }}

      function getFilteredStops() {{
        if (activeDay === 'all') return allResolvedStops;
        return allResolvedStops.filter(s => String(s.day) === String(activeDay));
      }}

      function buildRouteGeoJson() {{
        const features = [];
        activeRouteCoords = [];
        activeRouteStopIndices = [];
        activeStopsList = getFilteredStops();

        (PLAN.days || []).forEach(d => {{
          if (activeDay !== 'all' && String(d.day) !== String(activeDay)) return;
          (d.segments || []).forEach(seg => {{
            const arc = makeArcPoints(seg.from_coord, seg.to_coord, 26);
            features.push({{
              type: 'Feature',
              properties: {{
                day: d.day,
                gap: seg.gap_unconfirmed ? 1 : 0
              }},
              geometry: {{
                type: 'LineString',
                coordinates: arc
              }}
            }});
            if (!seg.gap_unconfirmed) {{
              if (activeRouteCoords.length === 0) {{
                activeRouteStopIndices.push({{ idx: 0, order: seg.from_order }});
              }}
              activeRouteCoords.push(...arc);
              activeRouteStopIndices.push({{ idx: activeRouteCoords.length - 1, order: seg.to_order }});
            }}
          }});
        }});

        return {{ type: 'FeatureCollection', features }};
      }}

      function ensureRouteLayers() {{
        const routeData = buildRouteGeoJson();
        if (!map.getSource('route-source')) {{
          map.addSource('route-source', {{ type: 'geojson', data: routeData }});
        }} else {{
          map.getSource('route-source').setData(routeData);
        }}

        if (!map.getLayer('route-glow')) {{
          map.addLayer({{
            id: 'route-glow',
            type: 'line',
            source: 'route-source',
            layout: {{ 'line-cap': 'round', 'line-join': 'round' }},
            paint: {{
              'line-color': ['case', ['==', ['get', 'day'], 2], '#38bdf8', '#fbbf24'],
              'line-width': 11,
              'line-opacity': ['case', ['==', ['get', 'gap'], 1], 0.1, 0.34],
              'line-blur': 6
            }}
          }});
        }}
        if (!map.getLayer('route-core')) {{
          map.addLayer({{
            id: 'route-core',
            type: 'line',
            source: 'route-source',
            layout: {{ 'line-cap': 'round', 'line-join': 'round' }},
            paint: {{
              'line-color': ['case', ['==', ['get', 'day'], 2], '#7dd3fc', '#fde68a'],
              'line-width': 3.6,
              'line-opacity': ['case', ['==', ['get', 'gap'], 1], 0.55, 0.95],
              'line-dasharray': ['case', ['==', ['get', 'gap'], 1], ['literal', [2, 3]], ['literal', [1, 0]]]
            }}
          }});
        }}

        // Moving beacon point for route playback
        const beaconData = {{ type: 'FeatureCollection', features: [] }};
        if (!map.getSource('beacon-source')) {{
          map.addSource('beacon-source', {{ type: 'geojson', data: beaconData }});
        }}
        if (!map.getLayer('beacon-halo')) {{
          map.addLayer({{
            id: 'beacon-halo',
            type: 'circle',
            source: 'beacon-source',
            paint: {{
              'circle-radius': 15,
              'circle-color': '#fbbf24',
              'circle-opacity': 0.32,
              'circle-blur': 0.5
            }}
          }});
        }}
        if (!map.getLayer('beacon-core')) {{
          map.addLayer({{
            id: 'beacon-core',
            type: 'circle',
            source: 'beacon-source',
            paint: {{
              'circle-radius': 6,
              'circle-color': '#ffffff',
              'circle-stroke-width': 3,
              'circle-stroke-color': '#f59e0b'
            }}
          }});
        }}
      }}

      function clearMarkers() {{
        spotMarkers.forEach(m => m.marker.remove());
        hotelMarkers.forEach(m => m.marker.remove());
        spotMarkers = [];
        hotelMarkers = [];
      }}

      function positionHoverCard(lngLat) {{
        const pt = map.project(lngLat);
        const w = appEl.clientWidth;
        const h = appEl.clientHeight;
        const cardW = hoverCard.offsetWidth || 315;
        const cardH = hoverCard.offsetHeight || 295;

        let left = pt.x + 34;
        if (left + cardW > w - 12) {{
          left = pt.x - cardW - 34;
        }}
        left = Math.max(12, Math.min(left, w - cardW - 12));

        let top = pt.y - cardH / 2;
        top = Math.max(54, Math.min(top, h - cardH - 76));

        hoverCard.style.left = `${{Math.round(left)}}px`;
        hoverCard.style.top = `${{Math.round(top)}}px`;
      }}

      function showHoverCard(item, isHotel, lngLat) {{
        clearTimeout(hideTimer);
        hoveredItemId = isHotel ? `hotel_${{item.order}}` : `stop_${{item.order}}`;

        const img = document.getElementById('hcImg');
        if (item.photo_url) {{
          img.src = item.photo_url;
          img.style.display = 'block';
          img.onerror = () => {{ img.style.display = 'none'; }};
        }} else {{
          img.style.display = 'none';
        }}

        const badge = document.getElementById('hcBadge');
        if (isHotel) {{
          badge.className = 'hc-badge hotel';
          badge.textContent = item.onsen ? '♨️ 宿泊候補（温泉）' : '🏨 宿泊候補';
          document.getElementById('hcTime').textContent = `${{item.city || ''}} ${{item.area || ''}}`.trim();
        }} else {{
          badge.className = `hc-badge ${{item.day === 2 ? 'day2' : ''}}`;
          badge.textContent = `${{item.day}}日目 · 訪問 #${{item.order}}`;
          const timeStr = item.arrival
            ? (item.departure ? `${{item.arrival}}〜${{item.departure}}` : `${{item.arrival}}`)
            : '時間目安なし';
          const stayStr = item.stay_minutes ? `（約${{item.stay_minutes}}分）` : '';
          document.getElementById('hcTime').textContent = timeStr + stayStr;
        }}

        document.getElementById('hcTitle').textContent = item.name;

        const hLabel = document.getElementById('hcHoursLabel');
        const hVal = document.getElementById('hcHoursVal');
        const hSub = document.getElementById('hcHoursSub');

        if (isHotel) {{
          hLabel.textContent = '🕐 チェックイン / チェックアウト';
          hVal.textContent = item.hours_text || '公式サイトをご確認ください';
          hSub.textContent = item.hours_closed || '';
        }} else if (item.hours_text) {{
          hLabel.textContent = '🕐 営業時間・拝観時間（目安）';
          hVal.textContent = item.hours_text;
          hSub.textContent = (item.hours_closed ? `定休: ${{item.hours_closed}} ／ ` : '') + '最新情報は公式サイトで確認';
        }} else {{
          hLabel.textContent = '🕐 営業時間・拝観時間';
          hVal.textContent = '公式サイトをご確認ください（データ未登録）';
          hSub.textContent = '※推測による営業時間は表示しません';
        }}

        const descEl = document.getElementById('hcDesc');
        const noteEl = document.getElementById('hcPlanNote');
        if (item.official_description) {{
          descEl.textContent = item.official_description;
          descEl.style.display = '-webkit-box';
        }} else {{
          descEl.style.display = 'none';
        }}

        if (!isHotel && item.reason) {{
          noteEl.textContent = `行程メモ：${{item.reason}}`;
          noteEl.style.display = '-webkit-box';
        }} else {{
          noteEl.style.display = 'none';
        }}

        document.getElementById('hcAddr').textContent = item.address ? `📍 ${{item.address}}` : (item.area ? `📍 ${{item.area}}` : '');

        const linkEl = document.getElementById('hcLink');
        const url = isHotel ? (item.homepage || item.maps_url) : (item.official_url || item.hours_source);
        if (url && /^https?:\\/\\//.test(url)) {{
          linkEl.href = url;
          linkEl.style.display = 'inline';
        }} else {{
          linkEl.style.display = 'none';
        }}

        hoverCard.classList.add('visible');
        positionHoverCard(lngLat);
      }}

      function scheduleHideCard() {{
        if (cardPinned) return;
        clearTimeout(hideTimer);
        hideTimer = setTimeout(() => {{
          hoverCard.classList.remove('visible');
          hoveredItemId = null;
        }}, 180);
      }}

      hoverCard.addEventListener('mouseenter', () => {{
        clearTimeout(hideTimer);
      }});
      hoverCard.addEventListener('mouseleave', () => {{
        scheduleHideCard();
      }});

      function renderMarkers() {{
        clearMarkers();
        const stops = getFilteredStops();

        // Slight visual jitter ONLY when multiple visits share identical coords (e.g., return to Fukui Station)
        const coordCounts = {{}};
        stops.forEach(s => {{
          const key = `${{s.lat.toFixed(5)}},${{s.lng.toFixed(5)}}`;
          const count = coordCounts[key] || 0;
          coordCounts[key] = count + 1;
          const offsetLng = count === 0 ? 0 : (count % 2 === 1 ? 0.0022 : -0.0022);
          const offsetLat = count === 0 ? 0 : 0.0014 * count;
          const pos = [s.lng + offsetLng, s.lat + offsetLat];

          const el = document.createElement('div');
          el.className = `spot-marker day-${{s.day}}`;
          el.innerHTML = `
            <div class="spot-ring">
              <div class="spot-photo-wrap">
                ${{s.photo_url
                  ? `<img src="${{s.photo_url}}" alt="" loading="lazy" onerror="this.parentElement.textContent='${{kindIcon(s.kind)}}'" />`
                  : kindIcon(s.kind)}}
              </div>
              <span class="spot-order-badge">${{s.order}}</span>
            </div>
            <div class="spot-stem"></div>
            <div class="spot-label">${{s.name}}</div>
          `;

          el.addEventListener('mouseenter', () => {{
            cardPinned = false;
            showHoverCard(s, false, pos);
          }});
          el.addEventListener('mouseleave', () => {{
            scheduleHideCard();
          }});
          el.addEventListener('click', (e) => {{
            e.stopPropagation();
            cardPinned = true;
            showHoverCard(s, false, pos);
            map.flyTo({{ center: pos, zoom: Math.max(map.getZoom(), 13.2), pitch: is3D ? 60 : 0, duration: 900 }});
          }});

          const marker = new maplibregl.Marker({{ element: el, anchor: 'bottom' }})
            .setLngLat(pos)
            .addTo(map);

          spotMarkers.push({{ stop: s, marker, el, pos }});
        }});

        if (showHotels) {{
          lodgingOptions.forEach(h => {{
            const pos = [h.lng, h.lat];
            const el = document.createElement('div');
            el.className = 'spot-marker hotel-marker';
            el.innerHTML = `
              <div class="spot-ring">
                <div class="spot-photo-wrap">
                  ${{h.photo_url
                    ? `<img src="${{h.photo_url}}" alt="" loading="lazy" onerror="this.parentElement.textContent='♨️'" />`
                    : (h.onsen ? '♨️' : '🏨')}}
                </div>
              </div>
              <div class="spot-stem"></div>
              <div class="spot-label">🏨 ${{h.name}}</div>
            `;

            el.addEventListener('mouseenter', () => {{
              cardPinned = false;
              showHoverCard(h, true, pos);
            }});
            el.addEventListener('mouseleave', () => {{
              scheduleHideCard();
            }});
            el.addEventListener('click', (e) => {{
              e.stopPropagation();
              cardPinned = true;
              showHoverCard(h, true, pos);
              map.flyTo({{ center: pos, zoom: Math.max(map.getZoom(), 13.8), pitch: is3D ? 58 : 0, duration: 900 }});
            }});

            const marker = new maplibregl.Marker({{ element: el, anchor: 'bottom' }})
              .setLngLat(pos)
              .addTo(map);
            hotelMarkers.push({{ hotel: h, marker, el, pos }});
          }});
        }}
      }}

      function fitToActivePoints() {{
        const coords = getFilteredStops().map(s => [s.lng, s.lat]);
        if (showHotels) {{
          lodgingOptions.forEach(h => coords.push([h.lng, h.lat]));
        }}
        if (coords.length === 0) return;
        if (coords.length === 1) {{
          map.flyTo({{ center: coords[0], zoom: 13.5, pitch: is3D ? 56 : 0, bearing: -14, duration: 900 }});
          return;
        }}
        const bounds = coords.reduce(
          (b, c) => b.extend(c),
          new maplibregl.LngLatBounds(coords[0], coords[0])
        );
        map.fitBounds(bounds, {{
          padding: {{ top: 75, bottom: 95, left: 65, right: 65 }},
          pitch: is3D ? 56 : 0,
          bearing: is3D ? -14 : 0,
          maxZoom: 14.2,
          duration: 1000
        }});
      }}

      function buildDayButtons() {{
        const wrap = document.getElementById('dayControls');
        wrap.innerHTML = '';

        const allBtn = document.createElement('button');
        allBtn.className = `pill-btn ${{activeDay === 'all' ? 'active' : ''}}`;
        allBtn.textContent = 'すべての日程';
        allBtn.onclick = () => {{ activeDay = 'all'; stopPlayback(); refreshAll(); }};
        wrap.appendChild(allBtn);

        (PLAN.days || []).forEach(d => {{
          const btn = document.createElement('button');
          btn.className = `pill-btn day${{d.day}} ${{String(activeDay) === String(d.day) ? 'active' : ''}}`;
          btn.textContent = `${{d.day}}日目`;
          btn.onclick = () => {{ activeDay = String(d.day); stopPlayback(); refreshAll(); }};
          wrap.appendChild(btn);
        }});

        if (lodgingOptions.length > 0) {{
          const hBtn = document.createElement('button');
          hBtn.className = `pill-btn hotel-btn ${{showHotels ? 'active' : ''}}`;
          hBtn.textContent = `🏨 宿泊候補 (${{lodgingOptions.length}})`;
          hBtn.onclick = () => {{ showHotels = !showHotels; buildDayButtons(); renderMarkers(); }};
          wrap.appendChild(hBtn);
        }}
      }}

      function updatePlaybackFrame(progress) {{
        if (activeRouteCoords.length < 2) return;
        const idx = Math.min(
          activeRouteCoords.length - 1,
          Math.floor(progress * (activeRouteCoords.length - 1))
        );
        const pt = activeRouteCoords[idx];
        const beaconSrc = map.getSource('beacon-source');
        if (beaconSrc) {{
          beaconSrc.setData({{
            type: 'FeatureCollection',
            features: [{{ type: 'Feature', geometry: {{ type: 'Point', coordinates: pt }} }}]
          }});
        }}
        document.getElementById('progressFill').style.width = `${{(progress * 100).toFixed(1)}}%`;

        // Find nearest passed stop
        let currentOrder = activeRouteStopIndices[0]?.order;
        for (const item of activeRouteStopIndices) {{
          if (idx >= item.idx) currentOrder = item.order;
        }}
        const activeStop = activeStopsList.find(s => s.order === currentOrder);
        spotMarkers.forEach(m => m.el.classList.toggle('is-active', m.stop.order === currentOrder));
        if (activeStop) {{
          const t = activeStop.arrival ? `${{activeStop.arrival}} ` : '';
          document.getElementById('nowLabel').textContent = `▶ #${{activeStop.order}} ${{t}}${{activeStop.name}}`;
        }}
      }}

      function stopPlayback() {{
        isPlaying = false;
        if (animFrameId) cancelAnimationFrame(animFrameId);
        document.getElementById('playBtn').textContent = '▶';
        spotMarkers.forEach(m => m.el.classList.remove('is-active'));
      }}

      function stepPlayback() {{
        if (!isPlaying) return;
        playProgress += 0.0022 * playSpeed;
        if (playProgress >= 1) {{
          playProgress = 1;
          updatePlaybackFrame(playProgress);
          stopPlayback();
          return;
        }}
        updatePlaybackFrame(playProgress);
        animFrameId = requestAnimationFrame(stepPlayback);
      }}

      function refreshAll() {{
        buildDayButtons();
        ensureRouteLayers();
        renderMarkers();
        fitToActivePoints();
        const hud = document.getElementById('playbackHud');
        hud.style.display = activeRouteCoords.length >= 2 ? 'flex' : 'none';
      }}

      // Controls bindings
      document.getElementById('playBtn').onclick = () => {{
        if (activeRouteCoords.length < 2) return;
        if (isPlaying) {{
          stopPlayback();
        }} else {{
          if (playProgress >= 0.99) playProgress = 0;
          isPlaying = true;
          document.getElementById('playBtn').textContent = '⏸';
          stepPlayback();
        }}
      }};

      document.getElementById('speedBtn').onclick = () => {{
        playSpeed = playSpeed === 1 ? 2 : 1;
        document.getElementById('speedBtn').textContent = `${{playSpeed}}x`;
      }};

      document.getElementById('fitBtn').onclick = () => {{
        stopPlayback();
        fitToActivePoints();
      }};

      document.getElementById('progressTrack').onclick = (e) => {{
        if (activeRouteCoords.length < 2) return;
        const rect = e.currentTarget.getBoundingClientRect();
        playProgress = Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width));
        updatePlaybackFrame(playProgress);
      }};

      document.getElementById('btnSat').onclick = () => {{
        if (baseMode === 'sat') return;
        baseMode = 'sat';
        document.getElementById('btnSat').classList.add('active');
        document.getElementById('btnStd').classList.remove('active');
        map.setStyle(createGsiStyle('sat'));
        map.once('style.load', () => {{ applyTerrain(); ensureRouteLayers(); }});
      }};

      document.getElementById('btnStd').onclick = () => {{
        if (baseMode === 'std') return;
        baseMode = 'std';
        document.getElementById('btnStd').classList.add('active');
        document.getElementById('btnSat').classList.remove('active');
        map.setStyle(createGsiStyle('std'));
        map.once('style.load', () => {{ applyTerrain(); ensureRouteLayers(); }});
      }};

      document.getElementById('btn3D').onclick = () => {{
        is3D = true;
        document.getElementById('btn3D').classList.add('active');
        document.getElementById('btn2D').classList.remove('active');
        applyTerrain();
        map.easeTo({{ pitch: 56, bearing: -14, duration: 700 }});
      }};

      document.getElementById('btn2D').onclick = () => {{
        is3D = false;
        document.getElementById('btn2D').classList.add('active');
        document.getElementById('btn3D').classList.remove('active');
        applyTerrain();
        map.easeTo({{ pitch: 0, bearing: 0, duration: 700 }});
      }};

      map.on('click', () => {{
        cardPinned = false;
        hoverCard.classList.remove('visible');
      }});

      map.on('load', () => {{
        applyTerrain();
        refreshAll();
      }});
    }}
  </script>
</body>
</html>
"""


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

        st.markdown("---")
        st.markdown("### 🗺️ 旅行ルートマップ（3D・インタラクティブ）")
        if source == "replay":
            st.caption(
                f"表示対象：{map_plan['source_label']} ｜ 各地点のアイコンにマウスを重ねると紹介・営業時間（目安）が表示されます。"
            )
        else:
            st.caption(
                "今回の生成プランから抽出したルート表示です。各地点のアイコンにマウスを重ねると紹介・営業時間（目安）が表示されます。"
            )

        analysis = map_plan["analysis"]
        map_html = render_route_map_html(map_plan, height_px=560)
        components.html(map_html, height=572, scrolling=False)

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
                    st.markdown(
                        f"- **#{s['order']}** `{time_txt}` **{s['name']}**{status_tag}{hours_txt}"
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
    except Exception as exc:
        logger.error("Route map rendering failed safely: %s", exc, exc_info=True)
        st.warning("旅行ルートマップの表示中に問題が発生しました。上の旅行プラン本文・写真・宿泊情報はそのままご利用いただけます。")
        return None
