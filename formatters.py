"""Centralized response formatters for consistent message formatting."""
import json
import re

# --- Auth ---
AUTH_REQUIRED = """🔐 **Sign in with Kroger**

To add items to your cart and complete your order, please sign in with your Kroger account.

Use the **Login** button shown in the card below.

After signing in, you can add products to your cart and book your order."""

AUTH_SESSION_EXPIRED = """Your session has expired. Please sign in again to continue.

Use the **Login** button shown in the card below."""

# --- Greeting ---
GREETING = """👋 **Hi! I'm the Kroger Assistant**

I can help with recipes, product search, stores, and order flow.
What would you like to do today?"""

# --- Add to cart ---
ADD_TO_CART_SUCCESS = """✅ **Item added to cart!**
• Cart Reference: `{cart_ref_id}`
• Quantity: {quantity} item(s)

**Next:** Provide your zip code to find nearby Kroger stores.
Example: `45202` or `find stores near 45202`"""

# --- Last order ---
LAST_ORDER = """📦 **Your Last Order**

| Field | Value |
|-------|-------|
| Order ID | `{order_id}` |
| Store | {location_name} |
| Address | {address} |
| Status | {status} |

Reply `book order on this store <location_id>` to create a new order."""

SIGNED_IN_MESSAGE = """✅ **Signed in with Kroger!**

You can now:
• **Search** — `find milk`, `search bread`
• **Add to cart** — `add 0001111042315 to cart`
• **Find stores** — `find stores near 45202`
• **Book order** — `book order on this store 01400513`

What would you like to do?"""


def integration_payload_block(
    type: str | None = None,
    list: dict | list | None = None,
    text: str | None = None,
    action: str | None = None,
    url: str | None = None,
    description: str | None = None,
    extra: dict | None = None,
) -> str:
    """Generic integration payload block for frontend card engine."""
    payload = {}
    if type:
        payload["type"] = type
    if list:
        payload["list"] = list
    if text:
        payload["text"] = text
    if action:
        payload["action"] = action
    if url:
        payload["url"] = url
    if description:
        payload["description"] = description
    if extra:
        payload.update(extra)
    return "\n\n```json\n" + json.dumps(payload) + "\n```"


def build_structured_response(
    message: str | None = None,
    cards: list | None = None,
    products: list | None = None,
    actions: list | None = None,
    version: str = "1",
) -> str:
    """Build canonical UI response JSON consumed by frontend."""
    payload = {
        "version": version,
        "message": message or "",
        "cards": cards or [],
        "products": products or [],
        "actions": actions or [],
    }
    return json.dumps(payload, ensure_ascii=False)


def _clean_markdown_text(value: str) -> str:
    text = value or ""
    text = re.sub(r"```[\s\S]*?```", "", text)
    # Convert markdown links to readable text only; URL is rendered via actions.
    text = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1", text)
    text = text.replace("**", "")
    text = text.replace("### ", "")
    text = text.replace("## ", "")
    text = text.replace("# ", "")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_payload_blocks(raw_response: str) -> list[dict]:
    blocks = re.findall(r"```json\s*([\s\S]*?)\s*```", raw_response or "")
    out = []
    for block in blocks:
        try:
            parsed = json.loads(block)
        except Exception:
            continue
        if isinstance(parsed, dict):
            out.append(parsed)
    return out


def _extract_list_items(payload: dict) -> list[dict]:
    """Normalize payload.list into a flat list of dict items."""
    container = payload.get("list")
    if isinstance(container, dict):
        return [v for v in container.values() if isinstance(v, dict)]
    if isinstance(container, list):
        return [v for v in container if isinstance(v, dict)]
    return []


def _to_products(payload: dict) -> list[dict]:
    items = _extract_list_items(payload)

    item_action = str(payload.get("item_action") or "").strip().lower()
    is_read_only_list = item_action in {"none", "hidden", "auto", "auto_added"}

    products = []
    for item in items:
        name = str(item.get("name") or item.get("title") or "").strip()
        if not name:
            continue
        product_id = str(item.get("product_id") or item.get("id") or "").strip()
        is_disabled = bool(item.get("disabled")) or is_read_only_list
        products.append(
            {
                "name": name,
                "price": str(item.get("price_text") or item.get("price") or "").strip(),
                "image": str(item.get("image_url") or item.get("image") or "").strip(),
                "cta": str(item.get("cta") or ("Added to Cart" if is_disabled else "Add to Cart")).strip(),
                "value": str(item.get("value") or product_id or name).strip(),
                "disabled": is_disabled,
            }
        )
    return products


