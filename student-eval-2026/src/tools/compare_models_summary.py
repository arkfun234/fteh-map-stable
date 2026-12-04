# -*- coding: utf-8 -*-
"""
compare_models.py の出力（tools/compare_out/<model>__<thinking>/*.json）を集計し、
モデル別に「生成時間」「出力トークン数」「ガード発動率」を並べて表示する。

実行（src ディレクトリから）:
  python tools/compare_models_summary.py            # Markdown 表を標準出力
  python tools/compare_models_summary.py --csv out.csv
  python tools/compare_models_summary.py --out tools/compare_out --per-label

指標の定義:
  - elapsed_sec        : generate_personalized_recommendations 全体（retrieval+生成+画像抽出）
  - gen_query_ms       : ML.GENERATE_TEXT を含む生成クエリ単体（client.query→result）
  - bq_job_ms          : BigQuery ジョブの started→ended
  - prompt/output/thought tokens : usage_metadata（output = candidates_token_count、thought = thoughts_token_count）
  - finish_reason=MAX_TOKENS 率 : 思考トークンが max_output_tokens を消費して本文が打ち切られた生成の割合
  - thought/output トークン比  : 思考トークン合計 ÷ 本文トークン合計（LOW / MEDIUM の思考量の差を見る）
  - fabricated_quote_removed 率 : 1 件以上の創作引用が削除された生成の割合（イベント数も併記）
  - lodging_unlisted_name 率    : リスト外の施設見出しが 1 件以上検出された生成の割合
                                  （in_spots=false = grounding のどこにも無い名称 = 捏造の疑い）
  - empty_quote / card_fallback : 発生した生成の割合
  本番 72h 集計（tools/analysis/03）の「生成比」と同じ分母の取り方（生成件数）に揃えている。
"""

import argparse
import csv
import glob
import json
import os
import statistics


def load_runs(out_dir):
    groups = {}
    for d in sorted(glob.glob(os.path.join(out_dir, '*__*'))):
        if not os.path.isdir(d):
            continue
        key = os.path.basename(d)
        runs = []
        for p in sorted(glob.glob(os.path.join(d, '*.json'))):
            with open(p, encoding='utf-8') as f:
                runs.append(json.load(f))
        if runs:
            groups[key] = runs
    return groups


def _mean(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.mean(xs), 1) if xs else None


def _median(xs):
    xs = [x for x in xs if isinstance(x, (int, float))]
    return round(statistics.median(xs), 1) if xs else None


def _rate(n, d):
    return f'{n}/{d} ({n / d * 100:.1f}%)' if d else '-'


