# -*- coding: utf-8 -*-
"""
スポット検索の加点（keyword_match）条件比較の集計（検証専用・デプロイ対象外）

compare_models.py を --boost / --scale 付きで実行した出力
（tools/compare_out_km/<model>__<thinking>__boost<B>__scale<S>/<label>_<run>.json）を条件ごとに集計する。

条件ごとに出すもの:
  1. 要望別の規則別件数（fixed / food / couple_onsen / other / promo）と固定加点対象（4 語を名前に含む）件数
  2. 参考情報スポットの平均距離（ML.DISTANCE COSINE。小さいほど要望に近い）
  3. 異なる要望どうしのスポット集合（参考情報の最大 20 件）の重なり（全ペアの平均 Jaccard）
  4. 生成プラン本文に登場した参考情報スポット名（正規化した部分一致。~ 付きは名前の一部トークンでの一致）
  5. 宿泊ガードの発動件数（創作引用削除 / リスト外ブロック削除 / 一覧外名称（in_spots=False））と
     final20_is_top20_by_rank が False の件数

実行（src ディレクトリから）:
  python tools/compare_keyword_match_summary.py
  python tools/compare_keyword_match_summary.py --out tools/compare_out_km --csv tools/compare_out_km/summary_km.csv
"""
import argparse
import csv
import glob
import itertools
import json
import os
import re
import statistics

RULES = ('fixed', 'food', 'couple_onsen', 'other', 'promo')
_NORM_RE = re.compile(r'[\s　・\-－−「」『』（）()]')
_GENERIC_TOKENS = {'福井県立', '大本山', 'えちぜん鉄道', 'レンタサイクル', '国民宿舎', '天然温泉', '福井県', '勝山', '永平寺町'}


def _norm(s):
    return _NORM_RE.sub('', s or '')


def spot_mentions(body, names):
    """本文に登場した参考情報スポット名。完全（正規化後の部分一致）は名前そのまま、
    名前を空白で区切ったトークン（3 文字以上・一般語でない）での一致は '~名前' として返す"""
    nb = _norm(body)
    found = []
    full_hits = [n for n in (_norm(x) for x in names) if n and n in nb]
    for name in names:
        n = _norm(name)
        if n and n in nb:
            found.append(name)
            continue
        for tok in re.split(r'[\s　\-－]+', name or ''):
            t = _norm(tok)
            # 一般語、別のスポット名そのもの、完全一致した別スポット名の一部（例: 東尋坊 正太楼 の「東尋坊」）は使わない
            if len(t) < 3 or t in _GENERIC_TOKENS or t not in nb:
                continue
            if any(t == h or t in h for h in full_hits):
                continue
            found.append('~' + name)
            break
    return found


def load_conditions(out_dir):
    conds = {}
    for d in sorted(glob.glob(os.path.join(out_dir, '*__boost*__scale*'))):
        runs = []
        for p in sorted(glob.glob(os.path.join(d, '*.json'))):
            with open(p, encoding='utf-8') as f:
                runs.append(json.load(f))
        if runs:
            conds[os.path.basename(d)] = runs
    return conds


def summarize_run(r):
    refs = r.get('spot_refs') or []
    names = [x['name'] for x in refs]
    dists = [x['distance'] for x in refs if isinstance(x.get('distance'), (int, float))]
    guards = r.get('guards') or {}
    return {
        'label': r['label'],
        'rules': {k: sum(1 for x in refs if x.get('matched_rule') == k) for k in RULES},
        'fixed_target': sum(1 for x in refs if x.get('fixed_target')),
        'spot_count': len(refs),
        'mean_dist': statistics.mean(dists) if dists else None,
        'names': names,
        'name_set': set(names),
        'mentions': spot_mentions(r.get('body', ''), names),
        'fabricated': len(r.get('fabricated_quote_removed') or []),
        'unlisted_removed': len(r.get('unlisted_block_removed') or []),
        'unlisted_name_false': guards.get('lodging_unlisted_name_in_spots_false', 0),
        'top20_ok': r.get('final20_is_top20_by_rank'),
        'candidates': r.get('candidate_spot_count'),
        'error': r.get('error'),
        'failed': r.get('generation_failed'),
    }


