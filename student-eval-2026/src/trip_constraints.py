"""Shared trip constraints; no psychology, cloud calls or timetable assumptions."""
import re
import unicodedata

TRANSPORT_NOTICE = '交通案内：以下の時刻・移動時間は行程上の目安で、運行時刻表の確認結果ではありません。利用日・路線の運行状況は交通事業者の公式案内で確認してください。'

def is_day_trip(request):
    text = unicodedata.normalize('NFKC', str(request or ''))
    # A conflicting overnight duration must not silently disable lodging.
    if re.search(r'[1-9一二三四五六七八九]+泊|[一二三四五六七八九1-9]+\s*晚', text):
        return False
    return bool(re.search(r'日帰り(?!ではな|でなく|ではなく)|日归|当日往返|宿泊(?:は)?しません|宿泊なし', text))

def apply_trip_constraints(query):
    marker = "    __PSYCH_V11_EXTENSION__"
    assert query.count(marker) == 1
    # Bind the same validated travel_preferences used by the teacher's template.
    rules = r"""
    '\n【共通の旅行条件・交通の正確性（宿泊関連指示より優先）】',
    '\n宿泊提案のルール、宿泊施設情報、宿の選定・見出し・該当なし文は、宿泊を伴う旅程にだけ適用します。日帰り・宿泊不要の場合、本文でも宿泊を勧めず、宿泊節や「一覧に該当する宿はありません。」を出力しないでください。日程が矛盾する場合は断定せず確認を促してください。',
    '\n交通の路線名・交通手段は参考情報に沿って提案できます。便の出発・到着時刻を事実として示すには、利用日、路線、区間に対応する交通事業者の時刻表の根拠が必要です。観光客の感想やアクセス所要時間は時刻表の根拠ではありません。根拠のない9:20発などの便時刻は創作せず「運行時刻は要確認」としてください。訪問時間・乗車所要時間を提案する場合は計画上の目安と明示し、乗換・待ち時間の余裕を確保してください。',
"""
    return query.replace(marker, rules + marker)

def validate_generated_text(text, request):
    """Conservative display guard: remove day-trip lodging sections; label timing.

    Does not assert that a quoted clock value proves a current timetable. No
    trusted timetable provenance is supplied by the current generation interface.
    """
    if is_day_trip(request):
        lines = text.splitlines(keepends=True)
        kept, skip_level = [], None
        for line in lines:
            heading = re.match(r'^\s*(#{1,6})\s*(.*?)\s*$', line)
            if heading and re.search(r'宿泊|ホテル.*(?:提案|おすすめ)|旅館.*(?:提案|おすすめ)', heading[2]):
                skip_level = len(heading[1]); continue
            if skip_level is not None:
                if heading and len(heading[1]) <= skip_level:
                    skip_level = None
                else:
                    continue
            if re.search(r'一覧に該当する宿はありません|(?:ホテル|旅館|宿).{0,30}(?:に宿泊|に泊ま|で一泊|への宿泊をおすすめ)', line):
                continue
            kept.append(line)
        text = ''.join(kept).rstrip()
    # Remove apparent service departure/arrival clock values, not itinerary headings.
    text = re.sub(r'(?<!\d)\d{1,2}[:：]\d{2}\s*(?:頃)?\s*(?:発|着)(?!想)', '（運行時刻は要確認）', text)
    if re.search(r'バス|鉄道|電車|列車|公共交通', text) and re.search(r'\d{1,2}[:：]\d{2}|\d+\s*(?:分|時間)', text):
        if TRANSPORT_NOTICE not in text:
            text = TRANSPORT_NOTICE + '\n\n' + text
    return text
