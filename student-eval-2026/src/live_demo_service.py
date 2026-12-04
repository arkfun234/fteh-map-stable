"""Opt-in live demo: current generator, read-only query boundary, durable claims.

No production persistence module is imported. ADC is used only after consent.
"""
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import uuid

from psychological_context import prepare_psychological_prompt
from psychological_ui_state import is_successful_generation

LEDGER = Path(__file__).resolve().parents[1] / 'local_experiments/live_demo/attempts.sqlite3'
RESOURCES = {'fukui-tourism.llm_dataset.' + name for name in
             ('gemini_model_3_8_flash', 'embedding', 'daily_survey_embeddings', 'embeddings_spot')}


class DemoError(RuntimeError):
    pass


def claim(key, path=LEDGER):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=10)
    try:
        with db:
            db.execute('CREATE TABLE IF NOT EXISTS attempts (request_key TEXT PRIMARY KEY, status TEXT NOT NULL)')
            cursor = db.execute("INSERT OR IGNORE INTO attempts VALUES (?, 'claimed')", (key,))
            if cursor.rowcount != 1:
                raise DemoError('この入力は実行済みまたは実行中です。重複生成を停止しました。')
    finally:
        db.close()


def request_key(session_token, data):
    comparable = {k: v for k, v in data.items() if k != 'email_address'}
    return hashlib.sha256((session_token + json.dumps(comparable, sort_keys=True, ensure_ascii=False)).encode()).hexdigest()


def check_sql(sql):
    # Strip literals/comments before checking executable tokens. Unknown syntax
    # or resources fail closed; query parameters carry all traveler free text.
    token = re.compile(r"'(?:\\.|''|[^'\\])*'|\"(?:\\.|\"\"|[^\"\\])*\"|`[^`]*`|--[^\n]*|/\*[\s\S]*?\*/")
    resources = []
    def replace(match):
        value = match[0]
        if value.startswith('`'):
            resources.append(value[1:-1])
        return ' '
    code = token.sub(replace, sql)
    if (not re.match(r'^\s*(WITH|SELECT)\b', code, re.I) or ';' in code or
        re.search(r'\b(INSERT|UPDATE|DELETE|MERGE|CREATE|ALTER|DROP|EXPORT|CALL|EXECUTE|TRUNCATE|LOAD|GRANT|REVOKE)\b', code, re.I)):
        raise DemoError('非読み取りSQLを停止しました。')
    if not resources or not set(resources) <= RESOURCES:
        raise DemoError('許可外のデータ参照を停止しました。')
    generation = len(re.findall(r'ML\.GENERATE_TEXT\s*\(', code, re.I))
    embedding = len(re.findall(r'ML\.GENERATE_EMBEDDING\s*\(', code, re.I))
    if generation > 1 or embedding > 2 or (not generation and embedding):
        raise DemoError('想定外のモデル呼び出しを停止しました。')
    if not generation and set(resources) != {'fukui-tourism.llm_dataset.embeddings_spot'}:
        raise DemoError('補足画像以外の追加検索を停止しました。')
    return bool(generation), embedding


class ReadOnlyDemoClient:
    def __init__(self, client):
        self._client = client
        self.jobs = []
        self.generation_submitted = False
        self.last_error = None

    def query(self, sql, job_config=None, **kwargs):
        from google.cloud import bigquery
        generation, embeddings = check_sql(sql)
        if len(self.jobs) >= 2 or (generation and self.generation_submitted) or (not generation and not self.generation_submitted):
            raise DemoError('作業数の上限に達しました。自動再試行しません。')
        config = deepcopy(job_config) if job_config is not None else bigquery.QueryJobConfig()
        if config.destination is not None or config.write_disposition is not None or config.create_disposition is not None:
            raise DemoError('永続テーブルへの出力指定を停止しました。')
        config.use_legacy_sql = False
        config.maximum_bytes_billed = 1_000_000_000
        config.labels = {'purpose': 'psych-live-demo'}
        if generation:
            anchor = ')) AS formatted_json,'
            if sql.count(anchor) != 1:
                raise DemoError('生成SQLの形式が変わっています。実行を停止しました。')
            sql = sql.replace(anchor, anchor + '\n ml_generate_text_llm_result.ml_generate_text_status AS generation_status,', 1)
            self.generation_submitted = True
        record = dict(job_id='psych_live_demo_' + uuid.uuid4().hex, generation=generation,
                      embedding_expressions=embeddings, status='submitting')
        self.jobs.append(record)  # Claim BEFORE submission, including ambiguous failures.
        started = time.monotonic()
        try:
            job = self._client.query(sql, job_config=config, job_id=record['job_id'],
                                      retry=None, job_retry=None, timeout=30)
            rows = list(job.result(timeout=300, retry=None, job_retry=None))
            record.update(status='complete', elapsed_seconds=round(time.monotonic()-started, 2),
                          total_bytes_billed=getattr(job, 'total_bytes_billed', None))
            if generation:
                if len(rows) != 1 or rows[0].get('generation_status') != '':
                    raise DemoError('生成ステータスが成功ではありません。追加生成は行いません。')
                answer = json.loads(rows[0]['formatted_json'])['answer']
                if isinstance(answer, str):
                    answer = json.loads(answer)
                candidates = answer.get('candidates', [])
                if answer.get('model_version', answer.get('modelVersion')) != 'gemini-3.8-flash' or len(candidates) != 1:
                    raise DemoError('モデルまたは返却件数を確認できません。')
                if candidates[0].get('finish_reason', candidates[0].get('finishReason')) != 'STOP':
                    raise DemoError('生成が正常終了していません。追加生成は行いません。')
            return BufferedJob(rows)
        except Exception as exc:
            record['status'] = 'failed_or_unknown'
            self.last_error = type(exc).__name__
            if generation:
                raise DemoError(f'クラウド生成に失敗、または状態不明です（{type(exc).__name__} / job: {record["job_id"]}）。自動再試行しません。') from exc
            # Images are supplemental: never discard a successful plan for this.
            return BufferedJob([])


class BufferedJob:
    def __init__(self, rows):
        self.rows = rows
    def result(self, *args, **kwargs):
        return self.rows
    def __iter__(self):
        return iter(self.rows)


def generate_once(data, key, *, ledger=LEDGER, client_factory=None, generator=None):
    prepare_psychological_prompt(data)  # Validate all answers before authentication.
    from registered_user_recommender import get_gemini_config, generate_personalized_recommendations
    cfg = get_gemini_config()
    if cfg != dict(model_name='gemini_model_3_8_flash', model_path='fukui-tourism.llm_dataset.gemini_model_3_8_flash',
                   temperature=0.7, thinking_level='LOW', max_output_tokens=8192):
        raise DemoError('モデル設定が検証済み設定と異なります。設定を自動変更せず停止します。')
    claim(key, ledger)
    from google.cloud import bigquery
    factory = client_factory or (lambda: bigquery.Client(project='fukui-tourism', location='US'))
    client = ReadOnlyDemoClient(factory())
    response = (generator or generate_personalized_recommendations)(deepcopy(data), query_client=client)
    if not is_successful_generation(response) or not client.generation_submitted:
        raise DemoError('新しいプランの生成に失敗しました。過去のプランへの切替は行いません。')
    response['demo_jobs'] = client.jobs
    response['demo_image_warning'] = client.last_error is not None
    return response
