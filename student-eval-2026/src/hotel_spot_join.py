# -*- coding: utf-8 -*-
"""
hotels.json（宿泊施設マスタ）と公式スポット（embeddings_spot）の名寄せと、
事前結合した公式紹介文（official_description）の扱い（LODGING_SPEC_v1 §6.6 の実装）

- normalize_name / core_name : 名寄せ用の正規化（NFKC・空白/記号除去・冠称/一般語の除去）
- match_hotel_to_spots       : 1 施設に対する候補スポットとスコア（確信度）を返す
- truncate_at_sentence       : プロンプト注入用の 200 字・句点止め切り詰め（SQL 側の▼公式スポットと同じ規則）
- build_hotels_payload       : 【宿泊施設情報】に注入する施設リスト（official_description を句点止めで付与、spot_id は落とす）

名寄せ自体はデプロイ時には走らない（tools/join_hotel_spots.py が hotels.json に書き込む）。
本番経路で使うのは truncate_at_sentence / build_hotels_payload のみ。
"""
import difflib
import re
import unicodedata

# 名称から取り除く記号（NFKC 後）
_SYMBOL_RE = re.compile(r'[\s・、。「」『』（）()【】\[\]&＆〜～~\-－‐–—/／:：,，.．\'"!！?？*＊＃#＋+]')

# どこにあっても除去する一般語（施設種別）
_GENERIC_WORDS = ('ビジネスホテル', 'ホテル', '料理旅館', '旅館', '料理民宿', '民宿', '御宿', 'お宿', '湯宿')
# 冠称（先頭にあれば除去）。順序は長いものから
_PREFIXES = (
    '光風湯圃', '北陸福井あわら温泉', '北陸福井', '北陸', '越前あわら温泉', 'あわら北潟温泉', 'あわら温泉', '東尋坊温泉',
    '天然温泉', '越前海岸玉川温泉', '越前くりや温泉', 'くりや温泉', '玉川温泉', '芦原温泉', '丸岡温泉', '大安寺温泉',
    '渓流温泉', '越前ダイビング越前がに', '越前がに専門店', '越前がに', '越前海岸', '越前海の家', '越前海の宿',
    '越前玉川の宿', '越前の宿', '越前国定公園', '越前', '若狭の宿', '若狭ふぐの宿', '若狭', '伝統のぬくもり',
    '愛犬と過ごす本格', '永平寺親禅の宿', 'おとなの', 'ふるさとの宿', '海鮮料理のおもてなし宿', '夕雅と旬彩の宿',
    '四季彩の宿', '四季の宿', '漁師の温泉宿', '漁師の宿', '旅を奏でる', '地魚もてなし', 'ふぐ料理の宿', '海のオーベルジュ',
    '庭園の宿', '料理宿', '民なの', '国民宿舎', '割烹', '町営', 'りぞうと', '旅籠', '宿',
)
# 末尾にあれば除去する一般語
_SUFFIXES = ('福井駅前', '駅前', '本館', '恐竜', 'リゾート', '温泉', '荘', '館', '宿')
# 名寄せでは、名称に休館・休業・廃業等の注記が付いた行を候補にしない（同一施設の注記なし行を優先するため。
# grounding 側の名前正規表現 closed_spots.CLOSED_SPOT_NAME_RE は恒久語のみで、こちらとは目的が異なる）
_CLOSED_RE = re.compile(r'休館|休業|閉館|廃業|閉店')


def is_closed_spot(spot):
    return bool(_CLOSED_RE.search(spot.get('name') or ''))


def is_onsen_category(spot):
    return '温泉' in (spot.get('category') or '')


def normalize_name(s):
    """NFKC + 小文字化 + 空白/記号除去（表記揺れ吸収用）"""
    s = unicodedata.normalize('NFKC', s or '').lower()
    return _SYMBOL_RE.sub('', s)


def core_name(s):
    """normalize_name に加えて冠称・一般語を除いた「固有部分」。空になる場合は normalize_name の値を返す"""
    n = normalize_name(s)
    for w in _GENERIC_WORDS:
        wn = normalize_name(w)
        if wn and wn in n and len(n) > len(wn):
            n = n.replace(wn, '')
    changed = True
    while changed and n:
        changed = False
        for p in _PREFIXES:
            pn = normalize_name(p)
            if pn and n.startswith(pn) and len(n) > len(pn):
                n = n[len(pn):]
                changed = True
                break
    changed = True
    while changed and n:
        changed = False
        for sfx in _SUFFIXES:
            sn = normalize_name(sfx)
            if sn and n.endswith(sn) and len(n) > len(sn) + 1:
                n = n[:-len(sn)]
                changed = True
                break
    return n or normalize_name(s)


