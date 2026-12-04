# -*- coding: utf-8 -*-
"""
モデル比較ハーネス（検証専用・デプロイ対象外）

同一の要望セット（tools/compare_requests.json）を複数のリモートモデル
（例: gemini_model_3_flash = gemini-3-flash-preview / gemini_model_3_8_flash = gemini-3.8-flash）
で実生成し、1 生成ごとに次を JSON に保存する:

  - 生成時間: elapsed_sec（generate_personalized_recommendations 全体）
              generation_query_ms（ML.GENERATE_TEXT を含む生成クエリ単体）
              bq_job_ms（BigQuery ジョブの started→ended）
  - トークン数: usage_metadata（BigQuery 出力は snake_case）の prompt_token_count /
                candidates_token_count（=本文出力）/ thoughts_token_count（=思考）/ total_token_count
  - model_version / finish_reason（MAX_TOKENS = 思考トークンが出力上限を消費して打ち切り）
  - 品質ガード: fabricated_quote_removed（registered_user_recommender が削除した創作引用）、
                unlisted_block_removed（同・宿泊提案節から削除したリスト外施設ブロック。名称|in_spots）、
                lodging_unlisted_name（in_spots 内訳つき）、empty_quote、card_fallback、
                カード枚数 —— いずれも eval_main.py と同じ関数・同じ判定で算出
  - prompt / reference / 本文

仕組みは verify_lodging_fixes.py と同一（BigQuery クエリを横取りして prompt 出力を注入）。
モデルの切替は環境変数 BIGQUERY_GEMINI_MODEL / GEMINI_THINKING_LEVEL を
呼び出し直前に設定して行う（registered_user_recommender は呼び出し時に環境変数を読む）。
本番モデル・本番データセットには一切書き込まない（SELECT のみ。評価用テーブルにも保存しない）。

実行（src ディレクトリから）:
  python tools/compare_models.py
  python tools/compare_models.py --models gemini_model_3_flash,gemini_model_3_8_flash --thinking LOW --runs 2
  python tools/compare_models.py --thinking MEDIUM          # LOW と別ディレクトリに出力される
  python tools/compare_models.py --only a_openair,b_budget --models gemini_model_3_8_flash --thinking MEDIUM
  # スポット検索の加点（keyword_match）の条件比較（環境変数 FIXED_SPOT_BOOST / KEYWORD_MATCH_SCALE）。
  # どちらかを指定すると出力ディレクトリ名に __boost<値>__scale<値> が付き、未指定側は既定値になる
  python tools/compare_models.py --models gemini_model_3_8_flash --boost 3.0 --scale 1.0 --out tools/compare_out_km   # A: 現行
  python tools/compare_models.py --models gemini_model_3_8_flash --boost 0 --out tools/compare_out_km                # B
  python tools/compare_models.py --models gemini_model_3_8_flash --boost 0 --scale 0.2 --out tools/compare_out_km    # C

出力: tools/compare_out/<model>__<thinking>[__boost<B>__scale<S>]/<label>_<run>.json（既存ならスキップ）
  加点比較用に次も保存する:
  - keyword_match_config: 生成時の設定
  - spot_refs: 参考情報に入ったスポット各件の 名前・keyword_match・距離・rank・当たった条件（SQL 実値 + Python 再現）
  - spot_candidates: ranked_data でスポット上位 25 件（rank_within_type / rank / 名前 / keyword_match / 距離）。
    final_recommendations のスポット側 LIMIT 20 に ORDER BY が無いため、残った 20 件が rank 順の上位 20 件か
    （final20_is_top20_by_rank）を確認する用途
集計: python tools/compare_models_summary.py
注意: BigQuery で実際に生成するため課金が発生する（1 生成あたり $0.05 程度の目安。
      要望 10 件 × 2 モデル × 1 回 = 20 生成で $1 前後）
"""

import argparse
import json
import os
import sys
import time
import traceback

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC_DIR)

import registered_user_recommender as rur  # noqa: E402
from google.cloud import bigquery as real_bq  # noqa: E402
from hotel_card_matching import (  # noqa: E402
    EMPTY_QUOTE_RE, find_unlisted_section_names, match_hotels, name_in_spot_names,
)

_captured = {}

_MARKER = 'reference_info AS reference'
_REPLACEMENT = 'reference_info AS reference,\n                prompt AS prompt'
# 診断列: ranked_data のスポット上位 25 件（top_recommendations の spot 側）を JSON で追加する。
# 最終 SELECT の末尾列 closed_ids_excluded の後ろに付ける（CTE は最終 SELECT のスカラーサブクエリから参照できる）
_CAND_MARKER = 'AS closed_ids_excluded\n'
_CAND_REPLACEMENT = ('AS closed_ids_excluded,\n'
                     '            (SELECT TO_JSON_STRING(ARRAY_AGG(STRUCT(rank_within_type, rank, spot_name, '
                     'keyword_match, cosine_similarity) ORDER BY rank_within_type))\n'
                     "             FROM top_recommendations WHERE data_type = 'spot') AS spot_candidates\n")


