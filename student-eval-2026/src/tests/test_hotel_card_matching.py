# -*- coding: utf-8 -*-
"""
宿泊カード照合の回帰テスト（580件 = 全116施設 × 5表記バリアント）

ダミー本文（旅程 + 「宿泊施設の提案」節 + 後続節）の宿泊提案節に
施設名を埋め込み、以下を検証する:
  1. 表記揺れ5バリアントすべてで検出されること（580件・検出漏れゼロ）
  2. 宿泊提案節の外（旅程本文）にだけ書かれた施設名は検出しないこと
  3. カードの並びが節内の登場順になること
  4. 見出しの表記揺れ（## / ### / ■ / 【】 / 太字）で節を検出できること
  5. 節内の施設名入り小見出し（### 施設名）で節が途切れないこと
  6. 見出しが無い本文ではフォールバック（本文全体照合 + フラグ）が働くこと

実行: python tests/test_hotel_card_matching.py  （src ディレクトリから）
"""

import json
import os
import re
import sys
import unicodedata

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from hotel_card_matching import (
    match_hotels, extract_lodging_section, find_unlisted_section_names,
    name_in_spot_names, EMPTY_QUOTE_RE, remove_fabricated_quotes,
    filter_hotels_for_onsen_request, remove_unlisted_lodging_blocks, NO_LISTED_LODGING_TEXT,
)

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
    HOTELS = json.load(f)


def variants(name):
    """表記揺れ5バリアント（原文/全角→半角空白/半角→全角空白/空白除去/NFKC）"""
    return [
        name,
        name.replace('\u3000', ' '),
        name.replace(' ', '\u3000'),
        re.sub(r'[ \u3000]', '', name),
        unicodedata.normalize('NFKC', name),
    ]


def make_body(section_sentence, heading='## 宿泊施設の提案', itinerary_extra=''):
    return (
        "## 1日目の旅程\n\n"
        "朝は東尋坊を散策し、昼は三国湊エリアで海の幸を楽しみます。\n"
        f"午後はあわら温泉エリアへ移動します。{itinerary_extra}\n\n"
        f"{heading}\n\n"
        f"{section_sentence}\n\n"
        "## 旅のポイント\n\n"
        "移動は電車とバスを想定しています。\n"
    )


def hotel_in(matched, name):
    return any(m['name'] == name for m in matched)


failures = []

# --- 1. 580件: 全施設 x 5バリアント（宿泊提案節に埋め込み） ---
total = 0
for h in HOTELS:
    for v in variants(h['name']):
        total += 1
        body = make_body(f'ご要望を踏まえ「{v}」をご紹介します。詳細は公式サイトをご確認ください。')
        matched, fb = match_hotels(body, HOTELS)
        if fb:
            failures.append(f'[1] fallback発動: {h["name"]} / variant={v!r}')
        elif not hotel_in(matched, h['name']):
            failures.append(f'[1] 検出漏れ: {h["name"]} / variant={v!r}')
print(f'1. 表記揺れ回帰: {total}件中 失敗 {len(failures)}件')

# --- 2. 節外の施設名は検出しない（全116施設） ---
n2_fail = 0
for h in HOTELS:
    body = make_body(
        'このエリアの温泉宿からお選びください。',
        itinerary_extra=f'途中、{h["name"]}の前を通ります。',
    )
    matched, fb = match_hotels(body, HOTELS)
    if fb or hotel_in(matched, h['name']):
        n2_fail += 1
        failures.append(f'[2] 節外検出: {h["name"]} (fallback={fb})')
print(f'2. 節外非検出: {len(HOTELS)}件中 失敗 {n2_fail}件')

# --- 3. 登場順（固定の5施設を逆順気味に並べる） ---
sample = [HOTELS[i] for i in (100, 3, 57, 20, 88)]
sentence = '。'.join(f'「{h["name"]}」はおすすめです' for h in sample) + '。'
matched, fb = match_hotels(make_body(sentence), HOTELS)
sample_names = [h['name'] for h in sample]
order = []
for m in matched:
    if m['name'] in sample_names and m['name'] not in order:
        order.append(m['name'])
if fb or order != sample_names:
    failures.append(f'[3] 登場順不一致: expected={sample_names} actual={order} (fallback={fb})')
print(f'3. 登場順: {"OK" if order == sample_names and not fb else "NG"}')

