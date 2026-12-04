# -*- coding: utf-8 -*-
"""
スポット検索の並び順だけを取り出す診断ツール（検索のみ・生成なし・デプロイ対象外）

registered_user_recommender が組み立てる SQL を BigQuery クライアントの差し替えで捕捉し、
ML.GENERATE_TEXT 以降を切り落として ranked_data のスポット上位 25 件（top_recommendations の spot 側）だけを
実行する。埋め込み（ML.GENERATE_EMBEDDING）は走るが Gemini の生成は走らないため安価。

条件:
  B : FIXED_SPOT_BOOST=0（固定加点なし。正の加点は 1.5 / 1.2 / 0.5 のまま）
  D : FIXED_SPOT_BOOST=0 に加え、正の加点 1.5 / 1.2 を 0.5 に揃える（= 純粋に距離順。-5.0 はそのまま）。
      KEYWORD_MATCH_SCALE=0 が不正値だった時期の実現方法で、捕捉した SQL の
      ') THEN 1.5' / ') THEN 1.2' を ') THEN 0.5' に置き換える（SQL の書き換え。Z との一致確認用に残す）
  Z : FIXED_SPOT_BOOST=0, KEYWORD_MATCH_SCALE=0（環境変数だけで実現する距離順。正の加点はすべて 0.0。
      デプロイで使うのはこちら。スポットの並びは D と同じになるはず）
  L : Z に加えて SPOT_LODGING_CAP（既定 5。--lodging-cap で変更）= 距離順＋宿泊施設の上限。
      20 件のうち宿泊施設（data/lodging_spots.json）は最大 N 件で、外れた枠は宿泊施設以外の次に近いスポットが埋める
  A : 既定（現行。参考用）

各行の is_lodging は、L では SQL の値（id の照合）、それ以外の条件では名前と一覧の照合（名前は一意）。

実行（src ディレクトリから）:
  python tools/diag_spot_ranking.py                       # 11 要望 × B, D
  python tools/diag_spot_ranking.py --conditions A,B,D --only f_dino_family
  python tools/diag_spot_ranking.py --compare-with tools/compare_out_km/gemini_model_3_8_flash__LOW__boost0__scale1
      # 記録済みの B の生成（spot_refs）と今回の B の検索結果が一致するかも確認

出力: tools/diag_out/spot_ranking.json（条件×要望の上位 25 件）と要望別の比較表
"""
import argparse
import glob
import json
import logging
import os
import statistics
import sys
import types

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC_DIR)

import registered_user_recommender as rur  # noqa: E402
from google.cloud import bigquery as real_bq  # noqa: E402

CONDITIONS = {
    'A': {'env': {}, 'flatten': False},
    'B': {'env': {'FIXED_SPOT_BOOST': '0'}, 'flatten': False},
    'D': {'env': {'FIXED_SPOT_BOOST': '0'}, 'flatten': True},
    'Z': {'env': {'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0'}, 'flatten': False},
    'L': {'env': {'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0', 'SPOT_LODGING_CAP': '5'}, 'flatten': False},
}
ENV_KEYS = ('FIXED_SPOT_BOOST', 'KEYWORD_MATCH_SCALE', 'SPOT_LODGING_CAP')
_CUT_MARKER = '        final_recommendations AS ('
_SELECT_TAIL = ("\n        SELECT rank_within_type, rank, spot_name, keyword_match, cosine_similarity, area\n"
                "        FROM top_recommendations WHERE data_type = 'spot' ORDER BY rank_within_type\n")
# 宿泊施設の上限が有効な SQL 用: is_lodging と、上限で 20 枠から外れた件数（recommender の lodging_capped_out と同じ式）
_SELECT_TAIL_CAP = (
    "\n        SELECT rank_within_type, rank, spot_name, keyword_match, cosine_similarity, area, is_lodging,\n"
    "            (SELECT COUNTIF(is_lodging AND lodging_rank > @spot_lodging_cap AND uncapped_rank <= 20)\n"
    "             FROM lodging_ranked WHERE data_type = 'spot') AS lodging_capped_out\n"
    "        FROM top_recommendations WHERE data_type = 'spot' ORDER BY rank_within_type\n")


class _Stop(Exception):
    pass


def capture_sql(profile, env):
    """env のもとで recommender が送る SQL とクエリパラメータを捕捉する（実行しない）"""
    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def query(self, query, job_config=None, **kw):
            captured['query'] = query
            captured['params'] = list(job_config.query_parameters)
            raise _Stop()

    saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}
    saved_client, saved_st, saved_last = rur.bigquery.Client, rur.st, rur._last_gemini_call
    rur.bigquery.Client = FakeClient
    rur.st = types.SimpleNamespace(error=lambda *a, **k: None)
    rur._last_gemini_call = 0
    try:
        os.environ.update(env)
        rur.generate_personalized_recommendations(dict(profile))
    finally:
        rur.bigquery.Client, rur.st, rur._last_gemini_call = saved_client, saved_st, saved_last
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v
    assert 'query' in captured, 'SQL を捕捉できなかった'
    return captured['query'], captured['params']


