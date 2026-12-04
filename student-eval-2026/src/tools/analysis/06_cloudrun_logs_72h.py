# -*- coding: utf-8 -*-
# =====================================================================
# 06: Cloud Run ログによる未生成44人の原因調査（配信後72時間窓）
# 入力: Cloud Logging（Cloud Run サービス fukui-tourism-evaluation-3flash の textPayload/httpRequest）
#       + BigQuery fukui-tourism.evaluation.{session_logs, recommendations}
# 実行日: 2026-09-15 / 窓: 2026-09-11 18:00 JST 〜 2026-09-14 18:00 JST
# 対象サービス: fukui-tourism-evaluation-3flash（本番）
#
# 実行方法: gcloud の ADC で Logging 読み取り権限があること
#   （google-cloud-logging 不要。google-auth の AuthorizedSession で
#     Logging REST API v2/entries:list を直接呼び出す）
#
# ■ 結果サマリ（2026-09-15 実行）
# [サーバ側エラーは 0 件]
#   - HTTP 5xx / 499 / 429: 0 件
#   - severity >= ERROR: 0 件 / Traceback: 0 件
#   - eval_main.py:575 の "Recommendation generation error"（except到達）: 0 件
#   - "レコメンドの生成に失敗"（UI表示文字列）: 0 件
#   - stderr の error 系 1,941 件の主体は非致命的な
#     "Error processing item: argument of type 'NoneType' is not iterable"
#     970 件（survey画像処理。生成自体は継続する）→ 9月課題で修正検討
#
# [生成開始マーカー "User data:" 1,037 件の完全分解]
#   - 抽出ユニークID 799 人 = 生成成功 777 人 + 未生成 22 人（残余 0）
#   - 生成成功 777 人の開始回数: {1:666, 2:82, 3:14, 4:6, 5:4, 6:3, 7:2} = 948 回
#     → 119 回は「開始したが保存に至らず、後で成功」（retryクリック窓内59件と整合）
#   - 未生成 22 人の開始回数: {1:10, 2:6, 3:2, 10:2, 11:1, 30:1} = 89 回
#     → 最大 30 回試行しても保存に至らなかったユーザーあり
#   - 948 + 89 = 1,037（ギャップ208 = 119 + 89 で完全に説明）
#
# [未生成 44 人の内訳（05 の結果と統合）]
#   - 22 人: 生成開始ログあり（1〜30回）だが保存なし・エラーなし
#       → 生成中のブラウザ離脱/リロード（Streamlit がスクリプト中断し
#         保存前に終了。例外にならないためログにも残らない）が確定的
#   - 3 人: submit ログのみで生成開始すら無し（登録直後に離脱）
#   - 19 人: session_logs に記録なし・Cloud Run 生成ログにも出現なし
#       → プロフィール保存のみ成功しログ経路が欠落 + 生成前離脱
#   - 30/44 人が 9/11 18:23〜23:16 JST（配信直後ピーク帯）に集中
#
# ■ 結論: サーバ側の生成失敗は発生していない。未生成の主因は
#   配信直後ピーク帯の生成待ち時間（30〜60秒）中の利用者離脱。
#   → 9月課題: 生成開始/完了/エラーの session_logs 記録追加で常時観測可能にする
# =====================================================================
import re
import collections
import google.auth
from google.auth.transport.requests import AuthorizedSession
from google.cloud import bigquery

PROJECT = 'fukui-tourism'
SVC = ('resource.type="cloud_run_revision" AND '
       'resource.labels.service_name="fukui-tourism-evaluation-3flash" AND '
       'timestamp>="2026-09-11T09:00:00Z" AND timestamp<"2026-09-14T09:00:00Z"')

creds, _ = google.auth.default(scopes=['https://www.googleapis.com/auth/logging.read'])
sess = AuthorizedSession(creds)
URL = 'https://logging.googleapis.com/v2/entries:list'


