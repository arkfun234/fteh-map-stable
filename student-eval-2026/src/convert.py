"""
FTEH 宿泊施設一覧 -> hotels.json 変換スクリプト
使い方: python convert.py <input.xlsx>
出力:  同フォルダに hotels.json が生成されます
"""
import openpyxl
import json
import re
import sys
from pathlib import Path
from urllib.parse import quote


def clean_area(s):
    s = re.sub(r'\uff08[^\uff09]*\uff09', '', str(s)).strip()
    s = re.sub(r'\u30a8\u30ea\u30a2$', '', s).strip()
    return s


def fmt_time(v):
    if v is None:
        return None
    if isinstance(v, (int, float)):
        total_min = round(float(v) * 24 * 60)
        h = (total_min // 60) % 24
        m = total_min % 60
        return f"{h:02d}:{m:02d}"
    return str(v)[:5]


def maps_url(name):
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote(name)


def get_cell_url(cell):
    if cell.hyperlink:
        target = cell.hyperlink.target or ''
        return target.strip()
    val = str(cell.value or '').strip()
    if val.startswith('http'):
        return val
    return ''


def convert(input_path):
    wb = openpyxl.load_workbook(input_path)

    if '\u5bbf\u6cca\u65bd\u8a2d\u4e00\u89a7' not in wb.sheetnames:
        print("ERROR: シートが見つかりません")
        sys.exit(1)

    ws = wb['\u5bbf\u6cca\u65bd\u8a2d\u4e00\u89a7']
    rows = list(ws.iter_rows())
    header = [str(c.value).strip() if c.value else '' for c in rows[0]]

    def col(name):
        return header.index(name) if name in header else None

    i_city  = col('\u5e02\u753a\u6751')
    i_area  = col('\u30a8\u30ea\u30a2')
    i_name  = col('\u65bd\u8a2d\u540d')
    i_type  = col('\u65bd\u8a2d\u30bf\u30a4\u30d7')
    i_in    = col('\u30c1\u30a7\u30c3\u30af\u30a4\u30f3')
    i_out   = col('\u30c1\u30a7\u30c3\u30af\u30a2\u30a6\u30c8')
    i_onsen = col('\u6e29\u6cc9')
    i_hp    = col('\u30db\u30fc\u30e0\u30da\u30fc\u30b8')

    records = []
    for row in rows[1:]:
        name_cell = row[i_name]
        if not name_cell.value:
            continue

        name = str(name_cell.value).strip()
        hp   = get_cell_url(row[i_hp]) if i_hp is not None else ''

        records.append({
            "name":     name,
            "city":     str(row[i_city].value or '').strip(),
            "area":     clean_area(str(row[i_area].value or '')),
            "type":     str(row[i_type].value or '').strip(),
            "onsen":    str(row[i_onsen].value or '') == '\u6709',
            "checkin":  fmt_time(row[i_in].value),
            "checkout": fmt_time(row[i_out].value),
            "homepage": hp,
            "mapsUrl":  maps_url(name),
        })

    output_path = Path(input_path).parent / 'hotels.json'
    lines = []
    for r in records:
        lines.append(
            '  {"name": ' + json.dumps(r["name"], ensure_ascii=False) +
            ', "city": ' + json.dumps(r["city"], ensure_ascii=False) +
            ', "area": ' + json.dumps(r["area"], ensure_ascii=False) +
            ', "type": ' + json.dumps(r["type"], ensure_ascii=False) +
            ', "onsen": ' + str(r["onsen"]).lower() +
            ', "checkin": ' + json.dumps(r["checkin"]) +
            ', "checkout": ' + json.dumps(r["checkout"]) +
            ', "homepage": ' + json.dumps(r["homepage"], ensure_ascii=False) +
            ', "mapsUrl": ' + json.dumps(r["mapsUrl"], ensure_ascii=False) + '}'
        )

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(lines) + '\n]')

    print("完了: " + str(len(records)) + "件 -> hotels.json")
    no_hp = sum(1 for r in records if not r['homepage'])
    print("ホームページあり: " + str(len(records)-no_hp) + "件 / なし: " + str(no_hp) + "件")


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("使い方: python convert.py <input.xlsx>")
        sys.exit(1)
    convert(sys.argv[1])
