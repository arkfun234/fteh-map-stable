from google.cloud import bigquery
import json
import logging
from image_loader import get_image_loader
import re
import time
from threading import Lock

# ロギングの設定
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 画像ローダーのインスタンスを取得
image_loader = get_image_loader()

client = bigquery.Client()

# グローバルロックを作成（同時実行を防ぐ）
_gemini_lock = Lock()
_last_gemini_call = 0

def generate_answer(question_text, keywords, chat_history):
    """パラメータ化されたクエリを使用して回答を生成する"""
    global _last_gemini_call
    
    # 同時実行を防ぐ
    with _gemini_lock:
        # 前回の呼び出しから最低2秒待つ
        current_time = time.time()
        time_since_last = current_time - _last_gemini_call
        if time_since_last < 2:
            time.sleep(2 - time_since_last)
        _last_gemini_call = time.time()
    
    # デバッグ: 入力パラメータを確認
    logger.info("=== Input Parameters ===")
    logger.info(f"Question: {question_text}")
    logger.info(f"Keywords: {keywords}")
    logger.info(f"Chat history length: {len(chat_history) if chat_history else 0}")
    
    # 質問が空の場合、条件に基づいた初期レスポンスを生成
    if not question_text.strip():
        job_config = bigquery.QueryJobConfig(
            query_parameters=[
                bigquery.ScalarQueryParameter("gender", "STRING", str(keywords['gender'])),
                bigquery.ScalarQueryParameter("age_group", "STRING", str(keywords['age_group'])),
                bigquery.ScalarQueryParameter("prefecture", "STRING", str(keywords['prefecture'])),
                bigquery.ScalarQueryParameter("companions", "STRING", str(keywords['companions'])),
                bigquery.ScalarQueryParameter("visit_purpose", "STRING", str(keywords['visit_purpose']))
            ]
        )

        initial_query = """
        SELECT ml_generate_text_result.text
        FROM ML.GENERATE_TEXT(
            MODEL `fukui-tourism.llm_dataset.gemini_model`,
            (
                SELECT CONCAT(
                    'ユーザーの属性情報から、福井県の観光についての最初の提案を行ってください。',
                    'ユーザー属性: 性別:',@gender,
                    ' 年代:',@age_group,
                    ' 出発地:',@prefecture,
                    ' 同行者:',@companions,
                    ' 訪問目的:',@visit_purpose
                ) AS prompt
            ),
            STRUCT(
                0.7 AS temperature,
                1000 AS max_output_tokens
            )
        );
        """

        query_job = client.query(initial_query, job_config=job_config)
        results = query_job.result()
        for row in results:
            return {
                'text': row.text,
                'images': [],  # 初回メッセージでは画像なし
                'image_groups': {}
            }

    # クエリパラメータの設定
    # keywordsを文字列として結合
    keywords_str = f"gender:{keywords.get('gender', '')} age_group:{keywords.get('age_group', '')} prefecture:{keywords.get('prefecture', '')} companions:{keywords.get('companions', '')} visit_purpose:{keywords.get('visit_purpose', '')}"
    
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("question_text", "STRING", question_text),
            bigquery.ScalarQueryParameter("keywords", "STRING", keywords_str),
            bigquery.ScalarQueryParameter("gender", "STRING", str(keywords['gender'])),
            bigquery.ScalarQueryParameter("age_group", "STRING", str(keywords['age_group'])),
            bigquery.ScalarQueryParameter("prefecture", "STRING", str(keywords['prefecture'])),
            bigquery.ScalarQueryParameter("companions", "STRING", str(keywords['companions'])),
            bigquery.ScalarQueryParameter("visit_purpose", "STRING", str(keywords['visit_purpose'])),
            bigquery.ScalarQueryParameter("chat_history", "STRING", chat_history)
        ]
    )

    query = """
WITH question_embedding AS (
    -- 1つのエンベディングで両方の検索に使用（ML呼び出しを削減）
    SELECT ml_generate_embedding_result AS embedding
    FROM ML.GENERATE_EMBEDDING(
        MODEL `fukui-tourism.llm_dataset.embedding`,
        (SELECT CONCAT(
            @question_text,
            CASE 
                WHEN LENGTH(@visit_purpose) > 0 THEN CONCAT(' ', @visit_purpose, ' 福井県 観光')
                ELSE ' 福井県 観光'
            END
        ) AS content)
    )
),
embedded_survey AS (
    SELECT
        CAST(base.gender AS STRING) as gender,
        CAST(base.age_group AS STRING) as age_group,
        CAST(base.prefecture AS STRING) as prefecture,
        CAST(base.response_month AS STRING) as response_month,
        CAST(base.response_area AS STRING) as area,
        CAST(base.companions AS STRING) as companions,
        CAST(base.visit_purpose_all AS STRING) as visit_purpose_all,
        CAST(base.transportation_to_fukui_all AS STRING) as transportation_to_fukui_all,
        CAST(base.reason_for_satisfaction AS STRING) as description,
        CAST(NULL AS STRING) as image_url,
        CAST(NULL AS STRING) as spot_name,
        'survey' as data_type,
        CAST(ML.DISTANCE(
            question_embedding.embedding,
            base.ml_generate_embedding_result,
            'COSINE'
        ) AS FLOAT64) AS cosine_similarity,
        CASE
            WHEN base.prefecture = @prefecture AND base.gender = @gender AND base.age_group = @age_group THEN 3
            WHEN base.prefecture = @prefecture AND base.gender = @gender THEN 2
            WHEN base.prefecture = @prefecture OR base.gender = @gender THEN 1
            ELSE 0
        END as keyword_match
    FROM
        `fukui-tourism.llm_dataset.daily_survey_embeddings` base,
        question_embedding
    WHERE
        ARRAY_LENGTH(base.ml_generate_embedding_result) = 768 AND  -- 正しい次元のレコードのみ
        ML.DISTANCE(
            question_embedding.embedding,
            base.ml_generate_embedding_result,
            'COSINE'
        ) < 0.95  -- より緩い閾値に変更
),
embedded_spot AS (
    SELECT
        CAST(NULL AS STRING) as gender,
        CAST(NULL AS STRING) as age_group,
        CAST(NULL AS STRING) as prefecture,
        CAST(NULL AS STRING) as response_month,
        CAST(spot.area AS STRING) as area,
        CAST(NULL AS STRING) as companions,
        CAST(NULL AS STRING) as visit_purpose_all,
        CAST(spot.access AS STRING) as transportation_to_fukui_all,
        CAST(spot.description AS STRING) as description,
        CAST(spot.image AS STRING) as image_url,
        CAST(spot.name AS STRING) as spot_name,
        'spot' as data_type,
        CAST(ML.DISTANCE(
            question_embedding.embedding,
            spot.ml_generate_embedding_result,
            'COSINE'
        ) AS FLOAT64) AS cosine_similarity,
        -- 最小限のキーワードマッチング（不適切な施設の除外のみ）
        CASE
            -- お寺巡りの場合、博物館や自然保護センターなどを除外
            WHEN @visit_purpose LIKE '%寺%' AND (
                 spot.name LIKE '%博物館%' OR
                 spot.name LIKE '%美術館%' OR
                 spot.name LIKE '%センター%' OR
                 spot.name LIKE '%科学館%' OR
                 spot.name LIKE '%記念館%' OR
                 spot.name LIKE '%資料館%' OR
                 spot.name LIKE '%ミュージアム%'
            ) AND spot.name NOT LIKE '%寺%' THEN -100
            -- 食と酒の場合、博物館やセンターを除外し、飲食関連を優先
            WHEN (@visit_purpose LIKE '%食%' OR @visit_purpose LIKE '%酒%' OR @visit_purpose LIKE '%グルメ%') AND (
                 spot.name LIKE '%博物館%' OR
                 spot.name LIKE '%美術館%' OR
                 spot.name LIKE '%センター%' OR
                 spot.name LIKE '%科学館%' OR
                 spot.name LIKE '%記念館%' OR
                 spot.name LIKE '%資料館%' OR
                 spot.name LIKE '%ミュージアム%' OR
                 spot.name LIKE '%ホール%' OR
                 spot.name LIKE '%会館%'
            ) AND spot.name NOT LIKE '%市場%' AND spot.name NOT LIKE '%いちば%' THEN -100
            -- 食と酒の場合、飲食関連施設を優先（ただし宿泊施設は除く）
            WHEN (@visit_purpose LIKE '%食%' OR @visit_purpose LIKE '%酒%' OR @visit_purpose LIKE '%グルメ%') AND (
                 (spot.name LIKE '%市場%' OR
                  spot.name LIKE '%いちば%' OR
                  spot.name LIKE '%道の駅%' OR
                  spot.name LIKE '%恐竜博物館%' OR
                  spot.name LIKE '%東尋坊%' OR
                  spot.name LIKE '%永平寺%' OR
                  spot.name LIKE '%越前%' OR
                  spot.name LIKE '%三方五湖%' OR
                  spot.name LIKE '%レインボーライン%' OR
                  spot.name LIKE '%あわら温泉%' OR
                  spot.name LIKE '%三国%' OR
                  spot.name LIKE '%若狭%') AND
                 spot.name NOT LIKE '%宿%' AND
                 spot.name NOT LIKE '%ホテル%' AND
                 spot.name NOT LIKE '%旅館%'
            ) THEN 50
            -- 食と酒の場合、主要観光地で食事も楽しめる場所を追加優先
            WHEN (@visit_purpose LIKE '%食%' OR @visit_purpose LIKE '%酒%' OR @visit_purpose LIKE '%グルメ%') AND (
                 spot.description LIKE '%食%' OR
                 spot.description LIKE '%料理%' OR
                 spot.description LIKE '%グルメ%' OR
                 spot.description LIKE '%名物%' OR
                 spot.description LIKE '%特産%'
            ) AND spot.name NOT LIKE '%宿%' THEN 30
            -- プロモーション系・観光案内・宿泊施設は除外
            WHEN spot.name LIKE '%おもてなし%' OR 
                 spot.name LIKE '%ボランティアガイド%' OR
                 spot.name LIKE '%観光案内%' OR
                 spot.name LIKE '%オーダーメイド%' OR
                 spot.name LIKE '%図書館%' OR
                 spot.name LIKE '%商工会議所%' OR
                 spot.name LIKE '%産業会館%' OR
                 spot.name LIKE '%民宿%' OR
                 spot.name LIKE '%旅館%' OR
                 spot.name LIKE '%ホテル%' OR
                 spot.name LIKE '%宿泊%' OR
                 spot.name LIKE '%ペンション%' OR
                 spot.name LIKE '%ゲストハウス%' OR
                 spot.name LIKE '%宿。%' OR
                 spot.name LIKE '%お宿%' OR
                 spot.name LIKE '%ドーミーイン%' OR
                 spot.name LIKE '%hanaゆらり%' THEN -50
            -- 質問文から余分な文字を除去して検索（は？、の？などを除去）
            WHEN LOWER(spot.name) LIKE CONCAT('%', LOWER(REGEXP_REPLACE(@question_text, r'[は？の。、]', '')), '%') THEN 20
            WHEN LOWER(spot.description) LIKE CONCAT('%', LOWER(REGEXP_REPLACE(@question_text, r'[は？の。、]', '')), '%') THEN 10
            -- 元の質問文でも検索
            WHEN LOWER(spot.name) LIKE CONCAT('%', LOWER(@question_text), '%') THEN 15
            WHEN LOWER(spot.description) LIKE CONCAT('%', LOWER(@question_text), '%') THEN 8
            -- 部分一致も考慮
            WHEN REGEXP_CONTAINS(LOWER(spot.name), LOWER(REGEXP_REPLACE(@question_text, r'[は？の。、]', ''))) THEN 12
            WHEN REGEXP_CONTAINS(LOWER(spot.description), LOWER(REGEXP_REPLACE(@question_text, r'[は？の。、]', ''))) THEN 6
            ELSE 0
        END as keyword_match
    FROM
        `fukui-tourism.llm_dataset.embeddings_spot` spot,
        question_embedding
    WHERE
        LENGTH(spot.ml_generate_embedding_status) = 0
        AND (
            -- キーワードマッチがある場合は必ず含める
            LOWER(spot.name) LIKE CONCAT('%', LOWER(REGEXP_REPLACE(@question_text, r'[は？の。、について教えて]', '')), '%')
            OR
            -- コサイン類似度が高い場合のみ（0.5未満 = 類似度50%以上）
            (ML.DISTANCE(
                question_embedding.embedding,
                spot.ml_generate_embedding_result,
                'COSINE'
            ) < 0.5
            AND
            -- かつプロモーション系・宿泊施設を除外
            spot.name NOT LIKE '%おもてなし特集%' AND 
            spot.name NOT LIKE '%ボランティアガイド%' AND
            spot.name NOT LIKE '%保存会%' AND
            spot.name NOT LIKE '%おせっ会%' AND
            spot.name NOT LIKE '%盛り上げ隊%' AND
            spot.name NOT LIKE '%グループ%' AND
            spot.name NOT LIKE '%委員会%' AND
            spot.name NOT LIKE '%協会%' AND
            spot.name NOT LIKE '%の会%' AND
            spot.name NOT LIKE '%民宿%' AND
            spot.name NOT LIKE '%旅館%' AND
            spot.name NOT LIKE '%ホテル%' AND
            spot.name NOT LIKE '%宿泊%' AND
            spot.name NOT LIKE '%ペンション%' AND
            spot.name NOT LIKE '%宿。%' AND
            spot.name NOT LIKE '%お宿%' AND
            spot.name NOT LIKE '%ドーミーイン%' AND
            spot.name NOT LIKE '%hanaゆらり%' AND
            -- お寺巡りの場合、博物館等も除外
            NOT (@visit_purpose LIKE '%寺%' AND (
                spot.name LIKE '%博物館%' OR
                spot.name LIKE '%美術館%' OR
                spot.name LIKE '%センター%' OR
                spot.name LIKE '%科学館%' OR
                spot.name LIKE '%記念館%' OR
                spot.name LIKE '%資料館%' OR
                spot.name LIKE '%ミュージアム%'
            ) AND spot.name NOT LIKE '%寺%') AND
            -- 食と酒の場合、博物館等も除外
            NOT ((@visit_purpose LIKE '%食%' OR @visit_purpose LIKE '%酒%' OR @visit_purpose LIKE '%グルメ%') AND (
                spot.name LIKE '%博物館%' OR
                spot.name LIKE '%美術館%' OR
                spot.name LIKE '%センター%' OR
                spot.name LIKE '%科学館%' OR
                spot.name LIKE '%記念館%' OR
                spot.name LIKE '%資料館%' OR
                spot.name LIKE '%ミュージアム%' OR
                spot.name LIKE '%ホール%' OR
                spot.name LIKE '%会館%'
            ) AND spot.name NOT LIKE '%市場%' AND spot.name NOT LIKE '%いちば%'))
        )
),
ranked_survey AS (
    SELECT *, 
        -- キーワードマッチを優先し、類似度も考慮
        RANK() OVER (ORDER BY keyword_match DESC, cosine_similarity ASC) as rank,
        -- デバッグ用: スコアを計算
        (keyword_match + (1 - cosine_similarity)) as total_score
    FROM embedded_survey
),
ranked_spot AS (
    SELECT *, 
        -- embedding距離とキーワードマッチの両方を考慮
        RANK() OVER (ORDER BY keyword_match DESC, cosine_similarity ASC) as rank,
        -- デバッグ用: スコアを計算（surveyと同じカラム数にするため）
        (keyword_match + (1 - cosine_similarity)) as total_score
    FROM embedded_spot
),
final_data AS (
    SELECT * FROM (
        -- spotデータ（最大30件、プロモーション系を除外）
        (
            SELECT *, 'A' as priority FROM ranked_spot 
            WHERE (rank <= 30 OR keyword_match > 10)
                AND keyword_match > -50  -- プロモーション系・宿泊施設・不適切な施設を除外
            ORDER BY rank
            LIMIT 30
        )
        UNION ALL
        -- surveyデータ（最大50件）
        (
            SELECT *, 'B' as priority FROM ranked_survey 
            WHERE rank <= 50
            ORDER BY rank
            LIMIT 50
        )
    )
    ORDER BY 
        priority,  -- spotを先に
        rank
    LIMIT 80
),
aggregated_data AS (
    SELECT
        STRING_AGG(
            TO_JSON_STRING(STRUCT(
                data_type,
                area,
                description,
                transportation_to_fukui_all,
                image_url,
                spot_name,
                rank,
                cosine_similarity,
                keyword_match
            )), ',' ORDER BY priority, rank) as aggregated_info,
        STRING_AGG(
            TO_JSON_STRING(STRUCT(
                data_type,
                area,
                description,
                transportation_to_fukui_all,
                image_url,
                spot_name,
                rank,
                cosine_similarity,
                keyword_match
            )), ',' ORDER BY priority, rank) as reference_info
    FROM final_data
)
SELECT
    TO_JSON_STRING(STRUCT(
        ml_generate_text_llm_result.ml_generate_text_result AS answer,
        @question_text AS question,
        reference_info AS reference
    )) AS formatted_json
FROM
    ML.GENERATE_TEXT(
        MODEL `fukui-tourism.llm_dataset.gemini_model`,
        (
            SELECT CONCAT(
   '次の参考情報は福井県の観光スポット情報(data_type=spot)と観光客の声(data_type=survey)です。',
   'スポット情報は公式の説明・アクセス・営業時間などを、観光客の声は実際の訪問経験や感想を示しています。',
   'できるだけ多くの参考情報を活用して、具体的な情報を含めて回答してください。',
   '回答では、固有名詞は参考情報に記載されているものを優先的に使用してください。',
   '施設の創業年や歴史的な情報については、参考情報に明確な記載がない限り言及しないでください。',
   'また、回答の際は対話履歴も参考にしてください。',
   'ユーザー属性: 性別:',@gender,' 年代:',@age_group,' 出発地:',@prefecture,' 同行者:',@companions,' 訪問目的:',@visit_purpose,
   '質問: ',@question_text,
   ' 参考情報: ',
   aggregated_info,
   '対話履歴: ',@chat_history
) AS prompt,
            reference_info
            FROM aggregated_data
        ),
        STRUCT(
            0.7 AS temperature,
            2000 AS max_output_tokens
        )
    ) AS ml_generate_text_llm_result;
"""

    # デバッグ用: クエリの一部を確認
    logger.info("Executing BigQuery with parameters:")
    logger.info(f"  question_text: {question_text}")
    logger.info(f"  keywords: {keywords}")
    
    query_job = client.query(query, job_config=job_config)
    try:
        # 60秒のタイムアウトを設定
        results = query_job.result(timeout=60)
    except Exception as timeout_error:
        logger.error(f"Query timeout or error: {timeout_error}")
        # レート制限エラーの場合は具体的なメッセージを返す
        if "quota" in str(timeout_error).lower() or "rate" in str(timeout_error).lower():
            return {
                'text': "申し訳ございません。現在アクセスが集中しているため、少し時間をおいてから再度お試しください。（通常1-2分程度で回復します）",
                'images': [],
                'image_groups': {}
            }
        raise

    for row in results:
        formatted_json = json.loads(row.formatted_json)
        answer_dict = formatted_json['answer']
        try:
            answer_text = answer_dict['text']
        except KeyError:
            try:
                answer_text = answer_dict['candidates'][0]['content']['parts'][0]['text']
            except KeyError:
                print("Debug - Answer structure:", json.dumps(answer_dict, indent=2))
                answer_text = "応答形式の解析に失敗しました。"

        # [IMAGE_URLS]セクションがある場合は削除
        image_section_pattern = r'\[IMAGE_URLS\](.*?)\[/IMAGE_URLS\]'
        answer_text = re.sub(image_section_pattern, '', answer_text, flags=re.DOTALL).strip()
        
        # ============================================================
        # 核心部分：複数の観光地を抽出して画像グループを作成
        # ============================================================
        
        # 1. BigQueryの参照情報から観光地を抽出（最大10個）
        top_spots = []
        unique_spot_names = set()
        
        if 'reference' in formatted_json and formatted_json['reference']:
            try:
                json_pattern = r'\{[^{}]*\}'
                reference_items = re.findall(json_pattern, formatted_json['reference'])
                
                logger.info(f"========== SPOT EXTRACTION START ==========")
                logger.info(f"Found {len(reference_items)} reference items")
                
                # スポット情報を収集（除外条件付き）
                for item in reference_items[:50]:  # 最初の50件から選ぶ
                    try:
                        ref_data = json.loads(item)
                        if ref_data.get('data_type') != 'spot':
                            continue
                            
                        spot_name = ref_data.get('spot_name', '')
                        
                        # 除外条件
                        exclude_keywords = [
                            'おもてなし特集', 'ボランティアガイド', '保存会', 
                            'おせっ会', '盛り上げ隊', 'グループ', '委員会', 
                            '協会', 'の会', '民宿', '旅館', 'ホテル', 
                            '宿泊', 'ペンション', 'ゲストハウス'
                        ]
                        
                        if any(keyword in spot_name for keyword in exclude_keywords):
                            continue
                        
                        # 有効な観光地として追加
                        if spot_name and spot_name not in unique_spot_names:
                            unique_spot_names.add(spot_name)
                            top_spots.append({
                                'name': spot_name,
                                'description': ref_data.get('description', ''),
                                'area': ref_data.get('area', ''),
                                'rank': ref_data.get('rank', 999),
                                'keyword_match': ref_data.get('keyword_match', 0)
                            })
                            
                    except json.JSONDecodeError:
                        continue
                
                # ランクとキーワードマッチでソート
                top_spots.sort(key=lambda x: (-x['keyword_match'], x['rank']))
                
                # 上位10個の観光地を選択
                top_spots = top_spots[:10]
                
                logger.info(f"Selected {len(top_spots)} top spots:")
                for i, spot in enumerate(top_spots, 1):
                    logger.info(f"  {i}. {spot['name']} (rank={spot['rank']}, match={spot['keyword_match']})")
                    
            except Exception as e:
                logger.error(f"Error extracting spots: {e}")
        
        # 2. 質問文に特定の観光地名が含まれている場合は優先的に追加
        if question_text:
            priority_spots = {
                '恐竜': '福井県立恐竜博物館',
                '東尋坊': '東尋坊',
                '永平寺': '永平寺',
                '三方五湖': '三方五湖',
                'レインボーライン': '三方五湖レインボーライン',
                '水族館': '越前松島水族館',
                '大野城': '越前大野城',
                '一乗谷': '一乗谷朝倉氏遺跡',
                # 複合語の工芸品・食材も追加
                '越前陶芸村': '越前陶芸村',
                '越前和紙': '越前和紙',
                '越前箪笥': '越前箪笥',
                '越前がに': '越前がに',
                '若狭ふぐ': '若狭ふぐ',
                '若狭ぐじ': '若狭ぐじ'
            }
            
            for keyword, spot_name in priority_spots.items():
                if keyword in question_text and spot_name not in [s['name'] for s in top_spots]:
                    # 優先スポットを先頭に追加
                    top_spots.insert(0, {
                        'name': spot_name,
                        'description': '',
                        'area': '',
                        'rank': 0,
                        'keyword_match': 100
                    })
                    break
        
        # 2. Geminiの回答文から観光地名を抽出
        # 「」で囲まれた観光地名を抽出
        mentioned_spots = re.findall(r'「([^」]+)」', answer_text)
        logger.info(f"Found {len(mentioned_spots)} spots mentioned in answer text")
        
        # 主要観光地キーワードも検索（複合語の工芸品・食材も含む）
        major_spots = ['東尋坊', '永平寺', '恐竜博物館', '三方五湖', 'レインボーライン', 
                       '越前松島', 'あわら温泉', '越前海岸', '一乗谷', '大野城',
                       '越前陶芸村', '越前和紙', '越前和紙の里', '越前箪笥', '越前竹人形',
                       '越前がに', '越前がにミュージアム', '若狭ふぐ', '若狭ぐじ']
        
        for major_spot in major_spots:
            if major_spot in answer_text and major_spot not in mentioned_spots:
                mentioned_spots.append(major_spot)
        
        # 推薦文から見つかった観光地をtop_spotsに追加（重複を避ける）
        for mentioned_spot in mentioned_spots:
            # すでにtop_spotsにある場合はスキップ
            if mentioned_spot not in [s['name'] for s in top_spots]:
                # 道の駅、温泉、市場などの画像がありそうな場所を優先
                if ('道の駅' in mentioned_spot or '温泉' in mentioned_spot or 
                    '市場' in mentioned_spot or 'いちば' in mentioned_spot or
                    any(major in mentioned_spot for major in major_spots)):
                    # 宿泊施設は除外
                    if not any(exclude in mentioned_spot for exclude in ['宿', 'ホテル', '旅館', 'つるや', '長谷川', '浜茄子']):
                        top_spots.append({
                            'name': mentioned_spot,
                            'description': '',
                            'area': '',
                            'rank': 999,
                            'keyword_match': 10
                        })
        
        # 観光地が見つからない場合は、デフォルトの主要観光地を使用
        if not top_spots:
            logger.info("No spots found, using default major spots")
            top_spots = [
                {'name': '東尋坊', 'description': '日本海の絶景スポット', 'area': '坂井市', 'rank': 1, 'keyword_match': 0},
                {'name': '永平寺', 'description': '曹洞宗の大本山', 'area': '永平寺町', 'rank': 2, 'keyword_match': 0},
                {'name': '福井県立恐竜博物館', 'description': '世界三大恐竜博物館の一つ', 'area': '勝山市', 'rank': 3, 'keyword_match': 0}
            ]
        
        # 3. 各観光地に対して画像を検索してカルーセル用グループを作成
        image_groups = {}
        
        logger.info("========== IMAGE SEARCH START ==========")
        for spot in top_spots[:10]:  # 最大10個の観光地
            spot_name = spot['name']
            spot_image_url = spot.get('image_url')  # embeddings_spotからの画像URL（940枚）
            logger.info(f"Searching images for: {spot_name}")
            
            spot_images = []
            
            # まず、embeddings_spotからの画像URLを最初に追加（940枚から）
            if spot_image_url:
                spot_images.append({
                    'url': spot_image_url,
                    'caption': f"{spot_name}（メイン画像）"
                })
                logger.info(f"  Added main image from embeddings_spot: {spot_image_url}")
            
            # 次に、4665枚のクロール画像から追加画像を検索
            additional_images = image_loader.search_images_by_keyword(spot_name)
            
            # 画像が見つからない場合は、短縮名で再検索
            if not additional_images:
                # 観光地名を簡略化して再検索
                simplified_names = {
                    '福井県立恐竜博物館': '恐竜',
                    '恐竜博物館': '恐竜',  # 追加：短縮名にも対応
                    '三方五湖レインボーライン': 'レインボーライン',
                    '越前松島水族館': '水族館',
                    '一乗谷朝倉氏遺跡': '一乗谷',
                    '越前大野城': '大野城'
                }
                
                if spot_name in simplified_names:
                    additional_images = image_loader.search_images_by_keyword(simplified_names[spot_name])
                    logger.info(f"  Retry with simplified name: {simplified_names[spot_name]}")
            
            # それでも見つからない場合は、特別処理
            if not additional_images:
                # 恐竜博物館の特別処理
                if '恐竜博物館' in spot_name or '恐竜' in spot_name:
                    # 複数のキーワードで試す
                    dinosaur_keywords = ['かつやま恐竜の森', 'かつやまディノパーク', '恐竜化石発掘']
                    for dino_keyword in dinosaur_keywords:
                        additional_images = image_loader.search_images_by_keyword(dino_keyword)
                        if additional_images:
                            logger.info(f"  Found images with alternative keyword: {dino_keyword}")
                            break
                # 道の駅の場合は地名だけで検索
                elif '道の駅' in spot_name:
                    # 「道の駅 三方五湖」→「三方五湖」
                    location_name = spot_name.replace('道の駅', '').strip()
                    if location_name:
                        additional_images = image_loader.search_images_by_keyword(location_name)
                        logger.info(f"  Retry with location name only: {location_name}")
                # 市場の場合も短縮名で検索
                elif 'ふくい鮮いちば' in spot_name or '中央卸売市場' in spot_name:
                    # 「日本海さかな街」など他の市場名で検索
                    market_keywords = ['日本海さかな街', '敦賀', '市場']
                    for market_keyword in market_keywords:
                        additional_images = image_loader.search_images_by_keyword(market_keyword)
                        if additional_images:
                            logger.info(f"  Found images with alternative keyword: {market_keyword}")
                            break
            
            # 追加画像をリストに追加（最大9枚、メイン画像と合わせて10枚まで）
            if additional_images:
                for img in additional_images[:9]:
                    spot_images.append(img)
                logger.info(f"  Added {len(additional_images[:9])} images from crawled data")
            
            # 画像が見つかった場合はグループに追加
            if spot_images:
                image_groups[spot_name] = spot_images
                logger.info(f"  Total {len(spot_images)} images for {spot_name} (SPOT: {1 if spot_image_url else 0}, Crawled: {len(additional_images[:9]) if additional_images else 0})")
            else:
                logger.info(f"  No images found for {spot_name}")
        
        logger.info(f"========== IMAGE SEARCH END ==========")
        logger.info(f"Created {len(image_groups)} image groups with total {sum(len(imgs) for imgs in image_groups.values())} images")
        
        # 4. 後方互換性のため、各観光地から1枚ずつ最大10枚を従来形式でも提供
        legacy_images = []
        for spot_name, images in image_groups.items():
            for img in images[:1]:  # 各観光地から1枚ずつ
                if len(legacy_images) < 10:  # 最大10枚まで
                    legacy_images.append({
                        'url': img['url'],
                        'name': img['caption']
                    })
        
        # 5. 結果を構造化して返す
        result = {
            'text': answer_text.replace("\\n", "\n").replace("\\t", "\t"),
            'images': legacy_images,  # 後方互換性のため
            'image_groups': image_groups,  # 新機能：観光地ごとの画像グループ（縦スクロール用）
            'spots_info': top_spots  # 観光地の詳細情報（オプション）
        }
        
        logger.info(f"Returning result with {len(image_groups)} image groups for vertical scroll display")
        return result

