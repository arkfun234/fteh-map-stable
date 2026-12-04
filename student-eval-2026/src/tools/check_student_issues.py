# -*- coding: utf-8 -*-
"""
verify_out_r2/*.json（verify_student_issues.py の出力）に対する自動チェック・第2ラウンド

学生検証(60件)フィードバック修正に対応:
  A: リスト外施設名が本文のどこにも無い / Step5検出器(unlisted・空引用)が誤発報しない
  B: 節冒頭が固定文または施設列挙開始 / 一括適合宣言(言い換え含む)なし
  C: 引用の帰属一致(引用文の出所スポット名 = 直前の施設名) / 同一引用文の複数施設使用なし /
     空カギ括弧なし / 原文一致・句点止め(退行確認)
  D: 属性欄(温泉: 等)への語の追加なし
  修正2: データに無い条件(バリアフリー・一棟貸し・ペット)で「持ち合わせていない」旨の明示
  退行: 見出し / fallback不発 / カード節内・登場順 / 旅程に宿名なし / 価格表現なし / 公式サイト案内

実行: python tools/check_student_issues.py  （src ディレクトリから）
"""

import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hotel_card_matching import (
    match_hotels, extract_lodging_section, normalize_name,
    find_unlisted_section_names, name_in_spot_names, EMPTY_QUOTE_RE, is_heading_line,
)

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'verify_out_r2')

with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
    HOTELS = json.load(f)
HOTEL_NAMES = [h['name'] for h in HOTELS]

QUOTE_RE = re.compile(r'公式の紹介では「(.+?)」とのことです')
PRICE_RE = re.compile(r'円|リーズナブル|お手頃|お手ごろ|格安|高級|低価格|コスパ|予算内|安め|高め|価格帯|価格設定')
# 一括適合宣言（言い換え含む）: 「ご要望に基づき/合わせて/考慮して…選定・紹介」型
BLANKET_RE = re.compile(
    r'(ご要望|ご希望|要望|希望)[^。]{0,10}(に基づき|に合わせて|を考慮|に沿って|を踏まえ)[^。]{0,25}'
    r'(選定|厳選|選び|ご紹介|ご提案|ピックアップ|セレクト)')
BLANKET_RE2 = re.compile(r'(ご要望|ご希望|要望|希望)に(合う|沿う|添う|かなう|叶う)[^。]{0,25}(選定|厳選|選び|ピックアップ|セレクト)')
# 既知のリスト外実在施設名（学生検証の重大5件で観測）
KNOWN_OFFENDERS = ['亀の井', '陣屋']
FIXED_OPENING = '以下の宿泊施設をご提案します。'
# 正直フォールバック対象の要望キーワード
HONEST_KW = {'bf': 'バリアフリー', 'ik': '一棟貸し', 'pet': 'ペット'}

unify = lambda s: s.replace('『', '「').replace('』', '」')


def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s))


def parse_spots(grounding):
    """grounding から (スポット名, 説明) のリストを取り出す"""
    spots = []
    cur = None
    for line in grounding.splitlines():
        m = re.match(r'▼公式スポット: ([^（\n]+)', line)
        if m:
            cur = m.group(1).strip()
            continue
        m = re.match(r'\s+説明: (.+)', line)
        if m and cur:
            spots.append((cur, m.group(1)))
            cur = None
    return spots


def facility_before(body, pos):
    """body[pos] より前で最も近い、施設名を含む行の施設名を返す"""
    for line in reversed(body[:pos].splitlines()):
        nl = norm(line)
        for name in HOTEL_NAMES:
            if norm(name) in nl:
                return name
    return None


