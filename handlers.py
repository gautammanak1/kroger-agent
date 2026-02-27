"""Message handlers: intent parsing, call_tool, handle_message."""
import asyncio
import json
import re

from uagents import Context
from uagents_core.contrib.protocols.chat import ChatMessage, TextContent

import config
import state
import storage
import kroger_api as kroger
from prompts import SYSTEM_PROMPT, RECIPE_EXTRACT_PROMPT
from formatters import (
    AUTH_REQUIRED, AUTH_SESSION_EXPIRED,
    ADD_TO_CART_SUCCESS,
    LAST_ORDER,
    integration_payload_block, build_structured_response,
)
from services.intent_service import (
    parse_user_intent_with_llm,
    build_greeting_message,
    build_followup_message,
)
from services.message_sender import send_message_to_user
from services.payload_builders import (
    to_keyed_list,
    build_search_products_payload,
    build_products_from_ids,
    build_locations_payload,
    build_location_cards,
)

openai_client = None
if config.OPENAI_API_KEY:
    try:
        from openai import OpenAI
        openai_client = OpenAI(api_key=config.OPENAI_API_KEY)
    except Exception:
        pass

QUEUE_PREVIEW_DEBOUNCE_SECONDS = 8.0
RECIPE_CONFIRM_FOLLOWUP_TEXT = "Would you like me to add all these ingredients to your cart? Tap Confirm Add All or reply yes. You can also tap Remove on any item first."


class _HandledMessage(Exception):
    """Internal control-flow marker for early-return message handling."""
    pass


def _safe_int(value, default: int = 1) -> int:
    try:
        return int(value) if value is not None else default
    except (TypeError, ValueError):
        return default


def _next_session_token(session: dict, key: str) -> int:
    """Increment and return a per-session integer token."""
    token = int(session.get(key, 0)) + 1
    session[key] = token
    return token


def _extract_zip_code(text: str, fallback: str | None = None) -> str | None:
    if fallback:
        return fallback
    matches = re.findall(r"\b\d{5}\b", text or "")
    return next((z for z in matches if z.isdigit()), None)


def _clean_search_term(base_text: str, words_to_remove: list[str]) -> str:
    search_term = str(base_text or "")
    for word in words_to_remove:
        if word:
            search_term = search_term.replace(word, "")
    return search_term.strip()


def _build_auth_required_response(auth_url: str, description: str = "Sign in with Kroger") -> str:
    response = AUTH_REQUIRED.format(auth_url=auth_url)
    response += integration_payload_block(
        type="auth",
        action="Login",
        url=auth_url,
        description=description,
        extra={"target": "_self", "same_tab": True, "new_tab": False, "open_in_new_tab": False},
    )
    return response


async def call_tool(tool_name: str, parameters: dict, user_address: str, include_price: bool = True) -> dict:
    if tool_name == "search_products":
        r = kroger.search_products(parameters.get("term"), parameters.get("location_id"), parameters.get("limit", 10))
        if r:
            return {"success": True, "data": r, "formatted": kroger.format_product_response(r, include_price=include_price)}
        return {"success": False, "error": "No products found"}
    if tool_name == "search_locations":
        r = kroger.search_locations(parameters.get("zip_code"), parameters.get("lat"), parameters.get("lon"), parameters.get("radius_miles", 10), parameters.get("limit", 10))
        if r:
            return {"success": True, "data": r, "formatted": kroger.format_location_response(r)}
        return {"success": False, "error": "No locations found"}
    if tool_name == "add_to_cart":
        return kroger.add_to_cart(user_address, parameters.get("upc"), parameters.get("quantity", 1), parameters.get("modality", "DELIVERY"))
    if tool_name == "get_product_details":
        r = kroger.get_product_details(parameters.get("product_id"), parameters.get("location_id"))
        if r:
            return {"success": True, "data": r, "formatted": kroger.format_product_details(r)}
        return {"success": False, "error": "Product not found"}
    if tool_name == "confirm_order":
        return kroger.confirm_order(user_address, parameters.get("location_id"))
    if tool_name == "get_location_details":
        r = kroger.get_location_details(parameters.get("location_id"))
        if r:
            return {"success": True, "data": r}
        return {"success": False, "error": "Location not found"}
    return {"success": False, "error": f"Unknown tool: {tool_name}"}


def _remember_catalog_products(sender: str, products: list[dict]) -> None:
    """Cache recent catalog products so name-only add actions can resolve IDs."""
    session = state._user_sessions.setdefault(sender, {})
    mapped = []
    for p in products[:50]:
        pid = p.get("product_id") or p.get("id")
        name = p.get("name") or p.get("label") or p.get("title")
        if not pid or not name:
            continue
        mapped.append({"product_id": str(pid), "name": str(name).strip()})
    if mapped:
        session["recent_catalog_products"] = mapped


def _resolve_product_id_from_name(sender: str, product_name: str | None) -> str | None:
    """Resolve product ID from cached catalog items using case-insensitive match."""
    if not product_name:
        return None
    needle = _normalize_product_text(product_name)
    if not needle:
        return None
    recent = (state._user_sessions.get(sender) or {}).get("recent_catalog_products") or []
    if not isinstance(recent, list):
        return None
    # Exact match first.
    for item in recent:
        name = _normalize_product_text(str(item.get("name", "")))
        if name and name == needle:
            return _sanitize_action_token(item.get("product_id"))
    # Fallback: contains match.
    for item in recent:
        name = _normalize_product_text(str(item.get("name", "")))
        if name and (needle in name or name in needle):
            return _sanitize_action_token(item.get("product_id"))
    return None


