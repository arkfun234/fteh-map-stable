# -*- coding: utf-8 -*-
"""
スポット検索の加点（keyword_match）の環境変数化（registered_user_recommender.get_keyword_match_config /
apply_keyword_match_config / classify_spot_rule / describe_spot_reference）のテスト

確認すること:
  1. 環境変数未設定時は現行と同一: 設定値が 3.0 / 1.0 で、BigQuery に送る SQL の keyword_match の CASE ブロックが
     環境変数化前のリテラル（ORIGINAL_CASE_BLOCK。2026-11 時点の student-eval-2026 から一字一句コピー）と完全一致し、
     プレースホルダが残らないこと
  2. FIXED_SPOT_BOOST=0（および負値）で固定加点 4 行（コメント行含む）が SQL から消え、後続の条件はそのまま残ること
  3. KEYWORD_MATCH_SCALE が正の加点（固定加点・1.5・1.2・0.5）に掛かり、-5.0 には掛からないこと。
     浮動小数誤差（1.5*0.2）が SQL リテラルに出ないこと
  4. 不正値（非数・NaN/inf・倍率の負値）は既定値に戻り WARNING が出ること。空文字は既定値（警告なし）
  5. Python 側の条件再現（classify_spot_rule）が SQL の CASE と同じ順序で判定し、SQL の keyword_match 実値との照合
     （describe_spot_reference）で不一致を検出できること
  6. KEYWORD_MATCH_SCALE=0 は有効な値で、正の加点がすべて 0.0 になり（並び順は距離だけ）、-5.0・CASE の条件・
     WHERE の除外条件は変わらないこと。CASE ブロック以外の SQL は既定と一字一句同じであること

SQL の捕捉は BigQuery クライアントを差し替えて行う（BigQuery には接続しない）。
実行: python tests/test_keyword_match_scale.py  （src ディレクトリから）
"""
import contextlib
import io
import logging
import os
import sys
import types

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import registered_user_recommender as rur  # noqa: E402

SRC_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ENV_KEYS = ('FIXED_SPOT_BOOST', 'KEYWORD_MATCH_SCALE')

# 環境変数化前（student-eval-2026 の 744c36f4 時点）の embedded_spot.keyword_match の CASE ブロック。
# 既定値で組み立てた SQL にこのブロックがそのまま含まれなければならない
ORIGINAL_CASE_BLOCK = """                CASE
                    -- プロモーション系コンテンツは大幅に減点
                    WHEN spot.name LIKE '%おもてなし特集%' OR 
                         spot.name LIKE '%ボランティアガイド%' OR
                         spot.name LIKE '%保存会%' OR
                         spot.name LIKE '%おせっ会%' OR
                         spot.name LIKE '%盛り上げ隊%' THEN -5.0
                    -- 主要観光地は優先
                    WHEN spot.name LIKE '%恐竜博物館%' THEN 3.0
                    WHEN spot.name LIKE '%東尋坊%' THEN 3.0
                    WHEN spot.name LIKE '%永平寺%' THEN 3.0
                    WHEN spot.name LIKE '%水族館%' THEN 3.0
                    -- 食事関連の希望がある場合
                    WHEN @travel_preferences LIKE '%食%' AND (
                        LOWER(spot.name) LIKE '%食%' OR 
                        LOWER(spot.name) LIKE '%料理%' OR 
                        LOWER(spot.name) LIKE '%グルメ%' OR
                        LOWER(spot.name) LIKE '%そば%' OR
                        LOWER(spot.description) LIKE '%美味%' OR
                        LOWER(spot.description) LIKE '%名物%'
                    ) THEN 1.5
                    -- 温泉・宿泊関連
                    WHEN @companions LIKE '%夫婦%' AND (
                        spot.name LIKE '%温泉%' OR 
                        spot.area LIKE '%あわら%' OR
                        spot.description LIKE '%宿%'
                    ) THEN 1.2
                    -- その他の観光スポット
                    ELSE 0.5
                END as keyword_match
"""
FIXED_ROWS = """                    -- 主要観光地は優先
                    WHEN spot.name LIKE '%恐竜博物館%' THEN 3.0
                    WHEN spot.name LIKE '%東尋坊%' THEN 3.0
                    WHEN spot.name LIKE '%永平寺%' THEN 3.0
                    WHEN spot.name LIKE '%水族館%' THEN 3.0
"""
assert FIXED_ROWS in ORIGINAL_CASE_BLOCK
# 現行 SQL には行末スペース（'OR ' の 4 行）がある。エディタの行末空白削除で消えると一致しなくなるので検出する
assert ORIGINAL_CASE_BLOCK.count(' OR ' + chr(10)) == 4, 'ORIGINAL_CASE_BLOCK の行末スペースが失われています'

