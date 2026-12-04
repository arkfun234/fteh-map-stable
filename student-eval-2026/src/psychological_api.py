"""Pure API mode validation; no prompt generation, cloud clients or persistence."""
from typing import Literal
from travel_style_diagnosis import validate_answers

RecommendationMode = Literal["baseline", "psychological_v11"]


def psychological_generation_fields(mode="baseline", answers=None):
    """Only validated answers can enable V1.1; legacy cluster is never enabled."""
    if mode not in ("baseline", "psychological_v11"):
        raise ValueError("mode must be baseline or psychological_v11")
    # Validate supplied answers even for baseline, but never use them in its prompt.
    if answers is not None:
        answers = validate_answers(answers)
    if mode == "baseline":
        return {}
    if answers is None:
        raise ValueError("psychological_v11 requires all 12 travel_style_answers")
    return {
        "use_psychological_cluster": True,
        "travel_style_answers": answers,
        "allow_unreviewed_legacy_cluster": False,
    }