def _normalize_product_text(value: str) -> str:
    cleaned = (value or "").lower()
    cleaned = cleaned.replace("®", "").replace("™", "")
    cleaned = re.sub(r"[^a-z0-9\s]", " ", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned


def _match_recent_catalog_item(sender: str, text: str | None) -> dict | None:
    """Match plain product-title clicks against recently shown catalog products."""
    if not text:
        return None
    needle = _normalize_product_text(text)
    if not needle:
        return None
    recent = (state._user_sessions.get(sender) or {}).get("recent_catalog_products") or []
    if not isinstance(recent, list):
        return None
    for item in recent:
        name = str(item.get("name", "")).strip()
        pid = _sanitize_action_token(item.get("product_id"))
        if not name or not pid:
            continue
        candidate = _normalize_product_text(name)
        if candidate and candidate == needle:
            return {"product_id": pid, "product_title": name}
    return None


def _sanitize_action_token(value: str | int | None) -> str | None:
    """Allow only safe token characters for integration action payload values."""
    if value is None:
        return None
    token = str(value).strip()
    if not token or len(token) > 128:
        return None
    if not re.fullmatch(r"[A-Za-z0-9._:-]+", token):
        return None
    return token


def _extract_integration_action_payload(text: str) -> dict | None:
    """Extract frontend JSON action payload from message text."""
    if not text:
        return None
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        return None
    try:
        payload = json.loads(match.group(0))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    action = payload.get("integration_action")
    if not isinstance(action, str) or not action.strip():
        return None
    return payload


def _extract_human_action_payload(sender: str, text: str) -> dict | None:
    """Parse human-readable frontend actions to keep chat UX clean."""
    t = (text or "").strip()
    if not t:
        return None
    t = re.sub(r"^@\S+\s+", "", t).strip()
    lowered = t.lower()

    if "done adding all" in lowered:
        return {"integration_action": "done_adding_all"}

    if "select location:" in lowered:
        loc_match = re.search(r"select location:\s*([A-Za-z0-9._:-]+)\s*$", t, re.IGNORECASE)
        location_id = _sanitize_action_token(loc_match.group(1)) if loc_match else None
        if location_id:
            return {"integration_action": "select_location", "location_id": location_id}

    if lowered == "confirm queued add":
        return {"integration_action": "confirm_queued_add"}

    remove_match = re.search(
        r"(?:remove queue item:|remove from queue:)\s*([A-Za-z0-9._:-]+)\s*$",
        t,
        re.IGNORECASE,
    )
    if remove_match:
        product_id = _sanitize_action_token(remove_match.group(1))
        if product_id:
            return {"integration_action": "remove_queue_item", "product_id": product_id}

    if "add to cart:" in lowered:
        title_match = re.search(r"add to cart:\s*(.+)$", t, re.IGNORECASE)
        product_title = title_match.group(1).strip() if title_match else ""
        # Optional compatibility if older clients still include "(ID: ...)" suffix.
        id_match = re.search(r"\(\s*id\s*:\s*([A-Za-z0-9._:-]+)\s*\)", product_title, re.IGNORECASE)
        product_id = _sanitize_action_token(id_match.group(1)) if id_match else None
        if id_match:
            product_title = re.sub(r"\(\s*id\s*:\s*[A-Za-z0-9._:-]+\s*\)\s*$", "", product_title, flags=re.IGNORECASE).strip()
        return {
            "integration_action": "queue_add_to_cart",
            "product_id": product_id,
            "quantity": 1,
            "product_title": product_title,
        }

    # Card click path: frontend often sends only product ID token.
    id_only_match = re.fullmatch(r"\d{10,}", t)
    if id_only_match:
        product_id = _sanitize_action_token(id_only_match.group(0))
        if product_id:
            return {
                "integration_action": "queue_add_to_cart",
                "product_id": product_id,
                "quantity": 1,
                "product_title": None,
            }

    # Plain product-title click fallback: map to queued add using recent catalog cache.
    matched = _match_recent_catalog_item(sender, t)
    if matched:
        return {
            "integration_action": "queue_add_to_cart",
            "product_id": matched["product_id"],
            "quantity": 1,
            "product_title": matched["product_title"],
        }

    return None


def _looks_like_confirmation(text: str) -> bool:
    t = (text or "").strip().lower()
    t = re.sub(r"^@\S+\s+", "", t).strip()
    if t in {"yes", "y", "confirm", "confirmed", "done", "yes done", "ok done", "add now"}:
        return True
    return "confirm queued add" in t


def _queue_product_for_user(sender: str, product_id: str, quantity: int = 1, product_title: str | None = None) -> list[dict]:
    session = state._user_sessions.setdefault(sender, {})
    queue = session.setdefault("pending_add_queue", [])
    existing = next((x for x in queue if x.get("product_id") == product_id), None)
    if existing:
        existing["quantity"] = min(100, max(1, int(existing.get("quantity", 1) + quantity)))
        if product_title and not existing.get("product_title"):
            existing["product_title"] = product_title
    else:
        queue.append(
            {
                "product_id": product_id,
                "quantity": min(100, max(1, int(quantity))),
                "product_title": product_title or product_id,
            }
        )
    return queue


def _remove_product_from_queue(sender: str, product_id: str) -> list[dict]:
    """Remove one product from queued add list by product ID."""
    session = state._user_sessions.setdefault(sender, {})
    queue = session.get("pending_add_queue") or []
    session["pending_add_queue"] = [
        item for item in queue if str(item.get("product_id", "")).strip() != product_id
    ]
    return session["pending_add_queue"]


def _clear_pending_add_queue(sender: str) -> None:
    """Clear all queued add-to-cart state for the user."""
    session = state._user_sessions.setdefault(sender, {})
    session.pop("pending_add_queue", None)
    session.pop("pending_add_confirmation", None)
    _next_session_token(session, "pending_add_queue_token")


def _build_queue_confirmation_response(queue: list[dict]) -> str:
    product_ids = [str(x.get("product_id")) for x in queue if x.get("product_id")]
    quantities = {str(x.get("product_id")): int(x.get("quantity", 1)) for x in queue if x.get("product_id")}
    product_cards = build_products_from_ids(product_ids)
    for p in product_cards:
        pid = p.get("product_id")
        if pid in quantities:
            p["quantity"] = quantities[pid]
        if pid:
            p["cta"] = "Remove"
            p["value"] = f"remove queue item: {pid}"
    response = (
        "I have queued these products for cart.\n\n"
        "Reply **yes** to confirm and add all items to cart."
    )
    if product_cards:
        response += integration_payload_block(
            type="catalog",
            text="Queued products. Confirm to add all.",
            list=to_keyed_list(product_cards, "product"),
            extra={"title": "Queued Products"},
        )
    response += integration_payload_block(
        action="Confirm Add All",
        description="Review the list above, then confirm to add all selected products.",
        extra={"agent_action": "confirm queued add"},
    )
    return response


async def _send_debounced_queue_preview(sender: str, token: int):
    """Send one combined queue card after short debounce window."""
    await asyncio.sleep(QUEUE_PREVIEW_DEBOUNCE_SECONDS)
    try:
        session = state._user_sessions.get(sender) or {}
        if session.get("pending_add_queue_preview_token") != token:
            return
        queue = session.get("pending_add_queue") or []
        if not queue:
            return

        preview = _build_queue_confirmation_response(queue)
        delivered = False
        stored_session = state._user_chat_sessions.get(sender)
        agent_ctx = state._agent_context
        if stored_session and agent_ctx:
            original_session = agent_ctx._session
            agent_ctx._session = stored_session
            try:
                delivered = await send_message_to_user(
                    sender, preview, ctx=agent_ctx, retries=2
                )
            finally:
                agent_ctx._session = original_session
        else:
            delivered = await send_message_to_user(
                sender, preview, ctx=agent_ctx, retries=2
            )

        if delivered:
            session["pending_add_queue_preview_token"] = 0
        else:
            session["pending_followup_message"] = preview
    except Exception:
        queue = (state._user_sessions.get(sender) or {}).get("pending_add_queue") or []
        if queue:
            state._user_sessions.setdefault(sender, {})[
                "pending_followup_message"
            ] = _build_queue_confirmation_response(queue)


async def _handle_integration_action(
    sender: str,
    text: str,
    integration_action_payload: dict,
) -> tuple[str, str | None, str, bool]:
    """
    Process explicit frontend integration actions.

    Returns:
      (possibly updated_text, response, intent, handled)
    """
    action = str(integration_action_payload.get("integration_action", "")).strip().lower()

    if action == "queue_add_to_cart":
        product_id = _sanitize_action_token(integration_action_payload.get("product_id"))
        quantity = _safe_int(integration_action_payload.get("quantity", 1), 1)
        quantity = min(100, max(1, quantity))
        product_title = integration_action_payload.get("product_title")
        if not product_id:
            product_id = _resolve_product_id_from_name(
                sender,
                str(product_title) if isinstance(product_title, str) else None,
            )
        if not product_id:
            return (
                text,
                "I couldn't identify that product. Please tap Add to Cart from the product card again.",
                "queue_add_to_cart",
                True,
            )

        _queue_product_for_user(
            sender,
            product_id=product_id,
            quantity=quantity,
            product_title=str(product_title) if isinstance(product_title, str) else None,
        )
        session = state._user_sessions.setdefault(sender, {})
        _next_session_token(session, "pending_add_queue_token")
        preview_token = _next_session_token(session, "pending_add_queue_preview_token")
        asyncio.create_task(_send_debounced_queue_preview(sender, preview_token))
        return text, None, "queue_add_to_cart", True

    if action == "done_adding_all":
        session = state._user_sessions.setdefault(sender, {})
        queue = session.get("pending_add_queue") or []
        _next_session_token(session, "pending_add_queue_token")
        if not queue:
            return (
                text,
                "No products are queued yet. Tap **Add to Cart** on products first.",
                "done_adding_all",
                True,
            )
        session["pending_add_confirmation"] = list(queue)
        return text, _build_queue_confirmation_response(queue), "done_adding_all", True

    if action == "select_location":
        location_id = _sanitize_action_token(integration_action_payload.get("location_id"))
        if not location_id:
            return text, "Invalid store selection. Please try again.", "select_location", True
        return f"book order on this store {location_id}", None, "", False

    if action == "confirm_queued_add":
        session = state._user_sessions.setdefault(sender, {})
        # Cancel any pending debounced preview before deterministic confirm flow.
        _next_session_token(session, "pending_add_queue_preview_token")
        queue = session.get("pending_add_queue") or []
        _next_session_token(session, "pending_add_queue_token")
        if not queue:
            return (
                text,
                "No products are queued yet. Tap **Add to Cart** on products first.",
                "confirm_queued_add",
                True,
            )
        session["pending_add_confirmation"] = list(queue)
        # Force deterministic confirmation path below; avoid LLM misclassification.
        return "confirm queued add", None, "", False

    if action == "remove_queue_item":
        session = state._user_sessions.setdefault(sender, {})
        # Cancel pending debounced preview to avoid duplicate queue cards.
        _next_session_token(session, "pending_add_queue_preview_token")
        product_id = _sanitize_action_token(integration_action_payload.get("product_id"))
        if not product_id:
            return text, "Could not remove item from queue. Please try again.", "remove_queue_item", True
        remaining_queue = _remove_product_from_queue(sender, product_id)
        if not remaining_queue:
            _clear_pending_add_queue(sender)
            return (
                text,
                "Removed the item from queue. Queue is empty now. Add products to queue to continue.",
                "remove_queue_item",
                True,
            )
        return text, _build_queue_confirmation_response(remaining_queue), "remove_queue_item", True

    return text, None, "", False


def _remember_recent_locations(sender: str, locations: list[dict], zip_code: str | None = None) -> None:
    """Cache recent location cards so user can select via CTA after validation errors."""
    session = state._user_sessions.setdefault(sender, {})
    if locations:
        session["recent_locations"] = locations[:10]
    if zip_code:
        session["recent_locations_zip"] = zip_code


def _build_location_selection_response(sender: str, base_message: str) -> str:
    """Return validation text plus recent location cards when available."""
    session = state._user_sessions.get(sender) or {}
    recent_locations = session.get("recent_locations") or []
    if not isinstance(recent_locations, list) or not recent_locations:
        return base_message
    return build_structured_response(
        message=f"{base_message}\n\nChoose your nearby store.",
        cards=build_location_cards(recent_locations),
        products=[],
        actions=[],
    )


async def _run_recipe_flow(text: str, dish: str, sender: str, ctx) -> str:
    """Extract recipe, queue products for confirmation, and return structured response."""
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": RECIPE_EXTRACT_PROMPT},
                {"role": "user", "content": f"User asked: {text}"},
            ],
            response_format={"type": "json_object"},
            temperature=0.3,
        )
        recipe_data = json.loads(r.choices[0].message.content)
    except Exception as e:
        print(f"Error extracting recipe: {e}")
        fallback = await _handle_recipe_fallback(dish, sender, ctx) or "Could not parse recipe. Try: 'find eggs' or 'search milk'."
        return fallback

    dish_name = recipe_data.get("dish", dish)
    ingredients = recipe_data.get("ingredients", [])
    steps = recipe_data.get("steps", [])

    if not ingredients:
        fallback = await _handle_recipe_fallback(dish_name, sender, ctx) or f"I couldn't extract ingredients for **{dish_name}**."
        return fallback

    # Build queue candidates from first matching product per ingredient.
    queued_items = []
    for ing in ingredients[:8]:
        name = ing.get("name") if isinstance(ing, dict) else str(ing)
        if not name:
            continue
        tr = await call_tool("search_products", {"term": name, "limit": 1}, sender)
        if tr.get("success"):
            prod_data = tr.get("data", {}).get("data", [])
            if prod_data:
                p = prod_data[0]
                pid = p.get("productId") or p.get("upc")
                if pid:
                    queued_items.append({"name": name, "product": p, "product_id": str(pid)})

    # Queue all matched recipe products; user must confirm before cart add.
    for item in queued_items:
        _queue_product_for_user(
            sender,
            product_id=item["product_id"],
            quantity=1,
            product_title=item["name"].title(),
        )

    if state._agent_context and getattr(state._agent_context, "storage", None):
        storage.save_persisted(state._agent_context.storage)

    # Build concise recipe text and emit canonical structured JSON (no markdown payload blocks).
    parts = [f"🍳 Recipe: {dish_name.title()}", "", "🧾 Ingredients:"]
    seen_ingredients = set()
    for ing in ingredients[:8]:
        name = ing.get("name") if isinstance(ing, dict) else str(ing)
        if not name or name.lower() in seen_ingredients:
            continue
        seen_ingredients.add(name.lower())
        qty = ing.get("quantity", "") if isinstance(ing, dict) else ""
        if qty:
            parts.append(f"• {name.title()} — {qty}")
        else:
            parts.append(f"• {name.title()}")

    if steps:
        parts.append("")
        parts.append("👩‍🍳 Steps:")
        for i, step in enumerate(steps[:6], 1):
            parts.append(f"{i}. {step}")
        if len(steps) > 6:
            parts.append("...")

    parts.append("")
    if queued_items:
        parts.append(f"🛒 I found {len(queued_items)} matching products for this recipe.")
    else:
        parts.append("⚠️ I could not find matching products right now, but your recipe is ready below.")
    recipe_products = []
    for item in queued_items:
        p = item["product"]
        pid = str(p.get("productId", "N/A"))
        brand = (p.get("brand") or "").strip()
        desc = (p.get("description") or "").strip()
        display_name = f"{brand} {desc}".strip() or item["name"].title()
        price_text = ""
        items = p.get("items") or []
        if items:
            pr = items[0].get("price", {}) or {}
            promo = pr.get("promo")
            regular = pr.get("regular")
            amount = promo if promo not in (None, 0) else regular
            if amount not in (None, 0):
                try:
                    price_text = f"${float(amount):.2f}"
                except Exception:
                    price_text = str(amount)
        recipe_products.append(
            {
                "name": display_name,
                "price": price_text,
                "image": kroger.get_product_image_url(p) or "",
                "cta": "Remove",
                "value": f"remove queue item: {pid}",
                "disabled": False,
            }
        )
    if not recipe_products:
        # Fallback product cards when cart add fails.
        for ing in ingredients[:8]:
            name = ing.get("name") if isinstance(ing, dict) else str(ing)
            if not name:
                continue
            recipe_products.append(
                {
                    "name": str(name).title(),
                    "price": "",
                    "image": "",
                    "cta": "Add to Cart",
                    "value": f"add to cart: {str(name).title()}",
                    "disabled": False,
                }
            )
    recipe_plain_text = "\n".join(parts).strip()
    state._user_sessions.setdefault(sender, {})["pending_recipe_plain_text"] = recipe_plain_text
    response = build_structured_response(
        message="",
        cards=[],
        products=recipe_products,
        actions=(
            [
                {
                    "label": "Confirm Add All",
                    "type": "postback",
                    "value": "confirm queued add",
                }
            ]
            if queued_items
            else []
        ),
    )
    return response