PROFILE = {'email_address': 'test@example.com', 'age_group': '40代', 'gender': '女', 'companions': '夫婦2人',
           'preferred_travel_month': '10月', 'travel_preferences': '露天風呂付き客室に泊まりたい',
           'recommended_destinations': ''}


@contextlib.contextmanager
def _quiet(level=logging.ERROR):
    """コード側（registered_user_recommender）のログを一時的に抑止する（不正値テストの WARNING、注入件数の INFO）"""
    log = logging.getLogger('registered_user_recommender')
    saved = log.level
    log.setLevel(level)
    try:
        yield
    finally:
        log.setLevel(saved)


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
def _capture_warnings():
    log = logging.getLogger('registered_user_recommender')
    handler = _CaptureHandler()
    saved_level, saved_propagate = log.level, log.propagate
    log.setLevel(logging.WARNING)
    log.propagate = False  # 不正値テストで期待どおり出る WARNING を画面に出さない（捕捉のみ）
    log.addHandler(handler)
    try:
        yield handler
    finally:
        log.removeHandler(handler)
        log.setLevel(saved_level)
        log.propagate = saved_propagate


class _Stop(Exception):
    pass


def _capture_sql(env):
    """環境変数 env のもとで generate_personalized_recommendations が BigQuery に送る SQL を捕捉する（実行はしない）"""
    captured = {}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        def query(self, query, job_config=None, **kw):
            captured['query'] = query
            raise _Stop()

    saved_client, saved_st, saved_last = rur.bigquery.Client, rur.st, rur._last_gemini_call
    rur.bigquery.Client = FakeClient
    rur.st = types.SimpleNamespace(error=lambda *a, **k: None)  # 例外時の st.error を無害化
    rur._last_gemini_call = 0  # 連続呼び出しの 2 秒待ちを省く
    try:
        with _quiet():
            _with_env(env, lambda: rur.generate_personalized_recommendations(dict(PROFILE)))
    finally:
        rur.bigquery.Client, rur.st, rur._last_gemini_call = saved_client, saved_st, saved_last
    assert 'query' in captured, 'SQL を捕捉できなかった'
    return captured['query']


def _case_block(query):
    """捕捉した SQL から embedded_spot の keyword_match CASE ブロックを切り出す"""
    start = query.index('                CASE\n                    -- プロモーション系コンテンツは大幅に減点')
    end = query.index('                END as keyword_match\n', start) + len('                END as keyword_match\n')
    return query[start:end]


def test_default_config_matches_production():
    assert rur.DEFAULT_FIXED_SPOT_BOOST == 3.0 and rur.DEFAULT_KEYWORD_MATCH_SCALE == 1.0
    cfg = _with_env({}, rur.get_keyword_match_config)
    assert cfg['fixed_spot_boost'] == 3.0 and cfg['keyword_match_scale'] == 1.0 and cfg['fixed_rows_enabled']
    assert cfg['scores'] == {'food': 1.5, 'couple_onsen': 1.2, 'other': 0.5, 'fixed': 3.0, 'promo': -5.0}
    assert [rur._sql_float(cfg['scores'][k]) for k in ('fixed', 'food', 'couple_onsen', 'other')] == \
        ['3.0', '1.5', '1.2', '0.5']
    assert rur.build_fixed_spot_boost_rows(cfg) == FIXED_ROWS


def test_default_sql_identical_to_original():
    # 実ソースにプレースホルダが各 1 回あること（apply_keyword_match_config が本物のテンプレートに掛かる）
    source = io.open(os.path.join(SRC_DIR, 'registered_user_recommender.py'), encoding='utf-8').read()
    assert source.count('                    __FIXED_SPOT_BOOST_ROWS__\n') == 1
    for ph in ('__KM_FOOD__', '__KM_COUPLE_ONSEN__', '__KM_OTHER__'):
        assert source.count(ph) == 2, ph  # テンプレート内 1 回 + _KM_PLACEHOLDERS の定義 1 回
    query = _capture_sql({})
    assert '__KM_' not in query and '__FIXED_SPOT' not in query
    assert query.count(ORIGINAL_CASE_BLOCK) == 1
    assert _case_block(query) == ORIGINAL_CASE_BLOCK
    # 空文字は未設定と同じ
    assert _case_block(_capture_sql({'FIXED_SPOT_BOOST': '', 'KEYWORD_MATCH_SCALE': ''})) == ORIGINAL_CASE_BLOCK


