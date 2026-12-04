"""
宿泊施設カード照合ロジック

- 照合対象を「宿泊施設の提案」節（見出しの次から次の見出しの手前まで）に限定する
- 節見出しが無い場合は明示的な宿の推薦文だけを照合する（呼び出し側でログを残す）
- 比較は NFKC 正規化 + 空白除去（全角/半角スペース等の表記揺れに耐える）
- カードの並びは本文（節内）の登場順
"""

import re
import unicodedata

# 見出し行のパターン（markdown見出し / 【…】 / 記号見出し / 太字単独行）
_MD_HEADING_RE = re.compile(r'^#{1,6}\s+\S')
_BRACKET_HEADING_RE = re.compile(r'^【[^】]+】$')
_SYMBOL_HEADING_RE = re.compile(r'^[■◆●▼◇○☆★][\s　]*\S')
_BOLD_HEADING_RE = re.compile(r'^\*\*[^*]+\*\*[:：]?$')

# 宿泊提案節の見出し判定（「宿泊施設の提案」「宿泊施設のご提案」「■ 宿泊施設」等の
# 表記揺れを許容。「宿泊エリアへ移動」のような旅程内見出しは拾わない）
_LODGING_HEADING_RE = re.compile(
    r'(?:おすすめ|お勧め)?(?:宿泊施設|宿泊先|宿泊|ホテル|旅館)(?:の)?(?:ご)?(?:提案|おすすめ|お勧め|推薦|紹介|候補)?'
)

# 宿泊提案節の後続として既知のセクション名（見出しレベルに関わらず節の終端とみなす）
_KNOWN_FOLLOWING_SECTION_RE = re.compile(r'観光スポット|ギャラリー|アンケート|旅のポイント|注意事項')


def normalize_name(s):
    """NFKC 正規化 + 空白除去（全角/半角スペースの揺れに耐える）"""
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', s))


def is_heading_line(line):
    """本文の1行が見出しとみなせるか"""
    s = line.strip()
    if not s:
        return False
    return bool(
        _MD_HEADING_RE.match(s)
        or _BRACKET_HEADING_RE.match(s)
        or _SYMBOL_HEADING_RE.match(s)
        or _BOLD_HEADING_RE.match(s)
    )


def is_lodging_heading(line):
    """Recognize a complete recommendation title, never a timed itinerary action."""
    if not is_heading_line(line):
        return False
    title = strip_heading_decoration(line)
    title = re.sub(r'\s+#+\s*$', '', title)  # Markdown closing hashes
    title = title.strip('🏨🛏️🛌 \t:：')
    title = title.strip('【】').strip('* ').strip()
    return _LODGING_HEADING_RE.fullmatch(normalize_name(title)) is not None


def extract_lodging_section(text, hotel_names=None):
    """「宿泊施設の提案」節を抽出する。

    節の範囲は見出し行の直後から「節の終端とみなす行」の手前まで。
    節の終端とみなすのは:
      - 節見出しと同レベル以上の markdown 見出し（## 節に対する ## / # 等）
      - 【】・記号見出し（節レベル相当とみなす）
      - 既知の後続セクション名（観光スポットギャラリー・アンケート等）を含む見出し
    節見出しより下位レベルの見出し（### 等）や太字行は、施設名が
    hotels.json に一致するかどうかに関わらず節の終端とみなさない
    （リスト外の施設見出しで節が切断され、後続のリスト内施設の
    カードが消えるのを防ぐ）。
    ただし施設名を含む見出し行は、レベルに関わらず節の終端とみなさない。
    見出しが見つからない場合は None を返す。
    """
    normalized_hotel_names = [normalize_name(n) for n in (hotel_names or [])]

    lines = text.splitlines(keepends=True)
    offsets = []
    pos = 0
    for line in lines:
        offsets.append(pos)
        pos += len(line)

    heading_indices = [i for i, line in enumerate(lines) if is_heading_line(line)]

    def _md_heading_level(line):
        m = re.match(r'^(#{1,6})\s', line.strip())
        return len(m.group(1)) if m else None

    def _contains_hotel_name(line):
        norm_line = normalize_name(line)
        return any(name and name in norm_line for name in normalized_hotel_names)

    for i in heading_indices:
        if is_lodging_heading(lines[i]):
            lodging_level = _md_heading_level(lines[i]) or 2  # 非markdown見出しは節レベル(##)相当
            start = offsets[i] + len(lines[i])
            end = len(text)
            for j in heading_indices:
                if j <= i:
                    continue
                s = lines[j]
                # 施設名入りの見出し（節内の小見出し）は節の終端としない
                if _contains_hotel_name(s):
                    continue
                # 既知の後続セクションはレベルに関わらず終端
                if _KNOWN_FOLLOWING_SECTION_RE.search(s):
                    end = offsets[j]
                    break
                level = _md_heading_level(s)
                if level is not None:
                    if level <= lodging_level:
                        end = offsets[j]  # 同レベル以上の見出し = 次の節
                        break
                    continue  # 下位見出し（### 等）は終端としない
                if _BOLD_HEADING_RE.match(s.strip()):
                    continue  # 太字行は終端としない
                end = offsets[j]  # 【】・記号見出しは節レベル相当 = 終端
                break
            return text[start:end]
    return None


