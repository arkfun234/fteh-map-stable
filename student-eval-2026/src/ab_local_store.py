"""Version-isolated SQLite experiment persistence, never production BigQuery.

Atomic unique keys protect double-clicks, parallel sessions and server restarts.
Resume tokens are stored only as hashes. Replay rows are not participant evidence.
"""
from copy import deepcopy
from contextlib import contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import secrets
import sqlite3

from ab_frozen_pair import canonical, digest, freeze_pair
from psychological_prompt_v11 import PSYCHOLOGICAL_PROMPT_VERSION
from web_ab_experiment import (EXPERIMENT_VERSION, EVALUATION_ITEMS, PLAN_MODES,
                               create_ab_assignment, normalize_participant_choice)

DEFAULT_DB = Path(__file__).resolve().parents[1] / 'local_experiments' / EXPERIMENT_VERSION / 'experiments.sqlite3'
FIELDS = tuple(key for key, _ in EVALUATION_ITEMS) + ('overall_choice',)


def now():
    return datetime.now(timezone.utc).isoformat()


def ready(results):
    return all(isinstance(results.get(mode), dict) and results[mode].get('status') == 'success'
               and isinstance(results[mode].get('text'), str) and results[mode]['text'].strip()
               and not results[mode].get('error')
               and results[mode]['text'].strip() not in ('レコメンドの生成に失敗しました。', 'レコメンドの生成中にエラーが発生しました。')
               for mode in PLAN_MODES)


