"""Outbound chat message sender."""
import asyncio
from datetime import datetime
from uuid import uuid4

from uagents_core.contrib.protocols.chat import ChatMessage, EndSessionContent, ResourceContent, Resource, TextContent

import state
from formatters import normalize_response_to_structured_json


async def send_message_to_user(
    sender: str,
    response: str,
    ctx=None,
    retries: int = 3,
    raise_on_fail: bool = False,
    browser_url: str = None,
    browser_title: str = None,
    normalize_json: bool = True,
):
    """Send a message to user. Returns True if delivered, False otherwise."""
    from uagents_core.types import DeliveryStatus

    agent_ctx = ctx or state._agent_context
    if not agent_ctx:
        if ctx and hasattr(ctx, "logger"):
            ctx.logger.warning("Agent context not available for sending message")
        return False

    outbound_text = (
        normalize_response_to_structured_json(response or "")
        if normalize_json
        else str(response or "")
    )
    content = [TextContent(type="text", text=outbound_text)]
    if browser_url:
        resource = Resource(
            uri=browser_url,
            metadata={
                "title": browser_title or "Kroger Schedule & Pay",
                "type": "iframe",
                "embed": "true",
                "widget": "true",
                "display": "embedded",
                "height": "600px",
                "width": "100%",
            },
        )
        content.append(ResourceContent(resource_id=uuid4(), resource=resource, type="resource"))
    content.append(EndSessionContent(type="end-session"))

    last_status = None
    for attempt in range(retries):
        status = await agent_ctx.send(
            sender,
            ChatMessage(timestamp=datetime.utcnow(), msg_id=uuid4(), content=content),
        )
        if status.status == DeliveryStatus.DELIVERED:
            return True
        last_status = status
        if ctx and hasattr(ctx, "logger"):
            ctx.logger.warning(f"Send failed (attempt {attempt + 1}/{retries}): {status.detail}")
        if attempt < retries - 1:
            await asyncio.sleep(2 * (attempt + 1))

    if last_status and ctx and hasattr(ctx, "logger"):
        ctx.logger.error(f"Send to {sender} failed after {retries} attempts: {last_status.detail}")
    if raise_on_fail:
        raise RuntimeError(f"Failed to deliver message: {last_status.detail if last_status else 'unknown'}")
    return False