def mean_jaccard(sets):
    vals = []
    for a, b in itertools.combinations(sets, 2):
        u = a | b
        vals.append(len(a & b) / len(u) if u else 0.0)
    return statistics.mean(vals) if vals else None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compare_out_km'))
    ap.add_argument('--csv', default='', help='要望別の行を CSV に書き出す')
    args = ap.parse_args()

    conds = load_conditions(args.out)
    if not conds:
        print('出力が見つかりません:', args.out)
        return
    rows_csv = []
    overall = []
    for cond, runs in conds.items():
        summ = [summarize_run(r) for r in runs]
        print('=' * 100)
        print(f'条件 {cond}  （{len(summ)} 生成）')
        print(f'{"label":<18}{"fixed":>6}{"food":>6}{"coupl":>6}{"other":>6}{"promo":>6}{"fx対象":>7}{"件数":>5}'
              f'{"平均距離":>9}{"top20":>7}{"創作":>5}{"外削":>5}{"外名":>5}  本文に登場した参考情報スポット')
        for s in summ:
            rr = s['rules']
            print(f'{s["label"]:<18}{rr["fixed"]:>6}{rr["food"]:>6}{rr["couple_onsen"]:>6}{rr["other"]:>6}{rr["promo"]:>6}'
                  f'{s["fixed_target"]:>7}{s["spot_count"]:>5}'
                  f'{(f"{s['mean_dist']:.3f}" if s["mean_dist"] is not None else "-"):>9}'
                  f'{str(s["top20_ok"]):>7}{s["fabricated"]:>5}{s["unlisted_removed"]:>5}{s["unlisted_name_false"]:>5}  '
                  + ', '.join(s['mentions']) + (f'  [ERROR {s["error"]}]' if s['error'] else ''))
            rows_csv.append({'condition': cond, **{k: s[k] for k in ('label', 'fixed_target', 'spot_count', 'mean_dist',
                                                                        'top20_ok', 'fabricated', 'unlisted_removed',
                                                                        'unlisted_name_false')},
                             **{f'rule_{k}': rr[k] for k in RULES},
                             'mentions': ' / '.join(s['mentions']), 'names': ' / '.join(s['names'])})
        jac = mean_jaccard([s['name_set'] for s in summ])
        dists = [s['mean_dist'] for s in summ if s['mean_dist'] is not None]
        agg = {
            'cond': cond, 'n': len(summ),
            'rules': {k: sum(s['rules'][k] for s in summ) for k in RULES},
            'fixed_target': sum(s['fixed_target'] for s in summ),
            'spots': sum(s['spot_count'] for s in summ),
            'mean_dist': statistics.mean(dists) if dists else None,
            'jaccard': jac,
            'fabricated': sum(s['fabricated'] for s in summ),
            'unlisted_removed': sum(s['unlisted_removed'] for s in summ),
            'unlisted_name_false': sum(s['unlisted_name_false'] for s in summ),
            'top20_false': sum(1 for s in summ if s['top20_ok'] is False),
            'top20_none': sum(1 for s in summ if s['top20_ok'] is None),
            'errors': sum(1 for s in summ if s['error'] or s['failed']),
            'mention_total': sum(len(s['mentions']) for s in summ),
        }
        overall.append(agg)
        print(f'--- 合計: 規則別 {agg["rules"]} / 固定加点対象 {agg["fixed_target"]}/{agg["spots"]} '
              f'/ 平均距離 {agg["mean_dist"]:.3f} / 平均 Jaccard {jac:.3f} '
              f'/ 創作引用削除 {agg["fabricated"]} / リスト外削除 {agg["unlisted_removed"]} / 一覧外名称 {agg["unlisted_name_false"]} '
              f'/ top20 False {agg["top20_false"]} / 本文登場スポット延べ {agg["mention_total"]} / エラー {agg["errors"]}')

    print('=' * 100)
    print('条件横断サマリ')
    print(f'{"条件":<48}{"n":>3}{"fixed":>6}{"food":>6}{"coupl":>6}{"other":>6}{"fx対象":>7}{"平均距離":>9}{"Jaccard":>8}'
          f'{"創作":>5}{"外削":>5}{"外名":>5}{"top20F":>7}{"登場":>5}')
    for a in overall:
        rr = a['rules']
        print(f'{a["cond"]:<48}{a["n"]:>3}{rr["fixed"]:>6}{rr["food"]:>6}{rr["couple_onsen"]:>6}{rr["other"]:>6}'
              f'{a["fixed_target"]:>7}{a["mean_dist"]:>9.3f}{a["jaccard"]:>8.3f}{a["fabricated"]:>5}{a["unlisted_removed"]:>5}'
              f'{a["unlisted_name_false"]:>5}{a["top20_false"]:>7}{a["mention_total"]:>5}')

    if args.csv:
        with open(args.csv, 'w', encoding='utf-8-sig', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(rows_csv[0].keys()))
            w.writeheader()
            w.writerows(rows_csv)
        print('csv ->', args.csv)


if __name__ == '__main__':
    main()
