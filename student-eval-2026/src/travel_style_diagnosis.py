"""Offline UI six-axis diagnosis, extracted without changing legacy weights.

This is the UI option-weight formula, NOT the cluster tag-derived six axes.
Semantic validity of the separate legacy tag mapping is still under review.
"""
from typing import Dict, List

QUESTIONNAIRE_VERSION = "legacy_ui12_worktree_v1"

PSYCHOLOGICAL_DIMENSION_LABELS = {
    "planning": "計画性",
    "relaxation": "リラックス志向",
    "exploration_experience": "探索・体験志向",
    "food_value": "美食・価値志向",
    "nature": "自然志向",
    "efficiency_touring": "効率・周遊志向",
}

TRAVEL_STYLE_QUESTIONS = [
    {
        "id": "q1",
        "question": "旅行前の準備はどのタイプですか？",
        "options": [
            {
                "label": "行程や移動時間までしっかり決めたい",
                "weights": {"planning": 1.0, "efficiency_touring": 0.6},
            },
            {
                "label": "行きたい場所だけ決めて、あとは現地で考えたい",
                "weights": {"planning": 0.5, "exploration_experience": 0.4, "relaxation": 0.2},
            },
            {
                "label": "あまり決めずに、気分に合わせて過ごしたい",
                "weights": {"relaxation": 0.8, "planning": 0.1, "exploration_experience": 0.3},
            },
        ],
    },
    {
        "id": "q2",
        "question": "1日の観光ペースはどれが近いですか？",
        "options": [
            {
                "label": "朝から夕方まで効率よく回りたい",
                "weights": {"efficiency_touring": 1.0, "planning": 0.7, "exploration_experience": 0.2},
            },
            {
                "label": "有名スポットを数か所、無理なく楽しみたい",
                "weights": {"planning": 0.5, "relaxation": 0.5, "efficiency_touring": 0.4},
            },
            {
                "label": "ひとつの場所でゆっくり過ごしたい",
                "weights": {"relaxation": 1.0, "nature": 0.3},
            },
        ],
    },
    {
        "id": "q3",
        "question": "旅先で一番うれしい時間は？",
        "options": [
            {
                "label": "温泉や宿でのんびりする時間",
                "weights": {"relaxation": 1.0, "planning": 0.2},
            },
            {
                "label": "自然の景色を眺める時間",
                "weights": {"nature": 1.0, "relaxation": 0.5},
            },
            {
                "label": "新しい体験に挑戦する時間",
                "weights": {"exploration_experience": 1.0, "efficiency_touring": 0.2},
            },
            {
                "label": "その土地ならではの食事を楽しむ時間",
                "weights": {"food_value": 1.0, "exploration_experience": 0.3},
            },
        ],
    },
    {
        "id": "q4",
        "question": "観光スポットを選ぶとき重視することは？",
        "options": [
            {
                "label": "移動しやすく、予定に組み込みやすいこと",
                "weights": {"efficiency_touring": 1.0, "planning": 0.8},
            },
            {
                "label": "混雑しすぎず、落ち着いて過ごせること",
                "weights": {"relaxation": 0.9, "planning": 0.3},
            },
            {
                "label": "写真映えする自然や景観があること",
                "weights": {"nature": 0.9, "exploration_experience": 0.3},
            },
            {
                "label": "まだ知られていない発見があること",
                "weights": {"exploration_experience": 1.0, "nature": 0.3},
            },
        ],
    },
    {
        "id": "q5",
        "question": "食事についての考え方は？",
        "options": [
            {
                "label": "地元グルメや名物をしっかり楽しみたい",
                "weights": {"food_value": 1.0, "exploration_experience": 0.3},
            },
            {
                "label": "食事場所も移動ルートに合わせて決めたい",
                "weights": {"efficiency_touring": 0.7, "planning": 0.6, "food_value": 0.4},
            },
            {
                "label": "景色や雰囲気のよい場所でゆっくり食べたい",
                "weights": {"food_value": 0.7, "relaxation": 0.6, "nature": 0.4},
            },
            {
                "label": "価格や満足感のバランスも大事にしたい",
                "weights": {"food_value": 0.8, "planning": 0.4, "efficiency_touring": 0.3},
            },
        ],
    },
    {
        "id": "q6",
        "question": "知らない場所への興味はどれくらいありますか？",
        "options": [
            {
                "label": "穴場や珍しい体験を積極的に入れたい",
                "weights": {"exploration_experience": 1.0, "nature": 0.3},
            },
            {
                "label": "有名スポットと穴場を半分ずつ楽しみたい",
                "weights": {"exploration_experience": 0.7, "planning": 0.4, "efficiency_touring": 0.3},
            },
            {
                "label": "まずは定番スポットを安心して回りたい",
                "weights": {"planning": 0.9, "relaxation": 0.3},
            },
        ],
    },
    {
        "id": "q7",
        "question": "移動方式はどれが好みですか？",
        "options": [
            {
                "label": "短い移動でテンポよく回りたい",
                "weights": {"efficiency_touring": 1.0, "planning": 0.5},
            },
            {
                "label": "景色がよければ少し遠くても行きたい",
                "weights": {"nature": 0.7, "exploration_experience": 0.5, "relaxation": 0.2},
            },
            {
                "label": "移動より滞在時間を長くしたい",
                "weights": {"relaxation": 0.9, "planning": 0.2},
            },
            {
                "label": "その場で行き先を変えられる自由度がほしい",
                "weights": {"exploration_experience": 0.7, "relaxation": 0.5},
            },
        ],
    },
    {
        "id": "q8",
        "question": "旅行中に予定が変わったら？",
        "options": [
            {
                "label": "すぐ代替案を考えて予定を整えたい",
                "weights": {"planning": 1.0, "efficiency_touring": 0.5},
            },
            {
                "label": "近くで楽しめる場所に切り替えたい",
                "weights": {"efficiency_touring": 0.8, "planning": 0.4, "exploration_experience": 0.3},
            },
            {
                "label": "その場の流れも旅の楽しみとして受け入れたい",
                "weights": {"relaxation": 0.7, "exploration_experience": 0.6},
            },
        ],
    },
    {
        "id": "q9",
        "question": "好きな観光体験はどれですか？",
        "options": [
            {
                "label": "海・山・湖などの自然景観を楽しむ",
                "weights": {"nature": 1.0, "relaxation": 0.4},
            },
            {
                "label": "歴史や文化に触れる",
                "weights": {"exploration_experience": 0.6, "planning": 0.4},
            },
            {
                "label": "ものづくりやアクティビティを体験する",
                "weights": {"exploration_experience": 1.0, "efficiency_touring": 0.2},
            },
            {
                "label": "市場や道の駅で食を楽しむ",
                "weights": {"food_value": 1.0, "exploration_experience": 0.3},
            },
        ],
    },
    {
        "id": "q10",
        "question": "宿泊や休憩に求めるものは？",
        "options": [
            {
                "label": "温泉や宿でしっかり休めること",
                "weights": {"relaxation": 1.0, "planning": 0.2},
            },
            {
                "label": "観光ルートに合う便利な場所であること",
                "weights": {"efficiency_touring": 0.8, "planning": 0.6},
            },
            {
                "label": "周辺に食事や散策の楽しみがあること",
                "weights": {"food_value": 0.6, "exploration_experience": 0.5, "relaxation": 0.3},
            },
            {
                "label": "価格と満足度のバランスがよいこと",
                "weights": {"food_value": 0.5, "planning": 0.5, "efficiency_touring": 0.3},
            },
        ],
    },
    {
        "id": "q11",
        "question": "複数スポットの周遊についてどう思いますか？",
        "options": [
            {
                "label": "できるだけ多くのスポットを効率よく回りたい",
                "weights": {"efficiency_touring": 1.0, "planning": 0.6},
            },
            {
                "label": "定番と発見型スポットを組み合わせたい",
                "weights": {"exploration_experience": 0.8, "efficiency_touring": 0.5, "planning": 0.3},
            },
            {
                "label": "数は少なくてよいので深く楽しみたい",
                "weights": {"relaxation": 0.8, "nature": 0.3, "exploration_experience": 0.3},
            },
        ],
    },
    {
        "id": "q12",
        "question": "旅行後にどんな印象が残るとうれしいですか？",
        "options": [
            {
                "label": "思いがけない発見があった",
                "weights": {"exploration_experience": 1.0, "nature": 0.2},
            },
            {
                "label": "しっかり癒やされて気分転換できた",
                "weights": {"relaxation": 1.0, "nature": 0.4},
            },
            {
                "label": "おいしいものに出会えて満足できた",
                "weights": {"food_value": 1.0, "relaxation": 0.2},
            },
            {
                "label": "行きたい場所をきちんと回れた達成感があった",
                "weights": {"planning": 0.8, "efficiency_touring": 0.8},
            },
        ],
    },
]

