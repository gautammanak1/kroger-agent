"""JSON persistence via uAgents ctx.storage. Loads/saves state; maintains query_log."""
from datetime import datetime

import state

_STORAGE_USER_SESSIONS = "user_sessions"
_STORAGE_USER_TOKENS = "user_tokens"
_STORAGE_QUERY_LOG = "query_log"
_QUERY_LOG_MAX_PER_USER = 50
RECENT_QUERIES_FOR_LLM = 10


def _to_json_safe(obj):
    if obj is None:
        return None
    if isinstance(obj, dict):
        return {k: _to_json_safe(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_to_json_safe(v) for v in obj]
    if hasattr(obj, "isoformat"):
        return obj.isoformat()
    if isinstance(obj, (str, int, float, bool)):
        return obj
    return str(obj)


def load_persisted(storage) -> None:
    if storage is None:
        return
    try:
        s = storage.get(_STORAGE_USER_SESSIONS)
        if isinstance(s, dict):
            state._user_sessions.clear()
            state._user_sessions.update(s)
        t = storage.get(_STORAGE_USER_TOKENS)
        if isinstance(t, dict):
            state._user_tokens.clear()
            state._user_tokens.update(t)
    except Exception as e:
        print(f"Error loading from storage: {e}")


def save_persisted(storage) -> None:
    if storage is None:
        return
    try:
        storage.set(_STORAGE_USER_SESSIONS, _to_json_safe(state._user_sessions))
        storage.set(_STORAGE_USER_TOKENS, _to_json_safe(state._user_tokens))
    except Exception as e:
        print(f"Error saving to storage: {e}")


def get_recent_queries(storage, sender: str, n: int = RECENT_QUERIES_FOR_LLM) -> list:
    if storage is None:
        return []
    try:
        log = storage.get(_STORAGE_QUERY_LOG) or {}
        return (log.get(sender) or [])[-n:]
    except Exception:
        return []


def append_query_log(storage, sender: str, query: str, response: str, intent: str = "") -> None:
    if storage is None:
        return
    try:
        log = storage.get(_STORAGE_QUERY_LOG) or {}
        entries = log.get(sender) or []
        entries.append({
            "query": query[:2000],
            "response": (response or "")[:2000],
            "ts": datetime.utcnow().isoformat(),
            "intent": intent or "",
        })
        log[sender] = entries[-_QUERY_LOG_MAX_PER_USER:]
        storage.set(_STORAGE_QUERY_LOG, log)
    except Exception as e:
        print(f"Error appending query_log: {e}")
