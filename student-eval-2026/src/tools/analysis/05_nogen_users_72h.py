# -*- coding: utf-8 -*-
# =====================================================================
# 集計5: 登録あり・生成なしユーザーの submit 以降ログ調査（今回72h窓）
# 入力: BigQuery fukui-tourism.evaluation.{user_profiles, recommendations, session_logs}
# 実行日: 2026-09-14
# 窓: 2026-09-11 18:00〜09-14 18:00 JST（UTC 09-11 09:00〜09-14 09:00）
#
# 実行結果（2026-09-14）:
#   窓内登録あり・窓内生成なし: 44人（=821-777。窓終了後に生成した人: 0人）
#   パターン別:
#     25人: profile_registered の submit ログのみで以降のログなし
#          （うち1人は submit×2=登録やり直し。生成完了・retry・survey等は一切なし）
#     19人: session_logs に記録が一切なし（submit ログすら無い。
#           user_profiles には行があるため、プロフィール保存とログ保存の
#           書き込み経路が別で、ログ側のみ失敗/未送信になったと考えられる）
#   エラーログ: session_logs に error/fail/timeout/exception を含む記録は0件
#     → アプリはエラーを BigQuery に記録しない設計のため、生成失敗か
#       生成待ち中の離脱かは BQ からは判別不能。切り分けには Cloud Run 側の
#       ログ（gcloud logging）が必要
#   時間分布: 44人中30人が 9/11 18:23〜23:16 JST（配信直後のピーク帯）に集中
#   参考: 未生成率 44/821 = 5.4%
# =====================================================================
import collections
from google.cloud import bigquery
client = bigquery.Client(project='fukui-tourism')
S, E = "TIMESTAMP('2026-09-11 09:00:00')", "TIMESTAMP('2026-09-14 09:00:00')"

q = f"""
WITH prof AS (
  SELECT user_id, MIN(created_at) AS first_prof, MAX(created_at) AS last_prof, COUNT(*) AS n_prof
  FROM `fukui-tourism.evaluation.user_profiles`
  WHERE created_at >= {S} AND created_at < {E}
  GROUP BY user_id
),
gen AS (
  SELECT DISTINCT user_id
  FROM `fukui-tourism.evaluation.recommendations`
  WHERE created_at >= {S} AND created_at < {E}
),
gen_after AS (
  SELECT user_id, COUNT(*) AS n_gen_after
  FROM `fukui-tourism.evaluation.recommendations`
  WHERE created_at >= {E}
  GROUP BY user_id
)
SELECT p.user_id, p.first_prof, p.last_prof, p.n_prof,
       IFNULL(ga.n_gen_after, 0) AS n_gen_after
FROM prof p
LEFT JOIN gen g ON g.user_id = p.user_id
LEFT JOIN gen_after ga ON ga.user_id = p.user_id
WHERE g.user_id IS NULL
ORDER BY p.first_prof
"""
nogen = list(client.query(q).result())
print(f'窓内登録あり・窓内生成なし: {len(nogen)} 人（うち窓後に生成あり: {sum(1 for r in nogen if r.n_gen_after > 0)} 人）')

id_list = ','.join(f"'{r.user_id}'" for r in nogen)
logs = collections.defaultdict(list)
for r in client.query(f"""
SELECT user_id, session_id, action_type, action_detail, timestamp
FROM `fukui-tourism.evaluation.session_logs`
WHERE user_id IN ({id_list}) AND timestamp >= {S} AND timestamp < {E}
ORDER BY user_id, timestamp
""").result():
    logs[r.user_id].append(r)

patterns = collections.Counter()
for r in nogen:
    evs = logs.get(r.user_id, [])
    after = [e for e in evs if e.timestamp > r.last_prof]
    has_submit = any(e.action_type == 'submit' and e.action_detail == 'profile_registered' for e in evs)
    after_types = collections.Counter(f'{e.action_type}:{e.action_detail}' for e in after)
    if not evs:
        key = 'session_logsに記録なし'
    elif not has_submit:
        key = 'profile_registered のsubmitログ自体なし'
    elif not after:
        key = 'submit後のログなし'
    else:
        key = 'submit後ログ: ' + ', '.join(f'{k}×{n}' for k, n in sorted(after_types.items()))
    patterns[key] += 1
    print(f'{r.user_id}\t{str(r.last_prof)[:19]}\t登録{r.n_prof}回\t{key}')

print('\n== パターン別人数 ==')
for k, n in patterns.most_common():
    print(f'{n}\t{k}')

rows3 = list(client.query(f"""
SELECT action_type, COUNT(*) AS n
FROM `fukui-tourism.evaluation.session_logs`
WHERE timestamp >= {S} AND timestamp < {E}
  AND (LOWER(action_type) LIKE '%error%' OR LOWER(action_type) LIKE '%fail%'
       OR LOWER(action_detail) LIKE '%error%' OR LOWER(action_detail) LIKE '%fail%'
       OR LOWER(action_detail) LIKE '%timeout%' OR LOWER(action_detail) LIKE '%exception%')
GROUP BY action_type
""").result())
print('\n== エラー語を含むログ（窓内・全体） ==')
print('\n'.join(f'{r.action_type}\t{r.n}' for r in rows3) if rows3 else '該当なし')