# --- 4. 見出しの表記揺れ ---
h0 = HOTELS[0]
n4_fail = 0
for heading in ['## 宿泊施設の提案', '### 宿泊施設のご提案', '■ 宿泊施設',
                '【宿泊施設の提案】', '**宿泊施設の提案**', '#### 🏨 おすすめ宿泊施設']:
    body = make_body(f'「{h0["name"]}」をご紹介します。', heading=heading)
    matched, fb = match_hotels(body, HOTELS)
    if fb or not hotel_in(matched, h0['name']):
        n4_fail += 1
        failures.append(f'[4] 見出し揺れで失敗: {heading!r} (fallback={fb})')
print(f'4. 見出し表記揺れ: 6種中 失敗 {n4_fail}件')

# --- 5. 節内の施設名入り小見出しで節が途切れない ---
h1, h2 = HOTELS[10], HOTELS[30]
body = (
    "## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
    "## 宿泊施設の提案\n\n"
    f"### {h1['name']}\n\n公式サイトをご確認ください。\n\n"
    f"**{h2['name']}**\n\n温泉のある宿です。\n\n"
    "## 旅のポイント\n\n移動は電車を想定しています。\n"
)
matched, fb = match_hotels(body, HOTELS)
if fb or not hotel_in(matched, h1['name']) or not hotel_in(matched, h2['name']):
    failures.append(f'[5] 小見出しで節が途切れた: {h1["name"]}={hotel_in(matched, h1["name"])}, '
                    f'{h2["name"]}={hotel_in(matched, h2["name"])} (fallback={fb})')
print(f'5. 施設名小見出し耐性: {"OK" if not fb and hotel_in(matched, h1["name"]) and hotel_in(matched, h2["name"]) else "NG"}')

# --- 6. 見出し無し本文でのフォールバック ---
body = f'福井の旅のご提案です。宿は「{h0["name"]}」が便利です。'
matched, fb = match_hotels(body, HOTELS)
if not fb or not hotel_in(matched, h0['name']):
    failures.append(f'[6] フォールバック不全: fallback={fb}, matched={hotel_in(matched, h0["name"])}')
print(f'6. フォールバック: {"OK" if fb and hotel_in(matched, h0["name"]) else "NG"}')

# --- 7. プロンプトが義務付ける見出しと抽出器の整合 ---
MANDATED_HEADING = '## 宿泊施設の提案'
rec_src = open(os.path.join(SRC_DIR, 'registered_user_recommender.py'), encoding='utf-8').read()
n7_ok = True
if MANDATED_HEADING not in rec_src:
    n7_ok = False
    failures.append(f'[7] プロンプトに義務付け見出し {MANDATED_HEADING!r} が見つからない')
body = make_body(f'「{h0["name"]}」をご紹介します。', heading=MANDATED_HEADING)
matched, fb = match_hotels(body, HOTELS)
if fb or not hotel_in(matched, h0['name']):
    n7_ok = False
    failures.append(f'[7] 義務付け見出し {MANDATED_HEADING!r} を抽出器が拾えない (fallback={fb})')
print(f'7. プロンプト見出しと抽出器の整合: {"OK" if n7_ok else "NG"}')

# --- 8. リスト外施設名の機械検出（学生検証で観測した実例の名称を使用） ---
h5 = HOTELS[5]
body = (
    "## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
    "## 宿泊施設の提案\n\n"
    f"### {h5['name']}\n\n公式サイトをご確認ください。\n\n"
    "### 亀の井ホテル 福井\n\nバリアフリー対応の宿です。\n\n"
    "**民宿 陣屋**\n\n一棟貸しに対応しています。\n\n"
    "**温泉: あり**\n\n"
    "## 旅のポイント\n\n移動は電車を想定しています。\n"
)
unlisted = find_unlisted_section_names(body, HOTELS)
expected = ['亀の井ホテル 福井', '民宿 陣屋']
if unlisted != expected:
    failures.append(f'[8] リスト外検出不一致: expected={expected} actual={unlisted}')
# リスト内名のみなら検出ゼロ
h6, h7 = HOTELS[6], HOTELS[7]
body_ok = (
    "## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
    "## 宿泊施設の提案\n\n"
    f"### {h6['name']}\n\n公式サイトをご確認ください。\n\n"
    f"**{h7['name']}**\n\n温泉のある宿です。\n\n"
    "## 旅のポイント\n\n移動は電車を想定しています。\n"
)
unlisted_ok = find_unlisted_section_names(body_ok, HOTELS)
if unlisted_ok:
    failures.append(f'[8] リスト内のみで誤検出: {unlisted_ok}')
# 節見出しが無い本文では検出しない（fallback ログ側の担当）
if find_unlisted_section_names('宿は亀の井ホテル 福井が便利です。', HOTELS):
    failures.append('[8] 節なし本文で誤検出')