async def run_recipe_after_auth(user_address: str, pending_recipe: dict):
    """Run recipe flow after OAuth: extract recipe, add to cart, send to user."""
    stored_session = state._user_auth_sessions.pop(user_address, None)
    if not state._agent_context:
        return
    original_session = state._agent_context._session
    if stored_session:
        state._agent_context._session = stored_session
    try:
        text = pending_recipe.get("text", pending_recipe.get("dish", ""))
        dish = pending_recipe.get("dish", text)
        response = await _run_recipe_flow(text, dish, user_address, state._agent_context)
        await send_message_to_user(
            user_address,
            response,
            ctx=state._agent_context,
            retries=3,
        )
        recipe_plain_text = (state._user_sessions.get(user_address) or {}).pop(
            "pending_recipe_plain_text",
            None,
        )
        if recipe_plain_text:
            await send_message_to_user(
                user_address,
                recipe_plain_text,
                ctx=state._agent_context,
                retries=3,
                normalize_json=False,
            )
        await send_message_to_user(
            user_address,
            RECIPE_CONFIRM_FOLLOWUP_TEXT,
            ctx=state._agent_context,
            retries=3,
            normalize_json=False,
        )
    except Exception as e:
        print(f"Error in run_recipe_after_auth: {e}")
        await send_message_to_user(
            user_address,
            "✅ Signed in! Something went wrong adding recipe ingredients. Try: 'how to make omelet' again.",
            ctx=state._agent_context,
            retries=3,
        )
    finally:
        state._agent_context._session = original_session