# 温泉系の要望語（この語が要望文にあれば、温泉なし施設をプロンプトに注入しない）
ONSEN_REQUEST_RE = re.compile(r'温泉|露天風呂|源泉|湯')


def filter_hotels_for_onsen_request(hotels, request_text):
    """要望文に温泉系の語が含まれる場合、温泉なし施設を注入リストから除外する

    プロンプトの選定指示（第2防壁）だけでは温泉なし施設の混入を防げなかったため、
    モデルに見せない決定論的な第1防壁として使う。
    戻り値: (残す施設リスト, 除外した施設名リスト)

    既知の限界（2026-09-11 記録）: 「温泉がなくてもよい」のような否定文も
    語が含まれるため除外される。当面許容し、否定表現の扱いは9月中に検討。
    """
    if not request_text or not ONSEN_REQUEST_RE.search(request_text):
        return hotels, []
    kept = [h for h in hotels if h.get('onsen')]
    excluded = [h['name'] for h in hotels if not h.get('onsen')]
    return kept, excluded


# 空引用の検出パターン（「公式の紹介では「」とのことです。」型。カギ括弧内が空白のみも含む）
EMPTY_QUOTE_RE = re.compile(r'公式の紹介では\s*「[\s　]*」')

# 「公式の紹介では「…」とのことです。」一文のパターン
# （引用内の「」一段ネスト・『』を許容。末尾の句点までを一文として扱う）
OFFICIAL_QUOTE_SENTENCE_RE = re.compile(
    r'公式の紹介では「((?:[^「」]|「[^「」]*」|『[^『』]*』)+?)」とのことです。'
)


def normalize_quote_text(s):
    """引用照合用の正規化（NFKC+空白除去に加えカッコ種『』→「」の統一）"""
    return normalize_name(s.replace('『', '「').replace('』', '」'))


def quote_in_descriptions(quote, norm_descs):
    """引用文がスポット説明文（正規化済みリスト）のいずれかに部分一致するか。

    - プロンプトには説明文の200字切り詰めが渡るため、引用が説明文の
      部分文字列であれば実在とみなす（完全一致は要求しない）
    - 引用内の省略記号（…）は NFKC 正規化で '...' になるため、そこで分割した
      各断片が同一の説明文内に全て現れれば実在とみなす
    """
    nq = normalize_quote_text(quote)
    segments = [seg for seg in nq.split('...') if seg]
    if not segments:
        return True  # 空引用は EMPTY_QUOTE_RE の検知対象（ここでは削除しない）
    for d in norm_descs:
        if all(seg in d for seg in segments):
            return True
    return False