class _FakeJob:
    def __init__(self, rows):
        self._rows = rows

    def result(self):
        return self._rows


class InterceptClient(real_bq.Client):
    """ML.GENERATE_TEXT クエリに prompt 出力を注入し、生の行とジョブ統計をキャプチャする"""

    def query(self, query, job_config=None, **kw):
        if 'ML.GENERATE_TEXT' in query:
            assert query.count(_MARKER) == 1, 'クエリ構造が想定と異なります'
            query = query.replace(_MARKER, _REPLACEMENT)
            assert query.count(_CAND_MARKER) == 1, 'クエリ構造が想定と異なります（closed_ids_excluded）'
            query = query.replace(_CAND_MARKER, _CAND_REPLACEMENT)
            job = super().query(query, job_config=job_config, **kw)
            rows = list(job.result())
            _captured['rows'] = rows
            try:
                _captured['bq_job_ms'] = int((job.ended - job.started).total_seconds() * 1000)
                _captured['job_id'] = job.job_id
                _captured['slot_millis'] = job.slot_millis
            except Exception:
                pass
            # 実際に送られたモデル名をクエリ文字列から確認する
            for line in query.splitlines():
                if 'MODEL `' in line:
                    _captured['model_in_query'] = line.strip()
                    break
            return _FakeJob(rows)
        return super().query(query, job_config=job_config, **kw)


rur.bigquery.Client = InterceptClient


def load_hotels():
    with open(os.path.join(SRC_DIR, 'hotels.json'), encoding='utf-8') as f:
        return json.load(f)


def compute_guards(text, hotels, grounding_spot_names):
    """eval_main.py show_recommendation_page と同じ判定でガード発動を算出する"""
    matched, section_fallback = match_hotels(text, hotels)
    unlisted = []
    for name in find_unlisted_section_names(text, hotels):
        unlisted.append({'name': name, 'in_spots': bool(name_in_spot_names(name, grounding_spot_names))})
    return {
        'card_count': len(matched),
        'card_names': [h['name'] for h in matched],
        'card_fallback': bool(section_fallback),
        'lodging_unlisted_name': unlisted,
        'lodging_unlisted_name_in_spots_false': sum(1 for u in unlisted if not u['in_spots']),
        'empty_quote': bool(EMPTY_QUOTE_RE.search(text)),
        'has_lodging_heading': '## 宿泊施設の提案' in text,
    }


def _set_env(name, value):
    if value is None:
        os.environ.pop(name, None)
    else:
        os.environ[name] = str(value)


