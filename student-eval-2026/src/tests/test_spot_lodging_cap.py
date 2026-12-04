# -*- coding: utf-8 -*-
"""
スポット 20 枠の宿泊施設の上限（環境変数 SPOT_LODGING_CAP。registered_user_recommender.get_spot_lodging_cap_config /
apply_spot_lodging_cap_config / describe_spot_lodging、lodging_spots、tools/build_lodging_spots）のテスト

確認すること:
  1. 未設定（無効）のとき、BigQuery に送る SQL とパラメータに宿泊施設上限の痕跡が一切無いこと。
     有効時の SQL から追加行を取り除くと無効時の SQL と一字一句同じになること（追加はプレースホルダの箇所だけ）
  2. 有効のとき、宿泊施設を外す CTE が ranked_data（上位 25 件・20 件に絞る順位付け）より前にあり、
     ranked_data がその結果を元に順位を付けること。スポットの LIMIT 20 に ORDER BY rank が付くこと。
     パラメータに一覧の id と上限が入ること
  3. 不正値は無効に戻り WARNING が出ること。空文字は無効（警告なし）。一覧が読めないときも無効に戻ること
  4. ログ用の判定（describe_spot_lodging）が SQL の is_lodging をそのまま使い、名前照合との食い違いを検出すること
  5. data/lodging_spots.json が tools/build_lodging_spots.py の出力と一致し、id がスナップショットに実在し、
     宿泊施設の名前がそれ以外のスポットの名前と重ならないこと（名前照合の前提）

SQL の捕捉は BigQuery クライアントを差し替えて行う（BigQuery には接続しない）。
実行: python tests/test_spot_lodging_cap.py  （src ディレクトリから）
"""
import contextlib
import json
import logging
import os
import sys
import types

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, SRC_DIR)
sys.path.insert(0, os.path.join(SRC_DIR, 'tools'))

import registered_user_recommender as rur  # noqa: E402
import lodging_spots  # noqa: E402
import build_lodging_spots  # noqa: E402

ENV_KEYS = ('FIXED_SPOT_BOOST', 'KEYWORD_MATCH_SCALE', 'SPOT_LODGING_CAP')
PROFILE = {'email_address': 'test@example.com', 'age_group': '60代', 'gender': '男', 'companions': '夫婦2人',
           'preferred_travel_month': '未定', 'travel_preferences': '露天風呂付き客室の温泉宿で福井の食と酒を堪能したい',
           'recommended_destinations': ''}


def _with_env(env, fn):
    saved = {k: os.environ.pop(k, None) for k in ENV_KEYS}
    try:
        os.environ.update(env)
        return fn()
    finally:
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        for k, v in saved.items():
            if v is not None:
                os.environ[k] = v


class _CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append((record.levelno, record.getMessage()))


@contextlib.contextmanager
def _capture_logs(level=logging.WARNING):
    log = logging.getLogger('registered_user_recommender')
    handler = _CaptureHandler()
    saved_level, saved_propagate = log.level, log.propagate
    log.setLevel(level)
    log.propagate = False
    log.addHandler(handler)
    try:
        yield handler
    finally:
        log.removeHandler(handler)
        log.setLevel(saved_level)
        log.propagate = saved_propagate


class _Stop(Exception):
    pass


def _capture(env):
    """環境変数 env のもとで BigQuery に送る SQL とクエリパラメータ（name -> 値）を捕捉する（実行はしない）"""
    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def query(self, query, job_config=None, **kw):
            captured['query'] = query
            captured['params'] = {p.name: (p.values if hasattr(p, 'values') else p.value)
                                  for p in job_config.query_parameters}
            raise _Stop()

    saved_client, saved_st, saved_last = rur.bigquery.Client, rur.st, rur._last_gemini_call
    rur.bigquery.Client = FakeClient
    rur.st = types.SimpleNamespace(error=lambda *a, **k: None)
    rur._last_gemini_call = 0
    try:
        with _capture_logs(logging.ERROR):
            _with_env(env, lambda: rur.generate_personalized_recommendations(dict(PROFILE)))
    finally:
        rur.bigquery.Client, rur.st, rur._last_gemini_call = saved_client, saved_st, saved_last
    assert 'query' in captured, 'SQL を捕捉できなかった'
    return captured['query'], captured['params']


