# -*- coding: utf-8 -*-
"""registered_user_recommender.py のプロンプト静的部分の文字数差分を算出

プロンプト内の文字列リテラル行（'...',）の増減を git diff から集計する。

実行: python tools/prompt_delta.py [基点リビジョン] [比較リビジョン]
  （リポジトリ内の任意のディレクトリから。省略時は f4021de7..HEAD、
    比較リビジョン省略時は基点..作業ツリー）
"""
import re
import subprocess
import sys

revs = sys.argv[1:3] or ['f4021de7', 'HEAD']

diff = subprocess.run(
    ['git', 'diff', *revs, '--',
     # :/ でリポジトリルート相対のパス指定（任意のディレクトリから実行可能に）
     ':/student-eval-2026/src/registered_user_recommender.py'],
    capture_output=True).stdout.decode('utf-8')

added, removed = [], []
for line in diff.splitlines():
    if line.startswith('+++') or line.startswith('---'):
        continue
    if line.startswith('+'):
        added.append(line[1:])
    elif line.startswith('-'):
        removed.append(line[1:])

LIT = re.compile(r"^\s*'(.*)',?\s*$")

def prompt_len(lines):
    total = 0
    for l in lines:
        m = LIT.match(l.rstrip('\r'))
        if m:
            # SQL文字列リテラル中の \\n は実プロンプトでは改行1文字
            s = m.group(1).replace('\\\\n', '\n')
            total += len(s)
    return total

a = prompt_len(added)
r = prompt_len(removed)
out = f'added lines={len(added)} removed lines={len(removed)}\n'
out += f'prompt static delta: +{a} chars / -{r} chars / net {a - r:+d} chars\n'
sys.stdout.buffer.write(out.encode('utf-8'))