async def _handle_recipe_fallback(dish: str, sender: str, ctx):
    """Fallback: search Kroger for the dish name as a product (e.g. frozen omelet)."""
    tr = await call_tool("search_products", {"term": dish, "limit": 5}, sender)
    if tr.get("success") and tr.get("formatted"):
        response = f"## Products for **{dish}**\n\n{tr.get('formatted', '')}"
        return response
    return None


async def _run_authenticated_intent(
    sender: str,
    text: str,
    intent: str,
    parameters: dict,
    ctx: Context | None,
    *,
    signed_in_context: bool = False,
    embed_schedule: bool = False,
    append_find_stores_prompt: bool = False,
) -> tuple[str | None, str | None, str | None]:
    """Execute common authenticated intents used by both chat and deferred flows."""
    if intent == "search_product":
        search_term = _clean_search_term(
            parameters.get("search_term") or text,
            ["find", "search", "product", "buy", "price", "show", "me", "the"],
        )
        if not search_term:
            msg = (
                "You're signed in. Please tell me what product you're looking for. For example: `find milk`"
                if signed_in_context
                else "Please tell me what product you're looking for. For example: 'find milk' or 'search for bread'"
            )
            return msg, None, None
        tr = await call_tool("search_products", {"term": search_term}, sender)
        if not tr.get("success"):
            return f"I couldn't find any products matching '{search_term}'.", None, None
        response = f"I found products for **{search_term}**."
        products_payload = build_search_products_payload(tr.get("data", {}))
        if products_payload:
            _remember_catalog_products(sender, products_payload)
            response += integration_payload_block(
                type="catalog",
                text=(
                    f"Products for {search_term}\n\n"
                    "Next steps:\n"
                    "1. Tap Add to Cart on any product.\n"
                    "2. Find stores near your zip code.\n"
                    "3. Book order and open schedule."
                ),
                list=to_keyed_list(products_payload, "product"),
            )
        return response, None, None

    if intent == "find_location":
        zip_code = _extract_zip_code(text, parameters.get("zip_code"))
        if not zip_code:
            msg = (
                "You're signed in. Please provide a zip code. Example: `find stores near 45202`"
                if signed_in_context
                else "Please provide a zip code to find nearby stores. For example: '45202' or 'find stores near 45202'"
            )
            return msg, None, None
        tr = await call_tool("search_locations", {"zip_code": zip_code}, sender)
        if not tr.get("success"):
            return f"I couldn't find any stores near zip code {zip_code}.", None, None
        response = ""
        locations_payload = build_locations_payload(tr.get("data", {}))
        if locations_payload:
            _remember_recent_locations(sender, locations_payload, zip_code=zip_code)
            response = build_structured_response(
                message="Choose your nearby store.",
                cards=build_location_cards(locations_payload),
                products=[],
                actions=[],
            )
        if append_find_stores_prompt and state._user_sessions.get(sender, {}).get("awaiting_location"):
            state._user_sessions[sender]["awaiting_location"] = False
        return response, None, None

    if intent == "full_search":
        zip_code = _extract_zip_code(text, parameters.get("zip_code"))
        search_term = _clean_search_term(
            parameters.get("search_term") or text,
            ["find", "search", "product", "buy", "show", "me", "the", "near", "in", "at"] + ([zip_code] if zip_code else []),
        )
        if not search_term or not zip_code:
            msg = (
                "You're signed in. Please provide both product and zip code. Example: `find milk near 45202`"
                if signed_in_context
                else "Please provide both a product and zip code. For example: 'find milk near 45202' or 'search bread in 90210'"
            )
            return msg, None, None
        loc_tr = await call_tool("search_locations", {"zip_code": zip_code}, sender)
        location_id = None
        if loc_tr.get("success") and loc_tr.get("data", {}).get("data"):
            first_loc = loc_tr["data"]["data"][0]
            location_id = first_loc.get("locationId")
        prod_tr = await call_tool("search_products", {"term": search_term, "location_id": location_id}, sender, include_price=False)
        parts = []
        if prod_tr.get("success"):
            parts.append(prod_tr.get("formatted", "Products found!"))
        if loc_tr.get("success"):
            parts.append(loc_tr.get("formatted", "Locations found!"))
        if parts:
            return "\n\n".join(parts), None, None
        return f"I couldn't find products matching '{search_term}' or stores near {zip_code}.", None, None

    if intent in ("select_location", "book_order"):
        location_ids = re.findall(r"\d{8}", text)
        location_id = parameters.get("location_id") or (location_ids[0] if location_ids else None)
        if not location_id:
            msg = (
                "You're signed in. Please provide a valid 8-digit location ID. Example: `book order on this store 01400513`"
                if signed_in_context
                else "Please provide a valid 8-digit location ID to select/book order at a store. For example: '01400513' or 'book order on this store 01400513'"
            )
            return _build_location_selection_response(sender, msg), None, None
        # Selecting a location should immediately confirm the order.
        tr = await call_tool("confirm_order", {"location_id": location_id}, sender)
        if not tr.get("success"):
            return f"Failed to book order: {tr.get('error', 'Unknown error')}", None, None
        sched = tr.get("scheduling_url", config.KROGER_SCHEDULING_URL)
        order_id = tr.get("order_id", "N/A")
        location_name = tr.get("location_name", "Store")
        address = tr.get("address", "")
        response = build_structured_response(
            message=(
                "Order confirmed.\n"
                f"Order ID: {order_id}\n"
                f"Store: {location_name}\n"
                f"Address: {address}\n\n"
                "Tap Open Schedule to continue."
            ),
            cards=[
                {
                    "title": f"Order {order_id}",
                    "description": address,
                    "image": "",
                    "actions": [
                        {"label": "Open Schedule", "type": "link", "value": sched}
                    ],
                }
            ],
            products=[],
            actions=[],
        )
        state._user_sessions.get(sender, {}).pop("awaiting_location", None)
        if embed_schedule:
            return response, sched, "Kroger — Schedule Order"
        return response, None, None

    if intent == "add_to_cart":
        product_id = parameters.get("product_id") or parameters.get("upc") or (re.findall(r"\d{10,}", text) or [None])[0]
        quantity = _safe_int(parameters.get("quantity"), 1)
        if not product_id:
            msg = (
                "You're signed in. Please provide a product ID or tap Add to Cart from a product card."
                if signed_in_context
                else "Please provide a product ID or UPC to add to cart. For example: 'add 0000980051204 to cart' or 'add 0000980051204 2' for quantity 2"
            )
            return msg, None, None
        if quantity <= 0 or quantity > 100:
            return f"Please provide a valid quantity (1-100). You specified: {quantity}", None, None
        tr = await call_tool("add_to_cart", {"upc": product_id, "quantity": quantity, "modality": parameters.get("modality", "DELIVERY")}, sender)
        if tr.get("success"):
            state._user_sessions.setdefault(sender, {})["awaiting_location"] = True
            return (
                ADD_TO_CART_SUCCESS.format(
                    cart_ref_id=tr.get("cart_ref_id", "N/A"),
                    quantity=quantity,
                ),
                None,
                None,
            )
        if tr.get("requires_auth"):
            auth_url, _ = kroger.get_authorization_url(user_address=sender)
            return AUTH_SESSION_EXPIRED.format(auth_url=auth_url), None, None
        return f"Failed to add item to cart: {tr.get('error', 'Unknown error')}", None, None

    if intent == "recipe":
        dish = parameters.get("dish") or text
        response = await _run_recipe_flow(text, dish, sender, ctx)
        return response, None, None

    if signed_in_context:
        return await _run_authenticated_intent(
            sender,
            text,
            "search_product",
            {"search_term": text},
            ctx,
            signed_in_context=True,
            embed_schedule=False,
            append_find_stores_prompt=False,
        )
    return None, None, None


