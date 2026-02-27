"""Mutable in-memory state. Load/save via storage.py; Kroger and handlers use these."""
_access_token = None
_token_expires_at = None
_refresh_token = None
_user_tokens = {}
_user_state_map = {}
_oauth_state_return_urls = {}  # oauth_state -> originating ASI chat URL
_user_sessions = {}
_agent_context = None
_user_auth_sessions = {}  # user_address -> session UUID for OAuth confirmation delivery
_user_chat_sessions = {}  # user_address -> latest chat session UUID for proactive follow-ups
