# -*- coding: utf-8 -*-
"""
hotels.json の各施設に公式スポット（embeddings_spot）を名寄せし、
spot_name / spot_id / official_description を付与する（LODGING_SPEC_v1 §6.6）

スポット一覧の入力:
  --spots <json>      [{id, name, area, category, description, url, ...}, ...]（--export-spots で保存したもの）
  --from-bigquery     fukui-tourism.llm_dataset.embeddings_spot から SELECT（読み取りのみ。課金は数 MB）

実行（src ディレクトリから）:
  python tools/join_hotel_spots.py --from-bigquery --export-spots ../data/spots_from_bigquery.json --report ../docs/HOTEL_SPOT_JOIN.md
      → 名寄せ結果の報告（自動採用 / 要確認 / 該当なし）を Markdown に書く。hotels.json は変更しない
  python tools/join_hotel_spots.py --spots ../data/spots_from_bigquery.json --apply
      → 自動採用分を hotels.json に書き込む
  python tools/join_hotel_spots.py --spots ... --apply --accept "ゆ楽=detail_4475" --accept "みくに隠居処=detail_xxxx"
      → 要確認分のうち人が確認した対応を追加で採用（複数指定可。施設名は hotels.json の name と完全一致）
  python tools/join_hotel_spots.py --spots ... --apply --reject "民宿 あらや"
      → その施設は対応なしとして official_description を付けない（候補を無視）

hotels.json の既存キー（name/city/area/type/onsen/checkin/checkout/homepage/mapsUrl）は変更しない。
再実行時は spot_* / official_description を付け直す（convert.py で hotels.json を再生成した後もこのツールで再付与できる）。
"""
import argparse
import datetime
import json
import os
import sys

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC_DIR)
from hotel_spot_join import classify, match_hotel_to_spots, spot_city  # noqa: E402

SPOT_FIELDS = ('id', 'name', 'kana', 'area', 'category', 'url', 'website', 'description', 'address')


def load_spots_from_bigquery():
    from google.cloud import bigquery
    client = bigquery.Client(project='fukui-tourism')
    q = f"SELECT {', '.join(SPOT_FIELDS)} FROM `fukui-tourism.llm_dataset.embeddings_spot` ORDER BY id"
    return [dict(r) for r in client.query(q).result()]