def run_one(profile, model, thinking, hotels, boost=None, scale=None):
    os.environ['BIGQUERY_GEMINI_MODEL'] = model
    os.environ['GEMINI_THINKING_LEVEL'] = thinking
    _set_env('FIXED_SPOT_BOOST', boost)      # None なら既定（現行）
    _set_env('KEYWORD_MATCH_SCALE', scale)
    _captured.clear()
    dump = {
        'label': profile['label'],
        'model_name': model,
        'thinking_level': thinking,
        'profile': {k: v for k, v in profile.items() if k != 'label'},
    }
    t0 = time.time()
    try:
        result = rur.generate_personalized_recommendations(dump['profile'])
    except Exception as e:
        dump['error'] = f'{type(e).__name__}: {e}'
        dump['traceback'] = traceback.format_exc()
        result = None
    dump['elapsed_sec'] = round(time.time() - t0, 1)

    rows = _captured.get('rows') or []
    if rows:
        fj = json.loads(rows[0].formatted_json)
        dump['prompt'] = fj.get('prompt', '')
        dump['reference'] = fj.get('reference', '')
        answer = fj.get('answer') or {}
        dump['usage'] = rur.extract_usage_metadata(answer)
        info = rur.extract_generation_info(answer)  # snake_case（model_version / candidates[0].finish_reason）
        dump['model_version'] = info['model_version']
        dump['finish_reason'] = info['finish_reason']
        dump['hit_max_tokens'] = info['finish_reason'] == 'MAX_TOKENS'
        try:
            dump['spot_candidates'] = json.loads(rows[0].spot_candidates or '[]')
        except Exception as e:  # 列が無い・JSON 不正
            dump['spot_candidates'] = []
            dump['spot_candidates_error'] = f'{type(e).__name__}: {e}'
    for k in ('bq_job_ms', 'job_id', 'slot_millis', 'model_in_query'):
        if k in _captured:
            dump[k] = _captured[k]

    result = result or {}
    body = result.get('text', '')
    dump['body'] = body
    dump['body_chars'] = len(body)
    dump['generation_query_ms'] = result.get('generation_query_ms')
    dump['generation_failed'] = (not body) or body in (
        'レコメンドの生成に失敗しました。', 'レコメンドの生成中にエラーが発生しました。')
    dump['fabricated_quote_removed'] = result.get('fabricated_quotes_removed', [])
    dump['unlisted_block_removed'] = result.get('unlisted_blocks_removed', [])
    # スポット検索の加点比較用
    dump['keyword_match_config'] = result.get('keyword_match_config')
    dump['spot_refs'] = result.get('spot_refs', [])
    cands = dump.get('spot_candidates') or []
    final_names = [r['name'] for r in dump['spot_refs']]
    top_names = [c['spot_name'] for c in sorted(cands, key=lambda c: c['rank_within_type'])[:len(final_names)]]
    dump['final_spot_count'] = len(final_names)
    dump['candidate_spot_count'] = len(cands)
    # LIMIT 20（ORDER BY 無し）で残った 20 件が rank 順の上位 20 件と一致するか（順序も含めて）
    dump['final20_is_top20_by_rank'] = bool(cands) and final_names == top_names
    dump['final20_not_in_top20'] = sorted(set(final_names) - set(top_names))
    dump['guards'] = compute_guards(body, hotels, result.get('grounding_spot_names', [])) if body else {}
    return dump


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--models', default='gemini_model_3_flash,gemini_model_3_8_flash',
                    help='比較するリモートモデル名（llm_dataset 内）をカンマ区切り')
    ap.add_argument('--thinking', default='LOW', help='思考レベル LOW/MEDIUM/HIGH（両モデル共通）')
    ap.add_argument('--runs', type=int, default=1, help='要望 1 件あたりの生成回数')
    ap.add_argument('--requests', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compare_requests.json'))
    ap.add_argument('--only', default='', help='実行する要望ラベルをカンマ区切りで限定')
    ap.add_argument('--out', default=os.path.join(os.path.dirname(os.path.abspath(__file__)), 'compare_out'))
    ap.add_argument('--boost', default=None, help='FIXED_SPOT_BOOST（固定加点。0 以下で 4 行を外す。未指定なら既定 3.0）')
    ap.add_argument('--scale', default=None, help='KEYWORD_MATCH_SCALE（正の加点に掛ける倍率。未指定なら既定 1.0）')
    args = ap.parse_args()

    models = [m.strip() for m in args.models.split(',') if m.strip()]
    thinking = args.thinking.strip().upper()
    with open(args.requests, encoding='utf-8') as f:
        profiles = json.load(f)
    if args.only:
        only = {x.strip() for x in args.only.split(',')}
        profiles = [p for p in profiles if p['label'] in only]
    hotels = load_hotels()

    km_suffix = ''
    if args.boost is not None or args.scale is not None:
        eff_boost = float(args.boost) if args.boost is not None else rur.DEFAULT_FIXED_SPOT_BOOST
        eff_scale = float(args.scale) if args.scale is not None else rur.DEFAULT_KEYWORD_MATCH_SCALE
        km_suffix = f'__boost{eff_boost:g}__scale{eff_scale:g}'

    total = len(models) * len(profiles) * args.runs
    print(f'モデル {models} / 思考レベル {thinking} / 要望 {len(profiles)} 件 × {args.runs} 回 = 最大 {total} 生成'
          + (f' / 加点条件 boost={args.boost} scale={args.scale}' if km_suffix else ''))

    # モデル→要望→回の順に回す（同一モデル内で連続実行し、ウォームアップ差を揃える）
    for model in models:
        out_dir = os.path.join(args.out, f'{model}__{thinking}{km_suffix}')
        os.makedirs(out_dir, exist_ok=True)
        for profile in profiles:
            for run in range(1, args.runs + 1):
                out_path = os.path.join(out_dir, f'{profile["label"]}_{run}.json')
                if os.path.exists(out_path):
                    print(f'[{model}/{profile["label"]}/{run}] 既存のためスキップ')
                    continue
                print(f'[{model}/{profile["label"]}/{run}] 生成開始: {profile["travel_preferences"]!r}')
                dump = run_one(profile, model, thinking, hotels, boost=args.boost, scale=args.scale)
                with open(out_path, 'w', encoding='utf-8') as f:
                    json.dump(dump, f, ensure_ascii=False, indent=1)
                u = dump.get('usage') or {}
                print(f'[{model}/{profile["label"]}/{run}] 完了 {dump["elapsed_sec"]}s'
                      f' / 生成クエリ {dump.get("generation_query_ms")}ms'
                      f' / 出力{u.get("candidates_token_count")}tok 思考{u.get("thoughts_token_count")}tok'
                      f' / 本文{dump["body_chars"]}字'
                      f' / finish={dump.get("finish_reason")}'
                      f' / 創作引用削除{len(dump["fabricated_quote_removed"])}'
                      f' / リスト外削除{len(dump["unlisted_block_removed"])}'
                      f' / リスト外{len((dump.get("guards") or {}).get("lodging_unlisted_name", []))}'
                      f' / 固定加点対象{sum(1 for r in dump.get("spot_refs", []) if r.get("fixed_target"))}/{dump.get("final_spot_count")}'
                      f' / rank順top20={dump.get("final20_is_top20_by_rank")}'
                      + (f' / ERROR {dump["error"]}' if dump.get('error') else ''))
    print('done ->', args.out)


if __name__ == '__main__':
    main()