def remove_fabricated_quotes(text, descriptions):
    """どのスポット説明文とも一致しない創作引用の一文だけを本文から削除する。

    - 削除単位は「公式の紹介では「…」とのことです。」の一文のみ
      （前後の属性行・公式サイト案内・段落は残す）
    - 実在文言の別施設への流用（誤帰属）は削除しない
      （いずれかの説明文に部分一致すれば実在扱い。従来のログ検知に委ねる）
    - 一文の削除で行が空（または箇条書き記号のみ）になる場合は行ごと除去する

    Returns:
        (新本文, 削除詳細のリスト)
        削除詳細は「施設名|best_ratio=0.12|quote=引用先頭…」形式（ログ記録用）
    """
    import difflib

    norm_descs = [normalize_quote_text(d) for d in (descriptions or []) if d]
    norm_descs = [d for d in norm_descs if d]
    removed = []
    out = text
    # 後ろの一致から順に処理する（前方のオフセットを保ったまま削除するため）
    for m in reversed(list(OFFICIAL_QUOTE_SENTENCE_RE.finditer(text))):
        quote = m.group(1)
        if quote_in_descriptions(quote, norm_descs):
            continue
        # どの施設ブロック内か（直前の markdown 小見出し）をログ用に特定
        facility = '(見出しなし)'
        for hm in re.finditer(r'^#{2,6}\s+.+$', text[:m.start()], re.M):
            facility = strip_heading_decoration(hm.group(0))
        nq = normalize_quote_text(quote)
        best = max((difflib.SequenceMatcher(None, nq, d).ratio() for d in norm_descs),
                   default=0.0)
        removed.append(f'{facility}|best_ratio={best:.2f}|quote={quote[:120]}')
        start, end = m.span()
        line_start = out.rfind('\n', 0, start) + 1
        line_end = out.find('\n', end)
        if line_end == -1:
            line_end = len(out)
        rest = out[line_start:start] + out[end:line_end]
        if not rest.strip() or rest.strip() in ('*', '-'):
            # 一文の削除で行が空（箇条書き記号のみ）になる場合は行ごと削除
            cut_end = line_end + 1 if line_end < len(out) else line_end
            out = out[:line_start] + out[cut_end:]
            # 行削除の結果、削除箇所に改行が3連続（空行2連続）残る場合のみ1つ詰める
            # （引用行の上下どちらか一方だけが空行だったケースの段落区切りは保持する）
            if (out[line_start:line_start + 1] == '\n'
                    and out[max(0, line_start - 2):line_start] == '\n\n'):
                out = out[:line_start] + out[line_start + 1:]
        else:
            out = out[:start] + out[end:]
    removed.reverse()  # 本文の登場順に戻す
    return out, removed

# 見出し名の先頭番号（「1. 」「①」等）
_HEADING_NUMBERING_RE = re.compile(r'^[0-9０-９]+[.．、)）]\s*|^[①-⑳]\s*')


def strip_heading_decoration(line):
    """見出し行から装飾（#・記号・【】・太字・先頭番号）を除いた表示名を返す"""
    s = line.strip()
    s = re.sub(r'^#{1,6}\s*', '', s)
    s = re.sub(r'^[■◆●▼◇○☆★][\s　]*', '', s)
    m = re.match(r'^【([^】]+)】$', s)
    if m:
        s = m.group(1)
    m = re.match(r'^\*\*([^*]+)\*\*[:：]?$', s)
    if m:
        s = m.group(1)
    s = _HEADING_NUMBERING_RE.sub('', s)
    return s.strip()


