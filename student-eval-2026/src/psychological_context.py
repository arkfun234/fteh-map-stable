"""Offline diagnosis and an optional parameterized V1.1 prompt extension.

The legacy cluster mapping is reproducible, not semantically validated. Its
auxiliary prompt is opt-in; UI axes and cluster-internal axes stay separate.
This module has no cloud, Streamlit, environment or persistence dependencies.
"""
from dataclasses import dataclass

from travel_style_diagnosis import (
    QUESTIONNAIRE_VERSION,
    calculate_psychological_profile,
    validate_answers,
)
import travel_cluster_matcher_legacy as legacy
from psychological_prompt_v11 import (
    PSYCHOLOGICAL_PROMPT_VERSION,
    build_matched_cluster_prompt_v11,
    build_psychological_cluster_prompt_sql_v11,
    build_psychological_prompt_v11,
    select_psychological_focus_v11,
)

LEGACY_MAPPING_VERSION = "legacy_positional_q12_psych144_v1"
LEGACY_MAPPING_STATUS = "pending_semantic_review"
PROMPT_INTERFACE_VERSION = "fteh_a305ca7_psych_v11_phase1"
PSYCH_SQL_MARKER = "    __PSYCH_V11_EXTENSION__\n"


def analyze_travel_style(answers):
    """Compute both formulas without claiming validity of the legacy mapping."""
    answers = validate_answers(answers)
    profile = calculate_psychological_profile(answers)
    tags = legacy.build_tag_counts(answers)
    focus, state = select_psychological_focus_v11(profile)
    return {
        "questionnaire_version": QUESTIONNAIRE_VERSION,
        "legacy_mapping_version": LEGACY_MAPPING_VERSION,
        "legacy_mapping_status": LEGACY_MAPPING_STATUS,
        "psychological_profile": profile,
        "focus_axes": focus,
        "focus_state": state,
        "legacy_tag_counts": tags,
        "legacy_behavior_vector": legacy.calc_behavior_vector_from_weights(tags),
        "legacy_cluster_internal_scores": legacy.compute_user_trait_scores(tags),
        "legacy_matched_cluster": legacy.match_travel_cluster(answers),
    }


@dataclass(frozen=True)
class PsychologicalPrompt:
    """Only fixed instructions and named text parameters enter the SQL prompt."""
    enabled: bool = False
    psychological_text: str = ""
    cluster_text: str = ""
    legacy_cluster_included: bool = False

    def sql_fragment(self):
        if not self.enabled:
            return ""
        # Preserve the extracted V1.1 rules; add only output-format compatibility.
        return build_psychological_cluster_prompt_sql_v11() + (
            "    '\\n既存の見出し構成・宿泊施設の提案・公式引用の形式を変更せず、"
            "心理傾向は旅行内容にのみ反映してください。',\n"
        )

    def parameter_values(self):
        if not self.enabled:
            return ()
        return (("psychological_profile", self.psychological_text),
                ("matched_cluster", self.cluster_text))

    def metadata(self):
        return {
            "interface_version": PROMPT_INTERFACE_VERSION,
            "prompt_version": PSYCHOLOGICAL_PROMPT_VERSION,
            "questionnaire_version": QUESTIONNAIRE_VERSION,
            "legacy_mapping_version": LEGACY_MAPPING_VERSION,
            "legacy_mapping_status": LEGACY_MAPPING_STATUS,
            "legacy_cluster_included": self.legacy_cluster_included,
        }


def prepare_psychological_prompt(user_data):
    """Opt-in generator contract; derive scores from answers, never trust payload scores.

    use_psychological_cluster=False (default): exact upstream prompt/parameters.
    True: require travel_style_answers; use UI six-axis V1.1 instructions.
    allow_unreviewed_legacy_cluster=True: additionally use the old cluster traits.
    This acknowledgement enables compatibility testing, not a claim of validity.
    """
    enabled = user_data.get("use_psychological_cluster", False)
    if type(enabled) is not bool:
        raise ValueError("use_psychological_cluster must be a boolean")
    if not enabled:
        return PsychologicalPrompt()
    allow_legacy = user_data.get("allow_unreviewed_legacy_cluster", False)
    if type(allow_legacy) is not bool:
        raise ValueError("allow_unreviewed_legacy_cluster must be a boolean")
    answers = validate_answers(user_data.get("travel_style_answers"))
    profile = calculate_psychological_profile(answers)
    cluster_text = ""
    if allow_legacy:
        cluster_text = build_matched_cluster_prompt_v11(legacy.match_travel_cluster(answers))
    return PsychologicalPrompt(
        enabled=True,
        psychological_text=build_psychological_prompt_v11(profile),
        cluster_text=cluster_text,
        legacy_cluster_included=allow_legacy,
    )


def apply_psychological_prompt(query, prompt):
    """Replace one entire marker line; baseline preserves upstream SQL bytes."""
    if query.count(PSYCH_SQL_MARKER) != 1:
        raise ValueError("Expected exactly one Psychological V1.1 SQL marker")
    return query.replace(PSYCH_SQL_MARKER, prompt.sql_fragment())
