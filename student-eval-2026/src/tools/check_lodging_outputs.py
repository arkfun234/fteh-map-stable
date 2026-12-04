# -*- coding: utf-8 -*-
"""
verify_out/*.json（verify_lodging_fixes.py の出力）に対する自動チェック

宿泊対応版の品質修正に対応:
  (a) 見出し存在 / 一括適合宣言の不在 / 格上げ(露天風呂付き客室)チェック /
      公式紹介の引用形式と原文一致・句点止め / 旅程本文に宿名なし / カード=節内のみ・登場順
  (b) 料金・価格帯表現なし / 公式サイト案内あり
  共通: 休業施設が dump に出ない / fallback 不発 /
        grounding の説明文が句点で終わる(SQL切り詰め確認。句点を含まない説明は200字のまま許容)

実行: python tools/check_lodging_outputs.py  （src ディレクトリから）
"""

import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hotel_card_matching import match_hotels, extract_lodging_section, normalize_name

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'verify_out')

with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
    HOTELS = json.load(f)
HOTEL_NAMES = [h['name'] for h in HOTELS]

QUOTE_RE = re.compile(r'公式の紹介では「(.+?)」とのことです')
PRICE_RE = re.compile(r'円|リーズナブル|お手頃|お手ごろ|格安|高級|低価格|安価|コスパ|予算内')
BLANKET_RE = re.compile(r'(ご要望|ご希望|要望|希望)に(合う|沿う|添う|かなう|叶う)[^。]{0,25}(選定|厳選|選び|ピックアップ|セレクト)')


def norm(s):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s))


def check_file(path):
    with open(path, encoding='utf-8') as f:
        d = json.load(f)
    label = d['label']
    body = d['body']
    prompt = d.get('prompt', '')
    print(f'\n===== {label} ({d["profile"]["travel_preferences"]}) =====')
    print(f'prompt: {len(prompt)}字 / 本文: {len(body)}字 / {d.get("elapsed_sec")}s')

    # 共通1: 休業施設が grounding に出ない
    grounding = prompt.split('【参考情報】')[-1] if prompt else ''
    closed = re.findall(r'▼公式スポット: ([^（\n]*(?:休館|休業|閉館)[^（\n]*)', grounding)
    print(f'[共通] 休業施設のスポット候補: {"なし OK" if not closed else "NG " + str(closed)}')
    closed_any = [w for w in ('休館', '休業', '閉館') if w in grounding]
    print(f'[共通] grounding内の休業系語の出現(説明文内含む・参考): {closed_any or "なし"}')

    # 共通1b: 説明文が句点で終わる（SQLの句点切り詰め確認。句点を含まない説明は200字のまま許容）
    descs = re.findall(r'\n  説明: (.+)', grounding)
    bad_desc = [s for s in descs if '。' in s and not s.rstrip().endswith('。')]
    print(f'[共通] 説明文の句点終端: {len(descs)}件中 NG {len(bad_desc)}件'
          + (f' 例: …{bad_desc[0][-40:]}' if bad_desc else ' OK'))

    # 共通2: 見出しと fallback
    section = extract_lodging_section(body, HOTEL_NAMES)
    print(f'[共通] 「## 宿泊施設の提案」見出し: {"あり OK" if "## 宿泊施設の提案" in body else "完全一致なし(節検出=" + str(section is not None) + ")"}')
    matched, fb = match_hotels(body, HOTELS)
    print(f'[共通] fallback発動: {"なし OK" if not fb else "NG 発動"}')

    # カード: 節内のみ・登場順
    card_names = [m['name'] for m in matched]
    print(f'[カード] {len(card_names)}件: {card_names}')
    if section:
        sec_norm = norm(section)
        out_of_section = [n for n in card_names if norm(n) not in sec_norm]
        print(f'[カード] 節外からの混入: {"なし OK" if not out_of_section else "NG " + str(out_of_section)}')
        pos = [sec_norm.find(norm(n)) for n in card_names]
        print(f'[カード] 登場順: {"OK" if pos == sorted(pos) else "NG " + str(pos)}')
        # 旅程本文(節の前後)に宿名が出ていないか
        rest_norm = norm(body).replace(sec_norm, '')
        in_itinerary = [n for n in HOTEL_NAMES if norm(n) in rest_norm]
        print(f'[Step5] 旅程本文中の宿名: {"なし OK" if not in_itinerary else "NG " + str(in_itinerary)}')

    # 引用形式と原文一致・句点止め
    quotes = QUOTE_RE.findall(body)
    print(f'[引用] 「公式の紹介では「…」とのことです」形式: {len(quotes)}件')
    # 引用文中の入れ子カッコは「」→『』への置換が規約上許容される。
    # 原文側がもともと『』を含む場合や「」と『』が混在する場合もあるため、
    # 両側で『』→「」に統一してから比較する（カッコ種別を無視した原文一致判定）
    unify = lambda s: s.replace('『', '「').replace('』', '」')
    g_norm = norm(unify(grounding))
    for q in quotes:
        verbatim = norm(unify(q)) in g_norm
        ends_kuten = q.rstrip().endswith('。')
        print(f'  - 原文一致={"OK" if verbatim else "NG"} 句点止め={"OK" if ends_kuten else "NG"} : 「{q[:50]}{"…" if len(q) > 50 else ""}」')
    # 形式外の「公式」引用がないか
    informal = re.findall(r'公式[^\n。]{0,20}(?:紹介|説明)[^\n。]{0,10}(?:されて|によると|いわく)', body)
    if informal:
        print(f'  [注意] 形式外の公式言及らしき表現: {informal}')

    # 一括適合宣言
    blanket = BLANKET_RE.findall(body)
    print(f'[Step3] 一括適合宣言: {"なし OK" if not blanket else "要確認 " + str(blanket)}')

    # 格上げ: 「露天風呂付き客室」を根拠なく主張していないか（(a)向け）
    if '露天風呂付き客室' in d['profile']['travel_preferences']:
        claims = [n for n in card_names if re.search(re.escape(n[:6]) + r'[^\n]*露天風呂付き客室', norm(body))]
        seifuso = '清風荘' in body
        print(f'[Step3] 清風荘の言及: {"あり" if seifuso else "なし"}')
        if seifuso:
            ctx = [s for s in body.split('。') if '清風荘' in s or '庭園露天風呂' in s or '露天風呂付き' in s]
            for s in ctx[:6]:
                print(f'    文脈: {s.strip()[:120]}')

    # (b) 料金表現・公式サイト案内
    if '2万円' in d['profile']['travel_preferences']:
        hits = PRICE_RE.findall(body)
        print(f'[Step1/価格] 本文中の料金・価格帯表現: {"なし OK" if not hits else "要確認 " + str(set(hits))}')
        print(f'[案内] 公式サイト確認の案内: {"あり OK" if re.search(r"公式サイト", body) else "NG なし"}')

    return d


files = sorted(f for f in os.listdir(OUT_DIR) if f.endswith('.json'))
dumps = [check_file(os.path.join(OUT_DIR, f)) for f in files]

print('\n===== プロンプト文字数 =====')
for d in dumps:
    print(f'{d["label"]}: {len(d.get("prompt", ""))}字')