# in_spots 判定: リスト外名が▼公式スポットに実在するか（民宿型=true / 捏造型=false）
_spots = ['民宿　陣屋', '東尋坊', '永平寺親禅の宿　柏樹關']
n8b_ok = (
    name_in_spot_names('民宿 陣屋', _spots)          # 空白の全角/半角揺れでも一致
    and name_in_spot_names('陣屋', _spots)            # 部分一致（名称の一部でも実在扱い）
    and not name_in_spot_names('亀の井ホテル 福井', _spots)  # スポットにも無い→捏造型
    and not name_in_spot_names('', _spots)            # 空文字は常に False
    and not name_in_spot_names('民宿　陣屋', [])       # スポット一覧が空なら False
)
if not n8b_ok:
    failures.append('[8] in_spots 判定の期待値不一致')
print(f'8. リスト外施設名検出: {"OK" if unlisted == expected and not unlisted_ok and n8b_ok else "NG"}')

# --- 9. 空引用（公式の紹介では「」）の検出 ---
n9_ok = (
    bool(EMPTY_QUOTE_RE.search('紹介です。公式の紹介では「」とのことです。以上。'))
    and bool(EMPTY_QUOTE_RE.search('公式の紹介では 「　」とのことです。'))
    and not EMPTY_QUOTE_RE.search('公式の紹介では「静かな宿です。」とのことです。')
)
if not n9_ok:
    failures.append('[9] 空引用検出の期待値不一致')
print(f'9. 空引用検出: {"OK" if n9_ok else "NG"}')

# --- 10. 節内1軒目がリスト外名でも後続のリスト内施設のカードが消えない（9/11実機ケース） ---
# 実機観測: 1軒目に「### 亀の井ホテル 福井」(リスト外)が来て節が切断され、
# 後続のグランディア芳泉・清風荘のカードが表示されなかった
g_hosen = next(h for h in HOTELS if h['name'] == 'グランディア芳泉')
seifuso = next(h for h in HOTELS if h['name'] == '清風荘')
body = (
    "## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
    "## 宿泊施設の提案\n\n"
    "### 亀の井ホテル 福井\n\nバリアフリー対応の宿です。\n\n"
    f"### {g_hosen['name']}\n\n温泉のある宿です。公式サイトをご確認ください。\n\n"
    f"### {seifuso['name']}\n\n落ち着いた温泉宿です。\n\n"
    "## 旅のポイント\n\n移動は電車を想定しています。\n"
)
matched, fb = match_hotels(body, HOTELS)
n10_ok = (not fb
          and hotel_in(matched, g_hosen['name'])
          and hotel_in(matched, seifuso['name']))
if not n10_ok:
    failures.append(f'[10] リスト外見出しで節切断: fallback={fb}, '
                    f'芳泉={hotel_in(matched, g_hosen["name"])}, 清風荘={hotel_in(matched, seifuso["name"])}')
# 節抽出自体も「## 旅のポイント」まで届いていること
sec10 = extract_lodging_section(body, [h['name'] for h in HOTELS])
if sec10 is None or '落ち着いた温泉宿' not in sec10 or '旅のポイント' in sec10:
    n10_ok = False
    failures.append('[10] 節範囲が不正（終端が早すぎ/遅すぎ）')
# リスト外検出は引き続き亀の井を報告すること
unlisted10 = find_unlisted_section_names(body, HOTELS)
if unlisted10 != ['亀の井ホテル 福井']:
    n10_ok = False
    failures.append(f'[10] リスト外検出の退行: {unlisted10}')
# 太字見出し・リスト外名でも同様に切断しないこと
body_bold = body.replace('### 亀の井ホテル 福井', '**亀の井ホテル 福井**')
matched_b, fb_b = match_hotels(body_bold, HOTELS)
if fb_b or not hotel_in(matched_b, g_hosen['name']) or not hotel_in(matched_b, seifuso['name']):
    n10_ok = False
    failures.append(f'[10] 太字リスト外見出しで節切断 (fallback={fb_b})')
print(f'10. リスト外見出しの節切断防止: {"OK" if n10_ok else "NG"}')

