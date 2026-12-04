# -*- coding: utf-8 -*-
# =====================================================================
# 集計2: 宿泊機能の利用実態（今回72h窓: 2026-09-11 18:00〜09-14 18:00 JST）
# 入力: BigQuery fukui-tourism.evaluation.{recommendations, user_profiles}
#       + src/hotels.json（施設マスタ）+ src/hotel_card_matching.py（本番と同一の照合ロジック）
# 実行日: 2026-09-14
# ※カード照合は本番と同一ロジック（hotel_card_matching.match_hotels）を
#   流用するため .sql ではなく .py で保存（SQLでは再現できない）。
# ※HP/地図クリック率は計測不能: カードのリンクは st.link_button
#   （eval_main.py:638,730）でクリックログを記録していないため。
#
# 実行結果（2026-09-14）:
#   生成数: 829 / 宿泊提案節あり: 827 (99.8%) / カード1枚以上: 826 (99.6%)
#   節抽出fallback: 2 / カード枚数分布: {0:3, 1:8, 2:34, 3:443, 4:279, 5:56, 6:6}
#   提案施設上位: 柏樹關391, グランディア芳泉303, べにや288, まつや千千181,
#                 野乃福井178, 料理旅館平成120, 清風荘115, 灰屋94, ゆ楽83, JAM勝山63
#   プロフィール登録: 899（要望文あり100%）
#   温泉系（温泉|露天風呂|源泉|湯）を含む要望: 362 (40.3%)
#     内訳: 温泉297 / 露天風呂77 / 源泉13 / 湯11（重複あり）
#   その他頻出語: 泊239, 宿194, 海134, 恐竜100, 車89, 海鮮79, ゆっくり77,
#                 寺73, グルメ62, ホテル45, 歴史44
# =====================================================================
import sys, os, json, re, collections
sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..', '..'))
from hotel_card_matching import match_hotels, ONSEN_REQUEST_RE
from google.cloud import bigquery

client = bigquery.Client(project='fukui-tourism')
S, E = "TIMESTAMP('2026-09-11 09:00:00')", "TIMESTAMP('2026-09-14 09:00:00')"  # UTC（JST-9h）

with open(os.path.join(os.path.dirname(__file__), '..', '..', 'hotels.json'), encoding='utf-8') as f:
    HOTELS = json.load(f)

rows = list(client.query(f"""
SELECT user_id, recommendation_text, created_at
FROM `fukui-tourism.evaluation.recommendations`
WHERE created_at >= {S} AND created_at < {E}
""").result())
total = len(rows)
has_section = 0
card_counts = collections.Counter()
facility_freq = collections.Counter()
fallback_n = 0
for r in rows:
    text = r.recommendation_text or ''
    if re.search(r'宿泊施設|宿泊[のご]*提案', text):
        has_section += 1
    matched, section_fallback = match_hotels(text, HOTELS)
    if section_fallback:
        fallback_n += 1
    card_counts[len(matched)] += 1
    for h in matched:
        facility_freq[h['name']] += 1

print(f'生成数（今回72h）: {total}')
print(f'宿泊提案節あり: {has_section} ({has_section/total*100:.1f}%)')
with_cards = sum(n for k, n in card_counts.items() if k > 0)
print(f'カード1枚以上（=カード表示）: {with_cards} ({with_cards/total*100:.1f}%)')
print(f'節抽出fallback発動: {fallback_n}')
print('カード枚数分布:', dict(sorted(card_counts.items())))
print('== 提案施設 上位20（カード化ベース） ==')
for name, n in facility_freq.most_common(20):
    print(f'{n}\t{name}')

reqs = [r.travel_request or '' for r in client.query(f"""
SELECT travel_request
FROM `fukui-tourism.evaluation.user_profiles`
WHERE created_at >= {S} AND created_at < {E}
""").result()]
n_prof = len(reqs)
n_onsen = sum(1 for t in reqs if ONSEN_REQUEST_RE.search(t))
print(f'プロフィール登録: {n_prof}')
print(f'温泉系（温泉|露天風呂|源泉|湯）を含む: {n_onsen} ({n_onsen/n_prof*100:.1f}%)')
for w in ('温泉', '露天風呂', '源泉', '湯'):
    print(f'  語「{w}」を含む: {sum(1 for t in reqs if w in t)}')
