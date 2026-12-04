# -*- coding: utf-8 -*-
"""
Gemini モデル切替設定（registered_user_recommender.get_gemini_config / build_model_params）のテスト

確認すること:
  1. 環境変数未設定時は本番と同一（gemini_model_3_8_flash / thinking LOW / 8192。2026-10-26 に既定値を 3.8 Flash へ変更）で、
     model_params の JSON 文字列が従来のリテラルと完全一致すること
  2. BIGQUERY_GEMINI_MODEL / GEMINI_THINKING_LEVEL / GEMINI_MAX_OUTPUT_TOKENS で切り替わること
  3. 不正値（SQL 識別子として危険な文字列・未知の思考レベル・非数値）は既定値に戻ること
  4. model_params に Gemini 3 系で非対応の candidate_count / top_p / top_k / thinking_budget を含まないこと
  5. usage_metadata（snake_case）/ model_version / finish_reason の抽出が欠損に耐え、camelCase にも対応すること
  6. 再現テスト: BIGQUERY_GEMINI_MODEL=gemini_model_3_8_flash のとき、BigQuery に送る SQL の MODEL 句が
     `fukui-tourism.llm_dataset.gemini_model_3_8_flash` になること（数字入りの名前が弾かれないこと）
  7. PowerShell のカンマ分割で混入した値（'gemini_model_3_8_flash GEMINI_THINKING_LEVEL=LOW'）は
     既定値に戻り、警告にヒントが出ること（2026-10-14 テスト環境リビジョン 00015 で発生）

実行: python -m pytest tests/test_gemini_config.py  または  python tests/test_gemini_config.py（src ディレクトリから）
"""
import contextlib
import json
import logging
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import registered_user_recommender as rur  # noqa: E402

ENV_KEYS = ('BIGQUERY_GEMINI_MODEL', 'GEMINI_THINKING_LEVEL', 'GEMINI_MAX_OUTPUT_TOKENS')
PROD_LITERAL = ('{"generation_config": {"temperature": 0.7, "max_output_tokens": 8192, '
                '"thinking_config": {"thinking_level": "LOW"}}}')


@contextlib.contextmanager
def _quiet(level=logging.ERROR):
    """コード側（registered_user_recommender）のログを一時的に抑止する。
    不正値を与えるテストでは WARNING が出るのが正常な動作であり、INFO（注入件数・モデル名など）も
    テストの合否とは無関係なので、画面には出さない。"""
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


def test_default_matches_production():
    assert rur.DEFAULT_GEMINI_MODEL == 'gemini_model_3_8_flash'
    cfg = _with_env({}, rur.get_gemini_config)
    assert cfg['model_path'] == 'fukui-tourism.llm_dataset.gemini_model_3_8_flash'
    assert cfg['thinking_level'] == 'LOW'
    assert cfg['max_output_tokens'] == 8192
    assert rur.build_model_params(cfg) == PROD_LITERAL


def test_switch_by_env():
    cfg = _with_env({'BIGQUERY_GEMINI_MODEL': 'gemini_model_3_8_flash',
                     'GEMINI_THINKING_LEVEL': 'medium',
                     'GEMINI_MAX_OUTPUT_TOKENS': '4096'}, rur.get_gemini_config)
    assert cfg['model_path'] == 'fukui-tourism.llm_dataset.gemini_model_3_8_flash'
    assert cfg['thinking_level'] == 'MEDIUM'
    assert cfg['max_output_tokens'] == 4096
    params = json.loads(rur.build_model_params(cfg))
    assert params['generation_config']['thinking_config']['thinking_level'] == 'MEDIUM'
    assert params['generation_config']['max_output_tokens'] == 4096


def test_invalid_values_fall_back():
    # わざと不正な値を与える。コード側の「〜が不正です -> 既定値」WARNING は期待どおりの動作なので抑止する
    with _quiet():
        cfg = _with_env({'BIGQUERY_GEMINI_MODEL': 'x`; DROP MODEL --',
                         'GEMINI_THINKING_LEVEL': 'ULTRA',
                         'GEMINI_MAX_OUTPUT_TOKENS': 'many'}, rur.get_gemini_config)
    assert cfg['model_name'] == 'gemini_model_3_8_flash'
    assert cfg['thinking_level'] == 'LOW'
    assert cfg['max_output_tokens'] == 8192
    with _quiet():
        cfg = _with_env({'BIGQUERY_GEMINI_MODEL': '', 'GEMINI_THINKING_LEVEL': ''}, rur.get_gemini_config)
    assert cfg['model_name'] == 'gemini_model_3_8_flash'
    assert cfg['thinking_level'] == 'LOW'


