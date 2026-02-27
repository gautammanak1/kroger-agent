"""OAuth callback, post-auth confirmation, and execute_pending_after_auth."""
import asyncio
from datetime import datetime

from aiohttp import web

import config
import state
import storage
import kroger_api as kroger
from services.message_sender import send_message_to_user
from services.intent_service import build_followup_message
from handlers import (
    run_recipe_after_auth,
    execute_deferred_query_after_auth,
    RECIPE_CONFIRM_FOLLOWUP_TEXT,
    openai_client,
)
from formatters import SIGNED_IN_MESSAGE
from templates import OAUTH_SUCCESS, OAUTH_ERROR


def _resolve_chat_redirect_url(user_address: str, preferred_url: str | None = None) -> str:
    """Resolve best ASI chat URL for post-OAuth browser redirect."""
    if isinstance(preferred_url, str) and preferred_url.strip():
        return preferred_url.strip()
    session = state._user_sessions.get(user_address) or {}
    chat_url = session.get("chat_session_url")
    if isinstance(chat_url, str) and chat_url.strip():
        return chat_url.strip()
    fallback_session = state._user_chat_sessions.get(user_address)
    if fallback_session:
        return config.chat_url_for_session(str(fallback_session))
    return config.CHAT_APP_BASE_URL + "/"


