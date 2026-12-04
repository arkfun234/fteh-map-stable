# -*- coding: utf-8 -*-
"""廃業・休業スポットの id リスト（data/closed_spots.json）

embeddings_spot の名称に「廃業」「休業」等の表記が無い施設（例: こはち detail_4112）を、
参照データ（grounding / reference / 画像）の候補から id で除外するための台帳。
名前正規表現による除外（registered_user_recommender.CLOSED_SPOT_NAME_RE）とは独立に働く。

レコード: {"id": "detail_NNNN", "name": str, "status": "廃業"|"休業",
           "reason": str, "verified_on": "YYYY-MM-DD", "source_url": str,
           "hotel_name": str（任意。hotels.json の name。あれば【宿泊施設情報】の注入からも除外）}

名前正規表現 CLOSED_SPOT_NAME_RE は恒久的な閉鎖語（廃業|閉店|閉館）だけに絞る（2026-10-24）。
休館・休業は一時的な場合があり、embeddings_spot の名称に古い注記が残ることがある
（例: 今庄365温泉やすらぎ【…休業中】は 2023 年 10 月に再開、スキージャム勝山 ※7/13大雨のため臨時休業）ため、
名称では除外せず、本当に休止中の施設だけをこの台帳に status: 休業 で個別登録する。

使い方:
    from closed_spots import CLOSED_SPOT_NAME_RE, closed_spot_ids, closed_hotel_names
    ids = closed_spot_ids()                       # ['detail_4112', ...]（ファイルが無ければ []）
    names = closed_hotel_names()                  # ['料理旅館 古八']（hotel_name を持つレコードのみ）

使い方:
    from closed_spots import closed_spot_ids
    ids = closed_spot_ids()                       # ['detail_4112']（ファイルが無ければ []）
"""
import json
import logging
import os
import re

logger = logging.getLogger(__name__)

CLOSED_SPOTS_PATH = os.path.normpath(os.path.join(
    os.path.dirname(os.path.abspath(__file__)), '..', 'data', 'closed_spots.json'))
# スポット名にこの語を含む施設は参照データの候補から無条件で除外する（恒久的な閉鎖語のみ。
# 休館・休業は台帳で個別管理。registered_user_recommender が SQL の REGEXP_CONTAINS に埋め込む）
CLOSED_SPOT_NAME_RE = r'廃業|閉店|閉館'
VALID_STATUS = ('廃業', '休業')
REQUIRED_KEYS = ('id', 'name', 'status', 'reason', 'verified_on', 'source_url')
OPTIONAL_KEYS = ('hotel_name',)
ID_RE = re.compile(r'^detail_\d+$')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')


def validate_closed_spots(records):
    """台帳の各レコードを検証し、問題があれば ValueError（メッセージに全件の不備を列挙）"""
    problems = []
    seen = set()
    if not isinstance(records, list):
        raise ValueError('closed_spots.json はレコードの配列である必要があります')
    for i, r in enumerate(records):
        if not isinstance(r, dict):
            problems.append(f'[{i}] レコードが dict でない')
            continue
        missing = [k for k in REQUIRED_KEYS if k not in r]
        if missing:
            problems.append(f'[{i}] キー不足: {missing}')
        extra = [k for k in r if k not in REQUIRED_KEYS and k not in OPTIONAL_KEYS]
        if extra:
            problems.append(f'[{i}] 未知のキー: {extra}')
        sid = r.get('id')
        if not isinstance(sid, str) or not ID_RE.match(sid):
            problems.append(f'[{i}] id の形式が不正: {sid!r}（detail_NNNN）')
        elif sid in seen:
            problems.append(f'[{i}] id が重複: {sid}')
        else:
            seen.add(sid)
        if not (isinstance(r.get('name'), str) and r['name'].strip()):
            problems.append(f'[{i}] name が空')
        if r.get('status') not in VALID_STATUS:
            problems.append(f'[{i}] status が不正: {r.get("status")!r}（{"|".join(VALID_STATUS)}）')
        if not (isinstance(r.get('reason'), str) and r['reason'].strip()):
            problems.append(f'[{i}] reason が空')
        if not (isinstance(r.get('verified_on'), str) and DATE_RE.match(r['verified_on'])):
            problems.append(f'[{i}] verified_on が YYYY-MM-DD でない: {r.get("verified_on")!r}')
        if not isinstance(r.get('source_url', ''), str):
            problems.append(f'[{i}] source_url が文字列でない')
        if 'hotel_name' in r and not (isinstance(r['hotel_name'], str) and r['hotel_name'].strip()):
            problems.append(f'[{i}] hotel_name が空（不要なら項目ごと省く）')
    if problems:
        raise ValueError('closed_spots.json の不備: ' + '; '.join(problems))
    return records


def load_closed_spots(path=CLOSED_SPOTS_PATH):
    """台帳を読み込み検証して返す。ファイルが無ければ []"""
    if not os.path.exists(path):
        logger.warning(f"closed_spots.json not found: {path} (no id-based exclusion)")
        return []
    with open(path, encoding='utf-8') as f:
        records = json.load(f)
    return validate_closed_spots(records)


def closed_spot_ids(path=CLOSED_SPOTS_PATH):
    """除外対象の id（重複なし・昇順）。ファイルが無ければ []"""
    return sorted({r['id'] for r in load_closed_spots(path)})


def closed_hotel_names(path=CLOSED_SPOTS_PATH):
    """hotels.json の注入から除外する施設名（台帳で hotel_name を持つレコードのみ。重複なし・昇順）"""
    return sorted({r['hotel_name'] for r in load_closed_spots(path) if r.get('hotel_name')})


def exclude_closed_hotels(hotels, names):
    """hotels.json のリストから name が names に含まれる施設を除く。戻り値 (残り, 除外した施設名)"""
    names = set(names or [])
    kept = [h for h in hotels if h.get('name') not in names]
    excluded = [h['name'] for h in hotels if h.get('name') in names]
    return kept, excluded


def exclude_closed(items, ids, key='id'):
    """dict のリストから id が ids に含まれるものを除く。戻り値 (残り, 除外したもの)"""
    ids = set(ids or [])
    kept = [x for x in items if x.get(key) not in ids]
    excluded = [x for x in items if x.get(key) in ids]
    return kept, excluded


def sql_id_list(ids):
    """f-string で組むクエリ用の id リテラル（"'detail_1','detail_2'"）。形式検証済みの id のみ通す"""
    safe = [i for i in ids if ID_RE.match(i)]
    return ', '.join(f"'{i}'" for i in safe)
