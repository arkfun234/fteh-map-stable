"""
統合版：縦スクロール + カルーセル表示（重複防止版）
永平寺、三方五湖などの重複を防ぐ修正版
"""
from google.cloud import bigquery
import os
import json
import webbrowser
import pandas as pd
import re
import logging

# ロギングの設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# Cloud Run環境では環境変数が既に設定されている
if not os.getenv('GOOGLE_APPLICATION_CREDENTIALS'):
    # ローカル環境の場合のみ設定
    service_account_paths = [
        'service-account.json',
        '../service-account.json',
        r'C:\Users\user\claude-projects\fukui-tourism-main\chatbot\service-account.json'
    ]
    for path in service_account_paths:
        if os.path.exists(path):
            os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = path
            break

client = bigquery.Client(project='fukui-tourism')

def get_all_images_for_spots(spot_names):
    """CSVファイルから指定された観光地の画像を取得（重複防止版）"""
    if not spot_names:
        logger.warning("No spot names provided to get_all_images_for_spots")
        return {}
    
    # 重複するバリアントを統合
    processed_names = set()
    unique_spots = []
    
    for spot in spot_names:
        # ベース名を抽出（_2、_3、全景、唐門、ライトアップなどを除去）
        base_name = re.sub(r'[_\d]+$', '', spot).strip()
        base_name = re.sub(r'[\s　]+(全景|唐門|夕日|商店街|開高丼|セリ市|ライトアップ).*$', '', base_name).strip()
        
        # 三方五湖関連の正規化
        if '三方五湖' in base_name or 'レインボーライン' in base_name:
            base_name = '三方五湖'
        # 氣比神宮の正規化
        elif '氣比神宮' in base_name or '気比神宮' in base_name:
            base_name = '氣比神宮'
        # 恐竜博物館の正規化
        elif '恐竜' in base_name or 'かつやま恐竜' in base_name:
            base_name = '福井県立恐竜博物館'
        # 永平寺の正規化
        elif '永平寺' in base_name:
            base_name = '永平寺'
        # 一乗谷朝倉氏遺跡の正規化
        elif '一乗谷' in base_name or '朝倉' in base_name:
            base_name = '一乗谷朝倉氏遺跡'
        # 東尋坊の正規化
        elif '東尋坊' in base_name:
            base_name = '東尋坊'
        # 丸岡城の正規化
        elif '丸岡城' in base_name:
            base_name = '丸岡城'
        
        if base_name not in processed_names:
            unique_spots.append(base_name)
            processed_names.add(base_name)
    
    spot_names = unique_spots
    
    print(f"DEBUG: Unique spots after normalization: {spot_names}")
    logger.info(f"Fetching all images for spots: {spot_names}")
    
    try:
        import os
        # Cloud Run環境とローカル環境の両方に対応
        possible_paths = [
            '/app/fukui_photos_final_title_url.csv',     # Cloud Run (プロジェクトルート) - 最優先
            '../fukui_photos_final_title_url.csv',       # 相対パス（1階層上）
            'fukui_photos_final_title_url.csv',          # 同じディレクトリ
            r'C:\Users\user\claude-projects\fukui-tourism-main\fukui_photos_final_title_url.csv',  # ローカル
            r'C:\Users\user\fukui-tourism\chatbot\fukui_photos_final_title_url.csv'  # ローカル（chatbot内）
        ]
        
        csv_path = None
        for path in possible_paths:
            if os.path.exists(path):
                csv_path = path
                break
        
        if not csv_path:
            logger.error(f"CSV file not found in any of the expected paths: {possible_paths}")
            logger.error(f"Current working directory: {os.getcwd()}")
            logger.error(f"Directory contents: {os.listdir('.')[:10]}")  # 最初の10ファイルを表示
            # CSVファイルがない場合は空の辞書を返す（エラーは出すが処理は続行）
            return {}
        
        print(f"Current directory: {os.getcwd()}")
        print(f"Using CSV path: {csv_path}")
    
        # CSVファイルを読み込み（1回だけ）
        df = pd.read_csv(csv_path, encoding='utf-8-sig')
        print(f"Loaded {len(df)} rows from CSV")
    
        # 結果を格納する辞書
        image_groups = {}
        
        # 各観光地名で部分一致検索
        for spot_name in spot_names:
            
            # 恐竜博物館の特別処理
            if spot_name == '福井県立恐竜博物館':
                print(f"DEBUG: Processing dinosaur museum")
                # かつやま恐竜の森とディノパーク関連のみを検索
                matched_df = df[
                    (df['title'].str.contains('かつやま恐竜の森', na=False, case=False)) |
                    (df['title'].str.contains('かつやまディノパーク', na=False, case=False)) |
                    (df['title'].str.contains('恐竜博物館', na=False, case=False)) |
                    (df['title'].str.contains('恐竜化石', na=False, case=False))
                ]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    images = images[:10]
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for 福井県立恐竜博物館")
            
            # 東尋坊の処理
            elif spot_name == '東尋坊':
                print(f"DEBUG: Processing Tojinbo")
                matched_df = df[df['title'].str.contains('東尋坊', na=False, case=False)]
                # 丸岡城を除外
                matched_df = matched_df[~matched_df['title'].str.contains('丸岡', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    images = images[:10]
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for 東尋坊")
            
            # 永平寺の処理
            elif spot_name == '永平寺':
                print(f"DEBUG: Processing Eiheiji")
                matched_df = df[df['title'].str.contains('永平寺', na=False, case=False)]
                # 丸岡城を除外
                matched_df = matched_df[~matched_df['title'].str.contains('丸岡', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for 永平寺")
            
            # 三方五湖の処理
            elif spot_name == '三方五湖':
                print(f"DEBUG: Processing Mikatagoko")
                matched_df = df[
                    (df['title'].str.contains('三方五湖', na=False, case=False)) |
                    (df['title'].str.contains('レインボーライン', na=False, case=False))
                ]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for 三方五湖")
            
            # 一乗谷朝倉氏遺跡の処理
            elif spot_name == '一乗谷朝倉氏遺跡':
                print(f"DEBUG: Processing Ichijodani")
                matched_df = df[df['title'].str.contains('一乗谷|朝倉', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for 一乗谷朝倉氏遺跡")
            
            # あわら温泉の処理
            elif 'あわら' in spot_name or '芦原' in spot_name:
                print(f"DEBUG: Processing Awara onsen")
                matched_df = df[df['title'].str.contains('あわら|芦原', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups['あわら温泉'] = images
                    logger.info(f"Found {len(images)} images for あわら温泉")
            
            # 越前松島水族館の処理
            elif '水族館' in spot_name or '越前松島' in spot_name:
                print(f"DEBUG: Processing aquarium")
                matched_df = df[df['title'].str.contains('越前松島|水族館', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups['越前松島水族館'] = images
                    logger.info(f"Found {len(images)} images for 越前松島水族館")
            
            # 芝政ワールドの処理
            elif '芝政' in spot_name:
                print(f"DEBUG: Processing Shibamasa World")
                matched_df = df[df['title'].str.contains('芝政', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups['芝政ワールド'] = images
                    logger.info(f"Found {len(images)} images for 芝政ワールド")
            
            # その他の観光地
            else:
                # 完全一致を優先
                exact_matched_df = df[df['title'] == spot_name]
                
                if not exact_matched_df.empty:
                    matched_df = exact_matched_df
                else:
                    # 部分一致検索
                    matched_df = df[df['title'].str.contains(spot_name, na=False, case=False)]
                    # 丸岡城と氣比神宮は明示的に除外（推薦文に含まれない限り）
                    if '丸岡' not in spot_name:
                        matched_df = matched_df[~matched_df['title'].str.contains('丸岡', na=False, case=False)]
                    if '氣比' not in spot_name and '気比' not in spot_name:
                        matched_df = matched_df[~matched_df['title'].str.contains('氣比|気比', na=False, case=False)]
                
                if not matched_df.empty:
                    images = []
                    for _, row in matched_df.head(10).iterrows():
                        images.append({
                            'url': row['image_url'],
                            'title': row['title'],
                            'id': row.get('image_id', '')
                        })
                    image_groups[spot_name] = images
                    logger.info(f"Found {len(images)} images for {spot_name}")
        
        return image_groups
        
    except Exception as e:
        logger.error(f"Error fetching images: {e}")
        import traceback
        traceback.print_exc()
        return {}

def create_integrated_carousel_html(spot_data):
    from carousel_view import render_carousel_html
    output_filename = "integrated_vertical_carousel.html"
    with open(output_filename, 'w', encoding='utf-8') as f:
        f.write(render_carousel_html(spot_data))
    return output_filename

# テスト用のメイン処理
if __name__ == "__main__":
    # テストデータ
    test_spots = [
        '永平寺', '永平寺_2', '永平寺_3', '永平寺 全景',
        '東尋坊', '三方五湖', '三方五湖レインボーライン',
        '福井県立恐竜博物館', 'かつやま恐竜の森',
        '氣比神宮', '氣比神宮_2'
    ]
    
    print("Testing deduplication...")
    spot_data = get_all_images_for_spots(test_spots)
    
    print(f"\nResults: {len(spot_data)} unique spots")
    for spot, images in spot_data.items():
        print(f"  {spot}: {len(images)} images")