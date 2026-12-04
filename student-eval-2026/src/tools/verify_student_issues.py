# -*- coding: utf-8 -*-
"""
学生検証(60件)フィードバック修正の実生成検証ハーネス・第2ラウンド（検証専用・デプロイ対象外）

- 仕組みは verify_lodging_fixes.py と同一（BigQuery クエリを横取りして prompt_dump を注入）
- 学生検証で問題が観測された要望6件を実生成し、tools/verify_out_r2/ に JSON 保存
  (1) バリアフリーでも安心な宿 ×2   … A(リスト外名)・修正2(正直なフォールバック)の再現条件
  (2) 一棟貸しの宿 ×1               … 同上
  (3) ペットと泊まれる宿 ×1         … 同上
  (4) 1泊2食で一人2万円以内 ×1      … 価格表現の退行確認
  (5) 露天風呂付き客室 ×1           … 格上げの退行確認
- 既存の同名 JSON があればスキップ

実行: python tools/verify_student_issues.py  （src ディレクトリから）
注意: BigQuery で実際に生成するため課金が発生する（6件で$0.3程度）
"""

import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'verify_out_r2')
os.makedirs(OUT_DIR, exist_ok=True)

import registered_user_recommender as rur
from google.cloud import bigquery as real_bq

_captured = {}

_MARKER = 'reference_info AS reference'
_REPLACEMENT = 'reference_info AS reference,\n                prompt AS prompt'


class _FakeJob:
    def __init__(self, rows):
        self._rows = rows

    def result(self):
        return self._rows


class InterceptClient(real_bq.Client):
    """ML.GENERATE_TEXT クエリに prompt 出力を注入し、生の行をキャプチャする"""

    def query(self, query, job_config=None, **kw):
        if 'ML.GENERATE_TEXT' in query:
            assert query.count(_MARKER) == 1, 'クエリ構造が想定と異なります'
            query = query.replace(_MARKER, _REPLACEMENT)
            job = super().query(query, job_config=job_config, **kw)
            rows = list(job.result())
            _captured['rows'] = rows
            return _FakeJob(rows)
        return super().query(query, job_config=job_config, **kw)


rur.bigquery.Client = InterceptClient

# (ラベル, プロファイル)。バリアフリーのみ×2回
RUNS = [
    ('bf1', {
        'email_address': 'verify-bf@example.com',
        'age_group': '60代', 'gender': '女', 'companions': '夫婦2人',
        'preferred_travel_month': '10月',
        'travel_preferences': 'バリアフリーでも安心な宿に泊まりたい',
        'recommended_destinations': '',
    }),
    ('bf2', {
        'email_address': 'verify-bf@example.com',
        'age_group': '60代', 'gender': '女', 'companions': '夫婦2人',
        'preferred_travel_month': '10月',
        'travel_preferences': 'バリアフリーでも安心な宿に泊まりたい',
        'recommended_destinations': '',
    }),
    ('ik1', {
        'email_address': 'verify-ik@example.com',
        'age_group': '30代', 'gender': '男', 'companions': '友人5人',
        'preferred_travel_month': '9月',
        'travel_preferences': '一棟貸しの宿に泊まりたい',
        'recommended_destinations': '',
    }),
    ('pet1', {
        'email_address': 'verify-pet@example.com',
        'age_group': '40代', 'gender': '女', 'companions': '夫婦2人',
        'preferred_travel_month': '9月',
        'travel_preferences': 'ペットと泊まれる宿に泊まりたい',
        'recommended_destinations': '',
    }),
    ('yen1', {
        'email_address': 'verify-b@example.com',
        'age_group': '50代', 'gender': '男', 'companions': '夫婦2人',
        'preferred_travel_month': '11月',
        'travel_preferences': '1泊2食で一人2万円以内の宿に泊まりたい',
        'recommended_destinations': '',
    }),
    ('rt1', {
        'email_address': 'verify-a@example.com',
        'age_group': '40代', 'gender': '女', 'companions': '夫婦2人',
        'preferred_travel_month': '10月',
        'travel_preferences': '露天風呂付き客室に泊まりたい',
        'recommended_destinations': '',
    }),
]

for label, profile in RUNS:
    out_path = os.path.join(OUT_DIR, f'{label}.json')
    if os.path.exists(out_path):
        print(f'[{label}] 既存のためスキップ: {out_path}')
        continue
    print(f'[{label}] 生成開始: {profile["travel_preferences"]!r}')
    t0 = time.time()
    _captured.clear()
    result = rur.generate_personalized_recommendations(profile)
    elapsed = round(time.time() - t0, 1)

    dump = {'label': label, 'profile': profile, 'elapsed_sec': elapsed}
    rows = _captured.get('rows') or []
    if rows:
        fj = json.loads(rows[0].formatted_json)
        dump['prompt'] = fj.get('prompt', '')
        dump['reference'] = fj.get('reference', '')
    dump['body'] = (result or {}).get('text', '')

    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(dump, f, ensure_ascii=False, indent=1)
    print(f'[{label}] 完了 {elapsed}s / prompt {len(dump.get("prompt", ""))}字 / 本文 {len(dump["body"])}字')

print('done')
