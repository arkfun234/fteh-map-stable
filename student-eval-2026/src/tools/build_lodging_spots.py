# -*- coding: utf-8 -*-
"""
スポット（embeddings_spot のスナップショット data/spots_from_bigquery.json）のうち宿泊施設にあたるものを
機械的に判定し、data/lodging_spots.json に書き出す（手動実行のツール。BigQuery には接続しない）

宿泊施設とする条件（いずれか。reasons に記録する）:
  hotels_json : src/hotels.json と名寄せ済み（spot_id が一致）
  onsen_stay  : カテゴリに「温泉」があり、説明文に宿泊の語（客室・宿泊・お部屋・泊まり・旅館・民宿・ホテル・宿）がある
  name        : 名前が宿と分かる（旅館・ホテル・民宿・ペンション・国民宿舎・〜の宿・お宿・料理宿・〜荘 など）
  same_name   : 上の条件で宿泊施設と判定したスポットと名前が同じ（空白と【…】等の注記を除いて一致。重複登録の行）

宿泊施設としないもの（条件に当たっても除外。日帰り温泉・温泉街・足湯・体験・跡地など）:
  名前に 温泉街 / 足湯 / 芦湯 / 日帰り / 体験 / キャンプ場 / ガイド / レンタサイクル / 跡 / 資料館 / 道の駅 を含む

説明文の定型文「福井県観光の公式サイト。…温泉・宿泊情報…」は宿泊の語として数えない（紹介文が未登録の行に入っている）。

uncertain（判定に迷うもの）は機械的な判定のまま残し、理由を付けて報告用に記録する。手で直す場合はこのファイルの
規則を変えるのではなく、別途 上書きの仕組みを決めてから行う（現時点では上書きは無い）。

実行（src ディレクトリから）: python tools/build_lodging_spots.py [--check]
  --check : 書き出さず、既存の data/lodging_spots.json と一致するかだけ確認する（不一致なら終了コード 1）
"""
import argparse
import collections
import json
import os
import re
import sys

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(os.path.dirname(SRC_DIR), 'data')
SNAPSHOT_PATH = os.path.join(DATA_DIR, 'spots_from_bigquery.json')
HOTELS_PATH = os.path.join(SRC_DIR, 'hotels.json')
OUT_PATH = os.path.join(DATA_DIR, 'lodging_spots.json')

ONSEN_TAG = '温泉'
BOILERPLATE_RE = re.compile(r'福井県観光の公式サイト。.*')
STAY_RE = re.compile(r'客室|宿泊|お部屋|泊まり|泊り|旅館|民宿|ホテル|宿')
NAME_RE = re.compile(r'旅館|ホテル|民宿|ペンション|国民宿舎|ゲストハウス|コテージ|ロッジ|オーベルジュ|'
                     r'[のお]宿|(?:料理|温泉|体感|漁師)宿|宿かり|荘$|荘[ 　（(]|ドーミーイン')
EXCLUDE_NAME_RE = re.compile(r'温泉街|足湯|芦湯|日帰り|体験|キャンプ場|ガイド|レンタサイクル|跡|資料館|道の駅')
# 判定に迷うものの検出用（判定そのものには使わない）
DAY_USE_RE = re.compile(r'日帰り|入浴料|立ち寄り|入浴のみ|の温泉大浴場|温泉施設')
INN_LIKE_DESC_RE = re.compile(r'料理|お食事|海の幸|活魚|くつろ|当館|おもてなし')
NOTE_RE = re.compile(r'[【［\[(（][^】］\])）]*[】］\])）]')


def tags(row):
    return [t.strip() for t in (row.get('category') or '').split(',') if t.strip()]


def norm_name(name):
    return re.sub(r'[\s　]', '', NOTE_RE.sub('', name or ''))


def stay_text(row):
    return BOILERPLATE_RE.sub('', row.get('description') or '')


def classify(rows, hotels):
    """各スポットの判定結果（reasons / excluded_by / uncertain）を返す"""
    joined = {h['spot_id']: h['name'] for h in hotels if h.get('spot_id')}
    result = {}
    for r in rows:
        name = r.get('name') or ''
        reasons = []
        if r['id'] in joined:
            reasons.append('hotels_json')
        m = STAY_RE.search(stay_text(r))
        if ONSEN_TAG in tags(r) and m:
            reasons.append('onsen_stay')
        if NAME_RE.search(name):
            reasons.append('name')
        ex = EXCLUDE_NAME_RE.search(name)
        result[r['id']] = {'row': r, 'reasons': reasons, 'excluded_by': ex.group(0) if ex else None,
                           'stay_word': m.group(0) if m else None, 'hotel_name': joined.get(r['id'])}
    lodging_names = {norm_name(v['row']['name']) for v in result.values() if v['reasons'] and not v['excluded_by']}
    for v in result.values():
        if not v['reasons'] and not v['excluded_by'] and norm_name(v['row']['name']) in lodging_names:
            v['reasons'].append('same_name')
    for v in result.values():
        v['is_lodging'] = bool(v['reasons']) and not v['excluded_by']
        v['uncertain'] = uncertain_reason(v)
    return result


