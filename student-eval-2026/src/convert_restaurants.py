"""
飲食店FTEH → restaurants.json 変換スクリプト
使い方: python convert_restaurants.py <input.xlsx>
出力:  同フォルダに restaurants.json が生成されます

※エリア列が空欄のため、現時点では city（市町村）と type（食分類）のみ収録。
  エリア列が入力されたら、このスクリプトに area 列を追加してください。
"""
import openpyxl
import json
import sys
from pathlib import Path
from urllib.parse import quote


def maps_url(name: str) -> str:
    return "https://www.google.com/maps/dir/?api=1&destination=" + quote(name)


def get_cell_url(cell) -> str:
    """ハイパーリンクがあれば使用、なければ施設名から自動生成するための空文字を返す"""
    if cell.hyperlink and cell.hyperlink.target:
        return cell.hyperlink.target.strip()
    return ''


def convert(input_path: str) -> None:
    wb = openpyxl.load_workbook(input_path)
    ws = wb['Sheet1']
    rows = list(ws.iter_rows())
    header = [str(c.value).strip() if c.value else '' for c in rows[0]]

    def col(name):
        return header.index(name) if name in header else None

    i_city = col('市町村')
    i_area = col('エリア')
    i_name = col('施設名')
    i_type = col('食分類')
    i_map  = col('Google MAP')

    records = []
    for row in rows[1:]:
        name_cell = row[i_name]
        if not name_cell.value:
            continue
        name = str(name_cell.value).strip()

        # Google MAPリンク：ハイパーリンクがあれば使う、なければ自動生成
        map_url = get_cell_url(row[i_map]) if i_map is not None else ''
        if not map_url:
            map_url = maps_url(name)

        city = str(row[i_city].value or '').strip() if i_city is not None else ''
        area = str(row[i_area].value or '').strip() if i_area is not None else ''
        food_type = str(row[i_type].value or '').strip() if i_type is not None else ''

        record = {
            "name": name,
            "city": city,
            "type": food_type,
            "mapsUrl": map_url,
        }
        # エリア列が入力されている場合のみ追加
        if area:
            record["area"] = area

        records.append(record)

    output_path = Path(input_path).parent / 'restaurants.json'
    lines = []
    for r in records:
        parts = [
            '"name": ' + json.dumps(r["name"], ensure_ascii=False),
            '"city": ' + json.dumps(r["city"], ensure_ascii=False),
        ]
        if "area" in r:
            parts.append('"area": ' + json.dumps(r["area"], ensure_ascii=False))
        parts.append('"type": ' + json.dumps(r["type"], ensure_ascii=False))
        parts.append('"mapsUrl": ' + json.dumps(r["mapsUrl"], ensure_ascii=False))
        lines.append('  {' + ', '.join(parts) + '}')

    with open(output_path, 'w', encoding='utf-8') as f:
        f.write('[\n' + ',\n'.join(lines) + '\n]')

    print(f"完了: {len(records)}件 -> {output_path}")
    no_map_count = sum(1 for r in records if not get_cell_url_check(r))


def get_cell_url_check(r):
    return True  # placeholder, not used for counting


if __name__ == '__main__':
    if len(sys.argv) < 2:
        print("使い方: python convert_restaurants.py <input.xlsx>")
        sys.exit(1)
    convert(sys.argv[1])