def test_disabled_by_default_leaves_no_trace():
    cfg = _with_env({}, rur.get_spot_lodging_cap_config)
    assert cfg == {'enabled': False, 'cap': None, 'lodging_ids': [], 'lodging_names': set()}
    query, params = _capture({})
    for word in ('lodging', 'LODGING', '__RANK_SOURCE__', 'capped_data', 'uncapped_rank'):
        assert word not in query, word
    assert 'lodging_spot_ids' not in params and 'spot_lodging_cap' not in params
    # 現行の構造がそのまま残っていること
    assert '            FROM combined_data\n        ),\n        top_recommendations AS (' in query
    assert "                WHERE data_type = 'spot'\n                LIMIT 20\n" in query
    assert '                        keyword_match,\n                        rank\n                    )),' in query
    assert query.count('SELECT * FROM embedded_survey\n        ),\n        ranked_data AS (') == 1
    # 空文字は未設定と同じ
    assert _capture({'SPOT_LODGING_CAP': ''})[0] == query
    # 実ソースにプレースホルダが各 1 回あること（置き換えが本物のテンプレートに掛かる）
    source = open(os.path.join(SRC_DIR, 'registered_user_recommender.py'), encoding='utf-8').read()
    for ph in rur._LODGING_LINE_PLACEHOLDERS.values():
        assert source.count(ph) == 1, ph
    assert source.count('FROM ' + rur._RANK_SOURCE_PLACEHOLDER + '\n') == 1