def write_hotels_json(path, hotels):
    """convert.py と同じ 1 施設 1 行の体裁で書き戻す（差分を読みやすくするため）"""
    lines = []
    for h in hotels:
        lines.append('  ' + json.dumps(h, ensure_ascii=False))
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write('[\n' + ',\n'.join(lines) + '\n]\n')


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--hotels', default=os.path.join(SRC_DIR, 'hotels.json'))
    ap.add_argument('--spots', default='', help='スポット一覧 JSON')
    ap.add_argument('--from-bigquery', action='store_true', help='embeddings_spot から読む')
    ap.add_argument('--export-spots', default='', help='読み込んだスポット一覧を JSON に保存')
    ap.add_argument('--report', default='', help='名寄せ結果の Markdown 出力先')
    ap.add_argument('--apply', action='store_true', help='hotels.json に書き込む')
    ap.add_argument('--accept', action='append', default=[], help='"施設名=detail_id" を採用（要確認分の手動確定）')
    ap.add_argument('--reject', action='append', default=[], help='この施設は対応なしとする')
    args = ap.parse_args()

    if args.from_bigquery:
        spots = load_spots_from_bigquery()
    elif args.spots:
        with open(args.spots, encoding='utf-8') as f:
            spots = json.load(f)
    else:
        ap.error('--spots か --from-bigquery を指定してください')
    if args.export_spots:
        with open(args.export_spots, 'w', encoding='utf-8') as f:
            json.dump(spots, f, ensure_ascii=False, indent=1)
    spots_by_id = {s['id']: s for s in spots}

    with open(args.hotels, encoding='utf-8') as f:
        hotels = json.load(f)
    accepts = {}
    for a in args.accept:
        name, _, sid = a.partition('=')
        accepts[name.strip()] = sid.strip()
    rejects = {r.strip() for r in args.reject}

    auto, review, none = [], [], []
    decided = {}  # hotel name -> spot
    for h in hotels:
        cands = match_hotel_to_spots(h, spots)
        if h['name'] in rejects:
            none.append((h, cands, 'rejected'))
            continue
        if h['name'] in accepts:
            sp = spots_by_id.get(accepts[h['name']])
            if not sp:
                sys.exit(f'--accept の detail_id が見つかりません: {accepts[h["name"]]}')
            decided[h['name']] = sp
            auto.append((h, (1.0, 'accepted', sp), cands))
            continue
        kind, best = classify(cands)
        if kind == 'auto':
            decided[h['name']] = best[2]
            auto.append((h, best, cands))
        elif kind == 'review':
            review.append((h, best, cands))
        else:
            none.append((h, cands, 'no_candidate'))

    # --- 報告 ---
    def fmt_cands(cands):
        return '<br>'.join(f"{c[0]:.2f} {c[1]} → {c[2]['name']}（{c[2]['id']}・{spot_city(c[2])}・{(c[2].get('category') or '-')}）"
                           for c in cands) or '-'

    lines = [f'# hotels.json × 公式スポット 名寄せ結果（{datetime.date.today().isoformat()}）', '',
             f'施設 {len(hotels)} 件 / スポット {len(spots)} 件。自動採用 {len(auto)}・要確認 {len(review)}・該当なし {len(none)}。',
             'score: 1.00 完全一致 / 0.95 固有部分一致 / 0.85 固有部分の包含 / 0.60-0.84 類似度。市町不一致は −0.15。',
             '', '## 1. 自動採用（score ≥ 0.85・市町一致）', '',
             '| 施設（hotels.json） | 市町 | 採用スポット | detail ID | score | 紹介文（先頭60字） |', '|---|---|---|---|---|---|']
    for h, best, cands in auto:
        sp = best[2]
        lines.append(f"| {h['name']} | {h['city']} | {sp['name']} | {sp['id']} | {best[0]:.2f} {best[1]} | {(sp.get('description') or '')[:60]} |")
    lines += ['', '## 2. 要確認（候補はあるが確信度が低い。採用するなら `--accept "施設名=detail_id"`）', '',
              '| 施設（hotels.json） | 市町 | 候補（score 理由 → スポット名（ID・市町・カテゴリ）） |', '|---|---|---|']
    for h, best, cands in review:
        lines.append(f"| {h['name']} | {h['city']} | {fmt_cands(cands)} |")
    lines += ['', '## 3. 該当なし（スポット一覧に無い = 連盟への紹介文依頼の対象）', '',
              '| 施設（hotels.json） | 市町 | エリア | 施設タイプ | 温泉 | 参考: 弱い候補 |', '|---|---|---|---|---|---|']
    for h, cands, why in none:
        lines.append(f"| {h['name']} | {h['city']} | {h['area']} | {h['type']} | {'あり' if h['onsen'] else 'なし'} | {fmt_cands(cands) if why != 'rejected' else '（reject 指定）'} |")
    report = '\n'.join(lines) + '\n'
    if args.report:
        with open(args.report, 'w', encoding='utf-8', newline='\n') as f:
            f.write(report)
        print('report ->', args.report)
    else:
        sys.stdout.write(report)

    if args.apply:
        for h in hotels:
            for k in ('spot_name', 'spot_id', 'official_description'):
                h.pop(k, None)
            sp = decided.get(h['name'])
            if sp:
                h['spot_name'] = sp['name']
                h['spot_id'] = sp['id']
                h['official_description'] = sp.get('description') or ''
        write_hotels_json(args.hotels, hotels)
        print(f'hotels.json 更新: official_description 付与 {len(decided)} 件 / {len(hotels)} 件 -> {args.hotels}')


if __name__ == '__main__':
    main()
