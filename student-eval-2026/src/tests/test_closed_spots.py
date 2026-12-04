# -*- coding: utf-8 -*-
"""data/closed_spots.json（廃業・休業スポットの id 台帳）と closed_spots.py のテスト

実行: python tests/test_closed_spots.py  （src ディレクトリから）
"""
import json
import logging
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import re  # noqa: E402

from closed_spots import (  # noqa: E402
    CLOSED_SPOTS_PATH, CLOSED_SPOT_NAME_RE, VALID_STATUS, load_closed_spots, closed_spot_ids, exclude_closed,
    validate_closed_spots, sql_id_list, closed_hotel_names, exclude_closed_hotels,
)

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SNAPSHOT = os.path.join(SRC_DIR, '..', 'data', 'spots_from_bigquery.json')

failures = []


def check(cond, msg):
    if not cond:
        failures.append(msg)


# 1. 実ファイルが読め、検証を通る
records = load_closed_spots()
check(os.path.exists(CLOSED_SPOTS_PATH), f'[1] 台帳が無い: {CLOSED_SPOTS_PATH}')
check(len(records) >= 1, '[1] 台帳が空')
ids = closed_spot_ids()
check(ids == sorted(set(ids)), '[1] id が昇順・重複なしでない')
print(f'1. 台帳の読込・検証: {"OK" if not failures else "NG"}（{len(records)} 件: {ids}）')

# 2. 登録内容: detail_4112 こはち（廃業・越前町観光サイトの URL・hotel_name=料理旅館 古八）。
#    営業中の施設は登録しない: detail_5711 今庄365温泉やすらぎ（2023-10 再開）/ detail_5712 今庄365スキー場
#    （2025-26 シーズン営業）/ detail_1275 スキージャム勝山（古い臨時休業注記）
n2 = len(failures)
check('detail_4112' in ids, '[2] detail_4112 こはち が登録されていない')
kohachi = next((r for r in records if r['id'] == 'detail_4112'), {})
check(kohachi.get('name') == 'こはち' and kohachi.get('status') == '廃業', f'[2] こはちのレコードが不正: {kohachi}')
check(kohachi.get('source_url', '').startswith('https://www.town-echizen.jp/'), '[2] こはちの source_url が越前町観光サイトでない')
check(kohachi.get('hotel_name') == '料理旅館 古八', f'[2] こはちの hotel_name が不正: {kohachi.get("hotel_name")!r}')
for bad_id, why in (('detail_5711', '今庄365温泉やすらぎ（県公式で再開確認済み）'),
                    ('detail_5712', '今庄365スキー場（2025-26 シーズン営業）'),
                    ('detail_1275', 'スキージャム勝山（古い臨時休業注記のみ）')):
    check(bad_id not in ids, f'[2] 営業中の {bad_id} {why} が登録されている')
check(all(r['status'] in VALID_STATUS for r in records), '[2] status が 廃業|休業 以外')
check(all(r['source_url'].startswith('http') for r in records), '[2] source_url の無いレコードがある（確認元 URL は必須運用）')
print(f'2. 登録内容: {"OK" if len(failures) == n2 else "NG"}')

# 2b. 名前正規表現は恒久語のみ（休館・休業は台帳で管理）
n2b = len(failures)
rx = re.compile(CLOSED_SPOT_NAME_RE)
for s in ('○○（廃業）', '△△ 閉店', '□□（閉館）'):
    check(rx.search(s), f'[2b] 恒久語に一致しない: {s}')
for s in ('今庄365温泉やすらぎ【現在、災害復旧工事のため休業中】', 'スキージャム勝山　※7/13大雨のため臨時休業',
          'すかっとランド九頭竜（休館）', '［現在休館中］森林の水ＰＲ館', 'こはち'):
    check(not rx.search(s), f'[2b] 休館・休業・無印の名称に一致した（台帳管理のはず）: {s}')
print(f'2b. 名前正規表現（{CLOSED_SPOT_NAME_RE}）: {"OK" if len(failures) == n2b else "NG"}')

# 2c. hotel_name は hotels.json に実在し、注入除外ヘルパーで落ちる
n2c = len(failures)
with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
    HOTELS = json.load(f)
hnames = closed_hotel_names()
check(hnames == ['料理旅館 古八'], f'[2c] closed_hotel_names が期待と異なる: {hnames}')
hotel_names_all = {h['name'] for h in HOTELS}
check(all(n in hotel_names_all for n in hnames), f'[2c] hotels.json に無い hotel_name: {[n for n in hnames if n not in hotel_names_all]}')
kept_h, excl_h = exclude_closed_hotels(HOTELS, hnames)
check(excl_h == ['料理旅館 古八'] and len(kept_h) == len(HOTELS) - 1 and all(h['name'] != '料理旅館 古八' for h in kept_h),
      f'[2c] 注入除外が不正: excluded={excl_h} kept={len(kept_h)}/{len(HOTELS)}')