def _calculate_legacy_profile(answers: List[int]) -> Dict[str, float]:
    """12問診断の回答から心理・旅行傾向スコアを計算"""
    scores = {key: 0.0 for key in PSYCHOLOGICAL_DIMENSION_LABELS}
    max_scores = {key: 0.0 for key in PSYCHOLOGICAL_DIMENSION_LABELS}

    for question, answer_index in zip(TRAVEL_STYLE_QUESTIONS, answers):
        options = question["options"]
        selected_weights = options[answer_index]["weights"]
        for key, value in selected_weights.items():
            scores[key] += value

        for key in max_scores:
            max_scores[key] += max(option["weights"].get(key, 0) for option in options)

    psychological_profile = {}
    for key in scores:
        if max_scores[key] > 0:
            psychological_profile[key] = round(scores[key] / max_scores[key], 3)
        else:
            psychological_profile[key] = 0.0

    return psychological_profile


def validate_answers(answers):
    """Return a fresh 12-answer list; reject Python's negative/bool indexing."""
    if not isinstance(answers, (list, tuple)) or len(answers) != len(TRAVEL_STYLE_QUESTIONS):
        raise ValueError("travel_style_answers must contain exactly 12 option indexes")
    result = list(answers)
    for index, (question, answer) in enumerate(zip(TRAVEL_STYLE_QUESTIONS, result), 1):
        if type(answer) is not int or not 0 <= answer < len(question["options"]):
            raise ValueError(f"Q{index}: invalid zero-based option index")
    return result


def calculate_psychological_profile(answers: List[int]) -> Dict[str, float]:
    """Validated public API; valid-input arithmetic is identical to the old UI."""
    return _calculate_legacy_profile(validate_answers(answers))