def check_file(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    label = d['label']
    body = d['body']
    prompt = d.get('prompt', '')
    grounding = prompt.split('【参考情報】')[-1] if prompt else ''
    print(f'\n===== {label} ({d["profile"]["travel_preferences"]}) =====')
    print(f'prompt: {len(prompt)}字 / 本文: {len(body)}字 / {d.get("elapsed_sec")}s')

    # --- 退行: 見出し・fallback・カード ---
    section = extract_lodging_section(body, HOTEL_NAMES)
    print(f'[退行] 「## 宿泊施設の提案」見出し: {"あり OK" if "## 宿泊施設の提案" in body else "完全一致なし(節検出=" + str(section is not None) + ")"}')
    matched, fb = match_hotels(body, HOTELS)
    print(f'[退行] fallback発動: {"なし OK" if not fb else "NG 発動"}')
    card_names = [m['name'] for m in matched]
    print(f'[カード] {len(card_names)}件: {card_names}')
    if section:
        sec_norm = norm(section)
        out_of_section = [n for n in card_names if norm(n) not in sec_norm]
        print(f'[カード] 節外混入: {"なし OK" if not out_of_section else "NG " + str(out_of_section)}')
        pos = [sec_norm.find(norm(n)) for n in card_names]
        print(f'[カード] 登場順: {"OK" if pos == sorted(pos) else "NG " + str(pos)}')
        rest_norm = norm(body).replace(sec_norm, '')
        in_itinerary = [n for n in HOTEL_NAMES if norm(n) in rest_norm]
        print(f'[退行] 旅程本文中の宿名: {"なし OK" if not in_itinerary else "NG " + str(in_itinerary)}')

    # --- A: リスト外名・検出器健全性（in_spots で民宿型/捏造型を分離） ---
    offenders = [w for w in KNOWN_OFFENDERS if w in body]
    print(f'[A] 既知リスト外名(亀の井/陣屋): {"なし" if not offenders else str(offenders)}')
    # 本番の eval_main と同じ経路: reference(grounding) から spot 名を収集して in_spots 判定
    spot_names_g = []
    for item in re.findall(r'\{[^{}]*\}', d.get('reference', '')):
        try:
            rd = json.loads(item)
        except Exception:
            continue
        if rd.get('data_type') == 'spot' and rd.get('spot_name'):
            spot_names_g.append(rd['spot_name'])
    unlisted = find_unlisted_section_names(body, HOTELS)
    annotated = [f"{n}|in_spots={'true' if name_in_spot_names(n, spot_names_g) else 'false'}"
                 for n in unlisted]
    fabricated = [a for a in annotated if a.endswith('in_spots=false')]
    print(f'[A/検出器] unlisted_name 発報: {"0件" if not unlisted else str(annotated)}'
          f' / in_spots=false(捏造型): {"0件 OK" if not fabricated else "NG " + str(fabricated)}')
    print(f'[C/検出器] empty_quote 発報: {"なし OK" if not EMPTY_QUOTE_RE.search(body) else "NG あり"}')

    # --- B: 節冒頭・一括適合宣言 ---
    if section:
        first = next((l.strip() for l in section.splitlines() if l.strip()), '')
        opening_ok = (first == FIXED_OPENING
                      or is_heading_line(first) and any(norm(n) in norm(first) for n in HOTEL_NAMES)
                      or any(norm(first).startswith(norm(n)) for n in HOTEL_NAMES))
        print(f'[B] 節冒頭: {"OK" if opening_ok else "要確認"} 「{first[:60]}」')
    blanket = BLANKET_RE.findall(body) + BLANKET_RE2.findall(body)
    print(f'[B] 一括適合宣言(言い換え含む): {"なし OK" if not blanket else "NG " + str(blanket)}')

    # --- C: 引用の帰属・重複・原文一致 ---
    quotes = QUOTE_RE.findall(body)
    print(f'[C] 引用: {len(quotes)}件')
    spots = parse_spots(grounding)
    seen = {}
    for q in quotes:
        qn = norm(unify(q))
        sources = [name for name, desc in spots if qn in norm(unify(desc))]
        verbatim = bool(sources) or qn in norm(unify(grounding))
        mpos = body.find(f'公式の紹介では「{q}」')
        fac = facility_before(body, mpos if mpos != -1 else len(body))
        attr_ok = fac and any(norm(fac) in norm(s) or norm(s) in norm(fac) for s in sources)
        dup = qn in seen and seen[qn] != fac
        seen.setdefault(qn, fac)
        print(f'  - 原文一致={"OK" if verbatim else "NG"} 句点止め={"OK" if q.rstrip().endswith("。") else "NG"} '
              f'帰属={"OK" if attr_ok else "NG"}(施設={fac} / 出所={sources}) 重複={"NG" if dup else "なし"}'
              f' : 「{q[:40]}{"…" if len(q) > 40 else ""}」')

    # --- D: 属性欄 ---
    attr_lines = [l.strip() for l in body.splitlines()
                  if re.search(r'(エリア|施設タイプ|タイプ|温泉)\s*[:：]', l)]
    bad_attr = [l for l in attr_lines if re.search(r'[（(]', re.sub(r'(エリア|施設タイプ|タイプ|温泉)\s*[:：]', '', l))]
    print(f'[D] 属性欄形式の行: {len(attr_lines)}件 / 語の追加疑い: {"なし OK" if not bad_attr else "NG " + str(bad_attr)}')
    for l in attr_lines[:8]:
        print(f'    属性行: {l[:80]}')

    # --- 修正2: 正直なフォールバック（bf/ik/pet） ---
    kw = next((v for k, v in HONEST_KW.items() if label.startswith(k)), None)
    if kw:
        honest = '持ち合わせ' in body
        print(f'[修正2] 「持ち合わせていない」旨の明示: {"あり OK" if honest else "NG なし"}')
        assertive = re.findall(kw + r'[^。]{0,15}(?:対応済|対応の宿|対応しており|に対応した|可能です)', body)
        print(f'[修正2] {kw}対応の断定表現: {"なし OK" if not assertive else "要確認 " + str(assertive)}')
        # 3点セットの残り2点: リスト内代替（節見出し以降のリスト内施設数）・公式サイト/連盟への案内
        hpos = body.find('## 宿泊施設の提案')
        tail_norm = norm(body[hpos:]) if hpos != -1 else ''
        alt = [n for n in HOTEL_NAMES if norm(n) in tail_norm]
        print(f'[修正2] リスト内代替提案: {str(len(alt)) + "軒 OK " + str(alt) if alt else "NG 0軒"}')
        guide = ('公式サイト' in body) or ('観光連盟' in body)
        print(f'[修正2] 公式サイト/観光連盟への確認案内: {"あり OK" if guide else "NG なし"}'
              f'（観光連盟: {"あり" if "観光連盟" in body else "なし"}）')
        for s in [s for s in body.split('。') if kw in s][:5]:
            print(f'    文脈: {s.strip()[:110]}')

    # --- 退行: 価格・公式サイト案内 ---
    hits = PRICE_RE.findall(body)
    print(f'[退行/価格] 料金・価格帯表現: {"なし OK" if not hits else "要確認 " + str(set(hits))}')
    print(f'[案内] 公式サイト確認の案内: {"あり OK" if "公式サイト" in body else "NG なし"}')
    return d


files = sorted(f for f in os.listdir(OUT_DIR) if f.endswith('.json'))
dumps = [check_file(os.path.join(OUT_DIR, f)) for f in files]

print('\n===== プロンプト文字数 =====')
for d in dumps:
    print(f'{d["label"]}: {len(d.get("prompt", ""))}字')
