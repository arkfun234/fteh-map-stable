from google.cloud import bigquery
import streamlit as st
import json
import logging
import time
import random
from threading import Lock
import math
import os
import re
from psychological_context import prepare_psychological_prompt, apply_psychological_prompt
from trip_constraints import apply_trip_constraints, validate_generated_text

# =====================================================================
# Gemini モデル設定（環境変数で切り替え可能。未設定時は本番と同じ既定値）
#   BIGQUERY_GEMINI_MODEL   : llm_dataset 内のリモートモデル名
#                             既定 gemini_model_3_8_flash（= gemini-3.8-flash GA。2026-10-24 本番切替、
#                             2026-10-26 から既定値）。旧 3 Flash に戻す場合のみ gemini_model_3_flash
#                             （= gemini-3-flash-preview）を指定する
#   GEMINI_THINKING_LEVEL   : Gemini 3 系の思考レベル LOW/MEDIUM/HIGH（既定 LOW）
#                             ※ gemini-3.8-flash は MINIMAL 非対応（API エラー）
#   GEMINI_MAX_OUTPUT_TOKENS: 最大出力トークン数（既定 8192）
# 値はクエリ組み立て時（呼び出しごと）に評価する。不正値は既定値にフォールバックし警告を出す。
# =====================================================================
GEMINI_PROJECT = 'fukui-tourism'
GEMINI_LLM_DATASET = 'llm_dataset'
DEFAULT_GEMINI_MODEL = 'gemini_model_3_8_flash'
DEFAULT_THINKING_LEVEL = 'LOW'
DEFAULT_MAX_OUTPUT_TOKENS = 8192
GEMINI_TEMPERATURE = 0.7  # Gemini 3 系では無視される（互換のため従来値を送る）
_MODEL_NAME_RE = re.compile(r'^[A-Za-z0-9_]{1,1024}$')
_THINKING_LEVELS = ('MINIMAL', 'LOW', 'MEDIUM', 'HIGH')


def get_gemini_config():
    """環境変数から Gemini モデル設定を読む（呼び出し時に評価）

    Returns:
        dict: model_name / model_path / thinking_level / max_output_tokens / temperature
    """
    model_name = (os.getenv('BIGQUERY_GEMINI_MODEL') or DEFAULT_GEMINI_MODEL).strip()
    if not _MODEL_NAME_RE.match(model_name):
        hint = ''
        if re.search(r'\s', model_name) or '=' in model_name:
            # 例: 'gemini_model_3_8_flash GEMINI_THINKING_LEVEL=LOW'
            # PowerShell から gcloud --update-env-vars A=x,B=y を引用符なしで渡すと、カンマで配列に分割された後
            # スペースで連結され、1 つ目の変数の値に 2 つ目以降が混入する（2026-10-14 テスト環境で発生）。
            hint = ('（値にスペースまたは = が含まれています。PowerShell で gcloud の --update-env-vars を'
                    '引用符なしで渡すとカンマ区切りが分割されます。値全体を "..." で囲んでください）')
        logging.getLogger(__name__).warning(
            f"BIGQUERY_GEMINI_MODEL が不正です（英数字と_のみ）: {model_name!r} -> 既定値 {DEFAULT_GEMINI_MODEL}{hint}")
        model_name = DEFAULT_GEMINI_MODEL
    level = (os.getenv('GEMINI_THINKING_LEVEL') or DEFAULT_THINKING_LEVEL).strip().upper()
    if level not in _THINKING_LEVELS:
        logging.getLogger(__name__).warning(
            f"GEMINI_THINKING_LEVEL が不正です: {level!r} -> 既定値 {DEFAULT_THINKING_LEVEL}")
        level = DEFAULT_THINKING_LEVEL
    try:
        max_tokens = int(os.getenv('GEMINI_MAX_OUTPUT_TOKENS') or DEFAULT_MAX_OUTPUT_TOKENS)
        if max_tokens <= 0:
            raise ValueError
    except ValueError:
        logging.getLogger(__name__).warning(
            f"GEMINI_MAX_OUTPUT_TOKENS が不正です -> 既定値 {DEFAULT_MAX_OUTPUT_TOKENS}")
        max_tokens = DEFAULT_MAX_OUTPUT_TOKENS
    return {
        'model_name': model_name,
        'model_path': f'{GEMINI_PROJECT}.{GEMINI_LLM_DATASET}.{model_name}',
        'thinking_level': level,
        'max_output_tokens': max_tokens,
        'temperature': GEMINI_TEMPERATURE,
    }


def build_model_params(cfg):
    """ML.GENERATE_TEXT の model_params（generateContent リクエスト本文の JSON 文字列）を組み立てる

    Gemini 3 系の制約に合わせ candidate_count / top_p / top_k / thinking_budget は送らない。
    SQL の単一引用符リテラルに埋め込むため、値は英数字に検証済みのもののみ使う。
    """
    params = {
        'generation_config': {
            'temperature': cfg['temperature'],
            'max_output_tokens': cfg['max_output_tokens'],
            'thinking_config': {'thinking_level': cfg['thinking_level']},
        }
    }
    text = json.dumps(params, ensure_ascii=True, separators=(', ', ': '))
    assert "'" not in text
    return text


# =====================================================================
# スポット検索の加点（keyword_match）設定（環境変数で切り替え可能。未設定時は本番と同じ既定値）
#   FIXED_SPOT_BOOST    : 名前に 恐竜博物館・東尋坊・永平寺・水族館 を含むスポットの固定加点（既定 3.0）。
#                         0 以下のときは 4 行の WHEN 自体を SQL から外し、後続の条件
#                         （食 1.5 / 夫婦×温泉 1.2 / その他 0.5）に落とす
#   KEYWORD_MATCH_SCALE : 正の加点（固定加点・1.5・1.2・0.5）に掛ける倍率（既定 1.0）。
#                         プロモーション系の -5.0 と観光客の声側の加点には掛けない。
#                         0 は有効な値で、正の加点がすべて 0.0 になり、スポットの並び順は距離だけで決まる
#                         （CASE の条件と -5.0、WHERE の除外条件は変えない。負値は不正値）
# 値はクエリ組み立て時（呼び出しごと）に評価する。不正値は既定値にフォールバックし警告を出す。
# 既定値のときに組み立てられる SQL は、環境変数化前の SQL と一字一句同一になる。
# =====================================================================
DEFAULT_FIXED_SPOT_BOOST = 3.0
DEFAULT_KEYWORD_MATCH_SCALE = 1.0
FIXED_SPOT_KEYWORDS = ('恐竜博物館', '東尋坊', '永平寺', '水族館')
PROMO_SPOT_KEYWORDS = ('おもてなし特集', 'ボランティアガイド', '保存会', 'おせっ会', '盛り上げ隊')
PROMO_SPOT_PENALTY = -5.0
SPOT_RULE_BASE_SCORES = {'food': 1.5, 'couple_onsen': 1.2, 'other': 0.5}
FOOD_NAME_WORDS = ('食', '料理', 'グルメ', 'そば')
FOOD_DESC_WORDS = ('美味', '名物')
_FIXED_SPOT_ROWS_INDENT = ' ' * 20
_FIXED_SPOT_ROWS_PLACEHOLDER = _FIXED_SPOT_ROWS_INDENT + '__FIXED_SPOT_BOOST_ROWS__\n'
_KM_PLACEHOLDERS = {'food': '__KM_FOOD__', 'couple_onsen': '__KM_COUPLE_ONSEN__', 'other': '__KM_OTHER__'}


def _env_float(name, default, allow_negative):
    """環境変数を float として読む。未設定・空は既定値、不正値（非数・NaN/inf・許可されない負値）は
    WARNING を出して既定値に戻す。0 はどちらの場合も有効（-0.0 は 0.0 に正規化する）"""
    raw = os.getenv(name)
    if raw is None or raw.strip() == '':
        return default
    try:
        value = float(raw.strip())
        if not math.isfinite(value):
            raise ValueError
        if not allow_negative and value < 0:
            raise ValueError
    except ValueError:
        logging.getLogger(__name__).warning(
            f"{name} が不正です（{'0 以下も可' if allow_negative else '0 以上の有限値'}）: {raw!r} -> 既定値 {default}")
        return default
    return value + 0.0  # -0.0 -> 0.0（SQL リテラルに -0.0 を出さない）


def get_keyword_match_config():
    """環境変数からスポット検索の加点設定を読む（呼び出し時に評価）

    Returns:
        dict: fixed_spot_boost / keyword_match_scale / fixed_rows_enabled / distance_only /
              scores（SQL に埋め込む各条件の点数。fixed は 4 行を外すとき None）
        distance_only は KEYWORD_MATCH_SCALE=0 のとき True（正の加点がすべて 0.0 で、並び順は距離だけ）
    """
    boost = _env_float('FIXED_SPOT_BOOST', DEFAULT_FIXED_SPOT_BOOST, allow_negative=True)
    scale = _env_float('KEYWORD_MATCH_SCALE', DEFAULT_KEYWORD_MATCH_SCALE, allow_negative=False)
    enabled = boost > 0
    scores = {rule: base * scale for rule, base in SPOT_RULE_BASE_SCORES.items()}
    scores['fixed'] = boost * scale if enabled else None
    scores['promo'] = PROMO_SPOT_PENALTY
    return {
        'fixed_spot_boost': boost,
        'keyword_match_scale': scale,
        'fixed_rows_enabled': enabled,
        'distance_only': scale == 0,
        'scores': scores,
    }


def _sql_float(value):
    """FLOAT64 リテラル文字列。既定値では現行 SQL のリテラル（3.0 / 1.5 / 1.2 / 0.5）と同じ表記になる。
    倍率を掛けた値の浮動小数誤差（1.5*0.2 = 0.30000000000000004）は 6 桁で丸める"""
    text = repr(round(float(value), 6))
    assert re.match(r'^-?[0-9]+(\.[0-9]+)?(e[+-]?[0-9]+)?$', text), text
    return text


def build_fixed_spot_boost_rows(cfg):
    """固定加点 4 行（コメント行を含む）の SQL。無効のときは空文字（行ごと消える）"""
    if not cfg['fixed_rows_enabled']:
        return ''
    value = _sql_float(cfg['scores']['fixed'])
    lines = [f"{_FIXED_SPOT_ROWS_INDENT}-- 主要観光地は優先"]
    lines += [f"{_FIXED_SPOT_ROWS_INDENT}WHEN spot.name LIKE '%{kw}%' THEN {value}" for kw in FIXED_SPOT_KEYWORDS]
    return '\n'.join(lines) + '\n'


def apply_keyword_match_config(query, cfg):
    """クエリ文字列のプレースホルダを加点設定で置き換える（各プレースホルダはちょうど 1 回出現すること）"""
    assert query.count(_FIXED_SPOT_ROWS_PLACEHOLDER) == 1, 'FIXED_SPOT_BOOST_ROWS プレースホルダが 1 回でない'
    query = query.replace(_FIXED_SPOT_ROWS_PLACEHOLDER, build_fixed_spot_boost_rows(cfg))
    for rule, placeholder in _KM_PLACEHOLDERS.items():
        assert query.count(placeholder) == 1, f'{placeholder} が 1 回でない'
        query = query.replace(placeholder, _sql_float(cfg['scores'][rule]))
    return query


def is_fixed_spot_target(name):
    """固定加点の対象名（4 語のいずれかを名前に含む）か"""
    name = name or ''
    return any(kw in name for kw in FIXED_SPOT_KEYWORDS)


def classify_spot_rule(name, description, area, travel_preferences, companions, cfg):
    """SQL の CASE（embedded_spot.keyword_match）と同じ順序で、どの条件に当たるかを Python で再現する。
    返り値は promo / fixed / food / couple_onsen / other。NULL 列は空文字として扱う（LIKE の NULL は不一致）"""
    name = name or ''
    desc = description or ''
    area = area or ''
    if any(kw in name for kw in PROMO_SPOT_KEYWORDS):
        return 'promo'
    if cfg['fixed_rows_enabled'] and is_fixed_spot_target(name):
        return 'fixed'
    if '食' in (travel_preferences or '') and (
            any(w in name.lower() for w in FOOD_NAME_WORDS) or any(w in desc.lower() for w in FOOD_DESC_WORDS)):
        return 'food'
    if '夫婦' in (companions or '') and ('温泉' in name or 'あわら' in area or '宿' in desc):
        return 'couple_onsen'
    return 'other'