def fetch_all(flt, cap=30000):
    entries, token = [], None
    while True:
        body = {'resourceNames': [f'projects/{PROJECT}'], 'filter': flt,
                'orderBy': 'timestamp asc', 'pageSize': 1000}
        if token:
            body['pageToken'] = token
        r = sess.post(URL, json=body)
        if r.status_code != 200:
            print('HTTP', r.status_code, r.text[:200])
            return entries
        d = r.json()
        entries.extend(d.get('entries', []))
        token = d.get('nextPageToken')
        if not token or len(entries) >= cap:
            return entries


# ---- (1) サーバ側エラーの有無 ----
checks = [
    ('HTTP 5xx/499/429', SVC + ' AND (httpRequest.status>=500 OR httpRequest.status=499 OR httpRequest.status=429)'),
    ('severity>=ERROR', SVC + ' AND severity>=ERROR'),
    ('Traceback', SVC + ' AND textPayload:"Traceback"'),
    ('"Recommendation generation error"', SVC + ' AND textPayload:"Recommendation generation error"'),
    ('"レコメンドの生成に失敗"', SVC + ' AND textPayload:"レコメンドの生成に失敗"'),
]
for name, flt in checks:
    print(f'{name}: {len(fetch_all(flt, 5000))} 件')

# ---- (2) BQ: 窓内登録（submitログあり）×窓内生成の有無 ----
bq = bigquery.Client(project=PROJECT)
Q = """
WITH prof AS (
  SELECT user_id, MIN(timestamp) AS reg_ts
  FROM `fukui-tourism.evaluation.session_logs`
  WHERE action_type = 'submit' AND action_detail = 'profile_registered'
    AND timestamp >= TIMESTAMP('2026-09-11 09:00:00')
    AND timestamp <  TIMESTAMP('2026-09-14 09:00:00')
  GROUP BY user_id
),
gen AS (
  SELECT DISTINCT user_id
  FROM `fukui-tourism.evaluation.recommendations`
  WHERE created_at >= TIMESTAMP('2026-09-11 09:00:00')
    AND created_at <  TIMESTAMP('2026-09-14 09:00:00')
)
SELECT p.user_id, (g.user_id IS NOT NULL) AS has_gen
FROM prof p LEFT JOIN gen g USING (user_id)
"""
rows = list(bq.query(Q).result())
nogen = {r.user_id for r in rows if not r.has_gen}
gen_users = {r.user_id for r in rows if r.has_gen}
print(f'\nsubmitログあり登録: {len(rows)} 人 / 生成あり: {len(gen_users)} / 生成なし: {len(nogen)}')
print('（注: プロフィール保存ベースの登録821人との差19人は session_logs 欠落分）')

# ---- (3) 生成開始マーカー "User data:" のID抽出と突き合わせ ----
entries = fetch_all(SVC + ' AND textPayload:"User data:"')
print(f'\n"User data:" 生成開始ログ: {len(entries)} 件')
attempts = collections.Counter()
unknown = 0
for e in entries:
    t = e.get('textPayload') or ''
    m = (re.search(r"'user_id':\s*'([^']+)'", t)
         or re.search(r"'email_address':\s*'([^'@]+)@", t))
    if m:
        attempts[m.group(1)] += 1
    else:
        unknown += 1
print(f'ID抽出失敗: {unknown} / ユニークID: {len(attempts)} 人 / 総開始回数: {sum(attempts.values())}')

started = set(attempts)
nogen_started = nogen & started
print(f'\n未生成{len(nogen)}人のうち 生成開始ログあり: {len(nogen_started)} / なし: {len(nogen - started)}')
print('未生成ユーザーの開始回数分布:',
      dict(sorted(collections.Counter(attempts[u] for u in nogen_started).items())))
gen_started = gen_users & started
print(f'生成あり{len(gen_users)}人のうち 開始ログあり: {len(gen_started)}')
print('生成ありユーザーの開始回数分布:',
      dict(sorted(collections.Counter(attempts[u] for u in gen_started).items())))
print(f'登録集合外のID: {len(started - gen_users - nogen)} 人')