def uncertain_reason(v):
    """判定に迷う理由（無ければ None）。is_lodging の値は変えない"""
    r, reasons = v['row'], v['reasons']
    desc = stay_text(r)
    if v['is_lodging']:
        if reasons == ['onsen_stay'] and DAY_USE_RE.search(desc):
            return '宿泊施設と判定したが、説明文に日帰り・入浴施設の語がある'
        if reasons == ['onsen_stay'] and v['stay_word'] in ('ホテル', '旅館', '民宿'):
            return f'宿泊施設と判定したが、根拠は説明文の「{v["stay_word"]}」だけ（他の施設への言及の可能性）'
        if reasons == ['same_name']:
            return '同名の宿泊施設があるため宿泊施設と判定（重複登録の行。説明文に宿泊の語は無い）'
        return None
    if v['excluded_by'] and reasons:
        return f'条件（{",".join(reasons)}）に当たるが、名前の「{v["excluded_by"]}」で除外'
    if ONSEN_TAG in tags(r) and not v['excluded_by']:
        if DAY_USE_RE.search(desc):
            return None  # 日帰り施設と読める
        if INN_LIKE_DESC_RE.search(desc) or len(desc) < 40:
            return '「温泉」タグで宿らしい説明だが、宿泊の語が無いため宿泊施設にしていない'
        return '「温泉」タグだが宿泊の語が無いため宿泊施設にしていない（日帰り施設の可能性）'
    if ONSEN_TAG not in tags(r) and not v['excluded_by'] and re.search(r'宿泊|客室|泊まれ|泊まる', desc):
        return '「温泉」タグが無く名前も宿でないが、説明文に宿泊の語がある'
    return None


def build():
    rows = json.load(open(SNAPSHOT_PATH, encoding='utf-8'))
    hotels = json.load(open(HOTELS_PATH, encoding='utf-8'))
    result = classify(rows, hotels)
    spots = [{'id': i, 'name': v['row']['name'], 'category': v['row'].get('category'), 'reasons': v['reasons'],
              **({'hotel_name': v['hotel_name']} if v['hotel_name'] else {}),
              **({'uncertain': v['uncertain']} if v['uncertain'] else {})}
             for i, v in sorted(result.items()) if v['is_lodging']]
    review = [{'id': i, 'name': v['row']['name'], 'category': v['row'].get('category'), 'uncertain': v['uncertain']}
              for i, v in sorted(result.items()) if not v['is_lodging'] and v['uncertain']]
    return {
        'description': 'スポットのうち宿泊施設にあたるものの id 一覧（tools/build_lodging_spots.py が機械的に生成。手で編集しない）',
        'source': {'spots': 'data/spots_from_bigquery.json', 'spot_count': len(rows),
                   'hotels': 'src/hotels.json', 'hotels_joined': sum(1 for h in hotels if h.get('spot_id'))},
        'count': len(spots),
        'spots': spots,
        'not_lodging_but_uncertain': review,
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--check', action='store_true')
    args = ap.parse_args()
    out = build()
    text = json.dumps(out, ensure_ascii=False, indent=1) + '\n'
    if args.check:
        same = os.path.exists(OUT_PATH) and open(OUT_PATH, encoding='utf-8').read() == text
        print('lodging_spots.json:', 'up to date' if same else 'OUT OF DATE')
        sys.exit(0 if same else 1)
    with open(OUT_PATH, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)
    spots = out['spots']
    print(f"spots {out['source']['spot_count']} -> lodging {len(spots)}  ({OUT_PATH})")
    print('  by reason (multi):', collections.Counter(x for s in spots for x in s['reasons']).most_common())
    print('  by reason set:', collections.Counter('+'.join(s['reasons']) for s in spots).most_common())
    print('  with 温泉 tag:', sum(1 for s in spots if ONSEN_TAG in (s['category'] or '').split(',')),
          ' without:', sum(1 for s in spots if ONSEN_TAG not in (s['category'] or '').split(',')))
    print('  uncertain (lodging):', sum(1 for s in spots if s.get('uncertain')),
          ' uncertain (not lodging):', len(out['not_lodging_but_uncertain']))
    for s in spots:
        if s.get('uncertain'):
            print('   [in ]', s['id'], s['name'], '|', s['uncertain'])
    for s in out['not_lodging_but_uncertain']:
        print('   [out]', s['id'], s['name'], '|', s['category'], '|', s['uncertain'])


if __name__ == '__main__':
    main()
