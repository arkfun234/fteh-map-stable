"""Pure Phase 2A page state and generator adapter; no cloud or persistence."""
from travel_style_diagnosis import calculate_psychological_profile, validate_answers
from psychological_context import prepare_psychological_prompt

BASELINE = "普通FTEH"
PSYCHOLOGICAL = "Psychological V1.1"
MODES = (BASELINE, PSYCHOLOGICAL)


def init_research_state(state):
    defaults = {"research_mode": BASELINE, "travel_style_draft": [None] * 12,
                "travel_style_answers": None, "psychological_profile": None,
                "diagnosis_status": "incomplete", "generation_status": "idle"}
    for key, value in defaults.items():
        if key not in state:
            state[key] = value


def complete_diagnosis(state, answers):
    answers = validate_answers(answers)
    state["travel_style_answers"] = answers
    state["travel_style_draft"] = answers.copy()
    state["psychological_profile"] = calculate_psychological_profile(answers)
    state["diagnosis_status"] = "complete"


def invalidate_diagnosis(state, draft):
    state["travel_style_draft"] = list(draft)
    state["travel_style_answers"] = None
    state["psychological_profile"] = None
    state["diagnosis_status"] = "incomplete"


def reset_generation(state):
    state["recommendation_generated"] = False
    state["recommendation_text"] = None
    state["image_groups"] = {}
    state["grounding_spot_names"] = []
    state["generation_status"] = "idle"
    state["is_retrying"] = False


def build_generation_user_data(user_id, profile, destinations, state):
    """Preserve upstream ordinary fields; only add validated V1.1 input when enabled."""
    data = {
        "email_address": f"{user_id}@example.com",
        "age_group": profile["age_group"], "gender": profile["gender"],
        "companions": profile["companions"],
        "preferred_travel_month": profile.get("travel_month", ""),
        "travel_preferences": profile["travel_request"],
        "recommended_destinations": destinations,
    }
    mode = state.get("research_mode", BASELINE)
    if mode not in MODES:
        raise ValueError("Unknown research mode")
    if mode == PSYCHOLOGICAL:
        if state.get("diagnosis_status") != "complete":
            raise ValueError("12問の診断を完了してください。")
        data.update(use_psychological_cluster=True,
                    travel_style_answers=validate_answers(state.get("travel_style_answers")),
                    allow_unreviewed_legacy_cluster=False)
        # Server recomputes UI axes. Neither client scores nor cluster IDs are trusted.
        prepare_psychological_prompt(data)
    return data


def is_successful_generation(response):
    """Handle upstream's status-less successes and known error text envelopes."""
    if not isinstance(response, dict) or response.get("error"):
        return False
    if response.get("status") not in (None, "success"):
        return False
    text = response.get("text")
    return isinstance(text, str) and bool(text.strip()) and text.strip() not in {
        "レコメンドの生成に失敗しました。",
        "レコメンドの生成中にエラーが発生しました。",
    }
