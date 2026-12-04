# -*- coding: utf-8 -*-
# =====================================================================
# 集計4: アンケート top-box 比較（配信後72h窓同士・2月 vs 9月）
# 実行日: 2026-09-14
# 入力: student-eval-2026/data/survey_responses_20260914.csv
#       （Googleフォーム全期間エクスポート・タイムスタンプはJST）
# 窓: 2月 = 2026-02-13 18:00〜02-16 18:00 / 今回 = 2026-09-11 18:00〜09-14 18:00
#     ※2月配信の開始は 2/13(金) 18:00（2/12 夜は教員のテスト。
#       2026-09-14 訂正: 当初 2/12 起点で誤集計していた）
# ※アンケートデータはCSVのみのため .sql ではなく .py で保存
#
# top-box 定義（回答ラベルは実データのインベントリで確認済み）:
#   満足度(4+5)=非常に満足+満足 / 興味一致(4+5)=とても合っていた+合っていた
#   画像有用性(4+5)=とても役立った+役立った / 新発見あり=はい
#   訪問意向(3+4)=ぜひ訪問したい+機会があれば訪問したい（4件法）
#   紹介意向(4+5)=強く紹介したい+紹介したい / 間違いはなかった=同左
#
# 実行結果（2026-09-14・訂正窓で再実行）: 全回答319 / 2月72h窓 n=92 / 今回72h窓 n=149
#   指標              2月72h           今回72h
#   満足度(4+5)       65/92 (70.7%)    81/149 (54.4%)
#   興味一致(4+5)     75/92 (81.5%)    105/149 (70.5%)
#   画像有用性(4+5)   76/92 (82.6%)    104/149 (69.8%)
#   新発見あり        54/92 (58.7%)    85/149 (57.0%)
#   訪問意向(3+4)     81/92 (88.0%)    115/149 (77.2%)
#   紹介意向(4+5)     55/92 (59.8%)    86/149 (57.7%)
#   間違いはなかった  87/92 (94.6%)    130/149 (87.2%)
#   コメント件数: 2月72h 49 / 今回72h 76
# =====================================================================
import csv, os
from collections import Counter
from datetime import datetime

path = os.path.join(os.path.dirname(__file__), '..', '..', '..', 'data', 'survey_responses_20260914.csv')
with open(path, encoding='utf-8-sig') as f:
    rows = list(csv.DictReader(f))

COLS = list(rows[0].keys())
C_TS, C_ID, C_ERR, C_SAT, C_INT, C_IMG, C_DISC, C_VISIT, C_REC, C_CMT = COLS

def parse_ts(s):
    return datetime.strptime(s.strip(), '%m/%d/%Y %H:%M:%S')

FEB = (datetime(2026, 2, 13, 18), datetime(2026, 2, 16, 18))
NOW = (datetime(2026, 9, 11, 18), datetime(2026, 9, 14, 18))

feb = [r for r in rows if FEB[0] <= parse_ts(r[C_TS]) < FEB[1]]
now = [r for r in rows if NOW[0] <= parse_ts(r[C_TS]) < NOW[1]]
print(f'全回答: {len(rows)} / 2月72h窓: {len(feb)} / 今回72h窓: {len(now)}\n')

print('== 各設問の回答値（全期間・定義検証用） ==')
for c in (C_ERR, C_SAT, C_INT, C_IMG, C_DISC, C_VISIT, C_REC):
    cnt = Counter((r[c] or '').strip() for r in rows)
    print(f'[{c[:24]}] ' + ' / '.join(f'{k or "(空)"}:{n}' for k, n in cnt.most_common()))
print()

TOPBOX = [
    ('満足度(4+5)', C_SAT, {'非常に満足', '満足'}),
    ('興味一致(4+5)', C_INT, {'とても合っていた', '合っていた'}),
    ('画像有用性(4+5)', C_IMG, {'とても役立った', '役立った'}),
    ('新発見あり', C_DISC, {'はい'}),
    ('訪問意向(3+4)', C_VISIT, {'ぜひ訪問したい', '機会があれば訪問したい'}),
    ('紹介意向(4+5)', C_REC, {'強く紹介したい', '紹介したい'}),
    ('間違いはなかった', C_ERR, {'間違いはなかった'}),
]

print('== top-box 比較（分母=各群の有効回答数） ==')
print(f'{"指標":<16}\t2月72h\t今回72h')
for label, col, top in TOPBOX:
    def rate(g):
        vals = [v for v in ((r[col] or '').strip() for r in g) if v]
        hit = sum(1 for v in vals if v in top)
        return f'{hit}/{len(vals)} ({hit/len(vals)*100:.1f}%)' if vals else 'n=0'
    print(f'{label:<16}\t{rate(feb)}\t{rate(now)}')
print()

print('== 今回72h窓のコメント一覧（回答順・分類なし） ==')
for r in now:
    c = (r[C_CMT] or '').strip()
    if c:
        print(f'- [{r[C_TS]} {r[C_ID]}] {c}')
n_cmt_feb = sum(1 for r in feb if (r[C_CMT] or '').strip())
n_cmt_now = sum(1 for r in now if (r[C_CMT] or '').strip())
print(f'\nコメント件数: 2月72h {n_cmt_feb} / 今回72h {n_cmt_now}')
