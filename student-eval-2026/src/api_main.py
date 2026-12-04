"""
福井県観光レコメンド API（Meta Quest 3 クライアント向け）

Streamlit 版（eval_main.py）と同じ推薦生成ロジック（recommend_core.py）を
HTTP API として公開する FastAPI アプリケーション。

起動方法（リポジトリルートから）:
    uvicorn src.api_main:app --host 0.0.0.0 --port 8000

API 仕様の詳細は docs/api_spec.md を参照。
"""

import os
import sys
import logging
from typing import List, Literal, Optional

from dotenv import load_dotenv

load_dotenv()

# src/ 内のフラットな import を可能にする（eval_main.py:23 と同じ方式）
sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field, StrictInt, model_validator, field_validator
from psychological_api import RecommendationMode, psychological_generation_fields

from recommend_core import generate_recommendation, RecommendationError

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="FTEH 福井観光レコメンド API",
    description="Meta Quest 3 クライアント向け 観光プラン推薦 API（学生評価実験用）",
    version="1.0.0",
)

# CORS 設定
# 学内WiFi上の別端末（Quest 3 / 開発用PC のブラウザ）からの呼び出しを想定し、
# 実験用途のため全オリジンを許可する。認証情報（Cookie等）は使用しない。
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ==============================
# リクエスト / レスポンスモデル
# ==============================

# 選択肢は Streamlit 版のフォーム（eval_main.py:293-327）と同一
Gender = Literal["男", "女", "その他", "無回答"]
AgeGroup = Literal["10歳未満", "10代", "20代", "30代", "40代",
                   "50代", "60代", "70代", "80歳以上"]
Prefecture = Literal["福井県", "石川県", "富山県", "その他北陸",
                     "関西", "中部", "関東", "その他"]
Companions = Literal["自分ひとり", "友人", "恋人", "夫婦2人",
                     "小学生以下連れの家族", "中学生以上連れの家族",
                     "親", "その他家族",
                     "学校関係（修学旅行・社会科見学等）", "職場の同僚"]
TravelMonth = Literal["未定", "1月", "2月", "3月", "4月", "5月", "6月",
                      "7月", "8月", "9月", "10月", "11月", "12月"]


class RecommendRequest(BaseModel):
    """推薦リクエスト（プロフィール + 音声書き起こしテキスト）"""
    gender: Gender = Field(..., description="性別")
    age_group: AgeGroup = Field(..., description="年代")
    prefecture: Prefecture = Field(..., description="お住まいの地域")
    companions: Companions = Field(..., description="一緒に行く人")
    travel_month: TravelMonth = Field("未定", description="訪問予定月")
    travel_request: str = Field(
        ...,
        min_length=1,
        max_length=200,
        description="旅行の希望（自由記述。音声書き起こしテキスト。10文字以上推奨）",
    )
    persist: bool = Field(
        True,
        description="True の場合、BigQuery (student_eval_2026) にプロフィール・推薦ログを保存する",
    )
    mode: RecommendationMode = Field(
        "baseline", description="baseline は従来のFTEH、psychological_v11 は12問の旅行傾向を追加",
    )
    travel_style_answers: Optional[List[StrictInt]] = Field(
        None, min_length=12, max_length=12,
        description="Q1〜Q12の0基選択肢番号。心理モードでは必須。各問の範囲も検証する",
    )

    @field_validator("travel_request")
    @classmethod
    def require_nonblank_request(cls, value):
        if not value.strip():
            raise ValueError("travel_request must not be blank")
        return value

    @model_validator(mode="after")
    def validate_psychological_input(self):
        psychological_generation_fields(self.mode, self.travel_style_answers)
        return self

    model_config = {
        # Preserve upstream handling of unknown fields; never forward client scores.
        "extra": "ignore",
        "json_schema_extra": {
            "examples": [
                {
                    "gender": "女",
                    "age_group": "20代",
                    "prefecture": "関東",
                    "companions": "友人",
                    "travel_month": "8月",
                    "travel_request": "友達と海で遊んで、新鮮な海鮮グルメを楽しみたい",
                    "persist": True,
                },
                {
                    "gender": "女",
                    "age_group": "20代",
                    "prefecture": "関東",
                    "companions": "友人",
                    "travel_request": "日帰りで自然と歴史を楽しみたい",
                    "persist": False,
                    "mode": "psychological_v11",
                    "travel_style_answers": [0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0],
                }
            ]
        }
    }


class TopSpot(BaseModel):
    """類似ユーザーの人気観光地"""
    rank: int = Field(..., description="順位（1-5）")
    spot_name: str = Field(..., description="観光地名")
    visit_count: int = Field(..., description="類似ユーザーの訪問回数（0 はデフォルト補完）")


class ImageItem(BaseModel):
    """カルーセル用画像"""
    url: str = Field(..., description="画像URL")
    title: Optional[str] = Field(None, description="画像タイトル")
    name: Optional[str] = Field(None, description="画像名（title と同内容の場合あり）")


class RecommendResponse(BaseModel):
    """推薦レスポンス"""
    user_id: str = Field(..., description="採番されたユーザーID（S### 形式）")
    recommendation_text: str = Field(..., description="Gemini が生成した推薦テキスト（Markdown）")
    recommended_spots: List[str] = Field(..., description="推薦テキストから抽出した観光地名リスト")
    top_spots: List[TopSpot] = Field(..., description="類似ユーザーの人気観光地 Top5")
    images: List[ImageItem] = Field(..., description="カルーセル用画像（最大20枚）")
    response_time_ms: int = Field(..., description="推薦生成の所要時間（ミリ秒）")


class HealthResponse(BaseModel):
    status: str


# ==============================
# エンドポイント
# ==============================

@app.get("/health", response_model=HealthResponse, tags=["system"])
def health() -> HealthResponse:
    """疎通確認用エンドポイント"""
    return HealthResponse(status="ok")


@app.post("/recommend", response_model=RecommendResponse, tags=["recommend"])
def recommend(request: RecommendRequest) -> RecommendResponse:
    """
    プロフィールと旅行希望テキストから福井県の観光プラン推薦を生成する。

    処理には 30秒〜1分程度かかるため、クライアント側はタイムアウトを
    90秒以上に設定すること。
    """
    profile = request.model_dump(exclude={"persist", "mode", "travel_style_answers"})
    # Do not log user travel text or questionnaire answers at the HTTP boundary.
    logger.info("POST /recommend: mode=%s persist=%s", request.mode, request.persist)

    try:
        result = generate_recommendation(
            profile,
            persist=request.persist,
            source="api",
            mode=request.mode,
            travel_style_answers=request.travel_style_answers,
        )
        # Response validation belongs inside the error boundary as well.
        return RecommendResponse(**result)
    except RecommendationError as e:
        logger.error(f"Recommendation failed: {e}")
        raise HTTPException(status_code=502, detail="レコメンドの生成に失敗しました。") from None
    except Exception as e:
        logger.exception("Unexpected error in /recommend")
        raise HTTPException(status_code=500, detail="内部エラーが発生しました。") from None