def generate_title(prompt):
    """チャットのタイトルを生成する"""
    global _last_gemini_call
    
    # 同時実行を防ぐ
    with _gemini_lock:
        # 前回の呼び出しから最低2秒待つ
        current_time = time.time()
        time_since_last = current_time - _last_gemini_call
        if time_since_last < 2:
            time.sleep(2 - time_since_last)
        _last_gemini_call = time.time()
    
    job_config = bigquery.QueryJobConfig(
        query_parameters=[
            bigquery.ScalarQueryParameter("prompt", "STRING", prompt)
        ]
    )

    query = """
SELECT ml_generate_text_result.candidates[0].content.parts[0].text AS title
FROM
    ML.GENERATE_TEXT(
        MODEL `fukui-tourism.llm_dataset.gemini_model`,
        (
            SELECT CONCAT(
                'このチャットの内容を端的に表す、魅力的な一つのタイトルを考えてください。',
                'ユーザー視点の簡潔なタイトルを日本語で生成してください。',
                '文末に特殊文字や絵文字を付けないでください。',
                '内容:', @prompt
            ) AS prompt
        ),
        STRUCT(
            0.5 AS temperature,
            100 AS max_output_tokens
        )
    );
"""

    query_job = client.query(query, job_config=job_config)
    results = query_job.result()
    
    for row in results:
        # 生成されたタイトルを返す
        if row.title:
            # 改行や余分な空白を削除
            title = row.title.strip().replace('\n', ' ')
            # タイトルが長すぎる場合は切り詰める
            if len(title) > 30:
                title = title[:30] + '...'
            return title
    
    # 生成に失敗した場合はデフォルトタイトル
    return "新しいチャット"