def summarize(runs):
    ok = [r for r in runs if not r.get('generation_failed') and not r.get('error')]
    n, n_ok = len(runs), len(ok)
    usage = [r.get('usage') or {} for r in ok]
    guards = [r.get('guards') or {} for r in ok]
    fab_runs = sum(1 for r in ok if r.get('fabricated_quote_removed'))
    fab_events = sum(len(r.get('fabricated_quote_removed') or []) for r in ok)
    ublk_runs = sum(1 for r in ok if r.get('unlisted_block_removed'))
    ublk_events = sum(len(r.get('unlisted_block_removed') or []) for r in ok)
    unl_runs = sum(1 for g in guards if g.get('lodging_unlisted_name'))
    unl_events = sum(len(g.get('lodging_unlisted_name') or []) for g in guards)
    unl_false_runs = sum(1 for g in guards if g.get('lodging_unlisted_name_in_spots_false'))
    unl_false_events = sum(g.get('lodging_unlisted_name_in_spots_false') or 0 for g in guards)
    return {
        'runs': n,
        'ok': n_ok,
        'failed': n - n_ok,
        'elapsed_sec_mean': _mean([r.get('elapsed_sec') for r in ok]),
        'elapsed_sec_median': _median([r.get('elapsed_sec') for r in ok]),
        'gen_query_ms_mean': _mean([r.get('generation_query_ms') for r in ok]),
        'gen_query_ms_median': _median([r.get('generation_query_ms') for r in ok]),
        'bq_job_ms_mean': _mean([r.get('bq_job_ms') for r in ok]),
        'prompt_tokens_mean': _mean([u.get('prompt_token_count') for u in usage]),
        'output_tokens_mean': _mean([u.get('candidates_token_count') for u in usage]),
        'output_tokens_median': _median([u.get('candidates_token_count') for u in usage]),
        'thought_tokens_mean': _mean([u.get('thoughts_token_count') for u in usage]),
        'body_chars_mean': _mean([r.get('body_chars') for r in ok]),
        'fabricated_quote_removed': _rate(fab_runs, n_ok),
        'fabricated_quote_events': fab_events,
        'unlisted_block_removed': _rate(ublk_runs, n_ok),
        'unlisted_block_events': ublk_events,
        'lodging_unlisted_name': _rate(unl_runs, n_ok),
        'lodging_unlisted_events': unl_events,
        'lodging_unlisted_in_spots_false': _rate(unl_false_runs, n_ok),
        'lodging_unlisted_in_spots_false_events': unl_false_events,
        'empty_quote': _rate(sum(1 for g in guards if g.get('empty_quote')), n_ok),
        'card_fallback': _rate(sum(1 for g in guards if g.get('card_fallback')), n_ok),
        'has_lodging_heading': _rate(sum(1 for g in guards if g.get('has_lodging_heading')), n_ok),
        'card_count_mean': _mean([g.get('card_count') for g in guards]),
        'max_tokens': _rate(sum(1 for r in ok if r.get('finish_reason') == 'MAX_TOKENS'), n_ok),
        # 07_model_compare.sql と同じく合計同士の比（SUM(thought)/SUM(output)）。MAX_TOKENS で本文が極端に短い生成に引きずられない
        'thought_output_ratio': (round(sum(u.get('thoughts_token_count') or 0 for u in usage)
                                       / sum(u.get('candidates_token_count') or 0 for u in usage), 2)
                                 if sum(u.get('candidates_token_count') or 0 for u in usage) else None),
        'finish_reasons': ','.join(sorted({str(r.get('finish_reason')) for r in ok})),
        'model_version': ','.join(sorted({str(r.get('model_version')) for r in ok})),
    }


ROWS = [
    ('生成数（成功/全体）', lambda s: f"{s['ok']}/{s['runs']}"),
    ('elapsed_sec 平均 / 中央値', lambda s: f"{s['elapsed_sec_mean']} / {s['elapsed_sec_median']}"),
    ('gen_query_ms 平均 / 中央値', lambda s: f"{s['gen_query_ms_mean']} / {s['gen_query_ms_median']}"),
    ('bq_job_ms 平均', lambda s: s['bq_job_ms_mean']),
    ('prompt tokens 平均', lambda s: s['prompt_tokens_mean']),
    ('output tokens 平均 / 中央値', lambda s: f"{s['output_tokens_mean']} / {s['output_tokens_median']}"),
    ('thought tokens 平均', lambda s: s['thought_tokens_mean']),
    ('本文文字数 平均', lambda s: s['body_chars_mean']),
    ('fabricated_quote_removed（生成比）', lambda s: f"{s['fabricated_quote_removed']} / {s['fabricated_quote_events']}件"),
    ('unlisted_block_removed（生成比）', lambda s: f"{s['unlisted_block_removed']} / {s['unlisted_block_events']}件"),
    ('lodging_unlisted_name（生成比・削除後）', lambda s: f"{s['lodging_unlisted_name']} / {s['lodging_unlisted_events']}件"),
    ('  うち in_spots=false', lambda s: f"{s['lodging_unlisted_in_spots_false']} / {s['lodging_unlisted_in_spots_false_events']}件"),
    ('empty_quote（生成比）', lambda s: s['empty_quote']),
    ('card_fallback（生成比）', lambda s: s['card_fallback']),
    ('「## 宿泊施設の提案」見出しあり', lambda s: s['has_lodging_heading']),
    ('カード枚数 平均', lambda s: s['card_count_mean']),
    ('finish_reason=MAX_TOKENS（生成比）', lambda s: s['max_tokens']),
    ('thought/output トークン比（合計比）', lambda s: s['thought_output_ratio']),
    ('finish_reason の種類', lambda s: s['finish_reasons']),
    ('model_version', lambda s: s['model_version']),
]


def print_markdown(groups):
    keys = list(groups.keys())
    sums = {k: summarize(groups[k]) for k in keys}
    print('| 指標 | ' + ' | '.join(keys) + ' |')
    print('|---|' + '---|' * len(keys))
    for name, fn in ROWS:
        print(f'| {name} | ' + ' | '.join(str(fn(sums[k])) for k in keys) + ' |')
    return sums