def to_search_only(query, flatten):
    """ML.GENERATE_TEXT 以降を切り落とし、スポット上位 25 件を返す SQL にする"""
    assert query.count(_CUT_MARKER) == 1, 'クエリ構造が想定と異なります（final_recommendations）'
    head = query[:query.index(_CUT_MARKER)].rstrip()
    assert head.endswith(','), head[-40:]
    head = head[:-1]
    if flatten:
        for old in (') THEN 1.5\n', ') THEN 1.2\n'):
            assert head.count(old) == 1, f'{old!r} が 1 回でない（FIXED_SPOT_BOOST=0 の SQL が前提）'
            head = head.replace(old, ') THEN 0.5\n')
        assert '主要観光地は優先' not in head
    return head + (_SELECT_TAIL_CAP if 'capped_data AS (' in head else _SELECT_TAIL)


def run_search(client, query, params, lodging_names):
    """検索を実行する。is_lodging は SQL に列があればその値、無ければ名前と一覧の照合"""
    job = client.query(query, job_config=real_bq.QueryJobConfig(query_parameters=params))
    rows = []
    for r in job.result():
        sql_lodging = r.get('is_lodging')
        rows.append({'rank_within_type': r.rank_within_type, 'rank': r.rank, 'spot_name': r.spot_name,
                     'keyword_match': r.keyword_match, 'distance': r.cosine_similarity, 'area': r.area,
                     'is_lodging': sql_lodging if sql_lodging is not None else r.spot_name in lodging_names,
                     'is_lodging_by_name': r.spot_name in lodging_names,
                     'lodging_capped_out': r.get('lodging_capped_out')})
    return rows


def load_recorded(dir_path):
    rec = {}
    for p in glob.glob(os.path.join(dir_path, '*.json')):
        d = json.load(open(p, encoding='utf-8'))
        rec[d['label']] = [r['name'] for r in d.get('spot_refs', [])]
    return rec


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--conditions', default='B,D')
    ap.add_argument('--requests', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compare_requests.json'))
    ap.add_argument('--only', default='')
    ap.add_argument('--top', type=int, default=20, help='比較する上位件数（final_recommendations の LIMIT 20 に合わせる）')
    ap.add_argument('--lodging-cap', default='5', help='条件 L の SPOT_LODGING_CAP（既定 5）')
    ap.add_argument('--compare-with', default='', help='記録済みの compare_models 出力ディレクトリ（B の spot_refs と照合）')
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'diag_out', 'spot_ranking.json'))
    args = ap.parse_args()
    logging.getLogger('registered_user_recommender').setLevel(logging.ERROR)

    conds = [c.strip().upper() for c in args.conditions.split(',') if c.strip()]
    profiles = json.load(open(args.requests, encoding='utf-8'))
    if args.only:
        only = {x.strip() for x in args.only.split(',')}
        profiles = [p for p in profiles if p['label'] in only]
    recorded = load_recorded(args.compare_with) if args.compare_with else {}
    client = real_bq.Client()
    from lodging_spots import lodging_spot_names
    lodging_names = lodging_spot_names()
    CONDITIONS['L']['env']['SPOT_LODGING_CAP'] = args.lodging_cap

    results = {}
    for profile in profiles:
        label = profile['label']
        results[label] = {}
        for c in conds:
            spec = CONDITIONS[c]
            query, params = capture_sql({k: v for k, v in profile.items() if k != 'label'}, spec['env'])
            rows = run_search(client, to_search_only(query, spec['flatten']), params, lodging_names)
            results[label][c] = rows
            top = rows[:args.top]
            print(f'[{label}/{c}] {len(rows)} 件  上位{args.top}件: {len(top)} 件 / 宿泊施設 {sum(1 for r in top if r["is_lodging"])} 件'
                  + (f' / 上限で外れた {rows[0]["lodging_capped_out"]} 件' if rows and rows[0]['lodging_capped_out'] is not None else '')
                  + (' / is_lodging 不一致あり' if any(r['is_lodging'] != r['is_lodging_by_name'] for r in rows) else ''))

    os.makedirs(os.path.dirname(args.out), exist_ok=True)
    json.dump(results, open(args.out, 'w', encoding='utf-8'), ensure_ascii=False, indent=1)

    base, others = conds[0], conds[1:]
    print()
    print(f'{"label":<18}' + ''.join(f'{c + "平均距離":>10}' for c in conds)
          + ''.join(f'{base + "→" + c + "入替":>10}' for c in others)
          + (f'{"記録B一致":>10}' if recorded else '') + '  入れ替わりの内訳（出た → 入った）')
    for label, by_c in results.items():
        tops = {c: rows[:args.top] for c, rows in by_c.items()}
        line = f'{label:<18}'
        for c in conds:
            ds = [r['distance'] for r in tops[c]]
            line += f'{statistics.mean(ds):>10.3f}' if ds else f'{"-":>10}'
        detail = []
        for c in others:
            sb, sc = {r['spot_name'] for r in tops[base]}, {r['spot_name'] for r in tops[c]}
            line += f'{len(sb - sc):>10}'
            if sb != sc:
                detail.append(f'{base}→{c}: 出 ' + ' / '.join(sorted(sb - sc)) + ' → 入 ' + ' / '.join(sorted(sc - sb)))
        if recorded:
            rec = recorded.get(label)
            same = rec is not None and rec == [r['spot_name'] for r in tops.get('B', [])]
            line += f'{str(same):>10}'
        print(line + '  ' + ' | '.join(detail))
    print('json ->', args.out)


if __name__ == '__main__':
    main()