def _to_cards(payload: dict) -> list[dict]:
    payload_type = str(payload.get("type") or "").strip().lower()
    items = _extract_list_items(payload)

    cards = []
    for item in items:
        title = str(item.get("title") or item.get("name") or "Item").strip()
        description = str(
            item.get("description") or item.get("address") or item.get("subtitle") or ""
        ).strip()
        image = str(item.get("image_url") or item.get("image") or "").strip()
        actions = []

        if payload_type in {"places", "location"}:
            location_id = str(item.get("location_id") or item.get("id") or "").strip()
            if location_id:
                actions.append(
                    {
                        "label": "Select",
                        "type": "postback",
                        "value": f"{location_id}",
                    }
                )
            maps_url = str(item.get("maps_url") or "").strip()
            if maps_url:
                actions.append({"label": "View Map", "type": "link", "value": maps_url})

        if payload_type == "order":
            schedule_url = str(item.get("scheduling_url") or "").strip()
            if schedule_url:
                actions.append(
                    {"label": "Open Schedule", "type": "link", "value": schedule_url}
                )

        cards.append(
            {
                "title": title,
                "description": description,
                "image": image,
                "actions": actions,
            }
        )
    return cards


def normalize_response_to_structured_json(raw_response: str) -> str:
    """Convert legacy markdown plus embedded payload blocks into canonical JSON."""
    raw_response = raw_response or ""

    try:
        parsed = json.loads(raw_response)
        if isinstance(parsed, dict) and (
            "message" in parsed
            or "cards" in parsed
            or "products" in parsed
            or "actions" in parsed
        ):
            return json.dumps(
                {
                    "version": str(parsed.get("version") or "1"),
                    "message": str(parsed.get("message") or ""),
                    "cards": parsed.get("cards") if isinstance(parsed.get("cards"), list) else [],
                    "products": parsed.get("products") if isinstance(parsed.get("products"), list) else [],
                    "actions": parsed.get("actions") if isinstance(parsed.get("actions"), list) else [],
                },
                ensure_ascii=False,
            )
    except Exception:
        pass

    payload_blocks = _extract_payload_blocks(raw_response)
    if not payload_blocks:
        return build_structured_response(message=_clean_markdown_text(raw_response))

    message = _clean_markdown_text(raw_response)
    cards: list = []
    products: list = []
    actions: list = []

    has_auth_payload = False

    for payload in payload_blocks:
        payload_type = str(payload.get("type") or "").strip().lower()
        payload_text = str(payload.get("text") or "").strip()
        if payload_text and not message:
            message = payload_text

        if payload_type in {"catalog", "products", "product"}:
            products.extend(_to_products(payload))
        else:
            cards.extend(_to_cards(payload))

        action_label = str(payload.get("action") or "").strip()
        action_url = str(payload.get("url") or "").strip()
        action_command = str(payload.get("agent_action") or payload.get("agentAction") or "").strip()
        if action_label and action_url:
            if payload_type == "auth":
                has_auth_payload = True
                # Keep auth action inside the card only to avoid duplicate Login buttons.
                cards.append(
                    {
                        "title": "Sign in with Kroger",
                        "description": "",
                        "image": "",
                        "actions": [
                            {
                                "label": action_label,
                                "type": "link",
                                "value": action_url,
                                "target": "_self",
                                "same_tab": True,
                                "new_tab": False,
                                "open_in_new_tab": False,
                            }
                        ],
                    }
                )
            else:
                actions.append({"label": action_label, "type": "link", "value": action_url})
        elif action_label and action_command:
            actions.append(
                {"label": action_label, "type": "postback", "value": action_command}
            )

    # Auth should render as a clean single-button card only.
    if has_auth_payload and not products:
        message = ""

    return build_structured_response(
        message=message,
        cards=cards,
        products=products,
        actions=actions,
    )
