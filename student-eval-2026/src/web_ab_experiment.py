"""Legacy randomization/choice rules, migrated from the actual old workspace.

Only mode identifiers are updated; no old generator or cluster code is imported.
"""
import hashlib
import uuid
from typing import Any, Dict, Optional

BASELINE_MODE = "baseline"
PSYCHOLOGICAL_MODE = "psychological_v11"
PLAN_MODES = (BASELINE_MODE, PSYCHOLOGICAL_MODE)
EXPERIMENT_VERSION = "fteh_38_psych_v11_phase5a_replay_v1"
EVALUATION_ITEMS = (
    ("style_fit", "自分の旅行スタイルに合う"),
    ("spot_selection", "観光地の選択が良い"),
    ("route", "ルートが合理的"),
    ("schedule_density", "日程の密度が適切"),
    ("reason_acceptance", "推薦理由に納得できる"),
    ("overall_quality", "総合的に良い"),
)
CHOICES = ("プランA", "プランB", "ほぼ同じ")
FINAL_CHOICES = ("総合的にプランAが良い", "総合的にプランBが良い", "ほぼ同じ")

def new_uuid() -> str:
    return str(uuid.uuid4())

def create_ab_assignment(
    experiment_mode: str,
    assignment_id: Optional[str] = None,
    assignment_seed: Optional[str] = None,
) -> Dict[str, Any]:
    """Create a reproducible assignment with display and generation randomization."""
    if experiment_mode not in {"debug", "formal"}:
        raise ValueError(f"Unsupported experiment mode: {experiment_mode}")

    assignment_id = assignment_id or new_uuid()
    assignment_seed = assignment_seed or new_uuid()

    if experiment_mode == "debug":
        plan_a_mode, plan_b_mode = BASELINE_MODE, PSYCHOLOGICAL_MODE
        generation_order = [BASELINE_MODE, PSYCHOLOGICAL_MODE]
        assignment_mode = "debug_fixed"
    else:
        digest = hashlib.sha256(assignment_seed.encode("utf-8")).digest()
        if digest[0] & 1:
            plan_a_mode, plan_b_mode = PSYCHOLOGICAL_MODE, BASELINE_MODE
        else:
            plan_a_mode, plan_b_mode = BASELINE_MODE, PSYCHOLOGICAL_MODE

        if digest[1] & 1:
            generation_order = [PSYCHOLOGICAL_MODE, BASELINE_MODE]
        else:
            generation_order = [BASELINE_MODE, PSYCHOLOGICAL_MODE]
        assignment_mode = "formal_random"

    return {
        "assignment_id": assignment_id,
        "assignment_seed": assignment_seed,
        "assignment_mode": assignment_mode,
        "plan_a_mode": plan_a_mode,
        "plan_b_mode": plan_b_mode,
        "generation_order": generation_order,
        "status": "created",
    }

def get_or_create_ab_assignment(
    existing_assignment: Optional[Dict[str, Any]],
    experiment_mode: str,
    assignment_id: Optional[str] = None,
    assignment_seed: Optional[str] = None,
) -> Dict[str, Any]:
    """Return an existing assignment unchanged across Streamlit reruns."""
    if existing_assignment:
        return existing_assignment
    return create_ab_assignment(
        experiment_mode,
        assignment_id=assignment_id,
        assignment_seed=assignment_seed,
    )

def mode_to_plan_label(assignment: Dict[str, Any], mode: str) -> str:
    if assignment.get("plan_a_mode") == mode:
        return "plan_a"
    if assignment.get("plan_b_mode") == mode:
        return "plan_b"
    raise ValueError(f"Mode {mode!r} is not part of assignment")

def normalize_participant_choice(value: str) -> str:
    if value in {"プランA", "総合的にプランAが良い", "plan_a"}:
        return "plan_a"
    if value in {"プランB", "総合的にプランBが良い", "plan_b"}:
        return "plan_b"
    if value in {"ほぼ同じ", "tie"}:
        return "tie"
    raise ValueError(f"Unsupported evaluation choice: {value!r}")
