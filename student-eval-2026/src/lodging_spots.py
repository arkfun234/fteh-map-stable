# -*- coding: utf-8 -*-
"""宿泊施設にあたるスポットの id 一覧（data/lodging_spots.json）

tools/build_lodging_spots.py が機械的に生成するファイルを読む。スポット検索の「宿泊施設の上限」
（環境変数 SPOT_LODGING_CAP。registered_user_recommender）でだけ使う。上限が無効のときは読み込まない。

ファイル: {"spots": [{"id": "detail_NNNN", "name": str, "reasons": [...], ...}, ...], ...}

使い方:
    from lodging_spots import lodging_spot_ids, lodging_spot_names
    ids = lodging_spot_ids()        # ['detail_1323', ...]（重複なし・昇順）
    names = lodging_spot_names()    # {'ホテルうみんぴあ', ...}（ログの照合用）
"""
import json
import os
import re

LODGING_SPOTS_PATH = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'lodging_spots.json'))
ID_RE = re.compile(r'^detail_\d+$')


def load_lodging_spots(path=LODGING_SPOTS_PATH):
    """一覧を読み込み検証して spots の配列を返す。ファイルが無い・形式が不正なら例外
    （上限を有効にしたのに一覧が無い状態で黙って動かさない。呼び出し側が上限を無効にして続行する）"""
    with open(path, encoding='utf-8') as f:
        data = json.load(f)
    spots = data.get('spots') if isinstance(data, dict) else None
    if not isinstance(spots, list) or not spots:
        raise ValueError('lodging_spots.json に spots の配列が無い、または空です')
    problems = []
    seen = set()
    for i, s in enumerate(spots):
        sid = s.get('id') if isinstance(s, dict) else None
        if not isinstance(sid, str) or not ID_RE.match(sid):
            problems.append(f'[{i}] id の形式が不正: {sid!r}')
        elif sid in seen:
            problems.append(f'[{i}] id が重複: {sid}')
        else:
            seen.add(sid)
        if not (isinstance(s, dict) and isinstance(s.get('name'), str) and s['name'].strip()):
            problems.append(f'[{i}] name が空')
    if problems:
        raise ValueError('lodging_spots.json の不備: ' + '; '.join(problems))
    return spots


def lodging_spot_ids(path=LODGING_SPOTS_PATH):
    """宿泊施設スポットの id（重複なし・昇順）"""
    return sorted({s['id'] for s in load_lodging_spots(path)})


def lodging_spot_names(path=LODGING_SPOTS_PATH):
    """宿泊施設スポットの名前の集合（スナップショット上、名前は一意。ログで SQL の is_lodging と照合する）"""
    return {s['name'] for s in load_lodging_spots(path)}
