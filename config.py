"""Configuration and constants for Kroger agent."""
import os
from dotenv import load_dotenv

load_dotenv()

AGENT_NAME = os.getenv("AGENT_NAME", "Kroger Agent")
SEED_PHRASE = os.getenv("AGENT_SEED_PHRASE", "Agent-kroger-new-agent----nfv")
PROD_ILABS_AGENTVERSE_KEY = os.getenv("ILABS_AGENTVERSE_API_KEY", "")
STAGING_ILABS_AGENTVERSE_KEY = os.getenv("STAGING_ILABS_AGENTVERSE_API_KEY", "")
AGENTVERSE_KEY = STAGING_ILABS_AGENTVERSE_KEY or PROD_ILABS_AGENTVERSE_KEY

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY")

# Kroger OAuth2
KROGER_CLIENT_ID = os.getenv("KROGER_CLIENT_ID", "")
KROGER_CLIENT_SECRET = os.getenv("KROGER_CLIENT_SECRET", "")
KROGER_REDIRECT_URI = os.getenv("KROGER_REDIRECT_URI", "http://localhost:8001/callback")
KROGER_OAUTH2_BASE_URL = os.getenv("KROGER_OAUTH2_BASE_URL", "https://api.kroger.com/v1/connect/oauth2")
KROGER_API_BASE_URL = os.getenv("KROGER_API_BASE_URL", "https://api.kroger.com/v1")
KROGER_SCHEDULING_URL = os.getenv(
    "KROGER_SCHEDULING_URL", "https://www.kroger.com/scheduling?fulfillmentType=CurbSide"
)
KROGER_SCOPES = os.getenv("KROGER_SCOPES", "cart.basic:write product.compact profile.compact")
KROGER_SCOPES_SERVICE = os.getenv("KROGER_SCOPES_SERVICE", "product.compact")

CHAT_APP_BASE_URL = os.getenv(
    "CHAT_APP_BASE_URL",
    "https://fetch-gepcnsotk-flockx.vercel.app",
).rstrip("/")


def chat_url_for_session(session_id: str) -> str:
    return f"{CHAT_APP_BASE_URL}/chat/{session_id}"
