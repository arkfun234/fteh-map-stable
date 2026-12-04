import pandas as pd
import logging
import re
import os

# ロギングの設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

class ImageLoader:
    """福井県の観光地画像を管理するクラス"""
    
    def __init__(self):
        """画像データをCSVから読み込む"""
        self.images_df = None
        self.image_groups = {}
        self.load_images()
    
    def load_images(self):
        """CSVファイルから画像データを読み込む"""
        try:
            # Cloud Run環境とローカル環境の両方に対応
            possible_paths = [
                '/app/fukui_photos_final_title_url.csv',     # Cloud Run (Dockerfileでコピーされた場所)
                '../fukui_photos_final_title_url.csv',       # 相対パス（1階層上）
                'fukui_photos_final_title_url.csv',          # 同じディレクトリ
                os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'fukui_photos_final_title_url.csv'),  # chatbot/
                r'C:\Users\user\fukui-tourism\chatbot\fukui_photos_final_title_url.csv',  # ローカル（chatbot内）
                r'C:\Users\user\claude-projects\fukui-tourism-main\fukui_photos_final_title_url.csv'  # ローカル
            ]
            
            csv_path = None
            for path in possible_paths:
                if os.path.exists(path):
                    csv_path = path
                    logger.info(f"Found CSV file at: {csv_path}")
                    break
            
            if csv_path:
                # CSVファイルを読み込む（UTF-8 with BOM）
                self.images_df = pd.read_csv(csv_path, encoding='utf-8-sig')
                logger.info(f"Loaded {len(self.images_df)} images from CSV")
                
                # 観光地名でグループ化
                self._group_images_by_spot()
            else:
                logger.error(f"CSV file not found in any of the expected paths")
                logger.error(f"Checked paths: {possible_paths}")
                logger.error(f"Current working directory: {os.getcwd()}")
                logger.error(f"Directory contents: {os.listdir('.')[:10]}")  # 最初の10ファイルを表示
                self.images_df = pd.DataFrame()
                
        except Exception as e:
            logger.error(f"Error loading images: {e}")
            self.images_df = pd.DataFrame()
    
    def _normalize_spot_name(self, name):
        """観光地名を正規化（番号や記号を除去）"""
        if pd.isna(name):
            return ""
        
        # 文字列に変換
        name = str(name)
        
        # _数字 の形式を除去（例: 永平寺_2 → 永平寺）
        name = re.sub(r'_\d+$', '', name)
        
        # 全角数字も考慮
        name = re.sub(r'[_＿][０-９0-9]+$', '', name)
        
        # 「〜」以降を除去（例: 三方五湖〜天空のテラス → 三方五湖）
        name = re.sub(r'[～〜~].*$', '', name)
        
        # 前後の空白を除去
        name = name.strip()
        
        return name
    
    def _group_images_by_spot(self):
        """画像を観光地ごとにグループ化"""
        if self.images_df.empty:
            return
        
        # 正規化した観光地名を追加
        self.images_df['normalized_title'] = self.images_df['title'].apply(self._normalize_spot_name)
        
        # グループ化
        for normalized_name in self.images_df['normalized_title'].unique():
            if normalized_name:  # 空文字列を除外
                group_df = self.images_df[self.images_df['normalized_title'] == normalized_name]
                
                images = []
                for _, row in group_df.iterrows():
                    images.append({
                        'url': row['image_url'],
                        'caption': row['title']
                    })
                
                self.image_groups[normalized_name] = images
                
        logger.info(f"Created {len(self.image_groups)} image groups")
        
        # デバッグ: いくつかのグループを表示
        for spot_name, images in list(self.image_groups.items())[:5]:
            logger.info(f"  {spot_name}: {len(images)} images")
    
    def get_images_for_spot(self, spot_name):
        """特定の観光地の画像リストを取得"""
        # 正規化した名前で検索
        normalized_name = self._normalize_spot_name(spot_name)
        
        # 完全一致を試みる
        if normalized_name in self.image_groups:
            return self.image_groups[normalized_name]
        
        # 特別な名前マッピング（恐竜博物館の場合）
        # CSVには「恐竜博物館」という正確な名前は存在しないため、
        # 関連する施設名を直接検索する
        special_mappings = {
            '恐竜博物館': ['かつやま恐竜の森', '恐竜化石発掘', 'かつやまディノパーク', '福井駅恐竜広場'],
            '福井県立恐竜博物館': ['かつやま恐竜の森', '恐竜化石発掘', 'かつやまディノパーク', '福井駅恐竜広場'],
        }
        
        if normalized_name in special_mappings:
            all_images = []
            for mapped_name in special_mappings[normalized_name]:
                for group_name, images in self.image_groups.items():
                    if mapped_name in group_name:
                        all_images.extend(images)
            if all_images:
                logger.info(f"Found {len(all_images)} images for {spot_name} via special mapping")
                return all_images[:20]  # 最大20枚まで
        
        # 部分一致を試みる
        for group_name, images in self.image_groups.items():
            if normalized_name in group_name or group_name in normalized_name:
                logger.info(f"Found {len(images)} images for {spot_name} via partial match with {group_name}")
                return images
        
        # キーワード検索（恐竜関連の場合は特別処理）
        if '恐竜' in spot_name:
            # 恐竜関連のすべての画像を収集
            dinosaur_images = []
            dinosaur_keywords = ['恐竜', 'かつやま', 'ディノ', '化石']
            for group_name, images in self.image_groups.items():
                for keyword in dinosaur_keywords:
                    if keyword in group_name:
                        dinosaur_images.extend(images)
                        break
            if dinosaur_images:
                logger.info(f"Found {len(dinosaur_images)} dinosaur-related images for {spot_name}")
                return dinosaur_images[:20]
        
        # その他のキーワード検索
        keywords = ['東尋坊', '永平寺', '三方五湖', 'レインボーライン', '越前', '若狭', '大野城']
        for keyword in keywords:
            if keyword in spot_name:
                for group_name, images in self.image_groups.items():
                    if keyword in group_name:
                        logger.info(f"Found {len(images)} images for {spot_name} via keyword {keyword}")
                        return images
        
        logger.warning(f"No images found for {spot_name}")
        return []
    
    def get_images_for_spots(self, spot_names):
        """複数の観光地の画像を取得"""
        result = {}
        
        for spot_name in spot_names:
            images = self.get_images_for_spot(spot_name)
            if images:
                # 正規化した名前をキーとして使用
                normalized_name = self._normalize_spot_name(spot_name)
                # 最大10枚まで
                result[spot_name] = images[:10]
                logger.info(f"Found {len(images)} images for {spot_name}")
        
        return result
    
    def search_images_by_keyword(self, keyword):
        """キーワードで画像を検索"""
        if self.images_df.empty:
            return []
        
        # 恐竜博物館の場合は特別処理
        if '恐竜博物館' in keyword or '福井県立恐竜博物館' in keyword:
            # 恐竜関連のキーワードで幅広く検索
            dinosaur_keywords = ['恐竜', 'かつやま', 'ディノ', '化石']
            mask = self.images_df['title'].str.contains('|'.join(dinosaur_keywords), case=False, na=False)
            matched_df = self.images_df[mask]
            
            if not matched_df.empty:
                images = []
                for _, row in matched_df.head(20).iterrows():
                    images.append({
                        'url': row['image_url'],
                        'caption': row['title']
                    })
                logger.info(f"Found {len(images)} dinosaur-related images for keyword: {keyword}")
                return images
        
        # 「街」や「館」などの不要な接尾辞を除去して検索
        search_keyword = keyword
        if 'あわら温泉街' in keyword:
            search_keyword = 'あわら温泉'
        elif keyword.endswith('街'):
            search_keyword = keyword[:-1]
        
        # 通常のキーワード検索
        mask = self.images_df['title'].str.contains(search_keyword, case=False, na=False)
        matched_df = self.images_df[mask]
        
        # 結果を画像リストとして返す
        images = []
        for _, row in matched_df.head(20).iterrows():  # 最大20件
            images.append({
                'url': row['image_url'],
                'caption': row['title']
            })
        
        if images:
            logger.info(f"Found {len(images)} images for keyword: {keyword}")
        else:
            logger.warning(f"No images found for keyword: {keyword}")
        
        return images

# シングルトンインスタンス
_image_loader = None

def get_image_loader():
    """ImageLoaderのシングルトンインスタンスを取得"""
    global _image_loader
    if _image_loader is None:
        _image_loader = ImageLoader()
    return _image_loader