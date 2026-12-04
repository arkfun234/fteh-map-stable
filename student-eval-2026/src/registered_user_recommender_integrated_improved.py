"""
登録ユーザー向けレコメンド生成モジュール（カルーセル統合版・改善版）
画像選択の多様性とランダム性を追加
"""

import os
import json
import logging
from google.cloud import bigquery
from registered_user_recommender import generate_personalized_recommendations as original_generate_recommendations
import re
import random

# ロギング設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# BigQueryクライアントの設定
# Cloud Run環境では環境変数が既に設定されている
if not os.getenv('GOOGLE_APPLICATION_CREDENTIALS'):
    # ローカル環境の場合のみ設定
    service_account_path = 'service-account.json'
    if os.path.exists(service_account_path):
        os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = service_account_path
    else:
        # 親ディレクトリも確認
        parent_service_account_path = '../service-account.json'
        if os.path.exists(parent_service_account_path):
            os.environ['GOOGLE_APPLICATION_CREDENTIALS'] = parent_service_account_path

client = bigquery.Client(project='fukui-tourism')

def get_carousel_images_for_spots(spot_names):
    """
    観光地名のリストから画像を取得（BigQueryから直接取得）
    """
    if not spot_names:
        return {}
    
    logger.info(f"Fetching carousel images for spots: {spot_names}")
    
    try:
        # 各観光地の検索キーワードを準備
        spot_mappings = {
            '恐竜博物館': ['恐竜博物館', 'かつやま恐竜', 'ディノパーク', '恐竜化石'],
            '福井県立恐竜博物館': ['恐竜博物館', 'かつやま恐竜', 'ディノパーク', '恐竜化石'],
            '越前松島水族館': ['越前松島', '水族館'],
            'あわら温泉': ['あわら', '芦原'],
            '東尋坊': ['東尋坊'],
            '永平寺': ['永平寺'],
            '一乗谷朝倉氏遺跡': ['一乗谷', '朝倉'],
            '三方五湖': ['三方五湖', 'レインボーライン'],
            '三方五湖レインボーライン': ['三方五湖', 'レインボーライン'],
            '越前海岸': ['越前海岸', '越前岬'],
            '芝政ワールド': ['芝政'],
            'スキージャム勝山': ['スキージャム'],
            '越前がに': ['越前がに', '越前ガニ', 'かに'],
            '若狭ふぐ': ['若狭ふぐ', '若狭フグ'],
            '越前そば': ['越前そば', '越前おろしそば'],
            'ソースカツ丼': ['ソースカツ丼', 'ソースかつ丼'],
            '日本海さかな街': ['日本海さかな街', '日本海魚街']
        }
        
        # クエリのWHERE句を構築
        conditions = []
        params = []
        
        for i, spot in enumerate(spot_names):
            # マッピングから検索語を取得
            search_terms = spot_mappings.get(spot, [spot])
            
            # 各検索語に対する条件を作成
            spot_conditions = []
            for j, term in enumerate(search_terms):
                param_name = f"term_{i}_{j}"
                spot_conditions.append(f"LOWER(title) LIKE CONCAT('%', LOWER(@{param_name}), '%')")
                params.append(bigquery.ScalarQueryParameter(param_name, "STRING", term))
            
            if spot_conditions:
                conditions.append(f"({' OR '.join(spot_conditions)})")
        
        if not conditions:
            return {}
        
        # BigQueryクエリ
        query = f"""
        SELECT DISTINCT 
            title,
            image_url,
            CASE
                WHEN title LIKE '%恐竜%' OR title LIKE '%かつやま%' THEN '福井県立恐竜博物館'
                WHEN title LIKE '%越前松島%' OR title LIKE '%水族館%' THEN '越前松島水族館'
                WHEN title LIKE '%あわら%' OR title LIKE '%芦原%' THEN 'あわら温泉'
                WHEN title LIKE '%東尋坊%' THEN '東尋坊'
                WHEN title LIKE '%永平寺%' THEN '永平寺'
                WHEN title LIKE '%一乗谷%' OR title LIKE '%朝倉%' THEN '一乗谷朝倉氏遺跡'
                WHEN title LIKE '%三方五湖%' OR title LIKE '%レインボーライン%' THEN '三方五湖'
                WHEN title LIKE '%芝政%' THEN '芝政ワールド'
                WHEN title LIKE '%スキージャム%' THEN 'スキージャム勝山'
                ELSE title
            END as matched_spot
        FROM `fukui-tourism.fukui_tourism.fukui_photos_final`
        WHERE {' OR '.join(conditions)}
        LIMIT 100
        """
        
        job_config = bigquery.QueryJobConfig(query_parameters=params)
        results = client.query(query, job_config=job_config)
        
        # 結果を整理
        carousel_data = {}
        for row in results:
            spot_key = None
            # どのスポットにマッチしたか判定
            for spot in spot_names:
                search_terms = spot_mappings.get(spot, [spot])
                for term in search_terms:
                    if term.lower() in row.title.lower():
                        spot_key = spot
                        break
                if spot_key:
                    break
            
            if spot_key:
                # 都市名や風景のみ除外（工芸品・食材は推薦文に登場すれば表示）
                if not any(exclude_word in row.title for exclude_word in ['越前市', '田園風景']):
                    if spot_key not in carousel_data:
                        carousel_data[spot_key] = []
                    
                    carousel_data[spot_key].append({
                        'url': row.image_url,
                        'title': row.title,
                        'name': row.title
                    })
        
        logger.info(f"Found carousel images for {len(carousel_data)} spots")
        return carousel_data
        
    except Exception as e:
        logger.error(f"画像取得エラー: {e}")
        return {}

