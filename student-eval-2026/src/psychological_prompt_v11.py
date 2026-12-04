"""Pure V1.1 relative-focus rules and Japanese instructions from the old worktree.

No model client, UI dependency, POI ranking or V2/R2/R3 code.
"""
import math

PSYCHOLOGICAL_PROMPT_VERSION = "legacy_v11_focus_rules_v1"

_PSYCH_V11_RULES = {
    "planning": ("計画性", "午前・午後の活動と滞在・移動の時間配分を明確にし、不確定な予定を減らす。時間は計画上の目安とし、未確認の交通時刻・営業時間は断定しない。"),
    "relaxation": ("リラックス志向", "単日の主要地点数を抑え、主な場所の滞在と休憩を長めに確保する。区域をまたぐ往復や穴埋めの追加を避ける。温泉は明確な希望があり日程に合う場合のみ優先する。"),
    "exploration_experience": ("探索・体験志向", "実際にできる活動が参考情報で確認できる体験型施設や非典型の場所を選び、体験時間を確保する。予約・開催日は事前確認を促し、体験を創作せず、日帰りを延泊に変えない。"),
    "food_value": ("美食・価値志向", "既存の食事・施設名・希望条件のルール内で、地域性ある料理を食事時間に組み込む。昼食と、旅程に含まれる場合の夕食を考慮し、料理の重複を避ける。店名・価格・営業状況を創作しない。"),
    "nature": ("自然志向", "旅行月とアクセスに合う海・山・湖・森林などから意味のある景観を選び、自然景観の地点割合と鑑賞時間を高める。室内希望には従い、自然のためだけの遠距離移動を避ける。"),
    "efficiency_touring": ("効率・周遊志向", "地理的に隣接する場所を訪問順に並べ、無意味な折返しを減らす。移動・滞在時間に余裕がある場合のみ訪問内容を増やし、安全性や必要な滞在時間を削らない。"),
}

def select_psychological_focus_v11(psychological_profile):
    """Select at most two relative prompt priorities; never score/rank places.

    Scores originate in [0, 1]. Invalid values are ignored, not treated as zero.
    A narrow range or a near-tied leading group of 3+ yields no forced winner.
    These tolerances are prompt heuristics, not validated psychological cutoffs.
    """
    if not isinstance(psychological_profile, dict):
        return [], "insufficient"
    scores = {}
    for key in _PSYCH_V11_RULES:
        value = psychological_profile.get(key)
        if isinstance(value, bool):
            continue
        try:
            value = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value) and 0 <= value <= 1:
            scores[key] = value
    if len(scores) < 4:
        return [], "insufficient"
    ranked = sorted(scores, key=scores.get, reverse=True)
    spread = scores[ranked[0]] - scores[ranked[-1]]
    if spread <= 0.12 + 1e-9:
        return [], "balanced"
    near_top = max(0.06, spread * 0.20)
    leaders = [key for key in ranked if scores[ranked[0]] - scores[key] <= near_top + 1e-9]
    if len(leaders) > 2:
        return [], "balanced"
    return leaders, "focused"

def build_psychological_prompt_v11(psychological_profile):
    focus, state = select_psychological_focus_v11(psychological_profile)
    lines = [
        "心理傾向は表現だけでなく、選ぶ観光地、訪問地点数、滞在・休憩時間、訪問順序に反映してください。",
        "今回の明確な希望と条件を優先し、傾向に合わない場所を知名度だけで追加しないでください。",
    ]
    if state == "insufficient":
        lines.append("有効な心理情報が不足しているため優位な傾向は断定せず、今回の希望と実現可能性で構成してください。")
    elif state == "balanced":
        lines.append("複数の傾向が近く、明確な優位はありません。一つを強調せず、今回の希望と移動・滞在の余裕を基準にバランスを取ってください。")
    else:
        lines.append("有効な回答の相対比較による重点（絶対的な性格判定ではありません）:")
        for key in focus:
            label, rule = _PSYCH_V11_RULES[key]
            lines.append(f"- {label}: {rule}")
        if len(focus) == 2:
            lines.append("この2傾向は近いため同等に扱い、両立しないときは明確な希望と移動・休憩の余裕を優先してください。")
        lines.append("他の軸の行動を一律に追加しないでください。")
    return "\n".join(lines)

def build_matched_cluster_prompt_v11(matched_cluster):
    """Use existing cluster traits as secondary style, excluding demographic prose."""
    if not isinstance(matched_cluster, dict) or not matched_cluster:
        return ""
    features = matched_cluster.get("psychological_features") or {}
    traits = features.get("top_cluster_traits", []) if isinstance(features, dict) else []
    labels = []
    for item in traits if isinstance(traits, list) else []:
        key = item.get("key") if isinstance(item, dict) else None
        if isinstance(key, str) and key in _PSYCH_V11_RULES:
            label = _PSYCH_V11_RULES[key][0]
            if label not in labels:
                labels.append(label)
    lines = [
        "20分類は補助的なスタイル参考です。分類に由来する年齢・性別・家族構成は利用者の属性ではありません。",
        "実際の年代・同行者・日数・交通・明確な希望と六軸の重点を上書きしないでください。",
    ]
    if labels:
        lines.append("条件と六軸に合う場合のみ参考: " + "、".join(labels[:3]))
    return "\n".join(lines)

def build_psychological_cluster_prompt_sql_v11():
    return """
    '\\n\\n【推薦根拠の優先順位】',
    '\\n既存の安全・事実・施設名の制約を守ったうえで、1.今回の明確な希望・年代・同行者・旅行月・日数・交通、2.六軸の突出した傾向、3.20分類の補助的スタイル、4.その他の観光参考情報の順に判断してください。',
    '\\n心理傾向のために施設・体験を創作したり、不自然なルートや時間不足を生じさせたりしないでください。参考情報は事実確認にも使ってください。',
    '\\n分類の内部名称・ID・六軸の数値・分類スコアは出力せず、長い心理分析を追加しないでください。',
    CASE WHEN @psychological_profile != ''
        THEN CONCAT('\\n【心理・旅行傾向】\\n', @psychological_profile)
        ELSE ''
    END,
    CASE WHEN @matched_cluster != ''
        THEN CONCAT('\\n【補助的な旅行スタイル】\\n', @matched_cluster)
        ELSE ''
    END,
"""