def test_model_params_respects_gemini3_constraints():
    for level in ('LOW', 'MEDIUM', 'HIGH'):
        cfg = _with_env({'GEMINI_THINKING_LEVEL': level}, rur.get_gemini_config)
        text = rur.build_model_params(cfg)
        assert "'" not in text  # SQL の単一引用符リテラルに埋め込むため
        params = json.loads(text)
        gc = params['generation_config']
        for forbidden in ('candidate_count', 'candidateCount', 'top_p', 'top_k', 'topP', 'topK',
                          'thinking_budget', 'frequency_penalty', 'presence_penalty'):
            assert forbidden not in gc
            assert forbidden not in gc['thinking_config']
        assert gc['thinking_config'] == {'thinking_level': level}


class _CaptureHandler(logging.Handler):
    def __init__(self):
        super().__init__()
        self.messages = []

    def emit(self, record):
        self.messages.append(record.getMessage())


def _capture_warnings(fn):
    """コード側の WARNING を捕捉して返す。捕捉中はルートロガーへ伝播させず、画面には出さない
    （不正値を与えて警告文を検証するテストで、期待どおりの WARNING が端末に流れないようにする）"""
    h = _CaptureHandler()
    log = logging.getLogger('registered_user_recommender')
    log.addHandler(h)
    saved_propagate = log.propagate
    log.propagate = False
    try:
        result = fn()
    finally:
        log.propagate = saved_propagate
        log.removeHandler(h)
    return result, h.messages


def test_model_names_with_digits_are_accepted():
    for name in ('gemini_model_3_8_flash', 'gemini_model_3_flash', 'gemini_model_4_argon', 'm1'):
        cfg, msgs = _capture_warnings(lambda: _with_env({'BIGQUERY_GEMINI_MODEL': name}, rur.get_gemini_config))
        assert cfg['model_name'] == name, (name, msgs)
        assert cfg['model_path'] == f'fukui-tourism.llm_dataset.{name}'
        assert not msgs


def test_powershell_split_value_falls_back_with_hint():
    # gcloud run deploy ... --update-env-vars A=x,B=y を PowerShell で引用符なしに渡すと、
    # 1 つ目の値に 2 つ目以降がスペース区切りで混入する（実際に観測された値）
    broken = 'gemini_model_3_8_flash GEMINI_THINKING_LEVEL=LOW'
    cfg, msgs = _capture_warnings(lambda: _with_env({'BIGQUERY_GEMINI_MODEL': broken}, rur.get_gemini_config))
    assert cfg['model_name'] == 'gemini_model_3_8_flash'
    assert any('BIGQUERY_GEMINI_MODEL が不正です' in m and '引用符' in m for m in msgs), msgs


class _FakeJob:
    def result(self):
        return []


class _CapturingClient:
    """BigQuery に接続せず、registered_user_recommender が送ろうとした SQL を記録する"""
    captured = []

    def __init__(self, *a, **kw):
        pass

    def query(self, query, job_config=None, **kw):
        _CapturingClient.captured.append(query)
        return _FakeJob()


def _run_generate_with_fake_client(env):
    real = rur.bigquery.Client
    rur.bigquery.Client = _CapturingClient
    _CapturingClient.captured = []
    try:
        profile = {'email_address': 't@example.com', 'age_group': '40代', 'gender': '女', 'companions': '夫婦2人',
                   'preferred_travel_month': '10月', 'travel_preferences': '露天風呂付き客室に泊まりたい',
                   'recommended_destinations': ''}
        # 偽クライアントで SQL を捕捉するだけなので、生成時の INFO（注入件数・モデル名など）は出さない
        with _quiet(logging.WARNING):
            _with_env(env, lambda: rur.generate_personalized_recommendations(profile))
    finally:
        rur.bigquery.Client = real
    gen = [q for q in _CapturingClient.captured if 'ML.GENERATE_TEXT' in q]
    assert len(gen) == 1, f'ML.GENERATE_TEXT クエリが {len(gen)} 件'
    return gen[0]