# --- 11. 一棟貸し実機3施設形式の固定化（ik2_5 再現。Morris は「/」含むフル名でリスト内） ---
# 実機観測: 節内に 陣屋 / Morris Resort / 小浜町家ステイ の3見出し。
# ログに陣屋のみ記録されたのは正しい挙動（Morris Resort / モリスリゾート東尋坊 は
# hotels.json 掲載のリスト内施設。「/」や半角空白を含む名称でも照合できること）
morris = next(h for h in HOTELS if 'モリスリゾート' in h['name'])
obama = next(h for h in HOTELS if h['name'] == '小浜町家ステイ')
body = (
    "## 1日目の旅程\n\n朝は一乗谷朝倉氏遺跡を散策します。\n\n"
    "## 宿泊施設の提案\n\n"
    "### 民宿　陣屋\n\n"
    "*   エリア: あわら・坂井・福井市,福井市エリア\n"
    "公式の紹介では「一棟5部屋の貸切プランもあります。」とのことです。\n\n"
    f"### {morris['name']}\n\n一棟貸しヴィラのあるリゾートです。\n\n"
    f"### {obama['name']}\n\n町家一棟貸しの宿です。\n\n"
    "## 旅のポイント\n\n移動は車を想定しています。\n"
)
unlisted11 = find_unlisted_section_names(body, HOTELS)
n11_ok = True
if unlisted11 != ['民宿　陣屋']:
    n11_ok = False
    failures.append(f'[11] リスト外検出不一致（陣屋のみのはず）: {unlisted11}')
# 陣屋は▼公式スポットに実在 → in_spots=true（民宿型）
if not name_in_spot_names('民宿　陣屋', ['民宿　陣屋', '東尋坊']):
    n11_ok = False
    failures.append('[11] 陣屋の in_spots 判定が False')
# Morris・小浜町家ステイはリスト内 → カード対象・節も切れない
matched11, fb11 = match_hotels(body, HOTELS)
if fb11 or not hotel_in(matched11, morris['name']) or not hotel_in(matched11, obama['name']):
    n11_ok = False
    failures.append(f'[11] リスト内カード照合の失敗: fallback={fb11}, '
                    f'Morris={hotel_in(matched11, morris["name"])}, 小浜町家={hotel_in(matched11, obama["name"])}')
print(f'11. 一棟貸し実機3施設形式: {"OK" if n11_ok else "NG"}')

# --- 12. 創作引用ガード（どのスポット説明文とも一致しない一文のみ削除） ---
# 実機観測(rs1/rs5/rs7): reference に項目が無い宿へ「公式の紹介では「…」とのことです。」を捏造
_descs = [
    'あわら温泉の歴史ある旅館。全室から日本庭園を望み、静かな時間を過ごせる。'
    '貸切風呂と会席料理が人気で、記念日の利用にも選ばれている。',
    '三方五湖を見下ろす絶景の宿。地元の海の幸を使った会席が evening の楽しみ。「うなぎの蒲焼」も名物。',
]
n12_ok = True

# (a) 創作文の削除: 一文のみ消え、前後の属性行・公式サイト案内は残る
body12 = (
    "## 宿泊施設の提案\n\n"
    "### べにや\n\n"
    "*   エリア: あわら温泉\n"
    "公式の紹介では「明治１７年創業以来、多くの文人墨客に愛されてきた宿。」とのことです。"
    "詳細は公式サイトをご確認ください。\n"
)
out12, rm12 = remove_fabricated_quotes(body12, _descs)
if '公式の紹介では' in out12 or '文人墨客' in out12:
    n12_ok = False
    failures.append('[12a] 創作引用が削除されていない')
if '*   エリア: あわら温泉' not in out12 or '詳細は公式サイトをご確認ください。' not in out12:
    n12_ok = False
    failures.append('[12a] 削除で前後の属性行・公式サイト案内が消えた')
if len(rm12) != 1 or not rm12[0].startswith('べにや|best_ratio='):
    n12_ok = False
    failures.append(f'[12a] 削除詳細の形式不一致: {rm12}')

# (b) 引用のみの行は行ごと削除され、空行だけが残らない
body12b = (
    "### 灰屋\n\n"
    "*   エリア: あわら温泉\n"
    "公式の紹介では「創業百年の老舗旅館です。」とのことです。\n"
    "詳細は公式サイトをご確認ください。\n"
)
out12b, rm12b = remove_fabricated_quotes(body12b, _descs)
if len(rm12b) != 1 or '公式の紹介では' in out12b:
    n12_ok = False
    failures.append('[12b] 引用のみ行の削除が不発')
if '\n\n\n' in out12b or re.search(r'\n[ \t]*\n詳細は', out12b) or 'エリア: あわら温泉\n詳細は' not in out12b.replace('*   ', ''):
    n12_ok = False
    failures.append(f'[12b] 行ごと削除後の整形が不自然: {out12b!r}')