def test_boost_zero_removes_fixed_rows():
    for value in ('0', '0.0', '-1'):
        query = _capture_sql({'FIXED_SPOT_BOOST': value})
        block = _case_block(query)
        assert '主要観光地は優先' not in block and "LIKE '%恐竜博物館%'" not in block, value
        assert block == ORIGINAL_CASE_BLOCK.replace(FIXED_ROWS, ''), value
        assert 'THEN -5.0' in block and ') THEN 1.5' in block and ') THEN 1.2' in block and 'ELSE 0.5' in block
    # 0 以下は不正値ではない（WARNING を出さない）
    with _capture_warnings() as h:
        cfg = _with_env({'FIXED_SPOT_BOOST': '-1'}, rur.get_keyword_match_config)
    assert not cfg['fixed_rows_enabled'] and cfg['scores']['fixed'] is None
    assert not h.messages, h.messages


def test_scale_applied_to_positive_scores_only():
    block = _case_block(_capture_sql({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0.2'}))
    expected = ORIGINAL_CASE_BLOCK.replace(FIXED_ROWS, '') \
        .replace(') THEN 1.5', ') THEN 0.3').replace(') THEN 1.2', ') THEN 0.24').replace('ELSE 0.5', 'ELSE 0.1')
    assert block == expected  # 1.5*0.2 の浮動小数誤差（0.30000000000000004）が出ないこと
    assert 'THEN -5.0' in block  # -5.0 には掛けない
    block = _case_block(_capture_sql({'FIXED_SPOT_BOOST': '2', 'KEYWORD_MATCH_SCALE': '0.5'}))
    expected = ORIGINAL_CASE_BLOCK.replace('THEN 3.0', 'THEN 1.0') \
        .replace(') THEN 1.5', ') THEN 0.75').replace(') THEN 1.2', ') THEN 0.6').replace('ELSE 0.5', 'ELSE 0.25')
    assert block == expected
    cfg = _with_env({'KEYWORD_MATCH_SCALE': '2'}, rur.get_keyword_match_config)
    assert cfg['scores'] == {'food': 3.0, 'couple_onsen': 2.4, 'other': 1.0, 'fixed': 6.0, 'promo': -5.0}


def test_invalid_values_fall_back_with_warning():
    for env in ({'FIXED_SPOT_BOOST': 'abc'}, {'FIXED_SPOT_BOOST': 'nan'}, {'FIXED_SPOT_BOOST': 'inf'},
                {'FIXED_SPOT_BOOST': '3.0 KEYWORD_MATCH_SCALE=1'}):
        with _capture_warnings() as h:
            cfg = _with_env(env, rur.get_keyword_match_config)
        assert cfg['fixed_spot_boost'] == 3.0 and cfg['fixed_rows_enabled'], env
        assert len(h.messages) == 1 and h.messages[0][0] == logging.WARNING and 'FIXED_SPOT_BOOST' in h.messages[0][1]
    for env in ({'KEYWORD_MATCH_SCALE': '-1'}, {'KEYWORD_MATCH_SCALE': '-0.001'}, {'KEYWORD_MATCH_SCALE': 'x'},
                {'KEYWORD_MATCH_SCALE': 'inf'}, {'KEYWORD_MATCH_SCALE': 'nan'},
                {'KEYWORD_MATCH_SCALE': '0 FIXED_SPOT_BOOST=0'}):
        with _capture_warnings() as h:
            cfg = _with_env(env, rur.get_keyword_match_config)
        assert cfg['keyword_match_scale'] == 1.0 and not cfg['distance_only'], env
        assert len(h.messages) == 1 and 'KEYWORD_MATCH_SCALE' in h.messages[0][1]
    # 不正値のとき SQL は既定（現行）と同一
    assert _case_block(_capture_sql({'FIXED_SPOT_BOOST': 'abc', 'KEYWORD_MATCH_SCALE': '-1'})) == ORIGINAL_CASE_BLOCK
    # 空文字・未設定は警告なし
    with _capture_warnings() as h:
        _with_env({'FIXED_SPOT_BOOST': '', 'KEYWORD_MATCH_SCALE': ''}, rur.get_keyword_match_config)
    assert not h.messages


def test_scale_zero_is_distance_only():
    zero_block = ORIGINAL_CASE_BLOCK.replace(FIXED_ROWS, '') \
        .replace(') THEN 1.5', ') THEN 0.0').replace(') THEN 1.2', ') THEN 0.0').replace('ELSE 0.5', 'ELSE 0.0')
    default_query = _capture_sql({})
    for value in ('0', '0.0', '-0', ' 0 '):
        # 0 は不正値ではない（WARNING を出さない）
        with _capture_warnings() as h:
            cfg = _with_env({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': value}, rur.get_keyword_match_config)
        assert not h.messages, (value, h.messages)
        assert cfg['keyword_match_scale'] == 0.0 and cfg['distance_only'] and not cfg['fixed_rows_enabled'], value
        assert cfg['scores'] == {'food': 0.0, 'couple_onsen': 0.0, 'other': 0.0, 'fixed': None, 'promo': -5.0}
        assert all(rur._sql_float(cfg['scores'][k]) == '0.0' for k in ('food', 'couple_onsen', 'other'))  # -0.0 を出さない
        query = _capture_sql({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': value})
        block = _case_block(query)
        # 正の加点だけが 0.0 になり、-5.0 と CASE の条件（WHEN の中身）はそのまま
        assert block == zero_block, value
        assert 'THEN -5.0' in block and '-0.0' not in block
        # CASE ブロック以外（WHERE の除外条件・並び順の式・観光客の声側の加点・プロンプト）は既定と一字一句同じ
        assert query.count(block) == 1
        assert query.replace(block, ORIGINAL_CASE_BLOCK) == default_query, value
    # 固定加点を残したまま倍率 0 でも、固定加点の行は 0.0 になる（どの条件でも加点なし）
    block = _case_block(_capture_sql({'KEYWORD_MATCH_SCALE': '0'}))
    assert block == ORIGINAL_CASE_BLOCK.replace('THEN 3.0', 'THEN 0.0') \
        .replace(') THEN 1.5', ') THEN 0.0').replace(') THEN 1.2', ') THEN 0.0').replace('ELSE 0.5', 'ELSE 0.0')
    # 既定・正の倍率では distance_only にならない
    assert not _with_env({}, rur.get_keyword_match_config)['distance_only']
    assert not _with_env({'KEYWORD_MATCH_SCALE': '0.2'}, rur.get_keyword_match_config)['distance_only']

    # ログ: matched_rule は CASE のどの条件に当たったかを示し、期待値 0.0 と SQL の実値を照合する
    cfg0 = _with_env({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0'}, rur.get_keyword_match_config)
    ref = {'data_type': 'spot', 'spot_name': '越前そば処', 'description': 'x', 'area': '丹南',
           'cosine_similarity': 0.2, 'keyword_match': 0.0, 'rank': 30}
    rec = rur.describe_spot_reference(ref, '福井の食', '夫婦2人', cfg0)
    assert rec['matched_rule'] == 'food' and rec['expected_keyword_match'] == 0.0 and not rec['mismatch']
    rec = rur.describe_spot_reference(dict(ref, spot_name='あわら温泉 芦湯'), '温泉', '夫婦2人', cfg0)
    assert rec['matched_rule'] == 'couple_onsen' and rec['expected_keyword_match'] == 0.0 and not rec['mismatch']
    rec = rur.describe_spot_reference(dict(ref, spot_name='大本山永平寺'), '寺社', '友人', cfg0)
    assert rec['matched_rule'] == 'other' and rec['fixed_target'] and not rec['mismatch']
    # SQL 側に加点が残っていれば（例: 倍率が効いていない 1.5 / 0.5）不一致として検出する
    for leaked in (1.5, 1.2, 0.5, None):
        assert rur.describe_spot_reference(dict(ref, keyword_match=leaked), '福井の食', '夫婦2人', cfg0)['mismatch'], leaked
    # プロモーション系は倍率 0 でも -5.0
    promo = dict(ref, spot_name='○○保存会', keyword_match=-5.0)
    rec = rur.describe_spot_reference(promo, '福井の食', '夫婦2人', cfg0)
    assert rec['matched_rule'] == 'promo' and rec['expected_keyword_match'] == -5.0 and not rec['mismatch']
    assert rur.describe_spot_reference(dict(promo, keyword_match=0.0), '福井の食', '夫婦2人', cfg0)['mismatch']


def test_classify_spot_rule_follows_case_order():
    cfg = _with_env({}, rur.get_keyword_match_config)
    tp = '希望旅行月: 10月\n福井の食を楽しみたい'
    f = lambda name, desc='', area='', tp_=tp, comp='夫婦2人', cfg_=cfg: rur.classify_spot_rule(name, desc, area, tp_, comp, cfg_)  # noqa: E731
    assert f('○○保存会') == 'promo'
    assert f('東尋坊おもてなし特集') == 'promo'  # プロモーション系が固定加点より先
    assert f('福井県立恐竜博物館') == 'fixed'
    assert f('大本山永平寺', desc='名物のごま豆腐') == 'fixed'  # 固定加点が食より先
    assert f('越前そば処') == 'food'
    assert f('〇〇食堂', tp_='希望旅行月: 10月\n温泉') == 'other'  # 要望に「食」が無ければ食条件は不成立
    assert f('海の駅', desc='名物の海鮮が美味しい') == 'food'
    assert f('あわら温泉 芦湯', tp_='温泉') == 'couple_onsen'
    assert f('○○公園', area='あわら', tp_='温泉') == 'couple_onsen'
    assert f('○○公園', desc='近くに宿がある', tp_='温泉') == 'couple_onsen'
    assert f('あわら温泉 芦湯', tp_='温泉', comp='友人') == 'other'  # 夫婦でなければ不成立
    assert f('○○公園', desc=None, area=None, tp_='温泉') == 'other'  # NULL 列
    # 固定加点を外すと 4 語の名前は後続の条件に落ちる
    cfg0 = _with_env({'FIXED_SPOT_BOOST': '0'}, rur.get_keyword_match_config)
    assert f('福井県立恐竜博物館', cfg_=cfg0) == 'other'
    assert f('永平寺門前そば', cfg_=cfg0) == 'food'
    assert f('あわら温泉水族館', tp_='温泉', cfg_=cfg0) == 'couple_onsen'
    assert rur.is_fixed_spot_target('越前松島水族館') and not rur.is_fixed_spot_target('芝政ワールド')


def test_describe_spot_reference_detects_mismatch():
    cfg = _with_env({}, rur.get_keyword_match_config)
    ref = {'data_type': 'spot', 'spot_name': '福井県立恐竜博物館', 'description': 'x', 'area': '勝山',
           'cosine_similarity': 0.41, 'keyword_match': 3.0, 'rank': 1}
    rec = rur.describe_spot_reference(ref, '温泉', '夫婦2人', cfg)
    assert rec['matched_rule'] == 'fixed' and rec['expected_keyword_match'] == 3.0
    assert rec['keyword_match'] == 3.0 and rec['distance'] == 0.41 and rec['rank'] == 1  # SQL の実値をそのまま使う
    assert rec['fixed_target'] and not rec['mismatch']
    # SQL の値と再現した条件の点数が違えば mismatch
    rec = rur.describe_spot_reference(dict(ref, keyword_match=0.5), '温泉', '夫婦2人', cfg)
    assert rec['mismatch']
    rec = rur.describe_spot_reference(dict(ref, keyword_match=None), '温泉', '夫婦2人', cfg)
    assert rec['mismatch']
    # 倍率を掛けた条件でも SQL 側が同じ倍率なら一致
    cfg_c = _with_env({'FIXED_SPOT_BOOST': '0', 'KEYWORD_MATCH_SCALE': '0.2'}, rur.get_keyword_match_config)
    rec = rur.describe_spot_reference(dict(ref, keyword_match=0.1), '温泉', '友人', cfg_c)
    assert rec['matched_rule'] == 'other' and not rec['mismatch'] and rec['fixed_target']
    rec = rur.describe_spot_reference(dict(ref, keyword_match=0.30000000000000004, spot_name='越前そば'), '食', '友人', cfg_c)
    assert rec['matched_rule'] == 'food' and not rec['mismatch']


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print(f'{name}: OK')
    print('all passed')