def find_unlisted_section_names(text, hotels):
    """「宿泊施設の提案」節内の施設見出しからリスト外の名称を検出する（出力バリデーション用）。

    節見出し以降の見出し行を直接走査する:
      - 節見出しと同レベル以上の markdown 見出し、または【】・記号見出し
        （いずれも施設名を含まないもの）が来たら節の終わりとして打ち切る
      - それ以外の下位見出し（### 等）・太字行を施設見出し候補とみなし、
        hotels のどの名称とも照合（正規化+部分一致）しないものを返す
      - 「温泉: あり」のようなコロンを含む欄形式の太字行は施設名でないため除外

    Returns:
        リスト外とみなした見出し名のリスト（本文の登場順・装飾除去済み）
    """
    normalized_hotel_names = [normalize_name(h['name']) for h in hotels]

    def contains_hotel_name(s):
        norm = normalize_name(s)
        return any(n and n in norm for n in normalized_hotel_names)

    lines = text.splitlines()
    start = None
    lodging_level = 2  # 見出しが markdown 以外（■等）の場合は節レベル相当とみなす
    for i, line in enumerate(lines):
        if is_lodging_heading(line):
            start = i
            m = re.match(r'^\s*(#{1,6})\s', line.strip())
            if m:
                lodging_level = len(m.group(1))
            break
    if start is None:
        return []

    unlisted = []
    for line in lines[start + 1:]:
        s = line.strip()
        if not is_heading_line(s):
            continue
        if contains_hotel_name(s):
            continue  # リスト内施設の見出し（節の終端ともみなさない）
        m = re.match(r'^(#{1,6})\s', s)
        if m and len(m.group(1)) <= lodging_level:
            break  # 次の節（同レベル以上の markdown 見出し）
        if not m and not _BOLD_HEADING_RE.match(s):
            break  # 【】・記号見出しは節区切りとみなす
        name = strip_heading_decoration(s)
        if not name or re.search(r'[:：]', name):
            continue  # 欄形式（「温泉: あり」等）は施設名でない
        unlisted.append(name)
    return unlisted


# 宿泊提案節からリスト外施設ブロックを全て削除した結果、紹介できる施設が残らない場合に置く定型文
# （プロンプト側の「一覧に該当する宿が無ければ…とだけ書く」指示と同じ文）
NO_LISTED_LODGING_TEXT = '一覧に該当する宿はありません。'


def remove_unlisted_lodging_blocks(text, hotels, spot_names=None):
    """「宿泊施設の提案」節内の、hotels.json のどの名称とも、参照データ（reference）の
    ▼公式スポット名とも照合しない施設ブロック（創作名）を削除する（出力ガード）。

    経緯: 2026-10-24 のテスト環境で、ペット可の要望に対し▼公式スポット側の宿泊施設
    （こはち（廃業）・レインボーマリン）が宿泊提案節に出たため、いったん hotels.json のみを
    照合対象にした（771533c3）。廃業・休業スポットが台帳（data/closed_spots.json）と名前正規表現で
    参照データから除外されるようになったため、同日、▼公式スポット由来の宿を条件付きで再許可し、
    照合対象を「hotels.json（台帳の hotel_name を除く）＋参照データのスポット名」に拡張した。

    - 節と施設見出しの判定は find_unlisted_section_names と同じ
      （節見出し以降の markdown 見出し・太字単独行を施設見出し候補とみなし、
      hotels の名称を含まず、spot_names にも無い（name_in_spot_names）ものをリスト外とする。
      欄形式の太字行（「**温泉: あり**」）は施設見出しでもブロック境界でもない）
    - spot_names を省略（None）した場合は hotels.json のみで照合する
    - 節の終端 = 施設名を含まない、節見出しと同レベル以上の markdown 見出し／
      【】・記号見出し／既知の後続セクション名（観光スポットギャラリー等）を含む見出し
    - 施設ブロック = 施設見出し行から、次の施設見出し候補または節の終端の手前まで
    - 削除後に節内へ hotels の名称が一つも残らない場合は、節の中身を
      NO_LISTED_LODGING_TEXT の一文だけにする（冒頭の固定文も落とす）
    - hotels が空、節が無い、リスト外が無い場合は本文を一切変更しない

    Returns:
        (新本文, 削除した施設見出し名のリスト（登場順・装飾除去済み））
    """
    if not hotels:
        return text, []
    normalized_hotel_names = [normalize_name(h['name']) for h in hotels if h.get('name')]
    spot_names = [s for s in (spot_names or []) if s]

    def contains_hotel_name(s):
        norm = normalize_name(s)
        return any(n and n in norm for n in normalized_hotel_names)

    def is_known_facility_heading(s):
        """hotels.json の名称を含む、または参照スポット名に一致する見出しか"""
        if contains_hotel_name(s):
            return True
        return bool(spot_names) and name_in_spot_names(strip_heading_decoration(s), spot_names)

    lines = text.splitlines(keepends=True)
    start = None
    lodging_level = 2  # 見出しが markdown 以外（■等）の場合は節レベル相当とみなす
    for i, line in enumerate(lines):
        if is_lodging_heading(line):
            start = i
            m = re.match(r'^\s*(#{1,6})\s', line.strip())
            if m:
                lodging_level = len(m.group(1))
            break
    if start is None:
        return text, []

    # 節の終端と、節内の施設見出し候補（行番号, リスト内または参照スポットか）
    end = len(lines)
    facility_heads = []
    for i in range(start + 1, len(lines)):
        s = lines[i].strip()
        if not is_heading_line(s):
            continue
        listed = is_known_facility_heading(s)
        m = re.match(r'^(#{1,6})\s', s)
        if not listed:
            if _KNOWN_FOLLOWING_SECTION_RE.search(s):
                break  # 既知の後続セクション
            if m and len(m.group(1)) <= lodging_level:
                break  # 次の節（同レベル以上の markdown 見出し）
            if not m and not _BOLD_HEADING_RE.match(s):
                break  # 【】・記号見出しは節区切り
        name = strip_heading_decoration(s)
        if not name or (not listed and re.search(r'[:：]', name)):
            continue  # 欄形式（「**温泉: あり**」等）は施設見出しでない
        facility_heads.append((i, listed))
    else:
        i = len(lines)
    end = i

    removed = []
    drop = set()
    for k, (i, listed) in enumerate(facility_heads):
        if listed:
            continue
        block_end = facility_heads[k + 1][0] if k + 1 < len(facility_heads) else end
        drop.update(range(i, block_end))
        removed.append(strip_heading_decoration(lines[i].strip()))
    if not removed:
        return text, []

    rest = ''.join(lines[i] for i in range(start + 1, end) if i not in drop)
    kept_heads = [i for i, listed in facility_heads if listed]
    if not kept_heads and not contains_hotel_name(rest):
        # 紹介できる施設が残らない: 節の中身を定型文の一文だけにする
        nl = '\r\n' if lines[start].endswith('\r\n') else '\n'
        drop.update(range(start + 1, end))
        lines[start] = lines[start] + nl + NO_LISTED_LODGING_TEXT + nl + (nl if end < len(lines) else '')
    out = ''.join(line for i, line in enumerate(lines) if i not in drop)
    return out, removed