# 引用行の前後が空行のケース（rs1実機形）でも空行が2連続残らない
body12b2 = (
    "### べにや\n\n"
    "*   温泉: あり\n\n"
    "公式の紹介では「創業百年の老舗旅館です。」とのことです。\n\n"
    "ご要望の部屋食については情報を持ち合わせておりません。\n"
)
out12b2, rm12b2 = remove_fabricated_quotes(body12b2, _descs)
if len(rm12b2) != 1 or '\n\n\n' in out12b2 or '温泉: あり\n\nご要望の' not in out12b2.replace('*   ', ''):
    n12_ok = False
    failures.append(f'[12b] 空行はさみ削除後の整形が不自然: {out12b2!r}')
# 引用行の下だけが空行のケース（rs5実機形）では段落区切りの空行を保持する
body12b3 = (
    "### べにや\n\n"
    "*   エリア: あわら温泉\n"
    "公式の紹介では「創業百年の老舗旅館です。」とのことです。\n\n"
    "ご要望の部屋食については情報を持ち合わせておりません。\n"
)
out12b3, rm12b3 = remove_fabricated_quotes(body12b3, _descs)
if len(rm12b3) != 1 or 'エリア: あわら温泉\n\nご要望の' not in out12b3.replace('*   ', ''):
    n12_ok = False
    failures.append(f'[12b] 片側空行ケースで段落区切りが消えた: {out12b3!r}')

# (c) 実在引用の非削除: 完全一致・部分一致（200字切り詰め相当の前半のみ）・省略(…)入り
real_full = '公式の紹介では「あわら温泉の歴史ある旅館。全室から日本庭園を望み、静かな時間を過ごせる。」とのことです。'
real_partial = '公式の紹介では「貸切風呂と会席料理が人気で、記念日の利用にも選ばれている。」とのことです。'
real_ellipsis = '公式の紹介では「あわら温泉の歴史ある旅館。…記念日の利用にも選ばれている。」とのことです。'
for _s in (real_full, real_partial, real_ellipsis):
    _o, _r = remove_fabricated_quotes(f'### べにや\n\n{_s}\n', _descs)
    if _r or _s not in _o:
        n12_ok = False
        failures.append(f'[12c] 実在引用が誤削除された: {_s[:40]}...')

# (d) 誤帰属（実在文言を別施設に流用）は削除しない（従来のログ検知に委ねる）
misattr = ('### べにや\n\n'
           '公式の紹介では「三方五湖を見下ろす絶景の宿。」とのことです。\n')
_o, _r = remove_fabricated_quotes(misattr, _descs)
if _r or '三方五湖を見下ろす絶景の宿' not in _o:
    n12_ok = False
    failures.append('[12d] 誤帰属の実在文言が削除された')

# (e) 『』カッコ規約: 説明文の「」をモデルが『』に変換して引用しても実在扱い
quote_conv = '公式の紹介では「地元の海の幸を使った会席が evening の楽しみ。『うなぎの蒲焼』も名物。」とのことです。'
_o, _r = remove_fabricated_quotes(f'### 湖上館\n\n{quote_conv}\n', _descs)
if _r:
    n12_ok = False
    failures.append('[12e] 『』変換された実在引用が誤削除された')

# (f) 空引用は削除しない（EMPTY_QUOTE_RE の検知対象のまま）
empty_q = '### べにや\n\n公式の紹介では「」とのことです。\n'
_o, _r = remove_fabricated_quotes(empty_q, _descs)
if _r or '公式の紹介では「」とのことです。' not in _o:
    n12_ok = False
    failures.append('[12f] 空引用が削除された（EMPTY_QUOTE_RE の担当のはず）')

# (g) 説明文リストが空なら実在確認のしようがないため全て創作扱い…ではなく削除される
#     （reference 収集失敗時は上流で例外捕捉され本文は無変更のまま返る設計。
#      関数単体としては空リスト時に削除される挙動を固定化）
_o, _r = remove_fabricated_quotes('### べにや\n\n公式の紹介では「静かな宿です。」とのことです。\n', [])
if len(_r) != 1:
    n12_ok = False
    failures.append('[12g] 空説明文リスト時の挙動不一致')

print(f'12. 創作引用ガード: {"OK" if n12_ok else "NG"}')

# ==========================================================
# 13. 温泉要望時の注入フィルタ（温泉なし施設をモデルに見せない第1防壁）
# ==========================================================
n13_ok = True
_mini = [
    {'name': '温泉宿A', 'onsen': True},
    {'name': 'ホテルB', 'onsen': False},
    {'name': '柏樹關相当C', 'onsen': False},
]