def extract_spot_names_from_text(text):
    """テキストから観光地名を抽出"""
    # 「」で囲まれた観光地名を抽出
    mentioned_spots = re.findall(r'「([^」]+)」', text)
    
    known_spots = [
        '東尋坊', '永平寺', '恐竜博物館', '福井県立恐竜博物館',
        '越前松島水族館', '越前松島', 'あわら温泉', '芦原温泉', '一乗谷朝倉氏遺跡',
        '越前大野城', '丸岡城', '越前海岸', '越前岬', '三方五湖', '気比の松原',
        '若狭和田海水浴場', '水晶浜', 'レインボーライン',
        '養浩館庭園', '福井城址', '足羽山公園',
        '芝政ワールド', 'スキージャム勝山', 'かつやまディノパーク',
        '道の駅', '三国', '敦賀', '小浜', '美浜町レイクセンター',
        # 工芸品・食材は明示的に推薦文に含まれる場合のみ（自動検索しない）
        '越前陶芸村', '越前和紙', '越前和紙の里', '越前箪笥', '越前竹人形'
    ]
    
    found_spots = []
    
    # まず「」で囲まれた観光地を追加
    for spot in mentioned_spots:
        # 宿泊施設のみ除外（工芸品・食材は推薦文に登場すれば表示）
        if not any(exclude in spot for exclude in ['宿', 'ホテル', '旅館', '民宿', 'ペンション']):
            # 正規化
            normalized = spot
            if '恐竜' in spot:
                normalized = '福井県立恐竜博物館'
            elif '水族館' in spot:
                normalized = '越前松島水族館'
            elif 'あわら' in spot or '芦原' in spot:
                normalized = 'あわら温泉'
            elif '東尋坊' in spot:
                normalized = '東尋坊'
            elif '永平寺' in spot:
                normalized = '永平寺'
            elif '一乗谷' in spot:
                normalized = '一乗谷朝倉氏遺跡'
            elif '三方五湖' in spot or 'レインボーライン' in spot:
                normalized = '三方五湖レインボーライン'
            elif '芝政' in spot:
                normalized = '芝政ワールド'
            elif 'スキージャム' in spot:
                normalized = 'スキージャム勝山'
            
            if normalized not in found_spots:
                found_spots.append(normalized)
    
    # 次に既知の観光地を検索
    for spot in known_spots:
        if spot in text:
            # 正規化（例：福井県立恐竜博物館 → 恐竜博物館）
            normalized = spot
            if '恐竜博物館' in spot:
                normalized = '福井県立恐竜博物館'
            elif '水族館' in spot:
                normalized = '越前松島水族館'
            elif 'あわら' in spot or '芦原' in spot:
                normalized = 'あわら温泉'
            elif '芝政' in spot:
                normalized = '芝政ワールド'
            elif 'スキージャム' in spot:
                normalized = 'スキージャム勝山'
            
            if normalized not in found_spots:
                found_spots.append(normalized)
    
    # 特定の食材・工芸品は明示的に言及されている場合のみ追加
    if '越前がに' in text or '越前ガニ' in text:
        if '越前がに' not in found_spots:
            found_spots.append('越前がに')
    if '若狭ふぐ' in text:
        if '若狭ふぐ' not in found_spots:
            found_spots.append('若狭ふぐ')
    if '越前そば' in text or '越前おろしそば' in text:
        if '越前そば' not in found_spots:
            found_spots.append('越前そば')
    if 'ソースカツ丼' in text or 'ソースかつ丼' in text:
        if 'ソースカツ丼' not in found_spots:
            found_spots.append('ソースカツ丼')
    if '日本海さかな街' in text:
        if '日本海さかな街' not in found_spots:
            found_spots.append('日本海さかな街')
    
    return found_spots[:20]  # 最大20つ