def test_model_clause_uses_env_model():
    # 再現テスト: 環境変数を設定したとき、実際に BigQuery へ送る SQL の MODEL 句が切り替わること
    q = _run_generate_with_fake_client({'BIGQUERY_GEMINI_MODEL': 'gemini_model_3_8_flash', 'GEMINI_THINKING_LEVEL': 'LOW'})
    assert 'MODEL `fukui-tourism.llm_dataset.gemini_model_3_8_flash`' in q
    assert 'gemini_model_3_flash`' not in q
    assert '__GEMINI_MODEL_PATH__' not in q and '__GEMINI_MODEL_PARAMS__' not in q
    m = re.search(r"'(\{\"generation_config\".*?\})' AS model_params", q)
    assert m, 'model_params リテラルが見つからない'
    params = json.loads(m.group(1))
    assert params['generation_config']['thinking_config']['thinking_level'] == 'LOW'
    assert params['generation_config']['max_output_tokens'] == 8192


def test_model_clause_defaults_to_production_model():
    q = _run_generate_with_fake_client({})
    assert 'MODEL `fukui-tourism.llm_dataset.gemini_model_3_8_flash`' in q
    assert 'gemini_model_3_flash`' not in q
    # 旧 3 Flash は環境変数で明示したときだけ使われる（戻し先）
    q_old = _run_generate_with_fake_client({'BIGQUERY_GEMINI_MODEL': 'gemini_model_3_flash'})
    assert 'MODEL `fukui-tourism.llm_dataset.gemini_model_3_flash`' in q_old
    assert PROD_LITERAL in q


def test_extract_usage_metadata_snake_case():
    # BigQuery の ml_generate_text_result は snake_case（2026-10 実機確認）
    full = {'usage_metadata': {'prompt_token_count': 9000, 'candidates_token_count': 2100,
                               'thoughts_token_count': 300, 'total_token_count': 11400}}
    assert rur.extract_usage_metadata(full) == {
        'prompt_token_count': 9000, 'candidates_token_count': 2100,
        'thoughts_token_count': 300, 'total_token_count': 11400}
    partial = rur.extract_usage_metadata({'usage_metadata': {'prompt_token_count': 1}})
    assert partial['prompt_token_count'] == 1 and partial['thoughts_token_count'] is None
    assert rur.extract_usage_metadata({})['total_token_count'] is None
    assert rur.extract_usage_metadata(None)['total_token_count'] is None
    assert rur.extract_usage_metadata('not a dict')['total_token_count'] is None


def test_extract_usage_metadata_camel_case_fallback():
    camel = {'usageMetadata': {'promptTokenCount': 5, 'candidatesTokenCount': 6,
                               'thoughtsTokenCount': 7, 'totalTokenCount': 18}}
    assert rur.extract_usage_metadata(camel) == {
        'prompt_token_count': 5, 'candidates_token_count': 6, 'thoughts_token_count': 7, 'total_token_count': 18}


def test_extract_generation_info():
    resp = {'model_version': 'gemini-3.8-flash',
            'candidates': [{'content': {'parts': [{'text': 'x'}]}, 'finish_reason': 'MAX_TOKENS'}],
            'usage_metadata': {'thoughts_token_count': 241, 'candidates_token_count': 11}}
    assert rur.extract_generation_info(resp) == {'model_version': 'gemini-3.8-flash', 'finish_reason': 'MAX_TOKENS'}
    camel = {'modelVersion': 'v', 'candidates': [{'finishReason': 'STOP'}]}
    assert rur.extract_generation_info(camel) == {'model_version': 'v', 'finish_reason': 'STOP'}
    assert rur.extract_generation_info({}) == {'model_version': None, 'finish_reason': None}
    assert rur.extract_generation_info(None) == {'model_version': None, 'finish_reason': None}
    assert rur.extract_generation_info({'candidates': []})['finish_reason'] is None


if __name__ == '__main__':
    for name, fn in list(globals().items()):
        if name.startswith('test_') and callable(fn):
            fn()
            print(f'{name}: OK')
    print('all passed')