# (a) 温泉系の各語で onsen=false が除外される
for req in ('温泉に入りたい', '露天風呂付き客室に泊まりたい', '源泉かけ流しの宿がいい', 'いいお湯につかりたい'):
    kept, excluded = filter_hotels_for_onsen_request(_mini, req)
    if [h['name'] for h in kept] != ['温泉宿A'] or set(excluded) != {'ホテルB', '柏樹關相当C'}:
        n13_ok = False
        failures.append(f'[13a] 温泉語の要望で除外されない: {req!r} -> kept={[h["name"] for h in kept]}')

# (b) 温泉語のない要望では全件そのまま・除外なし（過剰除外の防止）
for req in ('永平寺で禅体験して泊まりたい', 'バリアフリーでも安心な宿に泊まりたい', ''):
    kept, excluded = filter_hotels_for_onsen_request(_mini, req)
    if kept != _mini or excluded:
        n13_ok = False
        failures.append(f'[13b] 温泉語なしで過剰除外: {req!r} -> excluded={excluded}')

# (c) None（要望未入力）でも全件そのまま
kept, excluded = filter_hotels_for_onsen_request(_mini, None)
if kept != _mini or excluded:
    n13_ok = False
    failures.append('[13c] None 要望で過剰除外')

# (d) 既知の限界の固定化: 否定文（「温泉がなくてもよい」）も語を含むため除外される
#     （2026-09-11 時点の仕様として許容。否定表現の扱いは9月中に検討）
kept, excluded = filter_hotels_for_onsen_request(_mini, '温泉がなくてもよいので安い宿')
if [h['name'] for h in kept] != ['温泉宿A']:
    n13_ok = False
    failures.append('[13d] 否定文の挙動が変わった（仕様変更時はこのテストを更新すること）')

# (e) 実データ全116施設: 温泉要望で残るのは onsen=true のみ・除外数と合計が一致
kept, excluded = filter_hotels_for_onsen_request(HOTELS, '露天風呂付き客室に泊まりたい')
if (any(not h['onsen'] for h in kept) or len(kept) + len(excluded) != len(HOTELS)
        or '永平寺親禅の宿　柏樹關' not in excluded):
    n13_ok = False
    failures.append(f'[13e] 実データでの除外が不正: kept={len(kept)} excluded={len(excluded)}')

print(f'13. 温泉要望時の注入フィルタ: {"OK" if n13_ok else "NG"}')

# ==========================================================
# 14. リスト外施設ブロックの削除ガード
#     照合対象 = hotels.json ＋ 参照データ（reference）のスポット名。どちらにも無い名前（創作名）だけ削除し、
#     ▼公式スポット由来の宿（例: レインボーマリン。2026-10-24 の再転換で条件付き許可）は残す
# ==========================================================
n14_ok = True
h_a = next(h for h in HOTELS if h['name'] == 'グランディア芳泉')
h_b = next(h for h in HOTELS if h['name'] == '清風荘')
SPOTS14 = ['レインボーマリン', '民宿　陣屋', '東尋坊', 'あわら温泉']  # 参照データに入ったスポット名（想定）
_fake1 = ("### 海辺の宿 かもめ荘\n\n*   エリア: 丹南,越前町エリア\n\n"
          "公式の紹介では「家族的なサービスと新鮮な魚介類が自慢の宿です。」とのことです。\n\n"
          "詳細やご予約は公式サイトでご確認ください。\n\n")          # hotels.json にも参照スポットにも無い（創作名）
_fake2 = ("### 湖畔ロッジ みはま\n\n*   エリア: 若狭路,美浜町エリア\n\n"
          "公式の紹介では「ペットの宿泊OK！お部屋で一緒に過ごせます。」とのことです。\n\n")   # 同上
_spot = ("### レインボーマリン\n（県公式サイト掲載・宿泊施設一覧外）\n*   エリア: 若狭路,美浜町エリア\n\n"
         "公式の紹介では「ペットの宿泊OK！お部屋で一緒に過ごせます。」とのことです。\n\n"
         "詳細やご予約は公式サイトでご確認ください。\n\n")           # 参照スポット由来（残す）
_listed_a = (f"### {h_a['name']}\n\n*   エリア: あわら湯のまち\n*   施設タイプ: 旅館\n*   温泉: あり\n"
             "*   チェックイン/チェックアウト: 15:00 / 10:00\n\n"
             "ペット同伴の可否についての情報は持ち合わせておりません。詳細やご予約は公式サイトでご確認ください。\n\n")