def test_enabled_sql_differs_only_by_added_lines():
    default_query, default_params = _capture({})
    query, params = _capture({'SPOT_LODGING_CAP': '5'})
    # 追加行を取り除き、順位付けの入力を戻すと、無効時の SQL と一字一句同じ
    stripped = query
    for key, text in rur._LODGING_ENABLED_LINES.items():
        assert stripped.count(text) == 1, key
        stripped = stripped.replace(text, '')
    assert stripped.count('            FROM capped_data\n') == 1
    stripped = stripped.replace('            FROM capped_data\n', '            FROM combined_data\n')
    assert stripped == default_query
    # パラメータは 2 つ増えるだけで、既存の値は変わらない
    assert set(params) - set(default_params) == {'lodging_spot_ids', 'spot_lodging_cap'}
    # （hotels_data は呼び出しごとに並びがシャッフルされるので比較から除く）
    same = [k for k in default_params if k != 'hotels_data']
    assert {k: params[k] for k in same} == {k: default_params[k] for k in same}
    assert params['spot_lodging_cap'] == 5
    assert params['lodging_spot_ids'] == lodging_spots.lodging_spot_ids() and len(params['lodging_spot_ids']) > 50
    # 加点の設定とは独立（距離順は KEYWORD_MATCH_SCALE=0 を併用する）
    q2, p2 = _capture({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0', 'SPOT_LODGING_CAP': '3'})
    assert 'ELSE 0.0\n' in q2 and p2['spot_lodging_cap'] == 3 and '            FROM capped_data\n' in q2


def test_cap_is_applied_before_top25_and_top20():
    query, _ = _capture({'SPOT_LODGING_CAP': '5'})
    i_combined = query.index('        combined_data AS (')
    i_lodging_ranked = query.index('        lodging_ranked AS (')
    i_capped = query.index('        capped_data AS (')
    i_ranked = query.index('        ranked_data AS (')
    i_top = query.index('        top_recommendations AS (')
    i_final = query.index('        final_recommendations AS (')
    assert i_combined < i_lodging_ranked < i_capped < i_ranked < i_top < i_final
    # 宿泊施設の上限+1 件目以降を外すのは capped_data（順位付けより前）
    capped = query[i_capped:i_ranked]
    assert "WHERE NOT (data_type = 'spot' AND is_lodging AND lodging_rank > @spot_lodging_cap)" in capped
    assert 'EXCEPT (uncapped_rank, lodging_rank)' in capped
    # 上位 25 件に絞る順位（rank_within_type）は、外した後の capped_data に対して付け直す
    ranked = query[i_ranked:i_top]
    assert 'as rank_within_type' in ranked and 'FROM capped_data\n' in ranked and 'combined_data' not in ranked
    assert "WHERE data_type = 'spot' AND rank_within_type <= 25" in query[i_top:i_final]
    # 20 件に絞るときは rank 順（上限を掛けた後の上位 20 件）
    assert "                WHERE data_type = 'spot'\n                ORDER BY rank\n                LIMIT 20\n" in query[i_final:]
    # 宿泊施設かどうかは id と一覧の照合（観光客の声は常に FALSE）で、参考情報の JSON と件数の列に出る
    assert ', spot.id IN UNNEST(@lodging_spot_ids) as is_lodging\n' in query
    assert ', FALSE as is_lodging\n' in query
    assert '                        rank\n                        , is_lodging\n                    )),' in query
    assert 'AS lodging_capped_out\n' in query and 'uncapped_rank <= 20' in query
    assert rur.SPOT_REFERENCE_LIMIT == 20
    # 並び順の式は既存の ranked_data と同じ
    order = 'ORDER BY (keyword_match + (1 - cosine_similarity)) DESC'
    assert query[i_lodging_ranked:i_capped].count(order) == 2 and ranked.count(order) == 2


def test_invalid_values_disable_with_warning():
    for value in ('abc', '-1', '5.5', '1e2', '5 KEYWORD_MATCH_SCALE=0', '1000'):
        with _capture_logs() as h:
            cfg = _with_env({'SPOT_LODGING_CAP': value}, rur.get_spot_lodging_cap_config)
        assert not cfg['enabled'] and cfg['cap'] is None, value
        assert len(h.messages) == 1 and h.messages[0][0] == logging.WARNING and 'SPOT_LODGING_CAP' in h.messages[0][1]
    # 不正値のとき SQL は無効時と同一
    assert _capture({'SPOT_LODGING_CAP': 'abc'})[0] == _capture({})[0]
    # 未設定・空文字は警告なしで無効
    for env in ({}, {'SPOT_LODGING_CAP': ''}, {'SPOT_LODGING_CAP': '  '}):
        with _capture_logs() as h:
            assert not _with_env(env, rur.get_spot_lodging_cap_config)['enabled']
        assert not h.messages
    # 有効な値（0 は「宿泊施設を入れない」）
    for value, cap in (('0', 0), ('5', 5), (' 7 ', 7), ('05', 5), ('20', 20)):
        with _capture_logs() as h:
            cfg = _with_env({'SPOT_LODGING_CAP': value}, rur.get_spot_lodging_cap_config)
        assert cfg['enabled'] and cfg['cap'] == cap and not h.messages, value
        assert cfg['lodging_ids'] == lodging_spots.lodging_spot_ids()
        assert cfg['lodging_names'] == lodging_spots.lodging_spot_names()


def test_missing_lodging_list_disables_cap():
    saved = lodging_spots.lodging_spot_ids

    def broken():
        raise FileNotFoundError('lodging_spots.json')

    lodging_spots.lodging_spot_ids = broken
    try:
        with _capture_logs() as h:
            cfg = _with_env({'SPOT_LODGING_CAP': '5'}, rur.get_spot_lodging_cap_config)
        assert not cfg['enabled']
        assert len(h.messages) == 1 and h.messages[0][0] == logging.ERROR and 'lodging_spots.json' in h.messages[0][1]
        assert _capture({'SPOT_LODGING_CAP': '5'})[0] == _capture({})[0]
    finally:
        lodging_spots.lodging_spot_ids = saved
    # ローダー自体は、ファイルが無い・spots が空・id が不正なら例外
    import tempfile
    for content in ('{"spots": []}', '[]', '{"spots": [{"id": "x", "name": "a"}]}',
                    '{"spots": [{"id": "detail_1", "name": "a"}, {"id": "detail_1", "name": "b"}]}'):
        with tempfile.NamedTemporaryFile('w', suffix='.json', delete=False, encoding='utf-8') as f:
            f.write(content)
        try:
            lodging_spots.load_lodging_spots(f.name)
            raise AssertionError(f'例外にならなかった: {content}')
        except ValueError:
            pass
        finally:
            os.unlink(f.name)


def test_describe_spot_lodging():
    cfg = _with_env({'SPOT_LODGING_CAP': '5'}, rur.get_spot_lodging_cap_config)
    lodging_name = sorted(cfg['lodging_names'])[0]
    rec = rur.describe_spot_lodging({'spot_name': lodging_name, 'is_lodging': True}, cfg)
    assert rec == {'is_lodging': True, 'lodging_mismatch': False}
    rec = rur.describe_spot_lodging({'spot_name': '大本山永平寺', 'is_lodging': False}, cfg)
    assert rec == {'is_lodging': False, 'lodging_mismatch': False}
    # SQL の値（id の照合）と名前の照合が食い違えば検出する（一覧とデータのずれ）
    assert rur.describe_spot_lodging({'spot_name': lodging_name, 'is_lodging': False}, cfg)['lodging_mismatch']
    assert rur.describe_spot_lodging({'spot_name': '大本山永平寺', 'is_lodging': True}, cfg)['lodging_mismatch']
    # SQL の値が無い（STRUCT に is_lodging が入っていない）のも不一致として扱う
    rec = rur.describe_spot_lodging({'spot_name': lodging_name}, cfg)
    assert rec['is_lodging'] is None and rec['lodging_mismatch']


def test_lodging_list_file_matches_generator():
    data = json.load(open(lodging_spots.LODGING_SPOTS_PATH, encoding='utf-8'))
    # 生成ツールの出力と一致（スナップショットか規則を変えたら tools/build_lodging_spots.py を再実行する）
    assert data == build_lodging_spots.build()
    spots = lodging_spots.load_lodging_spots()
    assert data['count'] == len(spots) == len(lodging_spots.lodging_spot_ids()) == 95
    rows = json.load(open(build_lodging_spots.SNAPSHOT_PATH, encoding='utf-8'))
    by_id = {r['id']: r for r in rows}
    ids = set(lodging_spots.lodging_spot_ids())
    assert ids <= set(by_id)
    assert all(by_id[s['id']]['name'] == s['name'] and s['reasons'] for s in spots)
    # 名前照合の前提: 宿泊施設の名前は、宿泊施設でないスポットの名前と重ならない
    names = lodging_spots.lodging_spot_names()
    assert len(names) == len(ids)
    assert not [r['name'] for r in rows if r['id'] not in ids and r['name'] in names]
    # 判定の例（機械的な規則の回帰確認）
    by_name = {r['name']: r['id'] for r in rows}
    for name in ('亀の井ホテル　福井', '光風湯圃　べにや', '民宿　陣屋', '永平寺親禅の宿　柏樹關'):
        assert by_name[name] in ids, name
    for name in ('あわら温泉街', 'あわら温泉「芦湯」', '温泉たまごづくり体験', '今庄宿', '熊川宿(鯖街道)',
                 '莨屋旅館跡（たばこやりょかんあと）', '勝山天然温泉　水芭蕉', '大本山永平寺'):
        assert by_name[name] not in ids, name
    # 迷うものの記録が残っていること
    assert sum(1 for s in spots if s.get('uncertain')) == 7 and len(data['not_lodging_but_uncertain']) == 26


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print(f'{name}: OK')
    print('all passed')