class LocalExperimentStore:
    def __init__(self, path=DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS assignments (
                    experiment_version TEXT NOT NULL, assignment_id TEXT PRIMARY KEY,
                    resume_hash TEXT UNIQUE NOT NULL, participant_id TEXT NOT NULL,
                    status TEXT NOT NULL, record_json TEXT NOT NULL, draft_json TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS evaluations (
                    experiment_version TEXT NOT NULL, assignment_id TEXT PRIMARY KEY,
                    record_json TEXT NOT NULL, FOREIGN KEY(assignment_id) REFERENCES assignments(assignment_id));
            ''')

    @contextmanager
    def connect(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.execute('PRAGMA foreign_keys=ON')
        try:
            with db:
                yield db
        finally:
            db.close()

    def create(self, pair, token=None, seed=None):
        expected = freeze_pair(pair['shared'], pair['answers'])
        for key in ('prompts', 'snapshot_sha256', 'extension', 'cluster_included'):
            if pair.get(key) != expected[key]:
                raise ValueError('Pair changed after freeze: ' + key)
        token = token or secrets.token_urlsafe(32)
        if len(token) < 32:
            raise ValueError('Invalid resume token')
        assignment = create_ab_assignment('formal', assignment_seed=seed)
        results = pair.get('results', {})
        status = ('ready' if ready(results) else 'failed') if results else 'created'
        record = dict(assignment, experiment_version=EXPERIMENT_VERSION,
                      participant_id=secrets.token_hex(16), code_version='phase5a',
                      prompt_version=PSYCHOLOGICAL_PROMPT_VERSION, created_at=now(),
                      data_origin=pair.get('data_origin', 'mock_only') if results else 'mock_only', pair=deepcopy(pair))
        record['pair']['data_origin'] = record['data_origin']
        # Historical A′ then B were already generated: randomize presentation,
        # never falsely claim that their generation order was randomized.
        record['planned_generation_order'] = list(assignment['generation_order'])
        record['generation_order_applied'] = not bool(results)
        if record['data_origin'] == 'historical_replay_not_new_generation':
            record['generation_order'] = list(PLAN_MODES)
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('INSERT OR IGNORE INTO assignments VALUES (?,?,?,?,?,?,?)',
                       (EXPERIMENT_VERSION, assignment['assignment_id'], digest(token), record['participant_id'],
                        status, canonical(record), '{}'))
        return token, self.restore(token)

    def restore(self, token):
        if not isinstance(token, str) or len(token) < 32:
            return None
        with self.connect() as db:
            row = db.execute('SELECT record_json,status,draft_json FROM assignments WHERE resume_hash=? AND experiment_version=?',
                             (digest(token), EXPERIMENT_VERSION)).fetchone()
            if not row:
                return None
            record = json.loads(row[0])
            record.update(status=row[1], draft=json.loads(row[2]))
            evaluation = db.execute('SELECT record_json FROM evaluations WHERE assignment_id=? AND experiment_version=?',
                                    (record['assignment_id'], EXPERIMENT_VERSION)).fetchone()
            record['evaluation'] = json.loads(evaluation[0]) if evaluation else None
            return record

    def save_draft(self, token, draft):
        cleaned = {key: normalize_participant_choice(value) for key, value in draft.items()
                   if key in FIELDS and value is not None}
        with self.connect() as db:
            db.execute("UPDATE assignments SET draft_json=? WHERE resume_hash=? AND experiment_version=? AND status='ready'",
                       (canonical(cleaned), digest(token), EXPERIMENT_VERSION))

    def submit(self, token, choices):
        if set(choices) != set(FIELDS) or any(v is None for v in choices.values()):
            raise ValueError('All seven original choices are required')
        choices = {key: normalize_participant_choice(value) for key, value in choices.items()}
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT record_json,status FROM assignments WHERE resume_hash=? AND experiment_version=?',
                             (digest(token), EXPERIMENT_VERSION)).fetchone()
            if not row:
                raise ValueError('Unknown experiment session')
            record, status = json.loads(row[0]), row[1]
            if db.execute('SELECT 1 FROM evaluations WHERE assignment_id=?', (record['assignment_id'],)).fetchone():
                return 'duplicate'
            if status != 'ready' or not ready(record['pair'].get('results', {})):
                raise ValueError('Both successful plans are required before evaluation')
            resolved = {key: record[value + '_mode'] if value != 'tie' else 'tie' for key, value in choices.items()}
            payload = dict(evaluation_id=secrets.token_hex(16), assignment_id=record['assignment_id'],
                           participant_id=record['participant_id'], experiment_version=EXPERIMENT_VERSION,
                           data_origin=record['data_origin'], submitted_at=now(), **choices,
                           resolved_modes=resolved, plan_a_mode=record['plan_a_mode'], plan_b_mode=record['plan_b_mode'])
            db.execute('INSERT INTO evaluations VALUES (?,?,?)', (EXPERIMENT_VERSION, record['assignment_id'], canonical(payload)))
            db.execute("UPDATE assignments SET status='submitted' WHERE assignment_id=?", (record['assignment_id'],))
        return 'inserted'

    def claim(self, token):
        """Durable at-most-once claim. Interrupted work cannot auto-retry."""
        with self.connect() as db:
            cursor = db.execute("UPDATE assignments SET status='generating' WHERE resume_hash=? AND experiment_version=? AND status='created'",
                                (digest(token), EXPERIMENT_VERSION))
            return cursor.rowcount == 1

    def finish(self, token, results):
        with self.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute("SELECT record_json FROM assignments WHERE resume_hash=? AND experiment_version=? AND status='generating'",
                             (digest(token), EXPERIMENT_VERSION)).fetchone()
            if not row:
                raise ValueError('No active generation claim')
            record = json.loads(row[0])
            record['pair']['results'] = results
            db.execute('UPDATE assignments SET record_json=?,status=? WHERE resume_hash=?',
                       (canonical(record), 'ready' if ready(results) else 'failed', digest(token)))


def execute_mock_pair_once(store, token, backend):
    """Injected Mock backend only; no production client is supplied or enabled.

    Both calls receive the very same shared snapshot. On failure the pair stops.
    A process interruption leaves a durable claim, requiring manual resolution.
    """
    if not store.claim(token):
        return store.restore(token)
    record = store.restore(token)
    pair, results = record['pair'], {}
    from trip_constraints import validate_generated_text
    for mode in record['generation_order']:
        try:
            response = backend(dict(mode=mode, shared=deepcopy(pair['shared']),
                                    prompt=pair['prompts'][mode], snapshot_sha256=pair['snapshot_sha256']))
            if not ready({m: response for m in PLAN_MODES}):
                raise ValueError('Unsuccessful generation')
            response = deepcopy(response)
            response['raw_text'] = response['text']
            response['text'] = validate_generated_text(response['text'], pair['shared']['input']['travel_request'])
            results[mode] = response
        except Exception as exc:
            results[mode] = dict(status='error', error_type=type(exc).__name__)
            break
    store.finish(token, results)
    return store.restore(token)