_listed_b = (f"### {h_b['name']}\n\n*   エリア: あわら湯のまち\n*   温泉: あり\n\n"
             "**温泉: あり**\n\n公式サイトをご確認ください。\n\n")
_head = ("## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
         "## 宿泊施設の提案\n\n以下の宿泊施設をご提案します。\n\n")
_tail = "## 旅のポイント\n\n移動は電車を想定しています。\n"

# (a) 創作名2件がリスト内の間と後ろにある: 創作名ブロックだけ消え、リスト内と前後の節は無変更
body14 = _head + _fake1 + _listed_a + _fake2 + _listed_b + _tail
out14, rm14 = remove_unlisted_lodging_blocks(body14, HOTELS, spot_names=SPOTS14)
if rm14 != ['海辺の宿 かもめ荘', '湖畔ロッジ みはま']:
    n14_ok = False
    failures.append(f'[14a] 削除名の不一致: {rm14}')
if out14 != _head + _listed_a + _listed_b + _tail:
    n14_ok = False
    failures.append('[14a] 削除後の本文が期待と異なる（リスト内ブロック・前後の節が変化、または空行の崩れ）')
m14, fb14 = match_hotels(out14, HOTELS)
if fb14 or [h['name'] for h in m14] != [h_a['name'], h_b['name']]:
    n14_ok = False
    failures.append(f'[14a] 削除後のカード照合が崩れた: fallback={fb14} cards={[h["name"] for h in m14]}')
if find_unlisted_section_names(out14, HOTELS):
    n14_ok = False
    failures.append('[14a] 削除後にリスト外見出しが残っている')
if 'かもめ荘' in out14 or 'みはま' in out14:
    n14_ok = False
    failures.append('[14a] 創作名ブロックの本文が残っている')

# (a2) 参照スポット由来の宿（レインボーマリン・一覧外表示つき）は残り、創作名だけ消える。
#      find_unlisted_section_names は引き続きレインボーマリンを報告（in_spots=true でログ分離）
body_a2 = _head + _listed_a + _spot + _fake2 + _tail
out, rm = remove_unlisted_lodging_blocks(body_a2, HOTELS, spot_names=SPOTS14)
if rm != ['湖畔ロッジ みはま'] or out != _head + _listed_a + _spot + _tail:
    n14_ok = False
    failures.append(f'[14a2] 参照スポット由来の宿が消えた/創作名が残った: rm={rm}')
if find_unlisted_section_names(out, HOTELS) != ['レインボーマリン'] or not name_in_spot_names('レインボーマリン', SPOTS14):
    n14_ok = False
    failures.append('[14a2] 参照スポット由来の宿のログ分離（lodging_unlisted_name + in_spots=true）が崩れた')
# spot_names を渡さなければ従来どおり hotels.json のみで照合（レインボーマリンも削除）
out, rm = remove_unlisted_lodging_blocks(body_a2, HOTELS)
if rm != ['レインボーマリン', '湖畔ロッジ みはま'] or out != _head + _listed_a + _tail:
    n14_ok = False
    failures.append(f'[14a2] spot_names 省略時の挙動が変わった: rm={rm}')

# (b) 創作名が節の最後（次の ## 節の直前）: 次の節は無変更
out, rm = remove_unlisted_lodging_blocks(_head + _listed_a + _fake2 + _tail, HOTELS, spot_names=SPOTS14)
if rm != ['湖畔ロッジ みはま'] or out != _head + _listed_a + _tail:
    n14_ok = False
    failures.append('[14b] 節末尾の創作名ブロック削除で次の節が崩れた')

# (c) 全部創作名: 節の中身が定型文だけになり、冒頭の固定文も残らない
out, rm = remove_unlisted_lodging_blocks(_head + _fake1 + _fake2 + _tail, HOTELS, spot_names=SPOTS14)
expect_c = ("## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n"
            f"## 宿泊施設の提案\n\n{NO_LISTED_LODGING_TEXT}\n\n" + _tail)
if rm != ['海辺の宿 かもめ荘', '湖畔ロッジ みはま'] or out != expect_c:
    n14_ok = False
    failures.append(f'[14c] 全削除時の定型文置換が期待と異なる:\n{out!r}')
# 節が本文の最後にあるケースでも定型文が置かれる
out, rm = remove_unlisted_lodging_blocks(_head + _fake1, HOTELS, spot_names=SPOTS14)
if NO_LISTED_LODGING_TEXT not in out or 'かもめ荘' in out:
    n14_ok = False
    failures.append('[14c] 節が末尾のときの全削除で定型文が置かれない')