def describe_spot_reference(ref, travel_preferences, companions, cfg):
    """参考情報のスポット 1 件（SQL の STRUCT を JSON 化したもの）からログ用レコードを作る。
    keyword_match / distance / rank は SQL の実値。matched_rule は Python で再現した条件で、
    その点数 expected_keyword_match が SQL の keyword_match と一致しなければ mismatch=True。
    KEYWORD_MATCH_SCALE=0 のときも matched_rule は CASE のどの条件に当たったかを示し（点数は 0.0）、
    SQL の値が 0.0（プロモーション系は -5.0）でなければ mismatch になる"""
    rule = classify_spot_rule(ref.get('spot_name'), ref.get('description'), ref.get('area'),
                              travel_preferences, companions, cfg)
    expected = cfg['scores'][rule]
    actual = ref.get('keyword_match')
    try:
        mismatch = actual is None or expected is None or abs(float(actual) - float(expected)) > 1e-6
    except (TypeError, ValueError):
        mismatch = True
    return {
        'name': ref.get('spot_name'),
        'keyword_match': actual,
        # SQL 列名は cosine_similarity だが値は ML.DISTANCE(..., 'COSINE') の距離（小さいほど近い）
        'distance': ref.get('cosine_similarity'),
        'rank': ref.get('rank'),
        'matched_rule': rule,
        'expected_keyword_match': expected,
        'fixed_target': is_fixed_spot_target(ref.get('spot_name')),
        'area': ref.get('area'),
        'mismatch': mismatch,
    }


# =====================================================================
# スポット 20 枠の宿泊施設の上限（環境変数 SPOT_LODGING_CAP。未設定時は無効で、SQL は現行と一字一句同一）
#   SPOT_LODGING_CAP : 参考情報のスポット 20 件に入れる宿泊施設（data/lodging_spots.json の id）の最大件数。
#                      0 以上の整数で有効（0 は宿泊施設を 1 件も入れない）。未設定・空は無効。不正値は無効に戻し警告を出す
# 有効のとき、点数順（keyword_match + 1 - 距離）で宿泊施設の上限+1 件目以降を、スポットを上位 25 件・20 件に絞る前に
# 候補から外す。外した枠には宿泊施設以外で次に点数の高いスポットが繰り上がる（20 件は確保される）。
# 並び順そのものは変えない。距離だけで並べるには KEYWORD_MATCH_SCALE=0 を併せて設定する。
# 【宿泊施設情報】（hotels.json の注入）と観光客の声には影響しない。
# =====================================================================
SPOT_REFERENCE_LIMIT = 20  # final_recommendations のスポット側 LIMIT（SQL のリテラルと同じ値）
_LODGING_LINE_PLACEHOLDERS = {
    'col_survey': ' ' * 16 + '__LODGING_COL_SURVEY__\n',
    'col_spot': ' ' * 16 + '__LODGING_COL_SPOT__\n',
    'ctes': ' ' * 8 + '__LODGING_CAP_CTES__\n',
    'limit_order': ' ' * 16 + '__SPOT_LIMIT_ORDER__\n',
    'struct_field': ' ' * 24 + '__LODGING_STRUCT_FIELD__\n',
    'capped_out_col': ' ' * 12 + '__LODGING_CAPPED_OUT_COL__\n',
}
_RANK_SOURCE_PLACEHOLDER = '__RANK_SOURCE__'
_LODGING_ENABLED_LINES = {
    'col_survey': ' ' * 16 + ', FALSE as is_lodging\n',
    'col_spot': ' ' * 16 + ', spot.id IN UNNEST(@lodging_spot_ids) as is_lodging\n',
    # lodging_ranked: 上限を掛ける前の順位（uncapped_rank）と、宿泊施設だけの順位（lodging_rank）を付ける
    # capped_data  : 宿泊施設の上限+1 件目以降を外した候補。ranked_data はこれを元に順位を付け直す
    'ctes': (
        '        lodging_ranked AS (\n'
        '            SELECT *,\n'
        '                ROW_NUMBER() OVER (\n'
        '                    PARTITION BY data_type\n'
        '                    ORDER BY (keyword_match + (1 - cosine_similarity)) DESC\n'
        '                ) as uncapped_rank,\n'
        '                ROW_NUMBER() OVER (\n'
        '                    PARTITION BY data_type, is_lodging\n'
        '                    ORDER BY (keyword_match + (1 - cosine_similarity)) DESC\n'
        '                ) as lodging_rank\n'
        '            FROM combined_data\n'
        '        ),\n'
        '        capped_data AS (\n'
        '            SELECT * EXCEPT (uncapped_rank, lodging_rank)\n'
        '            FROM lodging_ranked\n'
        "            WHERE NOT (data_type = 'spot' AND is_lodging AND lodging_rank > @spot_lodging_cap)\n"
        '        ),\n'
    ),
    'limit_order': ' ' * 16 + 'ORDER BY rank\n',
    'struct_field': ' ' * 24 + ', is_lodging\n',
    # 上限で 20 枠から外れた件数 = 上限を掛ける前の上位 20 件に入っていた宿泊施設のうち、上限を超えた分
    'capped_out_col': (
        ' ' * 12 + ', (SELECT COUNTIF(is_lodging AND lodging_rank > @spot_lodging_cap'
        f' AND uncapped_rank <= {SPOT_REFERENCE_LIMIT})\n'
        + ' ' * 15 + "FROM lodging_ranked WHERE data_type = 'spot') AS lodging_capped_out\n"
    ),
}


def get_spot_lodging_cap_config():
    """環境変数 SPOT_LODGING_CAP と宿泊施設一覧を読む（呼び出し時に評価）

    Returns:
        dict: enabled / cap（無効時 None）/ lodging_ids（無効時 []）/ lodging_names（無効時 空集合）
    不正値、または一覧（data/lodging_spots.json）が読めないときは無効に戻す（現行と同じ SQL で動く）
    """
    disabled = {'enabled': False, 'cap': None, 'lodging_ids': [], 'lodging_names': set()}
    raw = os.getenv('SPOT_LODGING_CAP')
    if raw is None or raw.strip() == '':
        return disabled
    log = logging.getLogger(__name__)
    if not re.match(r'^[0-9]{1,3}$', raw.strip()):
        log.warning(f"SPOT_LODGING_CAP が不正です（0 以上の整数）: {raw!r} -> 無効（宿泊施設の上限なし）")
        return disabled
    try:
        from lodging_spots import lodging_spot_ids, lodging_spot_names
        ids, names = lodging_spot_ids(), lodging_spot_names()
    except Exception as e:
        log.error(f"lodging_spots.json load failed -> SPOT_LODGING_CAP を無効にして続行: {e}")
        return disabled
    return {'enabled': True, 'cap': int(raw.strip()), 'lodging_ids': ids, 'lodging_names': names}


def apply_spot_lodging_cap_config(query, cfg):
    """クエリ文字列の宿泊施設上限のプレースホルダを置き換える（各プレースホルダはちょうど 1 回出現すること）。
    無効のときはプレースホルダ行を行ごと消し、順位付けの入力を combined_data に戻す（現行の SQL と同一になる）"""
    for key, placeholder in _LODGING_LINE_PLACEHOLDERS.items():
        assert query.count(placeholder) == 1, f'{placeholder.strip()} が 1 回でない'
        query = query.replace(placeholder, _LODGING_ENABLED_LINES[key] if cfg['enabled'] else '')
    assert query.count(_RANK_SOURCE_PLACEHOLDER) == 1, f'{_RANK_SOURCE_PLACEHOLDER} が 1 回でない'
    return query.replace(_RANK_SOURCE_PLACEHOLDER, 'capped_data' if cfg['enabled'] else 'combined_data')


def spot_lodging_cap_query_parameters(cfg):
    """宿泊施設上限のクエリパラメータ（無効のときは空。SQL が参照しないパラメータは渡さない）"""
    if not cfg['enabled']:
        return []
    return [bigquery.ArrayQueryParameter('lodging_spot_ids', 'STRING', cfg['lodging_ids']),
            bigquery.ScalarQueryParameter('spot_lodging_cap', 'INT64', cfg['cap'])]


def describe_spot_lodging(ref, cfg):
    """参考情報のスポット 1 件が宿泊施設かどうか（ログ用。上限が有効のときだけ呼ぶ）。
    is_lodging は SQL の実値（STRUCT の is_lodging = id が一覧にあるか）。名前と一覧の照合と食い違えば
    lodging_mismatch=True（一覧を作ったスナップショットと embeddings_spot のずれの検出用）"""
    sql_value = ref.get('is_lodging')
    by_name = ref.get('spot_name') in cfg['lodging_names']
    return {'is_lodging': sql_value,
            'lodging_mismatch': not isinstance(sql_value, bool) or sql_value != by_name}


USAGE_KEYS = ('prompt_token_count', 'candidates_token_count', 'thoughts_token_count', 'total_token_count')


def _camel(snake):
    head, *rest = snake.split('_')
    return head + ''.join(w.capitalize() for w in rest)


def extract_usage_metadata(answer_dict):
    """応答 JSON の usage_metadata からトークン数を取り出す（無ければ None 値）

    BigQuery の ml_generate_text_result は snake_case（usage_metadata.thoughts_token_count 等。
    2026-10 実機で確認）。念のため generateContent 生の camelCase（usageMetadata.thoughtsTokenCount）にも対応する。
    candidates_token_count = 本文の出力トークン、thoughts_token_count = 思考トークン。
    """
    try:
        if not isinstance(answer_dict, dict):
            raise TypeError
        um = answer_dict.get('usage_metadata') or answer_dict.get('usageMetadata') or {}
        return {k: (um.get(k) if um.get(k) is not None else um.get(_camel(k))) for k in USAGE_KEYS}
    except Exception:
        return {k: None for k in USAGE_KEYS}


def extract_generation_info(answer_dict):
    """応答 JSON から model_version / finish_reason を取り出す（snake_case 優先・camelCase 併用）

    finish_reason が 'MAX_TOKENS' の場合、思考トークンが max_output_tokens を消費して本文が
    打ち切られた可能性がある（思考トークンも出力上限に含まれる）。
    """
    info = {'model_version': None, 'finish_reason': None}
    try:
        if isinstance(answer_dict, dict):
            info['model_version'] = answer_dict.get('model_version') or answer_dict.get('modelVersion')
            cands = answer_dict.get('candidates') or []
            if cands and isinstance(cands[0], dict):
                info['finish_reason'] = cands[0].get('finish_reason') or cands[0].get('finishReason')
    except Exception:
        pass
    return info

# グローバルロックを作成（同時実行を防ぐ）
_gemini_lock = Lock()
_last_gemini_call = 0

# ロギングの設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# スポット名にこの語を含む施設は検索候補（grounding / reference / 画像）から無条件で除外する
# （LODGING_SPEC_v1 §1.4。恒久的な閉鎖語 廃業|閉店|閉館 のみ。休館・休業は data/closed_spots.json で個別管理）
from closed_spots import CLOSED_SPOT_NAME_RE  # noqa: E402

def get_latest_cleaned_table(client):
    """最新のクリーニング済みテーブルを取得"""
    query = """
    SELECT table_id
    FROM `fukui-tourism.llm_dataset.__TABLES__`
    WHERE table_id LIKE 'sheets_tourism_user_data_cleaned_%'
    ORDER BY creation_time DESC
    LIMIT 1
    """
    for row in client.query(query):
        return row.table_id
    return None

def get_user_data(email):
    """登録ユーザーの情報を取得"""
    try:
        client = bigquery.Client()
        latest_table = get_latest_cleaned_table(client)
        
        if not latest_table:
            return None

        # まずカラムの存在を確認
        columns_query = f"""
        SELECT column_name
        FROM `fukui-tourism.llm_dataset.INFORMATION_SCHEMA.COLUMNS`
        WHERE table_name = '{latest_table}'
        """
        
        columns = [row.column_name for row in client.query(columns_query)]
        has_recommended = 'recommended_destinations' in columns
        
        # カラムの存在に応じてクエリを構築
        if has_recommended:
            query = f"""
            SELECT
                email_address,
                age_group,
                gender,
                companions,
                preferred_travel_month,
                travel_preferences,
                recommended_destinations
            FROM `fukui-tourism.llm_dataset.{latest_table}`
            WHERE email_address = @email
            """
        else:
            query = f"""
            SELECT
                email_address,
                age_group,
                gender,
                companions,
                preferred_travel_month,
                travel_preferences,
                '' as recommended_destinations
            FROM `fukui-tourism.llm_dataset.{latest_table}`
            WHERE email_address = @email
            """

        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("email", "STRING", email)
            ]
        )

        query_job = client.query(query, job_config=job_config)
        results = list(query_job.result())
        
        if not results:
            return None
            
        return dict(results[0])
    except Exception as e:
        st.error(f"Error fetching user data: {str(e)}")
        return None