kept_h2, excl_h2 = exclude_closed_hotels(HOTELS, [])
check(kept_h2 == HOTELS and excl_h2 == [], '[2c] 空の名前リストで除外が起きた')
print(f'2c. hotel_name と注入除外: {"OK" if len(failures) == n2c else "NG"}')

# 3. 登録 id が embeddings_spot スナップショットに実在し、name が一致する
n3 = len(failures)
if os.path.exists(SNAPSHOT):
    with open(SNAPSHOT, encoding='utf-8') as f:
        by_id = {s['id']: s for s in json.load(f)}
    for r in records:
        s = by_id.get(r['id'])
        check(s is not None, f'[3] {r["id"]} がスナップショットに無い')
        if s:
            check(s.get('name', '').startswith(r['name']) or r['name'] in s.get('name', ''),
                  f'[3] name 不一致: 台帳={r["name"]!r} スナップショット={s.get("name")!r}')
else:
    print('   (スナップショット無し: 3 はスキップ)')
print(f'3. スナップショットとの整合: {"OK" if len(failures) == n3 else "NG"}')

# 4. バリデーション: 不正レコードを弾く
n4 = len(failures)
good = {'id': 'detail_1', 'name': 'x', 'status': '休業', 'reason': 'r', 'verified_on': '2026-10-24', 'source_url': ''}
check(validate_closed_spots([good]) == [good], '[4] 正常レコードが弾かれた')
bad_cases = {
    'id形式': {**good, 'id': '4112'},
    'status': {**good, 'status': '閉店'},
    'キー不足': {k: v for k, v in good.items() if k != 'reason'},
    '未知キー': {**good, 'note': 'x'},
    'verified_on': {**good, 'verified_on': '2026/10/24'},
    'name空': {**good, 'name': ' '},
    'hotel_name空': {**good, 'hotel_name': ''},
}
check(validate_closed_spots([{**good, 'hotel_name': '料理旅館 古八'}]), '[4] hotel_name 付きの正常レコードが弾かれた')
for label, rec in bad_cases.items():
    try:
        validate_closed_spots([rec])
        check(False, f'[4] 不正レコードが通った: {label}')
    except ValueError:
        pass
try:
    validate_closed_spots([good, dict(good)])
    check(False, '[4] id 重複が通った')
except ValueError:
    pass
try:
    validate_closed_spots({'id': 'detail_1'})
    check(False, '[4] 配列以外が通った')
except ValueError:
    pass
print(f'4. バリデーション: {"OK" if len(failures) == n4 else "NG"}')

# 5. ファイルが無い場合は [] を返す（除外なしで続行）
n5 = len(failures)
missing = os.path.join(tempfile.gettempdir(), 'no_such_closed_spots_xxx.json')
# わざと存在しないパスを与える。コード側の「closed_spots.json not found」WARNING は期待どおりの動作なので抑止する
_log = logging.getLogger('closed_spots')
_saved_level = _log.level
_log.setLevel(logging.ERROR)
try:
    check(load_closed_spots(missing) == [] and closed_spot_ids(missing) == [], '[5] ファイル無しで [] が返らない')
finally:
    _log.setLevel(_saved_level)
print(f'5. ファイル無し時の挙動: {"OK" if len(failures) == n5 else "NG"}')

# 6. exclude_closed / sql_id_list
n6 = len(failures)
items = [{'id': 'detail_4112', 'name': 'こはち'}, {'id': 'detail_4639', 'name': 'レインボーマリン'}, {'name': 'id無し'}]
kept, excluded = exclude_closed(items, ids)
check([x.get('id') for x in kept] == ['detail_4639', None] and [x['id'] for x in excluded] == ['detail_4112'],
      f'[6] exclude_closed の結果が不正: kept={kept} excluded={excluded}')
kept2, excluded2 = exclude_closed(items, [])
check(kept2 == items and excluded2 == [], '[6] 空 ids で除外が起きた')
check(sql_id_list(['detail_4112', "x' OR 1=1 --", 'detail_7']) == "'detail_4112', 'detail_7'",
      f'[6] sql_id_list が不正な id を通した: {sql_id_list(["detail_4112", "x", "detail_7"])!r}')
check(sql_id_list([]) == '', '[6] 空リストで空文字が返らない')
print(f'6. 除外ヘルパー: {"OK" if len(failures) == n6 else "NG"}')

print('---')
if failures:
    for m in failures:
        print('FAIL:', m)
    print(f'合計 {len(failures)} 件の失敗')
    sys.exit(1)
print(f'ALL PASS（closed_spots.json {len(records)} 件: {", ".join(r["id"] + " " + r["name"] + "(" + r["status"] + ")" for r in records)}）')