def spot_city(spot):
    """embeddings_spot.area（例: 'あわら・坂井・福井市,あわら市'）の末尾要素 = 市町"""
    area = (spot.get('area') or '')
    return area.split(',')[-1].strip() if area else ''


def match_hotel_to_spots(hotel, spots, max_candidates=3):
    """施設 1 件に対する候補スポットを [(score, reason, spot), ...]（score 降順）で返す。

    score の意味:
      1.00 正規化名が完全一致
      0.95 固有部分（core）が完全一致
      0.85 固有部分の片方がもう片方を含む（短い方が 2 文字以上）。ただしスポットのカテゴリが温泉（宿泊系）でなく、
           かつ短い方が長い方の半分未満の長さなら 0.70（観光地名「東尋坊」を含む宿名などの誤結合を確認に回す）
      0.60-0.84 固有部分の difflib 類似度（0.75 以上のみ候補）
    市町（hotels.json の city と spot.area 末尾）が一致しない場合は score を 0.15 下げ、reason に city_mismatch を付ける。
    休館・休業・閉館を名称に含むスポットは候補にしない。
    """
    hn, hc = normalize_name(hotel['name']), core_name(hotel['name'])
    out = []
    for sp in spots:
        if is_closed_spot(sp):
            continue
        sn, sc = normalize_name(sp['name']), core_name(sp['name'])
        if not sn:
            continue
        if hn == sn:
            score, reason = 1.0, 'exact'
        elif hc and hc == sc:
            score, reason = 0.95, 'core_exact'
        elif len(hc) >= 2 and len(sc) >= 2 and (hc in sc or sc in hc):
            short, long_ = sorted((hc, sc), key=len)
            if is_onsen_category(sp) or len(short) * 2 >= len(long_):
                score, reason = 0.85, 'core_contains'
            else:
                score, reason = 0.70, 'core_contains(weak)'
        else:
            r = difflib.SequenceMatcher(None, hc, sc).ratio() if hc and sc else 0.0
            if r < 0.75:
                continue
            score, reason = round(0.6 + (r - 0.75) * 0.96, 2), f'similar({r:.2f})'
        city = spot_city(sp)
        if hotel.get('city') and city and hotel['city'] != city:
            score = round(score - 0.15, 2)
            reason += ',city_mismatch'
        out.append((score, reason, sp))
    out.sort(key=lambda x: (-x[0], x[2].get('id') or ''))
    return out[:max_candidates]


AUTO_THRESHOLD = 0.85     # これ以上は自動採用（市町一致が前提 = city_mismatch は 0.15 減点済み）
REVIEW_THRESHOLD = 0.60   # これ以上 AUTO 未満は確認対象


def classify(candidates):
    """候補リストから (判定, 採用候補) を返す。判定は 'auto' / 'review' / 'none'"""
    if not candidates:
        return 'none', None
    best = candidates[0]
    if best[0] >= AUTO_THRESHOLD:
        # 同点の別候補がある場合（例: グランディア芳泉 と グランディア芳泉(恐竜ホテル)）は exact/core_exact を優先、無ければ確認
        ties = [c for c in candidates if c[0] == best[0]]
        if len(ties) > 1 and best[1] not in ('exact', 'core_exact'):
            return 'review', best
        return 'auto', best
    if best[0] >= REVIEW_THRESHOLD:
        return 'review', best
    return 'none', None


def truncate_at_sentence(desc, limit=200):
    """limit 字以内の最後の句点（。）までで切り詰める。句点が無ければ limit 字のまま（SQL 側と同じ規則）"""
    if not desc:
        return ''
    head = desc[:limit]
    i = head.rfind('。')
    return head[:i + 1] if i >= 0 else head


def build_hotels_payload(hotels, limit=200):
    """【宿泊施設情報】に注入する施設リストを作る（元リストは変更しない）。

    - official_description があれば truncate_at_sentence で句点止めにして付与（空なら項目ごと落とす）
    - spot_id はモデルに不要なので落とす（spot_name は▼公式スポットとの同一視に使えるので残す）
    """
    out = []
    for h in hotels:
        item = {k: v for k, v in h.items() if k != 'spot_id'}
        desc = truncate_at_sentence(h.get('official_description') or '', limit)
        if desc:
            item['official_description'] = desc
        else:
            item.pop('official_description', None)
            item.pop('spot_name', None)
        out.append(item)
    return out


def official_descriptions(hotels):
    """創作引用ガードに渡す、事前結合した公式紹介文の原文（全文）のリスト"""
    return [h['official_description'] for h in hotels if h.get('official_description')]