def generate_personalized_recommendations(user_data, *, query_client=None):
    """ユーザー属性に基づいたレコメンドを生成"""
    global _last_gemini_call
    # Validate the optional research input before any cloud client is created.
    psychological_prompt = prepare_psychological_prompt(user_data)
    
    logger.info("=== generate_personalized_recommendations called ===")
    logger.info(f"User data: {user_data}")
    logger.info(f"User email: {user_data.get('email_address', 'N/A')}")
    logger.info(f"Recommended destinations: {user_data.get('recommended_destinations', 'None')}")
    
    # 同時実行を防ぐ
    with _gemini_lock:
        # 前回の呼び出しから最低2秒待つ
        current_time = time.time()
        time_since_last = current_time - _last_gemini_call
        if time_since_last < 2:
            time.sleep(2 - time_since_last)
        _last_gemini_call = time.time()
    
    try:
        client = query_client if query_client is not None else bigquery.Client()
        
        # ユーザー属性の準備
        user_age = user_data['age_group']
        user_gender = user_data['gender']
        user_companion = user_data['companions']
        preferred_month = user_data.get('preferred_travel_month', '')
        base_preferences = user_data.get('travel_preferences', '')
        travel_preferences = f"希望旅行月: {preferred_month}\n{base_preferences}" if preferred_month else base_preferences
        recommended_destinations = user_data.get('recommended_destinations', '')

        ## genderの変換（chatbotとの互換性のため）
        if user_gender in ['男性', '男']:
            gender_mapped = '男'
        elif user_gender in ['女性', '女']:
            gender_mapped = '女'
        else:
            gender_mapped = user_gender  # 「その他」「無回答」はそのまま

        # ==========================================
        # JSONファイルをPython側で読み込む（全件を対象にする）
        # ==========================================
        import os
        import json
        base_dir = os.path.dirname(__file__)

        # 廃業・休業スポットの台帳（data/closed_spots.json）。
        # - id: 名称に廃業表記が無い施設（こはち等）を参照データの候補から id で除外する（名前正規表現
        #   CLOSED_SPOT_NAME_RE の除外とは独立）。クエリパラメータ @closed_spot_ids として渡す
        #   （プロンプトは SQL 内で組み立てられるため、取得後の Python 側では除外できない）
        # - hotel_name: 同一施設が hotels.json にもある場合（こはち＝料理旅館 古八）は注入からも除外する
        # 読込に失敗しても生成は止めない（除外なしで続行）
        try:
            from closed_spots import closed_spot_ids, closed_hotel_names, sql_id_list
            closed_ids = closed_spot_ids()
            closed_ids_sql = sql_id_list(closed_ids)
            closed_hotels = closed_hotel_names()
        except Exception as e:
            logger.error(f"closed_spots.json load failed (continuing without id-based exclusion): {e}")
            closed_ids, closed_ids_sql, closed_hotels = [], '', []

        hotels_path = os.path.join(base_dir, 'hotels.json')
        if os.path.exists(hotels_path):
            with open(hotels_path, encoding='utf-8') as f:
                hotels_list = json.load(f)
            # 台帳に hotel_name がある廃業・休業施設は注入しない（hotels.json 自体は連盟一覧との対応のため残す）
            closed_hotels_excluded = []
            try:
                from closed_spots import exclude_closed_hotels
                hotels_list, closed_hotels_excluded = exclude_closed_hotels(hotels_list, closed_hotels)
            except Exception as e:
                logger.error(f"closed hotel exclusion failed: {e}")
            # 出力ガード（宿泊提案節のリスト外施設ブロック削除）用に全件を保持する（廃業施設は除いた後）。
            # 注入リスト hotels_list は以下で絞り込まれる（温泉要望時の除外）
            hotels_all = list(hotels_list)
            # 温泉要望時は温泉なし施設を注入前に除外（決定論的な第1防壁。プロンプトの選定指示は第2防壁）
            try:
                from hotel_card_matching import filter_hotels_for_onsen_request
                hotels_list, onsen_excluded = filter_hotels_for_onsen_request(hotels_list, base_preferences)
                if onsen_excluded:
                    logger.info(f"Onsen request detected: excluded {len(onsen_excluded)} non-onsen hotels from prompt: {onsen_excluded}")
            except Exception as e:
                logger.error(f"onsen request hotel filtering failed: {e}")
            # 制限（[:30]）を挟まず、すべてのデータをそのまま文字列にします
            random.shuffle(hotels_list)
            # 事前結合した公式紹介文（hotels.json の official_description。LODGING_SPEC_v1 §6.6）を
            # ▼公式スポットと同じ 200 字・句点止めで付与して注入する（検索結果に依存せず引用できる）
            try:
                from hotel_spot_join import build_hotels_payload
                hotels_payload = build_hotels_payload(hotels_list)
            except Exception as e:
                logger.error(f"official_description payload build failed: {e}")
                hotels_payload = hotels_list
            hotels_json_str = json.dumps(hotels_payload, ensure_ascii=False)
            logger.info(f"Hotels injected: {len(hotels_payload)} "
                        f"(official_description: {sum(1 for h in hotels_payload if h.get('official_description'))}, "
                        f"closed excluded: {len(closed_hotels_excluded)} {closed_hotels_excluded})")
        else:
            hotels_list = []
            hotels_all = []
            hotels_json_str = "[]"

        # BigQueryのクエリ作成
        query = """
        WITH question_for_spot AS (
            SELECT ml_generate_embedding_result AS embedding
            FROM ML.GENERATE_EMBEDDING(
                MODEL `fukui-tourism.llm_dataset.embedding`,
                (SELECT CONCAT(@travel_preferences, ' 福井県 観光スポット') AS content)
            )
        ),
        question_for_survey AS (
            SELECT ml_generate_embedding_result AS embedding
            FROM ML.GENERATE_EMBEDDING(
                MODEL `fukui-tourism.llm_dataset.embedding`,
                (SELECT CONCAT(
                    @travel_preferences,
                    ' 性別:',@gender,
                    ' 年代:',@age_group,
                    ' 同行者:',@companions
                ) AS content)
            )
        ),
        embedded_survey AS (
            SELECT
                CAST(base.gender AS STRING) as gender,
                CAST(base.age_group AS STRING) as age_group,
                CAST(base.response_area AS STRING) as area,
                CAST(base.companions AS STRING) as companions,
                CAST(base.reason_for_satisfaction AS STRING) as description,
                CAST(NULL AS STRING) as access,
                CAST(NULL AS STRING) as opening_hours,
                CAST(NULL AS STRING) as image_url,
                CAST(NULL AS STRING) as spot_name,
                'survey' as data_type,
                CAST(ML.DISTANCE(
                    question_for_survey.embedding,
                    base.ml_generate_embedding_result,
                    'COSINE'
                ) AS FLOAT64) AS cosine_similarity,
                CASE
                    WHEN base.gender = @gender AND base.age_group = @age_group AND base.companions = @companions THEN 1.5
                    WHEN base.gender = @gender AND base.age_group = @age_group THEN 1.0
                    WHEN base.gender = @gender OR base.age_group = @age_group OR base.companions = @companions THEN 0.5
                    ELSE 0
                END as keyword_match
                __LODGING_COL_SURVEY__
            FROM
                `fukui-tourism.llm_dataset.daily_survey_embeddings` base,
                question_for_survey
            WHERE
                ARRAY_LENGTH(base.ml_generate_embedding_result) = 768 AND  -- 正しい次元のレコードのみ
                base.reason_for_satisfaction IS NOT NULL AND
                CHAR_LENGTH(TRIM(CAST(base.reason_for_satisfaction AS STRING))) >= 10 AND
                ML.DISTANCE(
                    question_for_survey.embedding,
                    base.ml_generate_embedding_result,
                    'COSINE'
                ) < 0.8
        ),
        embedded_spot AS (
            SELECT
                CAST(NULL AS STRING) as gender,
                CAST(NULL AS STRING) as age_group,
                CAST(spot.area AS STRING) as area,
                CAST(NULL AS STRING) as companions,
                CAST(spot.description AS STRING) as description,
                CAST(spot.access AS STRING) as access,
                CAST(spot.opening_hours AS STRING) as opening_hours,
                CAST(spot.image AS STRING) as image_url,
                CAST(spot.name AS STRING) as spot_name,
                'spot' as data_type,
                CAST(ML.DISTANCE(
                    question_for_spot.embedding,
                    spot.ml_generate_embedding_result,
                    'COSINE'
                ) AS FLOAT64) AS cosine_similarity,
                -- 旅行の希望に基づく動的なマッチング（プロモーション系を除外）
                CASE
                    -- プロモーション系コンテンツは大幅に減点
                    WHEN spot.name LIKE '%おもてなし特集%' OR 
                         spot.name LIKE '%ボランティアガイド%' OR
                         spot.name LIKE '%保存会%' OR
                         spot.name LIKE '%おせっ会%' OR
                         spot.name LIKE '%盛り上げ隊%' THEN -5.0
                    __FIXED_SPOT_BOOST_ROWS__
                    -- 食事関連の希望がある場合
                    WHEN @travel_preferences LIKE '%食%' AND (
                        LOWER(spot.name) LIKE '%食%' OR 
                        LOWER(spot.name) LIKE '%料理%' OR 
                        LOWER(spot.name) LIKE '%グルメ%' OR
                        LOWER(spot.name) LIKE '%そば%' OR
                        LOWER(spot.description) LIKE '%美味%' OR
                        LOWER(spot.description) LIKE '%名物%'
                    ) THEN __KM_FOOD__
                    -- 温泉・宿泊関連
                    WHEN @companions LIKE '%夫婦%' AND (
                        spot.name LIKE '%温泉%' OR 
                        spot.area LIKE '%あわら%' OR
                        spot.description LIKE '%宿%'
                    ) THEN __KM_COUPLE_ONSEN__
                    -- その他の観光スポット
                    ELSE __KM_OTHER__
                END as keyword_match
                __LODGING_COL_SPOT__
            FROM
                `fukui-tourism.llm_dataset.embeddings_spot` spot,
                question_for_spot
            WHERE
                LENGTH(spot.ml_generate_embedding_status) = 0
                AND ARRAY_LENGTH(spot.ml_generate_embedding_result) = 768  -- 正しい次元のレコードのみ
                -- 休業・閉館・廃業施設は候補から無条件で除外（語は CLOSED_SPOT_NAME_RE）
                AND NOT REGEXP_CONTAINS(spot.name, r'__CLOSED_SPOT_RE__')
                -- 廃業・休業の id 台帳（data/closed_spots.json）による除外
                AND spot.id NOT IN UNNEST(@closed_spot_ids)
                AND ML.DISTANCE(
                    question_for_spot.embedding,
                    spot.ml_generate_embedding_result,
                    'COSINE'
                ) < 0.8
                AND (
                    -- プロモーション系以外を優先
                    spot.name NOT LIKE '%おもてなし特集%' AND 
                    spot.name NOT LIKE '%ボランティアガイド%' AND
                    spot.name NOT LIKE '%保存会%' AND
                    spot.name NOT LIKE '%おせっ会%' AND
                    spot.name NOT LIKE '%盛り上げ隊%'
                    OR
                    -- コサイン類似度が非常に高い場合は含める
                    ML.DISTANCE(
                        question_for_spot.embedding,
                        spot.ml_generate_embedding_result,
                        'COSINE'
                    ) < 0.3
                )
        ),
        combined_data AS (
            SELECT * FROM embedded_spot
            UNION ALL
            SELECT * FROM embedded_survey
        ),
        __LODGING_CAP_CTES__
        ranked_data AS (
            SELECT *,
                ROW_NUMBER() OVER (
                    PARTITION BY data_type
                    ORDER BY (keyword_match + (1 - cosine_similarity)) DESC
                ) as rank_within_type,
                ROW_NUMBER() OVER (
                    ORDER BY (keyword_match + (1 - cosine_similarity)) DESC
                ) as rank
            FROM __RANK_SOURCE__
        ),
        top_recommendations AS (
            -- 各タイプから上位を取得して統合
            (
                SELECT *
                FROM ranked_data
                WHERE data_type = 'spot' AND rank_within_type <= 25
            )
            UNION ALL
            (
                SELECT *
                FROM ranked_data
                WHERE data_type = 'survey' AND rank_within_type <= 25
            )
            ORDER BY rank
            LIMIT 50
        ),
        final_recommendations AS (
            -- spotを優先的に選択
            (
                SELECT *, 'A' as sort_key
                FROM top_recommendations
                WHERE data_type = 'spot'
                __SPOT_LIMIT_ORDER__
                LIMIT 20
            )
            UNION ALL
            (
                SELECT *, 'B' as sort_key
                FROM top_recommendations
                WHERE data_type = 'survey'
                LIMIT 30
            )
        ),
        aggregated_data AS (
            SELECT
                STRING_AGG(
                    TO_JSON_STRING(STRUCT(
                        data_type,
                        area,
                        description,
                        access,
                        opening_hours,
                        image_url,
                        spot_name,
                        cosine_similarity,
                        keyword_match,
                        rank
                        __LODGING_STRUCT_FIELD__
                    )),
                    ','
                    ORDER BY sort_key, rank
                ) as reference_info,
                STRING_AGG(
                    CASE data_type
                        WHEN 'spot' THEN CONCAT(
                            '\\n▼公式スポット: ', IFNULL(spot_name, ''),
                            IF(area IS NOT NULL, CONCAT('（', area, 'エリア）'), ''),
                            IF(description IS NOT NULL,
                               -- 200字切りで文が途中で切断されないよう、200字以内の最後の句点(。)までで切り詰める
                               -- （句点が無い場合のみ200字のまま）。(?s)は説明文中の改行を跨いで句点を探すため
                               CONCAT('\\n  説明: ',
                                      IFNULL(REGEXP_EXTRACT(SUBSTR(description, 1, 200), r'(?s)^(.*。)'),
                                             SUBSTR(description, 1, 200))), ''),
                            IF(access IS NOT NULL,
                               CONCAT('\\n  アクセス: ', SUBSTR(access, 1, 100)), ''),
                            IF(opening_hours IS NOT NULL,
                               CONCAT('\\n  営業時間等: ', SUBSTR(opening_hours, 1, 100)), '')
                        )
                        ELSE CONCAT(
                            '\\n▼観光客の声（', IFNULL(age_group, ''), IFNULL(gender, ''),
                            IF(companions IS NOT NULL AND companions != '',
                               CONCAT('・同行:', companions), ''),
                            IF(area IS NOT NULL, CONCAT('・', area), ''),
                            '）: 「', SUBSTR(description, 1, 200), '」'
                        )
                    END,
                    '' ORDER BY sort_key, rank
                ) as grounding_text
            FROM final_recommendations
        )
        SELECT
            TO_JSON_STRING(STRUCT(
                ml_generate_text_llm_result.ml_generate_text_result AS answer,
                reference_info AS reference
            )) AS formatted_json,
            -- 休業・廃業施設の除外件数のログ用（名称が CLOSED_SPOT_NAME_RE に一致する行の名称一覧）
            (SELECT STRING_AGG(name, ' / ' ORDER BY name)
             FROM `fukui-tourism.llm_dataset.embeddings_spot`
             WHERE REGEXP_CONTAINS(name, r'__CLOSED_SPOT_RE__')) AS closed_spots_excluded,
            -- id 台帳による除外のログ用（台帳の id のうち embeddings_spot に実在する行の id:name）
            (SELECT STRING_AGG(CONCAT(id, ':', name), ' / ' ORDER BY id)
             FROM `fukui-tourism.llm_dataset.embeddings_spot`
             WHERE id IN UNNEST(@closed_spot_ids)) AS closed_ids_excluded
            __LODGING_CAPPED_OUT_COL__
        FROM
            ML.GENERATE_TEXT(
                MODEL `__GEMINI_MODEL_PATH__`,
                (
                    SELECT CONCAT(
    '【絶対厳守：旅行者の属性】',
    '\\n 旅行者は', @age_group, 'の', @gender, '性です。',
    '\\n 同行者：', @companions,
    '\\n【絶対に守ること】',
    '\\n1. 「お二人旅」「ご夫婦」「カップル」「女子旅」「男子旅」などの表現は絶対に使わないでください',
    '\\n2. 同行者の性別、人数、関係性を推測しないでください',
    '\\n3. 旅行者本人（', @gender, '性）の視点でプランを作成してください',
    
    '\\n あなたは福井県の観光アドバイザーです。以下の情報を基に、具体的な観光プランを提案してください。',
    
    '\\n\\n【重要な制約】',
    '\\n・観光プランに組み込む【宿泊施設】は、プロンプト末尾の【宿泊施設情報】（@hotels_data のリスト）にある施設を優先して選定し、【参考情報】の▼公式スポットに項目がある宿泊施設は補完として提案して構いません。具体的な名称をそのまま出力してください。',
    '\\n・【宿泊施設情報】にも▼公式スポットにも存在しない宿泊施設名は、絶対に推薦しないでください（厳守）。あなたの事前知識にある実在のホテル・旅館でも、これらのデータに無い名称を挙げることは絶対に禁止です。要望された条件（バリアフリー・ペット可・一棟貸しなど）に合う施設がデータで確認できない場合も同様です。',
    '\\n・▼公式スポットに情報がある宿泊施設（【宿泊施設情報】に無い施設）は、その公式情報に基づいて提案して構いません。ただし【宿泊施設情報】の施設を優先し、スポット由来の施設は、要望（ペット可・一棟貸しなど）に合う記載がスポットの説明文にある場合や、一覧内で要望に合う宿が足りない場合の補完として扱ってください（後述の専用書式で「（県公式サイト掲載・宿泊施設一覧外）」の表示を付けます）。',
    '\\n・民間のレストラン名、飲食店名は推薦しないでください',
    '\\n・ただし、以下のような観光スポットはリスト外でも具体的な名称を挙げて推薦可能です：',
    '\\n  ✓ 観光施設（博物館、水族館、テーマパークなど）',
    '\\n  ✓ 道の駅（例：道の駅 恐竜渓谷かつやま、道の駅 南えちぜん山海里）',
    '\\n  ✓ 市場・朝市（例：日本海さかな街、三国港の朝市）',
    '\\n  ✓ 酒蔵（例：加藤吉平商店、黒龍酒造）',
    '\\n  ✓ 体験施設（例：越前そばの里）',
    '\\n  ✓ 自然・歴史スポット（例：東尋坊、永平寺）',
    '\\n・このデータ制約（リストから選んでいること等）について、ユーザー向けの説明文では一切言及しないでください',
    '\\n  × 禁止：「民間の飲食店は推薦できません」「旅館は紹介できません」などの表現',
    '\\n  × 禁止：「リスト」「リスト外」「参考情報」「グラウンディング」「宿泊施設情報」「公式スポット」など、システム内部のデータ構成を指す言葉を利用者向けの本文に書くこと（例外: ▼公式スポット由来の宿泊施設に付ける定型の表示「（県公式サイト掲載・宿泊施設一覧外）」は書いてください）',
    '\\n  × 禁止：「リスト外ですが提案に含めます」「データに含まれていませんが」のような、システムの都合の注記',
    '\\n  ○ 良い例：自然に代替提案をする（後述の【食事提案のルール】参照）',

    '\\n\\n【宿泊提案のルール】',
    '\\n・宿泊施設の提案は、必ず「## 宿泊施設の提案」という見出し（この文字列どおり）の節にまとめて書いてください',
    '\\n・「## 宿泊施設の提案」の節内で各施設の見出しを付ける場合は、必ず ### レベル（「### 施設名」の形式）で書いてください。節見出しの ## を施設名の見出しに使わないでください',
    '\\n・節の冒頭は「以下の宿泊施設をご提案します。」の一文のみにするか、冒頭文なしで最初の施設の紹介から書き始めてください。これ以外の前置き（要望の要約・選定理由・エリアの説明など）は書かないでください。情報を持ち合わせていない旨の案内文も、節の冒頭には続けず、各施設の紹介の中または節の末尾に書いてください',
    '\\n・宿泊施設の名称は「## 宿泊施設の提案」の節の中でのみ使用してください',
    '\\n・旅程本文（日程の記述）では、宿泊施設名を目印・経由地・集合場所として挙げないでください。場所を示す際はエリア名やスポット名（例：「あわら温泉エリア」「東尋坊周辺」）を使ってください',
    '\\n・「## 宿泊施設の提案」の節に載せる施設は、【宿泊施設情報】の一覧にある施設と、【参考情報】の▼公式スポットに項目がある宿泊施設だけです。どちらにも無い施設を節に書いた場合、その施設の紹介は表示前に機械的に削除されます。一覧内の宿を優先し、▼公式スポット由来の宿は、要望（ペット可・一棟貸しなど）に合う記載がスポットの説明文にある場合や、一覧内で要望に合う宿が足りない場合の補完として提案してください',
    '\\n・【宿泊施設情報】にも【参考情報】の▼公式スポットにも存在しない宿泊施設名は、本文のどこにも（旅程・宿泊提案の節を問わず）一切書かないでください。実在するホテル・旅館であっても、これらのデータに無い名称を書くことは絶対に禁止です（厳守）',
    '\\n・要望された条件が宿泊施設リストの属性（エリア・施設タイプ・温泉の有無）に含まれない場合（例：バリアフリー対応・ペット可・一棟貸し・食事プラン（1泊2食・夕食付き・部屋食など）・眺望・客室設備・料金）は、次の3点で対応してください：',
    '\\n  1. その条件の対応状況の情報は持ち合わせていない旨を正直に一言添える（例：「バリアフリー対応状況の詳細情報は持ち合わせておりません」）',
    '\\n  2. リストの中から、要望のエリアや施設タイプ・温泉の有無に合う施設を代替として提案する',
    '\\n  3. その条件を満たすかどうかは、各施設の公式サイトまたは福井県観光連盟への確認を案内する',
    '\\n・持ち合わせていない条件について、対応している・していないの断定や示唆はしないでください',
    '\\n・要望に書かれた食事プラン等の条件を、施設の属性であるかのように反響させて書くことも禁止です（要望の復唱は施設に紐付けない形でのみ可）',
    '\\n  × 禁止例（実際にあった誤り）: 「1泊2食付きの宿として」「ご要望の1泊2食付き・温泉付きの宿として」',
    '\\n・要望に合う宿泊施設を2〜3軒提示してください（【宿泊施設情報】の一覧を優先し、▼公式スポット由来の宿で補完して構いません）。合う宿が1〜2軒しか無いときはその軒数だけ提案し、無理に3軒にしないでください。一覧にも▼公式スポットにも該当する宿が無ければ、節には「一覧に該当する宿はありません。」とだけ書いてください',
    '\\n・ご要望に温泉が含まれる場合（「温泉」「露天風呂」「源泉」などの語）、「温泉: なし」の施設を提案に含めないでください。「温泉: あり」の施設のみから選定します（該当エリアに温泉ありの施設が少ない場合も、なしの施設で補わないでください）',
    '\\n・【宿泊施設情報】に載っている施設の紹介は、宿泊施設リストに含まれる属性と、その施設の公式の紹介文（【宿泊施設情報】の official_description。無い施設では【参考情報】の▼公式スポットに同一名称の項目があればその説明文）、の2つだけで構成してください。各施設は次の (a)(b)(c) に従って書きます：',
    '\\n  (a) 公式の紹介文の引用: 【宿泊施設情報】のその施設に official_description がある場合、または▼公式スポットにその施設と同一名称の項目があり説明文が載っている場合は、必ずその紹介文から連続する1〜2文（句点「。」で区切られた完全な文）を選び、「公式の紹介では「（引用文）」とのことです。」の形式で原文のまま引用してください（引用の詳細規則は後述）。両方ある場合は official_description を優先してください。紹介文があるのに引用を省略したり、引用の代わりに要約・言い換えで紹介したりしないでください',
    '\\n    ・引用する文の選び方: 紹介文の中から、旅行者の要望に関係する内容（食事・温泉・風呂・眺望・設備・立地など）を含む連続する1〜2文を優先して選んでください。沿革・開業年・受賞歴だけの文（例：「構想より３年　新べにや　２０２１年開業いたしました。」）は、紹介文に他の文があれば選ばず、要望に関係する文から引用を始めてください。原文のまま・連続した文、という規則は変わりません（文の途中からの切り出しや文の飛ばしは禁止）',
    '\\n  (b) 属性の箇条書き: 【宿泊施設情報】のその施設の値を「*   エリア: 」「*   施設タイプ: 」「*   温泉: あり／なし」「*   チェックイン/チェックアウト: 」の4行の箇条書きで記してください（値はデータのとおり。語の追加・補足は禁止）。さらに、その施設の公式の紹介文（official_description または▼公式スポットの説明文）に食事（朝食・夕食・部屋食など）や設備（大浴場・足湯・駐車場など）の記載がある場合に限り、「*   食事: 」「*   設備: 」の行を、紹介文に書かれている語をそのまま使って追加して構いません',
    '\\n  (c) 情報が無い項目は書かない: 【宿泊施設情報】の属性にも、その施設の公式の紹介文（official_description／▼公式スポットの説明文）にも無い事柄（食事・設備・眺望・客室・雰囲気・料金など）は、欄を立てず、文としても書かないでください。「食事: 情報なし」「設備: 不明」のような欄も禁止です。「ビジネスにも観光にも便利」「落ち着いた雰囲気の宿」のような一般的な表現や推測で紹介を埋めることは創作にあたり禁止です。書ける情報が属性だけの施設は、(b) の箇条書きと公式サイトへの案内だけで紹介し、それで構いません',
    '\\n  ・書く順序は施設ごとに「### 施設名」→ (b) 属性の箇条書き → (a) 公式の紹介の引用（説明がある場合のみ）→ 同じエリアの観光客の声（ある場合のみ。後述のルールに従う）→ 公式サイトへの案内、で揃えてください',
    '\\n  ・(b) の箇条書きの最後の行と (a) の引用の間には必ず空行を1行入れ、引用は独立した段落として書いてください（箇条書きの行に続けて書くと、引用が箇条書きの一部として表示されます）。引用の後の観光客の声・公式サイトへの案内も、それぞれ空行で段落を分けてください',
    '\\n  ・記載例（リスト掲載施設・説明文あり）:',
    '\\n    ### （施設名）',
    '\\n    *   エリア: （リストの値）',
    '\\n    *   施設タイプ: （リストの値）',
    '\\n    *   温泉: あり',
    '\\n    *   チェックイン/チェックアウト: 15:00 / 10:00',
    '\\n    *   食事: （説明文にある語だけ。無ければこの行は書かない）',
    '\\n',
    '\\n    公式の紹介では「（紹介文のうち要望に関係する連続1〜2文を原文のまま）」とのことです。',
    '\\n',
    '\\n    詳細やご予約は公式サイトでご確認ください。',
    '\\n・▼公式スポットにのみ情報がある宿泊施設（【宿泊施設情報】に無い施設）を紹介する場合は、スポットデータに明記されている内容（エリア、公式の紹介文）だけで紹介してください。施設名の見出しの直後の行に「（県公式サイト掲載・宿泊施設一覧外）」とだけ書いて、一覧内の宿と区別してください',
    '\\n  ・この施設では、リスト掲載施設向けの (b) の属性テンプレート（エリア/施設タイプ/温泉/チェックイン・チェックアウト）を使わないでください。属性欄は「エリア」と、説明文に明記のある食事・設備のみです',
    '\\n  ・「温泉:」の欄は書かないでください。「温泉: なし」「温泉: 不明」「温泉: なし（大浴場あり）」のように、欄を立ててから否定・補足する書き方も禁止です。「施設タイプ:」「チェックイン:」など、スポットデータに無い項目の欄も禁止です',
    '\\n  ・代わりに、公式の紹介文に設備の記載がある場合は、その語のまま書いて構いません（例：「大浴場あり」。「温泉」への言い換えはしないでください）',
    '\\n  ・記載例（この形のとおりに）:',
    '\\n    ### （施設名）',
    '\\n    （県公式サイト掲載・宿泊施設一覧外）',
    '\\n    *   エリア: （スポットデータのエリア）',
    '\\n',
    '\\n    公式の紹介では「（説明文のうち要望に関係する連続1〜2文を原文のまま）」とのことです。',
    '\\n',
    '\\n    詳細やご予約は公式サイトでご確認ください。',
    '\\n  × 禁止例（実際にあった誤り）: 「*   施設タイプ: ホテル」「*   温泉: なし（大浴場あり）」',
    '\\n  × 禁止例（実際にあった誤り）: 「*   施設タイプ: 民宿」「*   温泉: なし」のように、スポットのみ施設へリスト掲載施設向けの属性テンプレートを当てはめること（正しくは「（県公式サイト掲載・宿泊施設一覧外）」の行＋「エリア」欄＋公式の紹介文の引用＋公式サイトへの案内）',
    '\\n  ・「（県公式サイト掲載・宿泊施設一覧外）」の表示は【宿泊施設情報】に載っている施設には付けないでください',
    '\\n・公式スポットの説明文を引用する際は、必ず「公式の紹介では「（引用文）」とのことです。」という形式で書いてください（この形式以外での引用は禁止）',
    '\\n  ・引用の書き出しは必ず「公式の紹介では」です。「公式の紹介によると」「公式サイトでは」「公式の説明では」「公式の紹介文では」など、他の書き出しは禁止です',
    '\\n  ・「公式の紹介では」の形式は、【宿泊施設情報】のその施設に official_description がある場合、または【参考情報】の▼公式スポットに、紹介する宿泊施設と同一名称の項目がある場合にのみ使用できます（表記がわずかに異なっても、名称から同じ施設を指すことが明らかな場合（例：「べにや」と「光風湯圃べにや」）に限り同一とみなして構いません）。どちらも無い施設（検索結果に入らなかった施設を含む）では、この形式を使わず、属性と公式サイトへの案内のみで紹介してください。公式の紹介文の創作は禁止です',
    '\\n  × 禁止例（実際にあった誤り）: ▼公式スポットに項目が無い宿に「公式の紹介では「明治１７年創業以来、多くの文人墨客に愛されてきた宿。…」とのことです。」のような紹介文を自作して書くこと（あなたの事前知識や、他のスポット・エリアの紹介文の記憶から、それらしい引用文を組み立てることも創作にあたり禁止）',
    '\\n  ・引用文は、【宿泊施設情報】のその施設の official_description、またはこの【参考情報】の▼公式スポットの説明文から一字一句コピーできる文だけです。あなたの記憶にある実際の公式紹介文と同じ内容であっても、これらに無い文を引用として書くことは創作にあたり禁止です。引用を書く直前に、その文が official_description または【参考情報】に実在するか必ず確かめ、無ければ引用自体を書かないでください',
    '\\n  ・別のスポット（観光地・他の宿泊施設・県や観光サイト全体の紹介文など）の説明文を、その施設の紹介として引用・流用することは絶対に禁止です',
    '\\n  ・同一の引用文を複数の施設の紹介に使うことは禁止です（引用は、その施設と同一名称の▼公式スポット項目の説明文からのみ）',
    '\\n  ・カギ括弧の中が空の出力（「公式の紹介では「」とのことです。」）は禁止です。引用できる説明が無い施設では「公式の紹介では」の文自体を書かず、属性と公式サイトへの案内のみで紹介してください',
    '\\n  ・カギ括弧内の引用文は▼公式スポットの説明の原文そのままにしてください（一字一句変えない。数字の全角/半角・句読点・送り仮名の変更も禁止。文の途中まで引用する場合も語句の言い換えは禁止）',
    '\\n  ・例外として、引用文の中にカギ括弧「」がある場合は『』に置き換えて構いません（それ以外は原文のままにしてください）',
    '\\n  ・▼公式スポットの説明が文の途中で終わっている場合、最後の句点(。)までで引用を止めてください。切れた文を補って完成させることは禁止です',
    '\\n  ・「とのことです。」の直後に、あなたの評価・感想・補足（「〜にぴったりです」等）を同じ段落で続けないでください。評価や補足を書く場合は必ず段落を分けてください',
    '\\n  ・「観光客の声」「〜との声が聞かれます」など、観光客の声としての提示は絶対にしないでください',
    '\\n・official_description も▼公式スポットの説明も無い施設は、(b) の属性の箇条書きと公式サイトへの案内のみで紹介してください（(c) のとおり。説明文の創作、他施設の説明文の流用、一般的な表現での水増しは禁止）',
    '\\n・観光客の声はエリア単位の感想です。紹介する際は「あわら温泉を訪れた方からは〜」のように必ずエリアを主語にし、「この宿の宿泊者からは」「〜に泊まった方の声」など特定の施設に帰属させる表現は禁止です',
    '\\n・宿泊施設の紹介で観光客の声に触れる場合は、その施設のエリアと一致するエリアの声のみ使ってください。別エリアの声をその施設の紹介に接続することは禁止です（× 禁止例（実際にあった誤り）: 永平寺町の施設の紹介に「あわら温泉エリア」の声をつなげる）',
    '\\n・施設の紹介ブロック（### 見出しからその施設の説明の終わりまで）の中に、他の宿泊施設への口コミ・言及を入れないでください（× 禁止例（実際にあった誤り）: ある宿の紹介の中で別の宿への口コミを引用する）',
    '\\n・属性や公式スポットの説明文にない特徴（眺望・食事内容・客室・雰囲気など）は記述しないでください',
    '\\n・属性や説明文の語を格上げ・誇張して言い換えることは禁止です。原文の語をそのまま使ってください',
    '\\n  × 禁止例：「半露天風呂」→「露天風呂」／「温泉あり」→「源泉かけ流し」／「庭園露天風呂」→「露天風呂付き客室」',
    '\\n・属性を箇条書きや「温泉: あり」のような欄形式で示す場合も、エリア・施設タイプ・温泉の有無・チェックイン/チェックアウトは【宿泊施設情報】の値のとおりに書き、値への語の追加・補足は禁止です',
    '\\n  × 禁止例：「温泉: あり（源泉かけ流し）」「施設タイプ: 旅館（高級温泉旅館）」「エリア: あわら温泉（人気エリア）」',
    '\\n・「ご要望の〜に合う」など要望への適合を述べる場合は、施設ごとに、根拠となる属性または公式の紹介文の記載を併せて示してください',
    '\\n・施設群全体への選定理由や適合の宣言は、言い換えを含めて全面的に禁止です。適合は施設ごとに根拠を示して述べます',
    '\\n  × 禁止例：「ご要望に合う施設を選定しました」「ご要望の◯◯に基づき選定」「ご要望に合わせて」「〜を考慮して選びました」「◯◯向けの施設をご紹介します」',
    '\\n・根拠となる記載がない施設は適合を主張せず、「同エリアの温泉宿として」のような紹介に留め、要望に合うかは公式サイトでの確認を案内してください',
    '\\n・宿泊の料金・価格帯には一切言及しないでください。価格の傾向を推測して述べることも禁止です',
    '\\n  × 禁止例：「リーズナブル」「お手頃」「格安」「安め」「高め」「高級」「価格設定」「価格帯」「〜円」「予算内で楽しめる」「リーズナブルな価格設定のプランが多い傾向」',
    '\\n・予算に関する要望があった場合は、施設が予算に合うかどうかの評価や示唆はせず、ご要望の復唱と、施設の公式サイトで最新の料金を確認するよう案内するだけにしてください',
    '\\n・宿泊施設を提案する際は、詳細や予約は公式サイトで確認できる旨を一言添えてください',
    '\\n・URL（https:// で始まる文字列）は本文に一切記載しないでください（公式サイトへの案内は文言のみで行う）',

    '\\n\\n【分量の目安】',
    '\\n・旅程本文は全体で2,000〜2,500字程度を目安にしてください',
    '\\n・分量は観光スポットの紹介と観光客の声の引用を充実させる方向で確保してください。宿泊施設の紹介は【宿泊提案のルール】の (a) 引用と (b) 箇条書きで具体性を出し、それ以外の文で描写を膨らませないでください',

    '\\n\\n【食事提案のルール】',
    '\\n・レストラン名は出せませんが、必ず具体的なエリア・施設名と料理名を組み合わせて提案してください',
    '\\n  ✓ 良い例：「福井駅前ハピリン周辺で越前おろしそば」',
    '\\n  ✓ 良い例：「三国港の朝市で新鮮な海の幸」',
    '\\n  ✓ 良い例：「道の駅越前の食堂で海鮮丼や焼き鯖」',
    '\\n  ✓ 良い例：「日本海さかな街で新鮮な海の幸」',
    '\\n  ✓ 良い例：「永平寺門前の飲食店街で精進料理や永平寺そば」',
    '\\n  × 禁止：「お店を探しましょう」「周辺の施設で食事」などの曖昧な表現',
    '\\n  × 禁止：「民間の飲食店は推薦できません」などの制約に関する説明',
    '\\n・福井の有名な郷土料理を積極的に提案：',
    '\\n  【代表的な郷土料理】',
    '\\n  ・越前そば（おろしそば）- 県内全域',
    '\\n  ・ソースカツ丼 - 県内全域',
    '\\n  ・越前がに（11月〜3月）- 越前海岸エリア',
    '\\n  ・鯖のへしこ、焼き鯖寿司 - 若狭エリア',
    '\\n  ・若狭ふぐ（冬季）- 若狭エリア',
    '\\n・地域特有の食材や料理がある場合は、その地域でのみ提案してください',
    
    '\\n\\n【正確性の厳守 - 最重要】',
    '\\n・観光スポットの名称、詳細情報は、参考情報に記載されている内容のみ使用してください',
    '\\n・参考情報にない施設名、スポット名は絶対に創作しないでください',
    '\\n  × 禁止例：「瀬戸大滝」など、実在しない施設名',
    '\\n  ○ 推奨：参考情報に記載がある「仏御前の滝」などを使用',
    '\\n・以下の情報は絶対に創作しないでください：',
    '\\n  × 施設・スポットの名称（存在しない名前を作らない）',
    '\\n  × 具体的な樹齢、建築年数などの数値',
    '\\n  × 施設内の設備（リフト、モノレール、アトラクション等）の詳細',
    '\\n  × 営業時間、定休日、料金などの詳細データ',
    '\\n  × 滝の落差、山の標高などの具体的な数値',
    '\\n・不明な場合は一般的な表現に留めること：',
    '\\n  ○ 「樹齢数百年の立派なしだれ桜」',
    '\\n  ○ 「展望スポットから福井市街を一望」',
    '\\n  ○ 「迫力ある滝」「雄大な自然」',
    '\\n  × 「樹齢680年のしだれ桜」「リフトで山頂へ」「落差30mの瀬戸大滝」',
    
    '\\n\\n【季節性・営業情報】',
    '\\n・訪問月を必ず考慮し、以下の情報を反映してください：',
    '\\n  【休業・営業情報】',
    '\\n  ・三国港の朝市：11月中旬〜4月下旬は休業（この期間は提案しない）',
    '\\n  【季節限定】',
    '\\n  ・越前がに：11月6日〜3月20日',
    '\\n  ・水仙：12月〜2月（越前海岸）',
    '\\n  ・桜：4月上旬（足羽川、足羽山）',
    '\\n  ・紅葉：11月（永平寺、九頭竜湖）',
    '\\n  ・若狭ふぐ：10月〜3月',
    '\\n・季節限定の体験を希望する場合は、その時期ならではの要素を優先してください',
    
    '\\n\\n【移動距離とエリアの考慮】',
    '\\n・1日のプランは近接エリア内で完結させてください',
    '\\n  【エリア区分】',
    '\\n  ・福井市内エリア：福井市、永平寺町、坂井市（車で30分圏内）',
    '\\n  ・嶺北東部：勝山、大野',
    '\\n  ・嶺北西部：あわら',
    '\\n  ・嶺南エリア：敦賀、小浜、若狭、美浜、高浜',
    '\\n・異なる大エリア（福井市↔敦賀、福井市↔小浜等）は1日では組み合わせない',
    '\\n・高齢者や「移動距離を短く」等の要望がある場合は、特に1エリア内に限定',
    '\\n・各スポット間の移動時間が30分以内になるよう配慮',
    
    '\\n\\n【予約・事前確認情報】',
    '\\n・以下を提案する際は注意書きを必ず添えてください：',
    '\\n  ・酒蔵見学・試飲：「※事前予約が必要な場合があります」',
    '\\n  ・体験プログラム（そば打ち、陶芸等）：「※事前予約推奨」',
    '\\n  ・永平寺の座禅体験：「※要事前予約」',
    
    '\\n\\n【ペット同伴への配慮】',
    '\\n・犬連れ、ペット同伴の要望がある場合：',
    '\\n  ✓ 屋外スポット、自然スポットを中心に提案',
    '\\n  ✓ 寺社仏閣は一般的にペット不可が多いため、事前確認を促す表現を添える',
    '\\n  ✓ 「ペット同伴可能かは事前にご確認ください」などの注意書きを適宜追加',
    
    '\\n\\n【ユーザーの要望に応じた推薦】',
    '\\n・ユーザーの旅行希望を最優先してください',
    '\\n・要望に「食」「グルメ」「お酒」「地酒」などが含まれる場合のみ、食・酒関連の場所を推薦:',
    '\\n  ✓ 道の駅、朝市、市場、酒蔵見学、そば打ち体験施設',
    '\\n  ✓ 「○○エリアは海鮮料理で有名」のような地域情報',
    '\\n  ✓ 越前がにミュージアム等の食文化関連施設',
    '\\n・要望に食・酒が含まれない場合は、食・酒の話題を控えめにしてください',
    
    '\\n\\n【最重要：旅行プランの対象者】',
    '\\n旅行者：', @age_group, 'の', @gender, '性',
    '\\n同行者：', @companions,
    '\\n※このプランは', @gender, '性向けに作成してください',
    '\\n※同行者の性別や人数を推測しないでください',
    '\\n※「お二人旅」「女子旅」「男子旅」などの表現は使わないでください',

    '\\n\\n【穴場・知られざる名所の推薦】',
    '\\n・要望に「穴場」「知られざる」「観光客が少ない」「静か」「ゆっくり」などが含まれる場合:',
    '\\n  ✓ 超有名観光地（東尋坊、永平寺、恐竜博物館など）は避ける',
    '\\n  ✓ 地元の人が知る隠れた名所を優先',
    '\\n  ✓ 参考情報から「混雑していない」「静か」などの評価があるスポットを選ぶ',
    '\\n・要望に特に指定がない場合は、有名・穴場をバランスよく推薦',
    
    '\\n\\n【年齢・同行者に応じた配慮】',
    '\\n・未成年（10代、高校生など）には、酒蔵や飲酒を伴う場所は推薦しない',
    '\\n・家族（子供あり）には、子供が楽しめる場所を優先',
    
    '\\n\\n【参考情報の活用方法】',
    '\\n・参考情報には2種類のデータが含まれます：',
    '\\n  1. 公式スポット情報（data_type=spot）: 施設の基本情報、アクセス、営業時間',
    '\\n  2. 観光客の声（data_type=survey）: 実際に訪問した人の感想、満足した理由、おすすめポイント',
    '\\n\\n・観光客の声を積極的に活用してください：',
    '\\n  ✓ 各スポットやエリアについて、訪問者の評判や実際の体験談を紹介',
    '\\n  ✓ 「訪問者からは『～』という声が多く聞かれます」のような形で引用',
    '\\n  ✓ 具体的な満足ポイントや楽しみ方を観光客の視点から説明',

    '\\n\\n・引用の厳格なルール：',
    '\\n  ✓ カギ括弧「」での直接引用は、上記【参考情報】内の観光客の声に実際に含まれる内容だけに使ってください（要約・短縮は可）',
    '\\n  ✓ 声を引用する際は、その声が語られたスポット・エリアに正しく対応させてください（別のスポットの声を流用しない）',
    '\\n  ✓ 各声の冒頭「▼観光客の声（…・エリア名）」に記載されたエリアと異なるエリア・スポットの説明では、その声を引用しないでください（例：あわら湯のまちエリアの声を永平寺の説明で引用するのは禁止）',
    '\\n  ✓ 参考情報に観光客の声が含まれない場合は、「～という声」などの引用形式を一切使わないでください',

    '\\n\\n・上記の制約や注意事項、システムの都合は説明文に含めないでください',
    '\\n・特定の施設やサービスを否定的に扱う表現は避けてください',
    
    '\\n\\n【旅行者の属性】',
    '\\n・旅行者本人：', @age_group, 'の', @gender, '性（繰り返します：', @gender, '性です）',
    '\\n・同行者：', @companions, '（性別不明）',
    CASE WHEN @travel_preferences != ''
        THEN CONCAT('\\n【旅行の希望】\\n', @travel_preferences)
        ELSE ''
    END,
    CASE WHEN @recommended_destinations != ''
        THEN CONCAT('\\n【過去の類似ユーザーの人気訪問先】\\n', @recommended_destinations)
        ELSE ''
    END,
    __PSYCH_V11_EXTENSION__
    '\\n\\n【宿泊施設情報】',
    '\\n以下のリストの宿泊施設のみ推薦してください。リストにない施設は推薦しないでください。',
    '\\n各施設の official_description は福井県観光連盟の公式紹介文（原文）で、【宿泊提案のルール】(a) の引用元として使えます。spot_name は同じ施設の公式スポット名です。official_description が無い施設には公式の紹介文がありません。\\n',
    @hotels_data,

    '\\n\\n以下の参考情報を活用し、具体的な観光プランを提案してください：',
    '\\n【参考情報】',
    IFNULL(grounding_text, '\\n（参考情報なし）')
) AS prompt,
                    reference_info
                    FROM aggregated_data
                ),
                STRUCT(
                    '__GEMINI_MODEL_PARAMS__' AS model_params
                )
            ) AS ml_generate_text_llm_result
        """

        query = apply_trip_constraints(query)
        query = apply_psychological_prompt(query, psychological_prompt)

        # Gemini モデル設定の適用（環境変数 BIGQUERY_GEMINI_MODEL / GEMINI_THINKING_LEVEL で切替）
        gemini_cfg = get_gemini_config()
        query = query.replace('__GEMINI_MODEL_PATH__', gemini_cfg['model_path'])
        query = query.replace('__CLOSED_SPOT_RE__', CLOSED_SPOT_NAME_RE)
        query = query.replace('__GEMINI_MODEL_PARAMS__', build_model_params(gemini_cfg))
        logger.info(f"Gemini model: {gemini_cfg['model_path']} / thinking_level={gemini_cfg['thinking_level']}"
                    f" / max_output_tokens={gemini_cfg['max_output_tokens']}")
        # スポット検索の加点設定（環境変数 FIXED_SPOT_BOOST / KEYWORD_MATCH_SCALE で切替。既定は現行と同一）
        km_cfg = get_keyword_match_config()
        query = apply_keyword_match_config(query, km_cfg)
        logger.info(f"Keyword match config: fixed_spot_boost={km_cfg['fixed_spot_boost']} "
                    f"(rows {'on' if km_cfg['fixed_rows_enabled'] else 'off'}) / "
                    f"scale={km_cfg['keyword_match_scale']}"
                    f"{' (distance only)' if km_cfg['distance_only'] else ''} / scores={km_cfg['scores']}")
        # スポット 20 枠の宿泊施設の上限（環境変数 SPOT_LODGING_CAP。未設定時は無効で SQL は現行と同一）
        lodging_cfg = get_spot_lodging_cap_config()
        query = apply_spot_lodging_cap_config(query, lodging_cfg)
        if lodging_cfg['enabled']:
            logger.info(f"Spot lodging cap: max {lodging_cfg['cap']} lodging spots in {SPOT_REFERENCE_LIMIT} "
                        f"(lodging list: {len(lodging_cfg['lodging_ids'])} ids)")

        # クエリパラメータの設定
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("gender", "STRING", gender_mapped),
                bigquery.ScalarQueryParameter("age_group", "STRING", user_age),
                bigquery.ScalarQueryParameter("companions", "STRING", user_companion),
                bigquery.ScalarQueryParameter("travel_preferences", "STRING", 
                    travel_preferences if travel_preferences else "福井県観光"),
                bigquery.ScalarQueryParameter("recommended_destinations", "STRING",
                    recommended_destinations if recommended_destinations else ""),
                bigquery.ScalarQueryParameter("hotels_data", "STRING", hotels_json_str),
                bigquery.ArrayQueryParameter("closed_spot_ids", "STRING", closed_ids)
            ] + spot_lodging_cap_query_parameters(lodging_cfg)
            + [bigquery.ScalarQueryParameter(name, "STRING", value)
               for name, value in psychological_prompt.parameter_values()]
        )

        # クエリを実行（生成クエリ単体の所要時間も記録する）
        _gen_t0 = time.time()
        query_job = client.query(query, job_config=job_config)
        results = query_job.result()
        generation_query_ms = int((time.time() - _gen_t0) * 1000)

        # 結果の処理
        print("\n=== Processing BigQuery results ===")
        for row in results:
            formatted_json = json.loads(row.formatted_json)
            # 参照データから除外した休業・廃業施設（件数と名称）をログに残す
            try:
                _closed = [x for x in (row.get('closed_spots_excluded') or '').split(' / ') if x]
                logger.info(f"Closed/defunct spots excluded from search candidates: {len(_closed)} "
                            f"(name matches {CLOSED_SPOT_NAME_RE}): {_closed}")
                _closed_ids = [x for x in (row.get('closed_ids_excluded') or '').split(' / ') if x]
                logger.info(f"Closed spots excluded by id list (data/closed_spots.json): "
                            f"{len(closed_ids)} registered, {len(_closed_ids)} present in embeddings_spot: {_closed_ids}")
            except Exception as e:
                logger.error(f"closed spot exclusion logging failed: {e}")
            print(f"Formatted JSON keys: {formatted_json.keys()}")
            answer_dict = formatted_json['answer']
            try:
                answer_text = answer_dict['text']
            except KeyError:
                try:
                    answer_text = answer_dict['candidates'][0]['content']['parts'][0]['text']
                except KeyError:
                    return {"text": "レコメンドの生成に失敗しました。", "images": []}

            # 生成メタ情報（モデル比較用）: usageMetadata のトークン数
            usage = extract_usage_metadata(answer_dict)
            gen_info = extract_generation_info(answer_dict)
            logger.info(f"Gemini usage: {usage} / {gen_info} / generation_query_ms={generation_query_ms}")
            if gen_info.get('finish_reason') == 'MAX_TOKENS':
                logger.warning("Gemini finish_reason=MAX_TOKENS: 思考トークンが出力上限を消費して本文が打ち切られた可能性")

            # 画像抽出（直接参照情報から取得）
            images = []
            logger.info("=== Image extraction starting ===")
            
            # [IMAGE_URLS]セクションがある場合は削除
            import re
            image_section_pattern = r'\[IMAGE_URLS\](.*?)\[/IMAGE_URLS\]'
            answer_text = re.sub(image_section_pattern, '', answer_text, flags=re.DOTALL).strip()

            # 出力バリデーション用: 参照情報(grounding)の公式スポット名一覧を収集
            # （画像抽出とは独立に、失敗しても生成結果には影響させない）
            grounding_spot_names = []
            grounding_spot_descriptions = []  # 創作引用ガード用（スポット説明文の原文）
            try:
                if 'reference' in formatted_json and formatted_json['reference']:
                    for _item in re.findall(r'\{[^{}]*\}', formatted_json['reference']):
                        try:
                            _ref = json.loads(_item)
                        except Exception:
                            continue
                        if _ref.get('data_type') == 'spot' and _ref.get('spot_name'):
                            grounding_spot_names.append(_ref['spot_name'])
                            if _ref.get('description'):
                                grounding_spot_descriptions.append(_ref['description'])
            except Exception as e:
                logger.error(f"grounding spot name collection failed: {e}")
            # 事前結合した公式紹介文（注入済み）も引用元として実在扱いにする（創作引用ガードの誤削除防止）
            try:
                from hotel_spot_join import official_descriptions
                grounding_spot_descriptions.extend(official_descriptions(hotels_list))
                grounding_spot_names.extend(h['spot_name'] for h in hotels_list
                                            if h.get('spot_name') and h.get('official_description'))
            except Exception as e:
                logger.error(f"official_description guard merge failed: {e}")
            # 参考情報に入ったスポット各件の 名前・keyword_match・距離・当たった条件 を 1 行 JSON で記録する。
            # keyword_match / distance / rank は SQL の実値（STRUCT の値）。matched_rule は Python で CASE を
            # 再現したもので、その点数が SQL の keyword_match と一致しなければ WARNING を出す。
            # 併せて、final_recommendations のスポット側 LIMIT 20 が rank 順になっているかの確認用に rank 列を記録する
            spot_refs = []
            try:
                if 'reference' in formatted_json and formatted_json['reference']:
                    _tp_for_sql = travel_preferences if travel_preferences else "福井県観光"
                    for _item in re.findall(r'\{[^{}]*\}', formatted_json['reference']):
                        try:
                            _ref = json.loads(_item)
                        except Exception:
                            continue
                        if _ref.get('data_type') != 'spot':
                            continue
                        _rec = describe_spot_reference(_ref, _tp_for_sql, user_companion, km_cfg)
                        if lodging_cfg['enabled']:
                            # 宿泊施設の上限が有効のときだけ、宿泊施設かどうか（SQL の実値）を加える
                            _rec.update(describe_spot_lodging(_ref, lodging_cfg))
                        spot_refs.append(_rec)
                        logger.info('spot_ref ' + json.dumps(_rec, ensure_ascii=False))
                        if _rec['mismatch']:
                            logger.warning(f"spot_ref keyword_match mismatch: SQL={_rec['keyword_match']} "
                                           f"vs rule {_rec['matched_rule']}={_rec['expected_keyword_match']} "
                                           f"({_rec['name']})")
                        if _rec.get('lodging_mismatch'):
                            logger.warning(f"spot_ref is_lodging mismatch: SQL={_rec['is_lodging']} "
                                           f"vs lodging_spots.json の名前照合 ({_rec['name']})")
                    _ranks = [r['rank'] for r in spot_refs]
                    _summary = {
                        'count': len(spot_refs),
                        'fixed_target_count': sum(1 for r in spot_refs if r['fixed_target']),
                        'mismatch_count': sum(1 for r in spot_refs if r['mismatch']),
                        'rules': {k: sum(1 for r in spot_refs if r['matched_rule'] == k)
                                  for k in ('promo', 'fixed', 'food', 'couple_onsen', 'other')},
                        'ranks': _ranks,
                        'ranks_ascending': _ranks == sorted(_ranks),
                        'fixed_spot_boost': km_cfg['fixed_spot_boost'],
                        'keyword_match_scale': km_cfg['keyword_match_scale'],
                    }
                    if lodging_cfg['enabled']:
                        _lodging_count = sum(1 for r in spot_refs if r['is_lodging'])
                        _summary.update({
                            'spot_lodging_cap': lodging_cfg['cap'],
                            'lodging_count': _lodging_count,
                            # 上限を掛ける前の上位 20 件に入っていた宿泊施設のうち、上限で外れた件数（SQL の実値）
                            'lodging_capped_out': row.get('lodging_capped_out'),
                            'lodging_mismatch_count': sum(1 for r in spot_refs if r['lodging_mismatch']),
                        })
                        if _lodging_count > lodging_cfg['cap']:
                            logger.warning(f"spot lodging cap exceeded: {_lodging_count} > {lodging_cfg['cap']}")
                        if len(spot_refs) < SPOT_REFERENCE_LIMIT:
                            logger.warning(f"spot references fewer than {SPOT_REFERENCE_LIMIT} "
                                           f"with lodging cap: {len(spot_refs)}")
                    logger.info('spot_ref_summary ' + json.dumps(_summary, ensure_ascii=False))
            except Exception as e:
                logger.error(f"spot reference logging failed: {e}")

            # 参照情報から画像を取得
            logger.info(f"Reference exists: {'reference' in formatted_json}")
            if 'reference' in formatted_json and formatted_json['reference']:
                logger.info(f"Reference data length: {len(formatted_json['reference'])}")
                logger.info(f"Reference data preview: {formatted_json['reference'][:500]}")
                try:
                    json_pattern = r'\{[^{}]*\}'
                    reference_items = re.findall(json_pattern, formatted_json['reference'])
                    logger.info(f"Found {len(reference_items)} reference items")
                    
                    # データタイプ別にカウント
                    spot_count = 0
                    survey_count = 0
                    for item in reference_items:
                        try:
                            ref_data = json.loads(item)
                            if ref_data.get('data_type') == 'spot':
                                spot_count += 1
                            elif ref_data.get('data_type') == 'survey':
                                survey_count += 1
                        except:
                            pass
                    logger.info(f"Total spots: {spot_count}, Total surveys: {survey_count}")
                    
                    # spotデータをすべて確認
                    for i, item in enumerate(reference_items[:20]):
                        try:
                            ref_data = json.loads(item)
                            if ref_data.get('data_type') == 'spot':
                                spot_name = ref_data.get('spot_name', '')
                                if '恐竜' in spot_name or 'ラプトル' in spot_name:
                                    logger.info(f"*** FOUND DINOSAUR SPOT: {spot_name}")
                            logger.info(f"Item {i}: type={ref_data.get('data_type')}, name={ref_data.get('spot_name')}, cosine_sim={ref_data.get('cosine_similarity')}")
                        except:
                            logger.error(f"Failed to parse item {i}: {item[:100]}")
                    
                    # 回答テキストに含まれるスポット名を探す（部分一致も考慮）
                    mentioned_spots = []
                    # 特定のキーワードマッピング（より具体的に）
                    keyword_mappings = {
                        'あわら温泉': ['あわら湯のまち', 'あわら温泉', 'あわら温泉街'],
                        '恐竜博物館': ['福井県立恐竜博物館', '恐竜博物館', 'かつやま恐竜の森'],
                        'ディノパーク': ['かつやまディノパーク', 'ディノパーク'],
                        '越前松島水族館': ['越前松島水族館', '水族館', '松島水族館'],
                        'イルカショー': ['越前松島水族館', '水族館', '松島水族館'],
                        '芝政ワールド': ['芝政ワールド', '芝政'],
                        'スキージャム': ['スキージャム勝山', 'スキージャム'],
                        '福井駅': ['福井駅前', '福井駅周辺'],
                        '東尋坊': ['東尋坊', '東尋坊商店街'],
                        '永平寺': ['永平寺', '永平寺門前'],
                        'エルどらんど': ['エルどらんど', 'えるどらんど'],
                        'ソースカツ丼': ['ヨーロッパ軒', 'ソースカツ', 'カツ丼'],
                        '海鮮': ['海鮮丼', '海鮮料理', '魚市場', '寿司']
                    }
                    
                    # 除外キーワード（クーポンやイベント関連）
                    exclude_keywords = ['クーポン', 'めぐり', 'イベント', 'キャンペーン', '特集']
                    
                    # まず、回答テキストにどのキーワードが含まれているか確認
                    found_keywords = []
                    for key in keyword_mappings.keys():
                        if key in answer_text:
                            found_keywords.append(key)
                            logger.info(f"Found keyword in answer: {key}")
                    
                    for item in reference_items[:50]:  # より多くの候補をチェック
                        try:
                            ref_data = json.loads(item)
                            spot_name = ref_data.get('spot_name', '')
                            
                            # surveyデータはスキップ
                            if ref_data.get('data_type') != 'spot' or not spot_name:
                                continue
                            
                            # 除外キーワードチェック
                            should_exclude = any(exc in spot_name for exc in exclude_keywords)
                            if should_exclude:
                                continue
                            
                            # 直接言及されているかチェック
                            is_mentioned = False
                            
                            # 完全一致チェック
                            if spot_name in answer_text:
                                is_mentioned = True
                                logger.info(f"Direct match found: {spot_name}")
                            
                            # キーワードマッピングを使用した部分一致チェック
                            if not is_mentioned:
                                for key, values in keyword_mappings.items():
                                    if key in answer_text:
                                        # デバッグ: キーワードが見つかった場合
                                        logger.debug(f"Checking keyword '{key}' against spot '{spot_name}'")
                                        for value in values:
                                            # 正規化して比較
                                            value_normalized = value.replace(' ', '').replace('　', '')
                                            spot_normalized = spot_name.replace(' ', '').replace('　', '')
                                            
                                            if value_normalized in spot_normalized or spot_normalized in value_normalized:
                                                is_mentioned = True
                                                logger.info(f"Keyword mapping match: {key} -> {spot_name}")
                                                break
                                            # 部分一致も試す
                                            elif any(part in spot_name for part in value.split()) or any(part in value for part in spot_name.split()):
                                                is_mentioned = True
                                                logger.info(f"Partial keyword mapping match: {key} -> {spot_name}")
                                                break
                                    if is_mentioned:
                                        break
                            
                            # より柔軟な部分一致（主要な単語で検索）
                            if not is_mentioned:
                                # スポット名から一般的な接頭辞・接尾辞を除去
                                spot_core = spot_name.replace('福井県立', '').replace('福井県', '').replace('かつやま', '').replace('越前', '').strip()
                                # 主要キーワードでチェック
                                important_keywords = ['恐竜博物館', '東尋坊', '永平寺', '水族館', 'エルどらんど', '松島', 'ヨーロッパ軒']
                                for keyword in important_keywords:
                                    if keyword in answer_text and (keyword in spot_name or keyword in spot_core):
                                        is_mentioned = True
                                        logger.info(f"Important keyword match: {keyword} -> {spot_name}")
                                        break
                            
                            if is_mentioned:
                                mentioned_spots.append(ref_data)
                                logger.info(f"Found mentioned spot: {spot_name}")
                        except json.JSONDecodeError:
                            continue
                    
                    # 言及されたスポットの画像を優先
                    logger.info(f"Found {len(mentioned_spots)} mentioned spots from reference data")
                    
                    # もし参照データから見つからない場合、直接データベースから主要スポットを検索
                    if len(mentioned_spots) < 3:
                        logger.info("Not enough spots found in reference data. Searching database directly.")
                        
                        # Geminiの回答から主要観光地を抽出
                        major_spots_to_search = []
                        # より具体的な検索語句のマッピング
                        spot_search_terms = {
                            '恐竜博物館': ['福井県立恐竜博物館'],
                            '東尋坊': ['東尋坊'],
                            '永平寺': ['永平寺'],
                            '越前松島水族館': ['越前松島水族館'],
                            'イルカショー': ['越前松島水族館'],
                            '芝政ワールド': ['芝政ワールド'],
                            'エルどらんど': ['若狭たかはまエルどらんど', 'エルどらんど'],
                            'あわら温泉': ['あわら温泉', 'グランディア芳泉'],
                            'ヨーロッパ軒': ['ヨーロッパ軒'],
                            '大野城': ['越前大野城'],
                            '一乗谷': ['一乗谷朝倉氏遺跡'],
                            '三方五湖': ['三方五湖', 'レインボーライン']
                        }
                        
                        for term, db_names in spot_search_terms.items():
                            if term in answer_text:
                                major_spots_to_search.extend(db_names)
                                logger.info(f"Found term '{term}' in answer, will search for {db_names}")
                        
                        # データベースから直接クエリ
                        if major_spots_to_search:
                            try:
                                # 完全一致を優先するクエリを構築
                                exact_conditions = " OR ".join([f"spot.name = '{term}'" for term in major_spots_to_search])
                                partial_conditions = " OR ".join([f"LOWER(spot.name) LIKE '%{term.lower()}%'" for term in major_spots_to_search])
                                
                                direct_query = f"""
                                WITH ranked_spots AS (
                                    SELECT DISTINCT
                                        spot.name as spot_name,
                                        spot.image as image_url,
                                        spot.area,
                                        spot.description,
                                        CASE 
                                            WHEN {exact_conditions} THEN 1
                                            ELSE 2
                                        END as match_rank
                                    FROM `fukui-tourism.llm_dataset.embeddings_spot` spot
                                    WHERE ({exact_conditions} OR {partial_conditions})
                                        AND NOT REGEXP_CONTAINS(spot.name, r'{CLOSED_SPOT_NAME_RE}')
                                        {('AND spot.id NOT IN (' + closed_ids_sql + ')') if closed_ids_sql else ''}
                                        AND spot.image IS NOT NULL
                                        AND spot.image != ''
                                        AND LENGTH(spot.image) > 10
                                )
                                SELECT 
                                    spot_name,
                                    image_url,
                                    area,
                                    description
                                FROM ranked_spots
                                ORDER BY match_rank, spot_name
                                LIMIT 10
                                """
                                
                                logger.info(f"Executing direct database query for major spots")
                                # clientは既に関数内で定義されている
                                direct_results = client.query(direct_query)
                                
                                for row in direct_results:
                                    if row.image_url and row.image_url.startswith('http'):
                                        mentioned_spots.append({
                                            'spot_name': row.spot_name,
                                            'image_url': row.image_url,
                                            'area': row.area,
                                            'description': row.description[:100] if row.description else ''
                                        })
                                        logger.info(f"Found major spot via direct query: {row.spot_name}")
                                        
                            except Exception as e:
                                logger.error(f"Error in direct database query: {e}")
                    
                    # 画像を追加
                    added_urls = set()  # 重複チェック用
                    
                    for spot in mentioned_spots:
                        if (spot.get('image_url') and 
                            isinstance(spot['image_url'], str) and
                            spot['image_url'].startswith('http') and
                            spot['image_url'] not in added_urls):
                            
                            images.append({
                                'url': spot['image_url'],
                                'name': spot.get('spot_name', 'スポット画像')
                            })
                            added_urls.add(spot['image_url'])
                            logger.info(f"Added image for mentioned spot: {spot.get('spot_name')}")
                            if len(images) >= 5:
                                break
                    
                    # 言及されたスポットが少ない場合、回答内容に関連するキーワードで画像を探す
                    if len(images) < 5:  # 5枚未満の場合
                        logger.info(f"Found only {len(images)} images. Looking for more context-relevant images")
                        
                        # 回答テキストから関連キーワードを抽出
                        context_keywords = []
                        if '永平寺' in answer_text:
                            context_keywords.extend(['永平寺', '寺'])
                        if '大野城' in answer_text or '越前大野' in answer_text:
                            context_keywords.extend(['大野城', '越前大野', '城'])
                        if 'お寺' in answer_text or '寺院' in answer_text:
                            context_keywords.extend(['寺', '神社', '宮'])
                        if '食' in answer_text or 'グルメ' in answer_text or '美味' in answer_text:
                            context_keywords.extend(['食', '料理', 'そば', 'グルメ', '美味', '名物', 'レストラン', 'カフェ', '海鮮', '越前がに', 'かに', '若狭'])
                        if '海' in answer_text or 'ビーチ' in answer_text or '海水浴' in answer_text:
                            context_keywords.extend(['海', 'ビーチ', '海水浴', '海岸', '浜'])
                        if '温泉' in answer_text:
                            context_keywords.extend(['温泉', '湯', 'あわら'])
                        if '自然' in answer_text or '景色' in answer_text:
                            context_keywords.extend(['自然', '景色', '絶景', '公園', '花'])
                        if '歴史' in answer_text or '文化' in answer_text:
                            context_keywords.extend(['歴史', '文化', '博物館', '資料館', '記念館'])
                        if '恐竜' in answer_text:
                            context_keywords.extend(['恐竜', 'ダイナソー', 'ラプトル', '化石'])
                        
                        # recommended_destinations からもキーワードを抽出
                        if 'reference' in formatted_json and formatted_json['reference']:
                            logger.info(f"Checking recommended_destinations for context")
                            # ユーザーデータからrecommended_destinationsを確認
                            if recommended_destinations:
                                logger.info(f"User recommended_destinations: {recommended_destinations}")
                                # 各推薦先からキーワードを抽出
                                if '恐竜' in recommended_destinations or 'ラプトル' in recommended_destinations:
                                    context_keywords.extend(['恐竜', '博物館', 'かつやま', '勝山', 'ラプトル', 'ダイナソー'])
                                if '一乗谷' in recommended_destinations:
                                    context_keywords.extend(['一乗谷', '朝倉', '遺跡'])
                                if '越前そば' in recommended_destinations:
                                    context_keywords.extend(['そば', '越前そば'])
                                if 'あわら' in recommended_destinations:
                                    context_keywords.extend(['あわら', '温泉', '湯'])
                                if '水族館' in recommended_destinations:
                                    context_keywords.extend(['水族館', '海洋', '魚', '松島'])
                        
                        logger.info(f"Context keywords: {context_keywords}")
                        
                        # 恐竜関連スポットを優先的に選択
                        added_count = 0
                        dinosaur_spots = []
                        other_spots = []
                        
                        for item in reference_items[:30]:  # より多くの候補から探す
                            try:
                                ref_data = json.loads(item)
                                spot_name = ref_data.get('spot_name', '')
                                spot_area = ref_data.get('area', '')
                                spot_description = ref_data.get('description', '')
                                
                                # 明らかに観光スポットではないものは除外
                                if any(keyword in spot_name for keyword in ['おもてなし', 'ボランティア', '保存会', 'クーポン', 'めぐり', 'キャンペーン']):
                                    continue
                                
                                # 恐竜関連スポットかチェック
                                is_dinosaur = any(dino in (spot_name or '') for dino in ['恐竜', 'ダイナソー', 'ラプトル'])
                                
                                # コンテキストに関連するスポットを優先
                                # spot_area や spot_description が None の場合も考慮
                                is_relevant = False
                                try:
                                    is_relevant = any(
                                        (keyword and spot_name and keyword in spot_name) or 
                                        (keyword and spot_area and keyword in spot_area) or 
                                        (keyword and spot_description and keyword in spot_description) 
                                        for keyword in context_keywords if keyword
                                    )
                                except Exception as e:
                                    logger.error(f"Relevance check error: {e}")
                                    logger.error(f"spot_name: {spot_name}, spot_area: {spot_area}")
                                    is_relevant = False
                                
                                # surveyデータは画像がないのでスキップ
                                if ref_data.get('data_type') != 'spot':
                                    continue
                                    
                                # 画像URLの確認とrelevantチェック
                                if (is_relevant and
                                    ref_data.get('image_url') and 
                                    isinstance(ref_data['image_url'], str) and
                                    ref_data['image_url'].startswith('http')):
                                    
                                    spot_info = {
                                        'url': ref_data['image_url'],
                                        'name': spot_name
                                    }
                                    
                                    # 恐竜関連かつ恐竜キーワードがある場合は優先リストへ
                                    if is_dinosaur and any(dino in context_keywords for dino in ['恐竜', 'ラプトル', '博物館']):
                                        dinosaur_spots.append(spot_info)
                                    else:
                                        other_spots.append(spot_info)
                                        
                            except json.JSONDecodeError as e:
                                logger.error(f"JSON decode error: {e}")
                                continue
                            except Exception as e:
                                logger.error(f"Error processing item: {e}")
                                logger.error(f"Item content: {item[:200]}")
                                continue
                        
                        # まず恐竜関連スポットから追加
                        for spot in dinosaur_spots:
                            if spot['url'] not in added_urls:
                                images.append(spot)
                                added_urls.add(spot['url'])
                                logger.info(f"Added dinosaur spot: {spot['name']}")
                                added_count += 1
                                if added_count >= 5:
                                    break
                        
                        # 残りの枠を他のスポットで埋める
                        if added_count < 5:
                            for spot in other_spots:
                                if spot['url'] not in added_urls:
                                    images.append(spot)
                                    added_urls.add(spot['url'])
                                    logger.info(f"Added context-relevant spot: {spot['name']}")
                                    added_count += 1
                                    if added_count >= 5:
                                        break
                        
                        # それでも画像が見つからない場合は、画像なしで返す
                        if len(images) == 0:
                            logger.info("No relevant images found. Returning without images.")
                    
                    logger.info(f"Final image count: {len(images)}")
                except Exception as e:
                    logger.error(f"フォールバック画像抽出エラー: {e}")
                    import traceback
                    logger.error(traceback.format_exc())

            # 構造化データとして返す
            final_text = answer_text.replace("\\n", "\n").replace("\\t", "\t")
            # 出力ガード: どのスポット説明文とも一致しない創作引用
            # 「公式の紹介では「…」とのことです。」の一文のみ削除する
            # （実在文言の誤帰属は削除せずログ検知のみ。失敗しても表示は止めない）
            fabricated_quotes_removed = []
            try:
                from hotel_card_matching import remove_fabricated_quotes
                final_text, fabricated_quotes_removed = remove_fabricated_quotes(
                    final_text, grounding_spot_descriptions)
                for _d in fabricated_quotes_removed:
                    logger.warning(f"Fabricated official quote removed: {_d}")
            except Exception as e:
                logger.error(f"fabricated quote removal failed: {e}")
            # 出力ガード: 「宿泊施設の提案」節の施設見出しを hotels.json の全名称（台帳の hotel_name を除く）と
            # 参照データ（reference）の▼公式スポット名の両方と照合し、どちらにも無い施設ブロック（創作名）だけを
            # 表示前に削除する。▼公式スポット由来の宿は残す（2026-10-24 再転換。LODGING_SPEC §6.7）。
            # 削除後に施設が残らなければ定型文を置く。失敗しても表示は止めない
            unlisted_blocks_removed = []
            try:
                from hotel_card_matching import remove_unlisted_lodging_blocks, name_in_spot_names
                final_text, _removed_names = remove_unlisted_lodging_blocks(
                    final_text, hotels_all, spot_names=grounding_spot_names)
                for _n in _removed_names:
                    _in_spots = 'true' if name_in_spot_names(_n, grounding_spot_names) else 'false'
                    _detail = f"{_n[:180]}|in_spots={_in_spots}"
                    unlisted_blocks_removed.append(_detail)
                    logger.warning(f"Unlisted lodging block removed from section: {_detail}")
            except Exception as e:
                logger.error(f"unlisted lodging block removal failed: {e}")
            final_text = validate_generated_text(final_text, base_preferences)
            result = {
                'text': final_text,
                'images': images[:5],  # 最大5枚まで表示
                # 出力バリデーション用（eval_main の in_spots 判定で使用。表示には影響しない）
                'grounding_spot_names': grounding_spot_names,
                # 出力ガード発動の記録用（eval_main が log_user_action で記録）
                'fabricated_quotes_removed': fabricated_quotes_removed,
                # 出力ガード発動の記録用: 宿泊提案節から削除したリスト外施設（名称|in_spots）
                'unlisted_blocks_removed': unlisted_blocks_removed,
                # スポット参考情報の内訳（名前・keyword_match・距離・当たった条件。比較ハーネス用）と加点設定
                'spot_refs': spot_refs,
                'keyword_match_config': {'fixed_spot_boost': km_cfg['fixed_spot_boost'],
                                         'keyword_match_scale': km_cfg['keyword_match_scale']},
                # 生成メタ情報（モデル比較用。eval_main が generation_meta として session_logs に記録）
                'model_name': gemini_cfg['model_name'],
                'thinking_level': gemini_cfg['thinking_level'],
                'usage': usage,
                'model_version': gen_info['model_version'],
                'finish_reason': gen_info['finish_reason'],
                'generation_query_ms': generation_query_ms,
            }
            if psychological_prompt.enabled:
                result['psychological_metadata'] = psychological_prompt.metadata()
            logger.info(f"=== Returning result with {len(result['images'])} images ===")
            return result

    except Exception as e:
        if query_client is not None:
            raise
        st.error(f"Error generating recommendations: {str(e)}")
        return {"text": "レコメンドの生成中にエラーが発生しました。", "images": []}
