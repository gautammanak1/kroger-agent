"""Kroger agent: main entry, protocol, startup, run."""
import asyncio
from datetime import datetime, timezone
from pathlib import Path
from uuid import UUID

from uagents import Context, Protocol, Agent
from uagents_core.contrib.protocols.chat import ChatMessage, ChatAcknowledgement, chat_protocol_spec
from uagents_core.utils.registration import register_chat_agent, RegistrationRequestCredentials

import config
import state
import storage
import kroger_api as kroger
import oauth
from handlers import handle_message
from templates import OAUTH_HOME

agent = Agent(
    name=config.AGENT_NAME,
    seed=config.SEED_PHRASE,
    port=8009,
    mailbox=True,
    agentverse="https://staging.agentverse.ai",
)

protocol = Protocol(spec=chat_protocol_spec)


def build_asi_chat_url(session_id: str) -> str:
    """Return the ASI chat URL for a given uAgents chat session UUID."""
    return config.chat_url_for_session(session_id)


def create_chat_ack(msg_id: UUID, metadata: dict[str, str] | None = None) -> ChatAcknowledgement:
    return ChatAcknowledgement(
        timestamp=datetime.now(timezone.utc),
        acknowledged_msg_id=msg_id,
        metadata=metadata,
    )


@protocol.on_message(ChatMessage)
async def _on_chat(ctx: Context, sender: str, msg: ChatMessage):
    session_id = str(ctx.session)
    chat_url = build_asi_chat_url(session_id)
    ack_metadata = {
        "protocol": "chat",
        "handler": "_on_chat",
        "session_id": session_id,
        "chat_url": chat_url,
    }
    await ctx.send(sender, create_chat_ack(msg.msg_id, metadata=ack_metadata))
    ctx.logger.info(f"🧭 uAgents session_id for {sender}: {session_id}")
    ctx.logger.info(f"🔗 ASI chat URL for {sender}: {chat_url}")
    ctx.logger.info(f"✅ Sent chat ack metadata to {sender}: {ack_metadata}")
    await handle_message(ctx, sender, msg)


@protocol.on_message(ChatAcknowledgement)
async def _on_chat_ack(ctx: Context, sender: str, msg: ChatAcknowledgement):
    # Handler required to satisfy chat protocol verification.
    ctx.logger.info(
        "📬 Received chat acknowledgement from %s (msg_id=%s, metadata=%s)",
        sender,
        msg.acknowledged_msg_id,
        getattr(msg, "metadata", None),
    )

agent.include(protocol, publish_manifest=True)

def load_agent_readme() -> str:
    """Load README from file for Agentverse registration, with safe fallback."""
    try:
        return Path(__file__).with_name("README.md").read_text(encoding="utf-8")
    except Exception:
        return "# Kroger AI Agent"


README = load_agent_readme()


@agent.on_event("startup")
async def startup_handler(ctx: Context):
    state._agent_context = ctx
    storage.load_persisted(ctx.storage)
    ctx.logger.info(f"🚀 Agent starting: {ctx.agent.name} at {ctx.agent.address}")

    try:
        from aiohttp import web
        app = web.Application()
        app.router.add_get("/callback", oauth.oauth_callback_handler)
        app.router.add_get("/", lambda r: web.Response(text=OAUTH_HOME, content_type="text/html"))
        # Kroger/OAuth flows can produce large headers (cookies/state). Increase parser limits.
        runner = web.AppRunner(
            app,
            max_line_size=16384,
            max_field_size=65536,
        )
        await runner.setup()
        site = web.TCPSite(runner, "0.0.0.0", 8001)
        await site.start()
        ctx.logger.info("✅ OAuth callback server started on http://localhost:8001/callback")
    except Exception as e:
        ctx.logger.error(f"Failed to start OAuth callback server: {e}")

    if kroger.get_access_token():
        ctx.logger.info("✅ Successfully obtained Kroger API access token")
    else:
        ctx.logger.error("❌ Failed to obtain Kroger API access token")

    if config.AGENTVERSE_KEY and config.SEED_PHRASE:
        for attempt in range(4):
            try:
                register_chat_agent(
                    config.AGENT_NAME,
                    agent._endpoints[0].url,
                    active=True,
                    credentials=RegistrationRequestCredentials(
                        agentverse_api_key=config.AGENTVERSE_KEY,
                        agent_seed_phrase=config.SEED_PHRASE,
                    ),
                    readme=README,
                    description="Recipe-to-order assistant: search products, queue recipe ingredients, confirm add-all, find stores, and schedule orders.",
                )
                ctx.logger.info("✅ Registered with Agentverse")
                break
            except Exception as e:
                ctx.logger.warning(f"Agentverse registration attempt {attempt + 1}/4 failed: {e}")
                if attempt < 3:
                    await asyncio.sleep(5 * (attempt + 1))
                else:
                    ctx.logger.error("Failed to register with Agentverse after 4 attempts. Agent may still work locally.")
    else:
        ctx.logger.warning("⚠️ Agentverse key or seed phrase not set, skipping Agentverse registration")


if __name__ == "__main__":
    agent.run()