def print_per_label(groups):
    keys = list(groups.keys())
    labels = sorted({r['label'] for runs in groups.values() for r in runs})
    print('\n### 要望別（elapsed_sec / output tokens / thought tokens / 創作引用削除 / リスト外削除 / リスト外残(in_spots=false)。* = MAX_TOKENS）')
    print('| 要望 | ' + ' | '.join(keys) + ' |')
    print('|---|' + '---|' * len(keys))
    for label in labels:
        cells = []
        for k in keys:
            rs = [r for r in groups[k] if r['label'] == label]
            if not rs:
                cells.append('-')
                continue
            parts = []
            for r in rs:
                u = r.get('usage') or {}
                g = r.get('guards') or {}
                if r.get('error') or r.get('generation_failed'):
                    parts.append('ERR')
                    continue
                parts.append(f"{r.get('elapsed_sec')}s/{u.get('candidates_token_count')}/{u.get('thoughts_token_count')}"
                             f"/{len(r.get('fabricated_quote_removed') or [])}"
                             f"/{len(r.get('unlisted_block_removed') or [])}"
                             f"/{len(g.get('lodging_unlisted_name') or [])}({g.get('lodging_unlisted_name_in_spots_false', 0)})"
                             + ('*' if r.get('finish_reason') == 'MAX_TOKENS' else ''))
            cells.append('<br>'.join(parts))
        print(f'| {label} | ' + ' | '.join(cells) + ' |')


def write_csv(groups, path):
    fields = ['group', 'label', 'run_file', 'model_name', 'thinking_level', 'elapsed_sec', 'generation_query_ms',
              'bq_job_ms', 'prompt_tokens', 'output_tokens', 'thought_tokens', 'total_tokens', 'body_chars',
              'fabricated_quote_removed', 'unlisted_block_removed', 'lodging_unlisted_name', 'lodging_unlisted_in_spots_false',
              'empty_quote', 'card_fallback', 'card_count', 'finish_reason', 'model_version', 'error']
    with open(path, 'w', encoding='utf-8-sig', newline='') as f:
        w = csv.DictWriter(f, fieldnames=fields)
        w.writeheader()
        for group, runs in groups.items():
            for i, r in enumerate(runs):
                u = r.get('usage') or {}
                g = r.get('guards') or {}
                w.writerow({
                    'group': group, 'label': r.get('label'), 'run_file': i,
                    'model_name': r.get('model_name'), 'thinking_level': r.get('thinking_level'),
                    'elapsed_sec': r.get('elapsed_sec'), 'generation_query_ms': r.get('generation_query_ms'),
                    'bq_job_ms': r.get('bq_job_ms'),
                    'prompt_tokens': u.get('prompt_token_count'), 'output_tokens': u.get('candidates_token_count'),
                    'thought_tokens': u.get('thoughts_token_count'), 'total_tokens': u.get('total_token_count'),
                    'body_chars': r.get('body_chars'),
                    'fabricated_quote_removed': len(r.get('fabricated_quote_removed') or []),
                    'unlisted_block_removed': len(r.get('unlisted_block_removed') or []),
                    'lodging_unlisted_name': len(g.get('lodging_unlisted_name') or []),
                    'lodging_unlisted_in_spots_false': g.get('lodging_unlisted_name_in_spots_false'),
                    'empty_quote': g.get('empty_quote'), 'card_fallback': g.get('card_fallback'),
                    'card_count': g.get('card_count'), 'finish_reason': r.get('finish_reason'),
                    'model_version': r.get('model_version'), 'error': r.get('error'),
                })


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compare_out'))
    ap.add_argument('--csv', default='', help='生成ごとの明細を CSV に書き出す')
    ap.add_argument('--per-label', action='store_true', help='要望別の内訳も表示する')
    args = ap.parse_args()

    groups = load_runs(args.out)
    if not groups:
        print(f'出力が見つかりません: {args.out}（先に tools/compare_models.py を実行）')
        return
    print_markdown(groups)
    if args.per_label:
        print_per_label(groups)
    if args.csv:
        write_csv(groups, args.csv)
        print(f'\nCSV -> {args.csv}')


if __name__ == '__main__':
    main()