def name_in_spot_names(name, spot_names):
    """リスト外として検出した名称が公式スポット名一覧に存在するか（NFKC正規化+空白除去の部分一致）。

    True  = リスト外だが▼公式スポットに実在（民宿型・hotels.json のデータギャップ）
    False = grounding のどこにも無い（真の捏造の疑い）
    """
    n = normalize_name(name)
    if not n:
        return False
    for s in spot_names or []:
        sn = normalize_name(s)
        if sn and (n in sn or sn in n):
            return True
    return False


def match_hotels(text, hotels):
    """本文と宿泊施設リストを照合する。

    Returns:
        (matched, fallback_used)
        matched: 節内（見出し無しでは明示的な推薦文）の登場順の施設 dict
        fallback_used: 宿泊提案節の見出しが見つからない場合 True
    """
    hotel_names = [h["name"] for h in hotels]
    section = extract_lodging_section(text, hotel_names)
    fallback_used = section is None
    if section is None:
        # Legacy unheaded recommendations only; incidental itinerary mentions are not cards.
        text = '\n'.join(line for line in text.splitlines()
                         if re.search(r'(?:宿|ホテル|旅館)は|宿泊先.{0,8}(?:おすすめ|提案)|おすすめの(?:宿|ホテル|旅館)', line)
                         and not re.search(r'出発|到着|移動|通過|前を通', line))
    body = normalize_name(section if section is not None else text)

    found = []
    for hotel in hotels:
        idx = body.find(normalize_name(hotel["name"]))
        if idx != -1:
            found.append((idx, hotel))
    found.sort(key=lambda t: t[0])
    return [h for _, h in found], fallback_used