async def execute_pending_after_auth(user_address: str):
    """Run pending add_to_cart (or other) stored before auth. Returns (message, followup)."""
    out = None
    followup = None
    try:
        if user_address not in state._user_sessions:
            return None, None
        pending = state._user_sessions[user_address].pop("pending_after_auth", None)
        if not pending:
            queued_items = (state._user_sessions.get(user_address) or {}).get("pending_add_queue") or []
            if queued_items:
                pending = {"intent": "bulk_add_to_cart", "parameters": {"items": list(queued_items)}}
        if not pending:
            return None, None
        if pending.get("intent") == "add_to_cart":
            p = pending.get("parameters") or {}
            upc = p.get("upc")
            if upc:
                qty = p.get("quantity", 1)
                try:
                    qty = int(qty) if qty is not None else 1
                except (TypeError, ValueError):
                    qty = 1
                r = kroger.add_to_cart(user_address, upc, qty, p.get("modality", "DELIVERY"))
                if r.get("success"):
                    state._user_sessions.setdefault(user_address, {})["awaiting_location"] = True
                    from formatters import ADD_TO_CART_SUCCESS
                    out = (
                        "✅ **Signed in!** Item added to cart.\n\n"
                        + ADD_TO_CART_SUCCESS.format(
                            cart_ref_id=r.get("cart_ref_id", "N/A"),
                            quantity=qty,
                        )
                        + "\n\n**Next steps after login:**\n"
                        + "1. `find stores near 45202`\n"
                        + "2. `book order on this store <location_id>`\n"
                        + "3. Open schedule from the order card"
                    )
                else:
                    out = (
                        f"✅ Signed in with Kroger. We couldn't add the item. "
                        f"Please try: `add {upc} to cart` again.\n\n"
                        "**Next steps after login:**\n"
                        "1. Search products: `find milk`\n"
                        f"2. Re-try add: `add {upc} to cart`"
                    )
        elif pending.get("intent") == "bulk_add_to_cart":
            from formatters import integration_payload_block
            p = pending.get("parameters") or {}
            items = p.get("items") or []
            successes = []
            failures = 0
            for item in items:
                if not isinstance(item, dict):
                    continue
                upc = item.get("product_id")
                qty = item.get("quantity", 1)
                if not upc:
                    continue
                try:
                    qty = int(qty) if qty is not None else 1
                except (TypeError, ValueError):
                    qty = 1
                qty = min(100, max(1, qty))
                r = kroger.add_to_cart(user_address, upc, qty, "DELIVERY")
                if r.get("success"):
                    detail = kroger.get_product_details(upc, None)
                    pd = (detail or {}).get("data") or {}
                    brand = (pd.get("brand") or "").strip()
                    desc = (pd.get("description") or "").strip()
                    name = f"{brand} {desc}".strip() or str(upc)
                    successes.append(
                        {
                            "product_id": str(upc),
                            "quantity": qty,
                            "name": name,
                            "image_url": kroger.get_product_image_url(pd) or "",
                        }
                    )
                else:
                    failures += 1
            if successes:
                state._user_sessions.setdefault(user_address, {})["awaiting_location"] = True
            out = (
                f"✅ Signed in! Added **{len(successes)}** queued product(s) to cart."
                + (f" {failures} item(s) failed." if failures else "")
            )
            if successes:
                out += integration_payload_block(
                    type="catalog",
                    text="These products were added after login.",
                    list={
                        f"product{i+1}": {
                            "name": s["name"],
                            "product_id": s["product_id"],
                            "quantity": s["quantity"],
                            "image_url": s["image_url"],
                        }
                        for i, s in enumerate(successes)
                    },
                    extra={"item_action": "none", "title": "Added Products"},
                )

            selected_location = (state._user_sessions.get(user_address) or {}).get("selected_location")
            if selected_location:
                confirm = kroger.confirm_order(user_address, selected_location)
                if confirm.get("success"):
                    sched = confirm.get("scheduling_url")
                    order_id = confirm.get("order_id", "N/A")
                    location_name = confirm.get("location_name", "Store")
                    address = confirm.get("address", "")
                    out += (
                        f"\n\n✅ **Order created after login**\n"
                        f"- Order ID: `{order_id}`\n"
                        f"- Store: {location_name}"
                    )
                    out += integration_payload_block(
                        type="order",
                        text=(
                            f"Order confirmed.\n"
                            f"Order ID: {order_id}\n"
                            f"Store: {location_name}\n"
                            f"Address: {address}\n\n"
                            "Open schedule on Kroger."
                        ),
                        action="Open Schedule",
                        url=sched,
                        list={
                            "order1": {
                                "id": order_id,
                                "title": f"Order {order_id}",
                                "subtitle": location_name,
                                "description": address,
                                "order_id": order_id,
                                "store_name": location_name,
                                "address": address,
                                "scheduling_url": sched,
                            }
                        },
                    )
                else:
                    out += (
                        "\n\n**Next steps:**\n"
                        "1. `find stores near 45202`\n"
                        "2. `book order on this store <location_id>`"
                    )
            else:
                out += (
                    "\n\n**Next steps:**\n"
                    "1. `find stores near 45202`\n"
                    "2. `book order on this store <location_id>`"
                )
            if user_address in state._user_sessions:
                state._user_sessions[user_address].pop("pending_add_queue", None)
                state._user_sessions[user_address].pop("pending_add_confirmation", None)
        elif pending.get("intent") == "deferred_query":
            p = pending.get("parameters") or {}
            out = await execute_deferred_query_after_auth(
                user_address,
                str(p.get("raw_text", "") or ""),
                str(p.get("intent", "") or ""),
                p.get("parameters") if isinstance(p.get("parameters"), dict) else {},
            )
            if str(p.get("intent", "") or "").strip() == "recipe" and out:
                recipe_plain_text = (state._user_sessions.get(user_address) or {}).pop(
                    "pending_recipe_plain_text",
                    None,
                )
                followup = (
                    f"{recipe_plain_text}\n\n{build_followup_message(RECIPE_CONFIRM_FOLLOWUP_TEXT, openai_client=openai_client)}"
                    if recipe_plain_text
                    else build_followup_message(RECIPE_CONFIRM_FOLLOWUP_TEXT, openai_client=openai_client)
                )
        if state._agent_context and getattr(state._agent_context, "storage", None):
            storage.save_persisted(state._agent_context.storage)
    except Exception as e:
        print(f"execute_pending_after_auth: {e}")
    return out, followup


