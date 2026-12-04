"""
Travel cluster matching migrated from yanyitraveldate.

The matching flow follows the original research implementation:
12 answers -> psych144 tag counts -> 53-d behavior vector -> 20 cluster cosine
similarity, with 6-trait cluster profiles as an auxiliary similarity signal.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path
from typing import Dict, List, Optional


TRAVEL_TRAIT_KEYS = [
    "planning",
    "relaxation",
    "exploration_experience",
    "food_value",
    "nature",
    "efficiency_touring",
]


USER_FACING_CLUSTER_PROFILES = {
    "cluster_0": {
        "name": "悠然滞在・安心計画型",
        "summary": "宿でゆったり過ごす時間、地元食、安心感のある行程を重視する滞在型の旅行スタイルです。落ち着いたペースで、無理のない計画と満足感の高い過ごし方を好みます。",
    },
    "cluster_1": {
        "name": "自然感受・落ち着き型",
        "summary": "花見や紅葉などの自然鑑賞を中心に、静かで落ち着いた時間を大切にする旅行スタイルです。混雑や過度な移動を避け、景色や空気感を味わう過ごし方と相性があります。",
    },
    "cluster_2": {
        "name": "文化探究・計画体験型",
        "summary": "名所旧跡、地域文化、体験型スポットへの関心が強く、学びや発見を旅の満足につなげる旅行スタイルです。行程には文化的背景や体験の意味が伝わる場所を含めます。",
    },
    "cluster_3": {
        "name": "温泉癒し・ゆったり滞在型",
        "summary": "温泉、露天風呂、宿泊、休憩を重視し、移動を詰め込みすぎない旅行スタイルです。滞在時間を長めに取り、心身を休められる場所を中心に組み立てます。",
    },
    "cluster_4": {
        "name": "郷土美食・計画滞在型",
        "summary": "地元の食、宿泊、地域ならではの食文化を重視する旅行スタイルです。食事の満足度と移動の安心感を両立し、落ち着いた計画の中に美食体験を組み込みます。",
    },
    "cluster_5": {
        "name": "文化滞在・安心型",
        "summary": "文化体験や地域イベントを、ゆったりした滞在ペースで楽しむ旅行スタイルです。安心感と落ち着きを保ちながら、地域らしさに触れる場所を重視します。",
    },
    "cluster_6": {
        "name": "リラックス重視・複泊滞在型",
        "summary": "宿での滞在、温泉、休憩を重視し、短時間で多くを回るよりも滞在の質を大切にする旅行スタイルです。複数泊や余白のある行程と相性があります。",
    },
    "cluster_7": {
        "name": "安定滞在・控えめ周遊型",
        "summary": "落ち着いた行動、安心できる場所選び、控えめな周遊を好む旅行スタイルです。派手な変化よりも、無理なく過ごせる安定感を重視します。",
    },
    "cluster_8": {
        "name": "穏やか体験・自然寄り型",
        "summary": "花や自然、地域体験を穏やかなペースで楽しむ旅行スタイルです。安心感のある行程の中に、軽い体験や季節感のあるスポットを取り入れます。",
    },
    "cluster_9": {
        "name": "自然優先・計画滞在型",
        "summary": "自然鑑賞、宿滞在、温泉を重視し、落ち着いた計画の中で景観を楽しむ旅行スタイルです。自然スポットと休憩をバランスよく組み込みます。",
    },
    "cluster_10": {
        "name": "穏やか美食・滞在型",
        "summary": "地元食、宿滞在、安心感、落ち着き、ゆったりした旅行を重視する旅行スタイルです。食の満足感と静かな滞在時間を両立する提案と相性があります。",
    },
    "cluster_11": {
        "name": "静養美食・個人滞在型",
        "summary": "宿での滞在、温泉、食事を大切にし、自分のペースで静かに過ごす旅行スタイルです。駅周辺や移動しやすい拠点を使いながら、休息と食を組み合わせます。",
    },
    "cluster_12": {
        "name": "安心滞在・のんびり型",
        "summary": "宿でのんびり過ごす時間、安心感、落ち着いた行程を重視する旅行スタイルです。無理のないスポット数と長めの滞在時間を意識します。",
    },
    "cluster_13": {
        "name": "静養重視・温泉美食型",
        "summary": "宿滞在、温泉、地元食を重視し、落ち着いた計画で休息を深める旅行スタイルです。移動負担を抑え、食と癒しを中心に組み立てます。",
    },
    "cluster_14": {
        "name": "リラックス美食・満足滞在型",
        "summary": "地元の美味しい食事、宿滞在、安心感を重視する旅行スタイルです。食の楽しみとゆったりした時間配分を両立する提案に向いています。",
    },
    "cluster_15": {
        "name": "落ち着き滞在・温泉美食型",
        "summary": "宿滞在、温泉、地元食を中心に、安心感のある計画で過ごす旅行スタイルです。移動を抑え、落ち着いたスポットを丁寧につなげます。",
    },
    "cluster_16": {
        "name": "穏やか探索・文化温泉型",
        "summary": "地元文化や温泉をゆったり楽しみ、落ち着きの中に小さな発見を求める旅行スタイルです。定番だけでなく、静かな文化スポットや体験要素も取り入れます。",
    },
    "cluster_17": {
        "name": "安心滞在重視・美食温泉型",
        "summary": "宿滞在、温泉、地元食を重視し、安心できる計画で満足感を高める旅行スタイルです。休憩と食事の時間を確保した無理のないルートに向いています。",
    },
    "cluster_18": {
        "name": "自然癒し・温泉滞在型",
        "summary": "自然鑑賞と温泉滞在を重視し、穏やかで落ち着いた時間を楽しむ旅行スタイルです。景色のよい場所と癒しの時間を中心に構成します。",
    },
    "cluster_19": {
        "name": "穏和滞在・温泉美食型",
        "summary": "宿滞在、温泉、地元食、安心感を重視し、穏やかなペースで過ごす旅行スタイルです。移動負担を抑え、落ち着いた観光と休憩を大切にします。",
    },
}

TAG_TRAIT_KEYWORDS = {
    "planning": [
        "planning",
        "plan_",
        "preparedness",
        "structure",
        "control",
        "official_info",
        "information",
        "validation",
        "logical",
        "risk_minimization",
        "risk_awareness",
    ],
    "relaxation": [
        "relaxation",
        "stress",
        "slow",
        "stay_based",
        "tranquility",
        "privacy",
        "quality_priority",
        "presence_focus",
        "subjective_satisfaction",
        "low_control",
    ],
    "exploration_experience": [
        "experience",
        "explor",
        "novelty",
        "local_culture",
        "activity",
        "spontaneity",
        "uncertainty",
        "intuition",
        "emotion",
        "opportunistic",
        "situational",
    ],
    "food_value": [
        "consumption",
        "cost",
        "value",
        "budget",
        "price",
        "spending",
        "willingness_to_pay",
        "cost_benefit",
    ],
    "nature": [
        "nature",
        "outdoor",
        "tranquility_seeking",
        "mixed_environment",
    ],
    "efficiency_touring": [
        "schedule_density_high",
        "multi_spot",
        "pace_fast",
        "efficiency",
        "time_optimization",
        "coverage",
        "hopping",
    ],
}


def _data_dir() -> Path:
    return Path(__file__).resolve().parents[1] / "data" / "travel_clusters"


def _load_json(name: str):
    path = _data_dir() / name
    if not path.exists():
        raise FileNotFoundError(f"Travel cluster data file not found: {path}")
    with path.open("r", encoding="utf-8-sig") as f:
        return json.load(f)


@lru_cache(maxsize=1)
def load_cluster_assets() -> Dict:
    cluster_profiles = _load_json("travel_cluster_profiles_20.json")
    trait_profiles = _load_json("cluster_trait_profiles.json")
    top_places = _load_json("cluster_top_places_20.json")
    q2psych = _load_json("questions12_to_psych144.json")
    tag_weights = _load_json("psych144_to_53_weights.fixed-new.json")

    top_place_map = {
        f"cluster_{item.get('id')}": item
        for item in top_places.get("clusters", [])
        if item.get("id") is not None
    }
    trait_profile_map = {
        item.get("cluster_id"): item
        for item in trait_profiles.get("clusters", [])
        if item.get("cluster_id")
    }

    return {
        "cluster_profiles": cluster_profiles,
        "trait_profiles": trait_profiles,
        "trait_profile_map": trait_profile_map,
        "top_places": top_places,
        "top_place_map": top_place_map,
        "q2psych": q2psych,
        "tag_weights": tag_weights,
    }


def _is_post_trip_evaluation_field(field: str) -> bool:
    name = str(field or "")
    return any(
        keyword in name
        for keyword in [
            "NPS",
            "満足度",
            "満足度の理由",
            "今後の来訪意向",
            "不便さ",
            "不便さの内容",
            "エリア訪問回数",
            "婧€瓒冲害",
            "婧€瓒冲害銇悊鐢?",
            "浠婂緦銇潵瑷剰鍚?",
            "涓嶄究",
            "銈ㄣ儶銈㈣í鍟忓洖鏁?",
        ]
    )


def _numeric_cluster_fields(cluster_profiles: Dict) -> List[str]:
    fields = set()
    for cluster in cluster_profiles.values():
        if not isinstance(cluster, dict):
            continue
        for field, value in cluster.items():
            if isinstance(value, (int, float)) and not math.isnan(value):
                fields.add(field)
    return list(fields)


def _generated_behavior_fields(tag_weights: Dict) -> List[str]:
    fields = set()
    for weight_def in tag_weights.values():
        if not isinstance(weight_def, dict):
            continue
        for field, value in weight_def.items():
            if isinstance(value, (int, float)) and not math.isnan(value):
                fields.add(field)
    return list(fields)


def get_classification_feature_keys() -> List[str]:
    assets = load_cluster_assets()
    cluster_fields = set(_numeric_cluster_fields(assets["cluster_profiles"]))
    return sorted(
        field
        for field in _generated_behavior_fields(assets["tag_weights"])
        if field in cluster_fields and not _is_post_trip_evaluation_field(field)
    )


def build_tag_counts(answer_indexes: List[int]) -> Dict[str, int]:
    """Build psych144 tag counts from 12 answer indexes.

    answer_indexes are 0-based option indexes in FT. They are mapped to the
    original yanyitraveldate keys as Q1/option_1 ... Q12/option_n.
    """
    q2psych = load_cluster_assets()["q2psych"]
    counts: Dict[str, int] = {}
    for index, answer_index in enumerate(answer_indexes):
        qid = f"Q{index + 1}"
        option_key = f"option_{answer_index + 1}"
        for tag in q2psych.get(qid, {}).get(option_key, []):
            counts[tag] = counts.get(tag, 0) + 1
    return counts


def calc_behavior_vector_from_weights(tag_counts: Dict[str, int]) -> Dict[str, float]:
    assets = load_cluster_assets()
    tag_weights = assets["tag_weights"]
    feature_keys = get_classification_feature_keys()
    vector = {field: 0.0 for field in feature_keys}

    for tag, count in tag_counts.items():
        weight_def = tag_weights.get(tag)
        if not isinstance(weight_def, dict):
            continue
        for field, weight in weight_def.items():
            if field in vector and isinstance(weight, (int, float)):
                vector[field] += count * float(weight)

    return vector


def compute_user_trait_scores(tag_counts: Dict[str, int]) -> Dict[str, float]:
    raw_scores = {trait: 0.0 for trait in TRAVEL_TRAIT_KEYS}

    for tag, count in tag_counts.items():
        normalized_tag = str(tag or "").lower()
        for trait, keywords in TAG_TRAIT_KEYWORDS.items():
            hit_count = sum(1 for keyword in keywords if keyword in normalized_tag)
            if hit_count:
                raw_scores[trait] += count * hit_count

    max_score = max(raw_scores.values()) if raw_scores else 0
    return {
        trait: (raw_scores[trait] / max_score if max_score > 0 else 0.0)
        for trait in TRAVEL_TRAIT_KEYS
    }


def cosine_similarity(a: List[float], b: List[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    na = sum(x * x for x in a)
    nb = sum(y * y for y in b)
    if na == 0 or nb == 0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


def _top_items(scores: Dict[str, float], limit: int = 5) -> List[Dict[str, float]]:
    return [
        {"key": key, "value": round(value, 4)}
        for key, value in sorted(scores.items(), key=lambda item: item[1], reverse=True)
        if value > 0
    ][:limit]


def _cluster_summary(description: str) -> str:
    if not description:
        return ""
    return description.split("旅行中に訪れた")[0].strip()


def build_user_facing_cluster(matched_cluster: Dict) -> Dict:
    """Return a copy with demographic labels removed for UI and AI prompts."""
    if not isinstance(matched_cluster, dict) or not matched_cluster:
        return {}

    cluster_id = matched_cluster.get("cluster_id", "")
    profile = USER_FACING_CLUSTER_PROFILES.get(str(cluster_id), {})
    user_facing = dict(matched_cluster)
    user_facing["cluster_name"] = profile.get("name") or matched_cluster.get("cluster_name", "")
    user_facing["travel_style_summary"] = (
        profile.get("summary")
        or matched_cluster.get("travel_style_summary", "")
        or "12問回答から推定された旅行行動の傾向を推薦に反映します。"
    )
    return user_facing


def _recommendation_guidance(trait_scores: Dict[str, float], top_places: List[Dict]) -> str:
    top_traits = [item["key"] for item in _top_items(trait_scores, 3)]
    guidance = []
    if "relaxation" in top_traits:
        guidance.append("移動を詰め込みすぎず、温泉・休憩・ゆったり滞在を重視します。")
    if "efficiency_touring" in top_traits:
        guidance.append("訪問順序と移動効率を明確にし、複数スポットを無理なくつなげます。")
    if "exploration_experience" in top_traits:
        guidance.append("体験型スポット、学び、穴場やレアな発見を含めます。")
    if "nature" in top_traits:
        guidance.append("海・山・湖・景観など自然を楽しめる場所を優先します。")
    if "food_value" in top_traits:
        guidance.append("地元グルメ、市場、そば・海鮮など食の満足度を重視します。")
    if "planning" in top_traits:
        guidance.append("時間配分、滞在時間、事前確認ポイントを明確にします。")

    if top_places:
        place_names = "、".join(place.get("place", "") for place in top_places[:3] if place.get("place"))
        if place_names:
            guidance.append(f"このクラスタの代表的な訪問傾向として、{place_names} との相性も参考にします。")

    return " ".join(guidance) if guidance else "クラスタの旅行傾向を推薦理由とルート密度に反映します。"


def match_travel_cluster(answer_indexes: List[int]) -> Dict:
    assets = load_cluster_assets()
    cluster_profiles = assets["cluster_profiles"]
    trait_profile_map = assets["trait_profile_map"]
    top_place_map = assets["top_place_map"]
    feature_keys = get_classification_feature_keys()

    tag_counts = build_tag_counts(answer_indexes)
    behavior_vector = calc_behavior_vector_from_weights(tag_counts)
    user_trait_scores = compute_user_trait_scores(tag_counts)
    user_behavior_values = [behavior_vector.get(field, 0.0) for field in feature_keys]

    best: Optional[Dict] = None
    similarities = []
    for cluster_id, cluster in cluster_profiles.items():
        cluster_values = [
            float(cluster.get(field, 0.0)) if isinstance(cluster.get(field, 0.0), (int, float)) else 0.0
            for field in feature_keys
        ]
        behavior_similarity = cosine_similarity(user_behavior_values, cluster_values)
        cluster_trait_scores = trait_profile_map.get(cluster_id, {}).get("trait_scores")
        trait_similarity = (
            cosine_similarity(
                [user_trait_scores.get(trait, 0.0) for trait in TRAVEL_TRAIT_KEYS],
                [cluster_trait_scores.get(trait, 0.0) for trait in TRAVEL_TRAIT_KEYS],
            )
            if cluster_trait_scores
            else behavior_similarity
        )
        final_score = behavior_similarity * 0.55 + trait_similarity * 0.45 if cluster_trait_scores else behavior_similarity
        item = {
            "cluster_id": cluster_id,
            "similarity": final_score,
            "behavior_similarity": behavior_similarity,
            "trait_similarity": trait_similarity,
        }
        similarities.append(item)
        if best is None or final_score > best["similarity"]:
            best = item

    if best is None:
        raise ValueError("No travel cluster could be matched.")

    similarities.sort(key=lambda item: item["similarity"], reverse=True)
    cluster_id = best["cluster_id"]
    top_place_info = top_place_map.get(cluster_id, {})
    trait_profile = trait_profile_map.get(cluster_id, {})
    cluster_name = top_place_info.get("name") or trait_profile.get("cluster_name") or cluster_id
    summary = _cluster_summary(top_place_info.get("description", ""))
    top_places = top_place_info.get("top_places", [])
    cluster_trait_scores = trait_profile.get("trait_scores", {})

    return {
        "cluster_id": cluster_id,
        "cluster_name": cluster_name,
        "similarity": round(best["similarity"], 6),
        "behavior_similarity": round(best["behavior_similarity"], 6),
        "trait_similarity": round(best["trait_similarity"], 6),
        "psychological_features": {
            "user_trait_scores": {key: round(value, 4) for key, value in user_trait_scores.items()},
            "cluster_trait_scores": cluster_trait_scores,
            "top_cluster_traits": _top_items(cluster_trait_scores, 3),
        },
        "behavior_features": {
            "top_behavior_vector": _top_items(behavior_vector, 8),
            "psych144_tag_counts": tag_counts,
        },
        "travel_style_summary": summary,
        "recommendation_guidance": _recommendation_guidance(cluster_trait_scores, top_places),
        "related_places": top_places,
        "top5_cluster_similarities": [
            {
                "cluster_id": item["cluster_id"],
                "similarity": round(item["similarity"], 6),
                "behavior_similarity": round(item["behavior_similarity"], 6),
                "trait_similarity": round(item["trait_similarity"], 6),
            }
            for item in similarities[:5]
        ],
        "source": "yanyitraveldate: cluster_profiles + questions12_to_psych144 + psych144_to_53_weights.fixed-new + cluster_trait_profiles",
    }