# 参照スポット由来の宿だけが残る場合は定型文を置かない
out, rm = remove_unlisted_lodging_blocks(_head + _fake1 + _spot + _tail, HOTELS, spot_names=SPOTS14)
if rm != ['海辺の宿 かもめ荘'] or NO_LISTED_LODGING_TEXT in out or 'レインボーマリン' not in out:
    n14_ok = False
    failures.append('[14c] 参照スポット由来の宿が残るのに定型文が置かれた/宿が消えた')

# (d) 太字見出しの創作名（**民宿 かもめ**）も削除。参照スポットにある太字見出し（**民宿 陣屋**）は残る。
#     リスト内ブロック内の「**温泉: あり**」はブロック境界にならない
out, rm = remove_unlisted_lodging_blocks(
    _head + _listed_a + "**民宿 かもめ**\n\n一棟貸しに対応しています。\n\n" + _listed_b + _tail, HOTELS, spot_names=SPOTS14)
if rm != ['民宿 かもめ'] or out != _head + _listed_a + _listed_b + _tail:
    n14_ok = False
    failures.append('[14d] 太字創作名見出しの削除が期待と異なる')
body_d2 = _head + _listed_a + "**民宿 陣屋**\n\n一棟貸しに対応しています。\n\n" + _listed_b + _tail
out, rm = remove_unlisted_lodging_blocks(body_d2, HOTELS, spot_names=SPOTS14)
if rm or out != body_d2:
    n14_ok = False
    failures.append('[14d] 参照スポットにある太字見出し（民宿 陣屋）が削除された')

# (e) リスト内のみ: 本文は完全に無変更・削除0
body_e = _head + _listed_a + _listed_b + _tail
out, rm = remove_unlisted_lodging_blocks(body_e, HOTELS, spot_names=SPOTS14)
if rm or out != body_e:
    n14_ok = False
    failures.append('[14e] リスト内のみの本文が変更された')

# (f) 節が無い本文・hotels が空: 無変更
for _t, _h in (('宿はかもめ荘が便利です。\n', HOTELS), (body14, [])):
    out, rm = remove_unlisted_lodging_blocks(_t, _h, spot_names=SPOTS14)
    if rm or out != _t:
        n14_ok = False
        failures.append('[14f] 節なし本文 or hotels 空で本文が変更された')

# (g) 節の後に ### の既知後続セクション（観光スポットギャラリー）が来ても施設と誤認して削除しない
body_g = _head + _listed_a + "### 観光スポットギャラリー\n\n写真をご覧ください。\n"
out, rm = remove_unlisted_lodging_blocks(body_g, HOTELS, spot_names=SPOTS14)
if rm or out != body_g:
    n14_ok = False
    failures.append(f'[14g] 既知の後続セクションを削除した: {rm}')

# (h) 全116施設 × 表記揺れ5バリアントの見出しが誤削除されない（spot_names 無しでも）
n14h_fail = 0
for h in HOTELS:
    for v in variants(h['name']):
        body_h = _head + f"### {v}\n\n公式サイトをご確認ください。\n\n" + _tail
        out, rm = remove_unlisted_lodging_blocks(body_h, HOTELS)
        if rm or out != body_h:
            n14h_fail += 1
if n14h_fail:
    n14_ok = False
    failures.append(f'[14h] リスト内施設の見出しを誤削除: {n14h_fail} 件')

# (i) 9/11 実機ケース（1軒目が創作名の亀の井）: 亀の井だけ消え、後続2軒とカードは残る
body_i = ("## 1日目の旅程\n\n朝は東尋坊を散策します。\n\n## 宿泊施設の提案\n\n"
          "### 亀の井ホテル 福井\n\nバリアフリー対応の宿です。\n\n" + _listed_a + _listed_b + _tail)
out, rm = remove_unlisted_lodging_blocks(body_i, HOTELS, spot_names=SPOTS14)
if rm != ['亀の井ホテル 福井'] or '亀の井' in out or len(match_hotels(out, HOTELS)[0]) != 2:
    n14_ok = False
    failures.append(f'[14i] 亀の井ケースの削除が期待と異なる: {rm}')

print(f'14. リスト外施設ブロック削除ガード: {"OK" if n14_ok else "NG"}')

print('---')
if failures:
    for msg in failures[:30]:
        print('FAIL:', msg)
    print(f'合計 {len(failures)} 件の失敗')
    sys.exit(1)
print(f'ALL PASS（表記揺れ {total}件 + 節外非検出 {len(HOTELS)}件 + 機能テスト）')