def generate_personalized_recommendations(user_data):
    """
    ユーザー属性に基づいたレコメンドを生成（カルーセル統合版・改善版）
    画像選択にランダム性と公平性を追加
    """
    logger.info("=== Integrated recommendation generation (improved) ===")
    
    # 既存の推奨生成を実行
    result = original_generate_recommendations(user_data)
    
    # テキストから観光地を抽出
    if isinstance(result, dict) and 'text' in result:
        recommendation_text = result['text']
        spot_names = extract_spot_names_from_text(recommendation_text)
        
        if spot_names:
            logger.info(f"Extracted spots: {spot_names}")
            
            # カルーセル画像を取得
            carousel_data = get_carousel_images_for_spots(spot_names)
            
            # 旧版の画像選択を破棄し、推薦文ベースの画像のみを使用
            result['images'] = []
            
            # 改善版：各スポットから公平に画像を選択
            # まず各スポットから最低1枚は選択
            for spot, images in carousel_data.items():
                if images and len(result['images']) < 20:
                    # 画像をシャッフルしてランダム性を追加
                    shuffled_images = images.copy()
                    random.shuffle(shuffled_images)
                    result['images'].append(shuffled_images[0])
            
            # 残りの枠を埋める（ラウンドロビン方式）
            spot_list = list(carousel_data.keys())
            spot_index = 0
            image_indices = {spot: 1 for spot in spot_list}  # 各スポットの次に選ぶ画像のインデックス
            
            while len(result['images']) < 20:
                if not spot_list:
                    break
                    
                spot = spot_list[spot_index % len(spot_list)]
                images = carousel_data[spot]
                
                # このスポットの画像をさらに追加
                if image_indices[spot] < len(images):
                    # 各スポットの画像もシャッフル済みなのでランダムに選ばれる
                    result['images'].append(images[image_indices[spot]])
                    image_indices[spot] += 1
                
                spot_index += 1
                
                # すべての画像を使い切ったスポットをリストから削除
                if image_indices[spot] >= len(images):
                    spot_list.remove(spot)
                    if spot_list:
                        spot_index = spot_index % len(spot_list)
            
            logger.info(f"Final image count: {len(result['images'])}")
            
            # 各スポットから何枚選択されたか記録
            spot_counts = {}
            for img in result['images']:
                for spot, images in carousel_data.items():
                    if any(i['url'] == img['url'] for i in images):
                        spot_counts[spot] = spot_counts.get(spot, 0) + 1
                        break
            
            logger.info(f"Images per spot: {spot_counts}")
    
    return result