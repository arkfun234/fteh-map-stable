"""Bounded, expiring in-process recovery for a refresh, never disk/database storage.

The URL contains only a random bearer token, no answers, scores or profile fields.
Recovery requires the same running server process; it is not account persistence.
"""
from copy import deepcopy
import secrets
from threading import RLock
import time

PROFILE_DRAFT_KEYS = tuple("profile_" + k for k in ("gender", "age_group", "prefecture", "companions", "month", "request", "transport", "duration"))

KEYS = PROFILE_DRAFT_KEYS + (
    "research_mode", "travel_style_draft", "travel_style_answers", "psychological_profile",
    "diagnosis_status", "generation_status", "page", "session_id", "user_id", "user_profile",
    "recommended_destinations", "recommendation_generated", "recommendation_text",
    "image_groups", "grounding_spot_names", "offline_travel_request", "sandbox_loaded_label", "live_demo_result", "live_demo_error",
)


class SessionRecovery:
    def __init__(self, ttl=1800, capacity=128, clock=time.monotonic):
        self.ttl, self.capacity, self.clock = ttl, capacity, clock
        self.records = {}
        self.lock = RLock()

    def _expire(self):
        for token, (stamp, _) in list(self.records.items()):
            if self.clock() - stamp >= self.ttl:
                del self.records[token]

    def create(self):
        with self.lock:
            self._expire()
            if len(self.records) >= self.capacity:
                del self.records[min(self.records, key=lambda k: self.records[k][0])]
            token = secrets.token_urlsafe(32)
            self.records[token] = (self.clock(), {})
            return token

    def save(self, token, state):
        with self.lock:
            self._expire()
            if token not in self.records:
                return False
            self.records[token] = (self.clock(), deepcopy({k: state[k] for k in KEYS if k in state}))
            return True

    def restore(self, token):
        with self.lock:
            self._expire()
            if not isinstance(token, str) or token not in self.records:
                return None
            stamp, payload = self.records[token]
            result = deepcopy(payload)
            if result.get("generation_status") == "generating":
                result.update(generation_status="interrupted", recommendation_generated=False)
            return result


# Imported module survives Streamlit script reruns; offline and live never share records.
RECOVERY = {False: SessionRecovery(), True: SessionRecovery(), "sandbox": SessionRecovery(), "live_demo": SessionRecovery()}


def restore_page_session(st, offline):
    if "research_session_token" in st.session_state:
        return
    store = RECOVERY[offline]
    old_token = st.query_params.get("research_session")
    restored = store.restore(old_token)
    if restored is not None:
        st.session_state.update(restored)
        token = old_token
    else:
        token = store.create()
        if old_token:
            st.session_state["research_recovery_expired"] = True
    st.session_state["research_session_token"] = token
    st.query_params["research_session"] = token


def save_page_session(st, offline):
    token = st.session_state.get("research_session_token")
    store = RECOVERY[offline]
    if token and not store.save(token, st.session_state):
        token = store.create()
        st.session_state["research_session_token"] = token
        st.query_params["research_session"] = token
        store.save(token, st.session_state)