async def execute_deferred_query_after_auth(
    sender: str,
    raw_text: str,
    pending_intent: str | None = None,
    pending_parameters: dict | None = None,
) -> str:
    """Run a previously blocked user query right after OAuth login."""
    text = (raw_text or "").strip()
    intent = (pending_intent or "").strip()
    parameters = pending_parameters if isinstance(pending_parameters, dict) else {}

    if not intent:
        intent_data = await parse_user_intent_with_llm(text, recent_context="", openai_client=openai_client)
        intent = intent_data.get("intent", "")
        parameters = intent_data.get("parameters", {}) or {}

    if intent in ("greeting", "authenticate"):
        return "✅ Signed in with Kroger! Now tell me what you'd like to do next."

    response, _, _ = await _run_authenticated_intent(
        sender,
        text,
        intent,
        parameters,
        state._agent_context,
        signed_in_context=True,
        embed_schedule=False,
        append_find_stores_prompt=False,
    )
    return response or "✅ Signed in with Kroger! Now tell me what you'd like to do next."


async def handle_message(ctx: Context, sender: str, msg: ChatMessage):
    state._user_chat_sessions[sender] = ctx.session
    state._user_sessions.setdefault(sender, {})["chat_session_url"] = config.chat_url_for_session(str(ctx.session))
    text = "".join(getattr(item, "text", "") for item in msg.content if isinstance(item, TextContent))
    if not text or not text.strip():
        ctx.logger.info(f"📨 Received empty message from {sender}, skipping...")
        return
    ctx.logger.info(f"📨 Received message from {sender}: {text}")

    # Auth confirmation: Agentverse returns 500 for proactive sends. Same delivery path as product
    # search - include in response to user's next message (request-response cycle).
    pending_confirmation = (state._user_sessions.get(sender) or {}).pop("pending_oauth_confirmation", None)
    pending_followup = (state._user_sessions.get(sender) or {}).pop("pending_followup_message", None)

    response = "Sorry, I wasn't able to process that."
    browser_url = None  # when set, send with Chat so client can open in embedded browser
    browser_title = None
    post_response_text = None
    post_response_plain = False
    plain_text_response = False
    intent = ""
    try:
        user_authenticated = kroger.get_user_access_token(sender) is not None
        integration_action_payload = _extract_integration_action_payload(text) or _extract_human_action_payload(sender, text)
        if integration_action_payload:
            text, action_response, action_intent, handled = await _handle_integration_action(
                sender,
                text,
                integration_action_payload,
            )
            if handled:
                response = action_response
                intent = action_intent
                raise _HandledMessage

        session = state._user_sessions.setdefault(sender, {})
        pending_confirmation_queue = session.get("pending_add_confirmation") or []
        if not pending_confirmation_queue and _looks_like_confirmation(text):
            queue = session.get("pending_add_queue") or []
            if queue:
                session["pending_add_confirmation"] = list(queue)
                pending_confirmation_queue = session["pending_add_confirmation"]
        if pending_confirmation_queue and _looks_like_confirmation(text):
            if not user_authenticated:
                state._user_auth_sessions[sender] = ctx.session
                state._user_sessions[sender]["pending_after_auth"] = {
                    "intent": "bulk_add_to_cart",
                    "parameters": {"items": pending_confirmation_queue},
                }
                auth_url, _ = kroger.get_authorization_url(user_address=sender)
                response = _build_auth_required_response(
                    auth_url,
                    description="Sign in with Kroger to add all queued products",
                )
            else:
                successes, failures = [], []
                for item in pending_confirmation_queue:
                    upc = _sanitize_action_token(item.get("product_id"))
                    qty = int(item.get("quantity", 1) or 1)
                    if not upc:
                        continue
                    tr = await call_tool("add_to_cart", {"upc": upc, "quantity": min(100, max(1, qty)), "modality": "DELIVERY"}, sender)
                    if tr.get("success"):
                        successes.append({"product_id": upc, "quantity": qty})
                    else:
                        failures.append({"product_id": upc, "error": tr.get("error", "Unknown error")})
                _clear_pending_add_queue(sender)
                if successes:
                    state._user_sessions.setdefault(sender, {})["awaiting_location"] = True
                success_ids = [x["product_id"] for x in successes]
                confirmed_cards = build_products_from_ids(success_ids)
                qty_map = {x["product_id"]: x["quantity"] for x in successes}
                for c in confirmed_cards:
                    if c.get("product_id") in qty_map:
                        c["quantity"] = qty_map[c["product_id"]]
                response = (
                    f"I added **{len(successes)}** queued products to your cart."
                )
                if failures:
                    response += f" {len(failures)} item(s) failed."
                if confirmed_cards:
                    response += integration_payload_block(
                        type="catalog",
                        text="Confirmed added products.\n\nNext: find stores near your zip code.",
                        list=to_keyed_list(confirmed_cards, "product"),
                        extra={"item_action": "none", "title": "Confirmed Added Products"},
                    )
                if successes:
                    post_response_text = build_followup_message(
                        "Please share your zip code so I can find nearby Kroger stores for you.",
                        openai_client=openai_client,
                    )
                    post_response_plain = True
            intent = "confirm_queued_add"
            raise _HandledMessage

        recent = storage.get_recent_queries(ctx.storage, sender, storage.RECENT_QUERIES_FOR_LLM)
        recent_context = "\n".join([f"User: {e.get('query','')}\nAssistant: {(e.get('response') or '')[:150]}{'...' if len((e.get('response') or '')) > 150 else ''}" for e in recent])
        intent_data = await parse_user_intent_with_llm(
            text,
            recent_context=recent_context,
            openai_client=openai_client,
        )
        intent = intent_data.get("intent", "")
        parameters = intent_data.get("parameters", {})

        if not user_authenticated and intent not in {"greeting", "authenticate"}:
            state._user_auth_sessions[sender] = ctx.session
            state._user_sessions.setdefault(sender, {})["pending_after_auth"] = {
                "intent": "deferred_query",
                "parameters": {
                    "raw_text": text,
                    "intent": intent,
                    "parameters": parameters,
                },
            }
            auth_url, _ = kroger.get_authorization_url(user_address=sender)
            response = _build_auth_required_response(
                auth_url,
                description="Sign in with Kroger. After login, I'll run your last query automatically.",
            )
            raise _HandledMessage

        if intent == "greeting":
            response = build_greeting_message(openai_client=openai_client)
            plain_text_response = True
        elif intent == "last_order":
            order = (state._user_sessions.get(sender) or {}).get("order")
            if order:
                response = LAST_ORDER.format(
                    order_id=order.get("order_id", "N/A"),
                    location_name=order.get("location_name", "Store"),
                    address=order.get("address", ""),
                    status=order.get("status", "confirmed"),
                )
            else:
                response = "You don't have a recent order. Add items to cart, pick a store, then book an order."
        elif intent == "authenticate":
            if user_authenticated:
                zip_code = _extract_zip_code(text)
                if zip_code:
                    flow_response, flow_browser_url, flow_browser_title = await _run_authenticated_intent(
                        sender,
                        text,
                        "find_location",
                        {"zip_code": zip_code},
                        ctx,
                        signed_in_context=False,
                        embed_schedule=True,
                        append_find_stores_prompt=True,
                    )
                    if flow_response is not None:
                        response = flow_response
                    if flow_browser_url:
                        browser_url = flow_browser_url
                        browser_title = flow_browser_title
                else:
                    response = build_followup_message(
                        "You're already signed in. Please share your zip code (for example, 45202) so I can show nearby Kroger stores.",
                        openai_client=openai_client,
                    )
                raise _HandledMessage
            product_id = parameters.get("product_id") or parameters.get("upc") or (re.findall(r"\d{10,}", text) or [None])[0]
            queued_items = (state._user_sessions.get(sender) or {}).get("pending_add_queue") or []
            if product_id:
                if sender not in state._user_sessions:
                    state._user_sessions[sender] = {}
                state._user_sessions[sender]["pending_after_auth"] = {"intent": "add_to_cart", "parameters": {"upc": product_id, "quantity": parameters.get("quantity", 1), "modality": parameters.get("modality", "DELIVERY")}}
            elif queued_items:
                state._user_sessions.setdefault(sender, {})["pending_after_auth"] = {
                    "intent": "bulk_add_to_cart",
                    "parameters": {"items": list(queued_items)},
                }
            state._user_auth_sessions[sender] = ctx.session
            auth_url, _ = kroger.get_authorization_url(user_address=sender)
            response = _build_auth_required_response(auth_url)
        elif intent in ("full_search", "search_product", "add_to_cart", "select_location", "book_order", "find_location", "recipe"):
            flow_response, flow_browser_url, flow_browser_title = await _run_authenticated_intent(
                sender,
                text,
                intent,
                parameters,
                ctx,
                signed_in_context=False,
                embed_schedule=False,
                append_find_stores_prompt=True,
            )
            if flow_response is not None:
                response = flow_response
            if flow_browser_url:
                browser_url = flow_browser_url
                browser_title = flow_browser_title
            if intent == "recipe" and flow_response:
                recipe_plain_text = (state._user_sessions.get(sender) or {}).pop(
                    "pending_recipe_plain_text",
                    None,
                )
                post_response_text = (
                    f"{recipe_plain_text}\n\n{build_followup_message(RECIPE_CONFIRM_FOLLOWUP_TEXT, openai_client=openai_client)}"
                    if recipe_plain_text
                    else build_followup_message(RECIPE_CONFIRM_FOLLOWUP_TEXT, openai_client=openai_client)
                )
                post_response_plain = True
        elif intent == "ask_quantity":
            product_id = parameters.get("product_id") or (re.findall(r"\d{10,}", text) or [None])[0]
            if product_id:
                response = f"How many do you want for product ID `{product_id}`? Please specify quantity, for example: '2', '3', or 'add {product_id} 2'."
            else:
                response = "Please provide a product ID. For example: 'how many for 12345' or 'add 12345'."
        elif state._user_sessions.get(sender, {}).get("awaiting_location") and re.findall(r"\d{8}", text):
            location_id = re.findall(r"\d{8}", text)[0]
            response, _, _ = await _run_authenticated_intent(
                sender,
                text,
                "select_location",
                {"location_id": location_id},
                ctx,
                signed_in_context=False,
                embed_schedule=False,
                append_find_stores_prompt=False,
            )
        else:
            if state._user_sessions.get(sender, {}).get("awaiting_location"):
                response = _build_location_selection_response(
                    sender,
                    "Please provide a valid 8-digit location ID to select a store.",
                )
            elif openai_client:
                try:
                    msgs = [{"role": "system", "content": SYSTEM_PROMPT}]
                    for e in recent:
                        if e.get("query"):
                            msgs.append({"role": "user", "content": e["query"]})
                        if e.get("response"):
                            msgs.append({"role": "assistant", "content": (e["response"] or "")[:500]})
                    msgs.append({"role": "user", "content": text})
                    r = openai_client.chat.completions.create(model="gpt-4o-mini", messages=msgs, temperature=0.7)
                    response = r.choices[0].message.content
                except Exception as e:
                    print(f"Error with LLM: {e}")
                    response = "I can help you: Search for Kroger products (e.g. 'find milk'), Find store locations (e.g. 'find stores near 45202'), Add items to cart (requires authentication). Try: 'find milk' or 'add 0000980051204 to cart'"
            else:
                response = "I can help you: Search for Kroger products (e.g. 'find milk'), Find store locations (e.g. 'find stores near 45202'), Add items to cart (requires authentication). Try: 'find milk' or 'add 0000980051204 to cart'"
    except _HandledMessage:
        pass
    except Exception as e:
        ctx.logger.exception("Error processing message")
        response = f"An error occurred: {str(e)}"

    if response is None and not pending_confirmation and not pending_followup:
        try:
            storage.append_query_log(ctx.storage, sender, text, "[queued_for_confirmation]", intent)
            storage.save_persisted(ctx.storage)
        except Exception as ex:
            ctx.logger.warning(f"Storage persist failed: {ex}")
        return

    if response is None:
        response = ""

    if pending_confirmation:
        response = f"{pending_confirmation}\n\n---\n\n{response}"
    if pending_followup:
        response = f"{pending_followup}\n\n---\n\n{response}"

    try:
        storage.append_query_log(ctx.storage, sender, text, response, intent)
        storage.save_persisted(ctx.storage)
    except Exception as ex:
        ctx.logger.warning(f"Storage persist failed: {ex}")
    ctx.logger.info(f"📤 Sending response to {sender}: {response[:100]}...")
    await send_message_to_user(
        sender,
        response,
        ctx,
        browser_url=browser_url,
        browser_title=browser_title,
        normalize_json=not plain_text_response,
    )
    if post_response_text:
        await send_message_to_user(
            sender,
            post_response_text,
            ctx,
            normalize_json=not post_response_plain,
        )