def store_oauth_confirmation_for_next_message(user_address: str, custom_msg: str = None):
    """Fallback if direct send fails."""
    msg = custom_msg if custom_msg else SIGNED_IN_MESSAGE
    if user_address not in state._user_sessions:
        state._user_sessions[user_address] = {}
    state._user_sessions[user_address]["pending_oauth_confirmation"] = msg


async def send_auth_confirmation_direct(user_address: str, custom_msg: str = None, followup_msg: str = None):
    """Send confirmation directly when auth completes. Uses stored session so Agentverse delivers (same session = same conversation)."""
    await asyncio.sleep(1)
    msg = custom_msg if custom_msg else SIGNED_IN_MESSAGE
    stored_session = state._user_auth_sessions.pop(user_address, None) or state._user_chat_sessions.get(user_address)
    if stored_session and state._agent_context:
        original_session = state._agent_context._session
        state._agent_context._session = stored_session
        try:
            delivered = await send_message_to_user(user_address, msg, ctx=state._agent_context, retries=3)
            if delivered:
                if followup_msg:
                    await send_message_to_user(
                        user_address,
                        followup_msg,
                        ctx=state._agent_context,
                        retries=3,
                        normalize_json=False,
                    )
                if user_address in state._user_sessions:
                    state._user_sessions[user_address].pop("pending_oauth_confirmation", None)
                return
            store_oauth_confirmation_for_next_message(user_address, custom_msg=custom_msg or msg)
        finally:
            state._agent_context._session = original_session
    else:
        store_oauth_confirmation_for_next_message(user_address, custom_msg=custom_msg or msg)


async def oauth_callback_handler(request):
    """Handle OAuth2 callback from Kroger."""
    try:
        q = dict(request.query)
        auth_code, state_param, error = q.get("code"), q.get("state"), q.get("error")
        if error:
            return web.Response(text=OAUTH_ERROR.format(error=error), content_type="text/html")
        if not auth_code:
            return web.Response(text=OAUTH_ERROR.format(error="No authorization code received."), content_type="text/html")
        token_data = kroger.exchange_code_for_tokens(auth_code)
        if not token_data:
            return web.Response(text=OAUTH_ERROR.format(error="Failed to exchange authorization code for tokens."), content_type="text/html")
        oauth_return_url = state._oauth_state_return_urls.pop(state_param, None)
        user_address = state._user_state_map.pop(state_param, None)
        if not user_address:
            return web.Response(text=OAUTH_ERROR.format(error="Invalid state parameter. Please try again from the chat."), content_type="text/html")
        state._user_tokens[user_address] = {"access_token": token_data.get("access_token"), "refresh_token": token_data.get("refresh_token"), "expires_at": datetime.now().timestamp() + token_data.get("expires_in", 1800)}
        if state._agent_context and getattr(state._agent_context, "storage", None):
            storage.save_persisted(state._agent_context.storage)
        pending_recipe = (state._user_sessions.get(user_address) or {}).get("pending_recipe")
        if pending_recipe:
            state._user_sessions[user_address].pop("pending_recipe", None)
            asyncio.create_task(run_recipe_after_auth(user_address, pending_recipe))
        else:
            custom_msg, followup_msg = await execute_pending_after_auth(user_address)
            await send_auth_confirmation_direct(
                user_address,
                custom_msg=custom_msg,
                followup_msg=followup_msg,
            )
        chat_url = _resolve_chat_redirect_url(user_address, preferred_url=oauth_return_url)
        success_html = OAUTH_SUCCESS.replace("__CHAT_URL__", chat_url)
        return web.Response(text=success_html, content_type="text/html")
    except Exception as e:
        print(f"Error in OAuth callback: {e}")
        return web.Response(text=OAUTH_ERROR.format(error=str(e)), content_type="text/html")
