# -*- coding: utf-8 -*-
"""
hotels.json × 公式スポットの名寄せ（hotel_spot_join）と official_description 注入のテスト

確認すること:
  1. 正規化・固有部分の抽出（冠称「光風湯圃」、一般語「ホテル」、空白・記号の除去）
  2. 既知の対応が自動採用になること（べにや⇔光風湯圃 べにや、つるや⇔越前あわら温泉 つるや、ゆ楽 等）
  3. 観光地名を含む宿名（モリスリゾート東尋坊）が観光スポット「東尋坊」に自動結合されないこと
  4. 休業中スポットが候補にならないこと、市町不一致は減点されること
  5. 200 字・句点止めの切り詰めが SQL 側と同じ規則であること
  6. 注入ペイロードで spot_id が落ち、official_description が句点止めになり、無い施設には項目が無いこと
  7. 実データ: hotels.json の official_description 付与件数が 40 件以上で、全件 spot_name / spot_id を伴うこと

実行: python tests/test_hotel_spot_join.py（src ディレクトリから）
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hotel_spot_join import (  # noqa: E402
    build_hotels_payload, classify, core_name, match_hotel_to_spots, normalize_name,
    official_descriptions, truncate_at_sentence,
)

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


SPOTS = [
    {'id': 'detail_5418', 'name': '光風湯圃　べにや', 'area': 'あわら・坂井・福井市,あわら市', 'category': '温泉', 'description': 'A。B。'},
    {'id': 'detail_4467', 'name': '越前あわら温泉　つるや', 'area': 'あわら・坂井・福井市,あわら市', 'category': '温泉', 'description': 'C。'},
    {'id': 'detail_4475', 'name': 'ゆ楽', 'area': 'あわら・坂井・福井市,あわら市', 'category': '温泉', 'description': 'D。'},
    {'id': 'detail_1476', 'name': '東尋坊', 'area': 'あわら・坂井・福井市,坂井市', 'category': '自然・公園,海岸・岬', 'description': 'E。'},
    {'id': 'detail_4414', 'name': '九頭竜ホテル　フレアール和泉', 'area': '永平寺・奥越,大野市', 'category': '温泉', 'description': 'F。'},
    {'id': 'detail_4500', 'name': '三国温泉 お宿あらや', 'area': 'あわら・坂井・福井市,坂井市', 'category': '温泉', 'description': 'G。'},
    {'id': 'detail_5711', 'name': '今庄365温泉やすらぎ【現在、災害復旧工事のため休業中】', 'area': '丹南,南越前町', 'category': '温泉', 'description': 'H。'},
    {'id': 'detail_4701', 'name': '今庄365温泉　やすらぎ', 'area': '丹南,南越前町', 'category': '温泉', 'description': 'I。'},
]


def best(hotel):
    kind, b = classify(match_hotel_to_spots(hotel, SPOTS))
    return kind, (b[2]['id'] if b else None)


# 1. 正規化
check(normalize_name('光風湯圃　べにや') == '光風湯圃べにや', '[1a] 空白除去')
check(core_name('光風湯圃　べにや') == 'べにや', f'[1b] 冠称除去: {core_name("光風湯圃　べにや")}')
check(core_name('九頭竜ホテル　フレアール和泉') == core_name('九頭竜フレアール和泉'), '[1c] 一般語ホテルの除去')
check(core_name('ホテル リバージュアケボノ') == 'リバージュアケボノ', f'[1d] {core_name("ホテル リバージュアケボノ")}')
check(normalize_name('あわら北潟温泉hanaゆらり') == normalize_name('あわら北潟温泉 hanaゆらり'), '[1e] 空白差の吸収')

# 2. 既知の対応
check(best({'name': 'べにや', 'city': 'あわら市'}) == ('auto', 'detail_5418'), f'[2a] べにや: {best({"name": "べにや", "city": "あわら市"})}')
check(best({'name': 'おとなの湯宿　つるや', 'city': 'あわら市'}) == ('auto', 'detail_4467'), '[2b] つるや')
check(best({'name': 'あわら温泉 庭園の宿 ゆ楽 YURAKU', 'city': 'あわら市'}) == ('auto', 'detail_4475'), f'[2c] ゆ楽: {best({"name": "あわら温泉 庭園の宿 ゆ楽 YURAKU", "city": "あわら市"})}')
check(best({'name': '九頭竜フレアール和泉', 'city': '大野市'}) == ('auto', 'detail_4414'), '[2d] フレアール和泉')
check(best({'name': '今庄365温泉やすらぎ', 'city': '南越前町'}) == ('auto', 'detail_4701'), f'[2e] やすらぎ: {best({"name": "今庄365温泉やすらぎ", "city": "南越前町"})}')

# 3. 観光地名を含む宿名の誤結合防止（確認対象止まり）
kind, sid = best({'name': 'Morris Resort / モリスリゾート東尋坊', 'city': '坂井市'})
check(kind != 'auto', f'[3] モリスリゾート東尋坊 が自動結合された: {kind} {sid}')

# 4. 休業スポットは候補外、市町不一致は減点
cands = match_hotel_to_spots({'name': '今庄365温泉やすらぎ', 'city': '南越前町'}, SPOTS)
check(all(c[2]['id'] != 'detail_5711' for c in cands), '[4a] 休業中スポットが候補に入った')
kind, sid = best({'name': '民宿 あらや', 'city': '越前町'})
check(kind != 'auto', f'[4b] 市町不一致のあらやが自動結合された: {kind} {sid}')

# 5. 句点止め
check(truncate_at_sentence('あ。い。う', 200) == 'あ。い。', '[5a] 最後の句点まで')
check(truncate_at_sentence('あ' * 250, 200) == 'あ' * 200, '[5b] 句点が無ければ 200 字')
long = 'x' * 150 + '。' + 'y' * 100 + '。'
check(truncate_at_sentence(long, 200) == 'x' * 150 + '。', '[5c] 200 字以内の最後の句点')
check(truncate_at_sentence('', 200) == '' and truncate_at_sentence(None, 200) == '', '[5d] 空')

# 6. 注入ペイロード
hotels = [
    {'name': 'べにや', 'city': 'あわら市', 'onsen': True, 'spot_name': '光風湯圃　べにや', 'spot_id': 'detail_5418',
     'official_description': 'x' * 150 + '。' + 'y' * 100 + '。'},
    {'name': '灰屋', 'city': 'あわら市', 'onsen': True},
    {'name': '空', 'city': 'あわら市', 'onsen': True, 'spot_name': 'n', 'spot_id': 'd', 'official_description': ''},
]
payload = build_hotels_payload(hotels)
check(all('spot_id' not in h for h in payload), '[6a] spot_id が注入に残っている')
check(payload[0]['official_description'] == 'x' * 150 + '。', '[6b] 注入時の句点止め')
check('official_description' not in payload[1] and 'official_description' not in payload[2], '[6c] 無い/空の施設に項目が付いた')
check('spot_name' not in payload[2], '[6d] 空の紹介文の施設に spot_name が残った')
check(hotels[0]['official_description'].endswith('y' * 100 + '。'), '[6e] 元リストが変更された')
check(official_descriptions(hotels) == [hotels[0]['official_description']], '[6f] ガード用の原文リスト')

# 7. 実データ
with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
    real = json.load(f)
with_desc = [h for h in real if h.get('official_description')]
check(len(with_desc) >= 40, f'[7a] official_description 付与が {len(with_desc)} 件（40 件以上のはず）')
check(all(h.get('spot_name') and h.get('spot_id', '').startswith('detail_') for h in with_desc), '[7b] spot_name/spot_id の欠落')
check(all(set(('name', 'city', 'area', 'type', 'onsen', 'checkin', 'checkout', 'homepage', 'mapsUrl')) <= set(h) for h in real),
      '[7c] 既存キーの欠落')
check(len(real) == 116, f'[7d] 施設数 {len(real)}')

if failures:
    for m in failures:
        print('FAIL:', m)
    sys.exit(1)
print(f'ALL PASS（名寄せ・切り詰め・注入ペイロード + 実データ {len(with_desc)}/{len(real)} 件に紹介文）')
