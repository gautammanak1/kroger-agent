"""Intent and conversational text generation helpers."""
import json
import re

from formatters import GREETING
from prompts import USER_INTENT_PROMPT, GREETING_PROMPT, FOLLOWUP_PROMPT


async def parse_user_intent_with_llm(text: str, recent_context: str, openai_client) -> dict:
    if not openai_client:
        return parse_user_query_simple(text)
    user_content = (
        f"Recent conversation:\n{recent_context.strip()}\n\nCurrent user message: {text}"
        if recent_context and recent_context.strip()
        else text
    )
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": USER_INTENT_PROMPT},
                {"role": "user", "content": user_content},
            ],
            response_format={"type": "json_object"},
            temperature=0.3,
        )
        return json.loads(r.choices[0].message.content)
    except Exception as e:
        print(f"Error parsing intent with LLM: {e}")
        return parse_user_query_simple(text)


def build_greeting_message(openai_client) -> str:
    """Generate a concise greeting via LLM, with deterministic fallback."""
    if not openai_client:
        return GREETING
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": GREETING_PROMPT},
                {"role": "user", "content": "Greet the user now."},
            ],
            temperature=0.4,
        )
        text = (r.choices[0].message.content or "").strip()
        return text or GREETING
    except Exception:
        return GREETING


def build_followup_message(fallback: str, openai_client) -> str:
    """Rewrite operational follow-up text via LLM; fallback if unavailable."""
    if not openai_client:
        return fallback
    try:
        r = openai_client.chat.completions.create(
            model="gpt-4o-mini",
            messages=[
                {"role": "system", "content": FOLLOWUP_PROMPT},
                {
                    "role": "user",
                    "content": f"Improve this follow-up text while keeping meaning:\n{fallback}",
                },
            ],
            temperature=0.3,
        )
        text = (r.choices[0].message.content or "").strip()
        return text or fallback
    except Exception:
        return fallback


def parse_user_query_simple(text: str) -> dict:
    t = text.lower().strip()
    if any(
        g in t
        for g in [
            "hi",
            "hello",
            "hey",
            "who are you",
            "what can you do",
            "help",
            "who are u",
            "who r u",
            "auth done",
            "signed in",
            "ok",
        ]
    ):
        return {"intent": "greeting", "parameters": {}}
    if any(k in t for k in ["last order", "my order", "order status", "what is my last order"]):
        return {"intent": "last_order", "parameters": {}}
    if any(x in t for x in ["book order", "book", "confirm order", "order at"]):
        ids = re.findall(r"\d{8}", text)
        return {"intent": "book_order", "parameters": {"location_id": ids[0] if ids else None}}
    if any(x in t for x in ["add", "cart", "to cart"]):
        ids = re.findall(r"\d{10,}", text)
        product_id = ids[0] if ids else None
        quantity = 1
        if any(k in t for k in ["how many"]) and product_id and "quantity" not in t:
            return {"intent": "ask_quantity", "parameters": {"product_id": product_id}}
        if product_id:
            match1 = re.search(rf"{re.escape(product_id)}\s+(\d{{1,3}})(?!\d)", text, re.IGNORECASE)
            if match1:
                qty = int(match1.group(1))
                if 1 <= qty <= 100:
                    quantity = qty
            else:
                match2 = re.search(r"(\d{1,3})\s+(?:of|×|x)\s+" + re.escape(product_id), text, re.IGNORECASE)
                if match2:
                    qty = int(match2.group(1))
                    if 1 <= qty <= 100:
                        quantity = qty
                else:
                    match3 = re.search(
                        r"(?:^|\s)(\d{1,3})\s+" + re.escape(product_id) + r"(?!\d)",
                        text,
                        re.IGNORECASE,
                    )
                    if match3:
                        qty = int(match3.group(1))
                        if 1 <= qty <= 100:
                            quantity = qty
                    else:
                        match4 = re.search(r"(?:quantity|qty)\s*[:=]?\s*(\d{1,3})", text, re.IGNORECASE)
                        if match4:
                            qty = int(match4.group(1))
                            if 1 <= qty <= 100:
                                quantity = qty
        return {"intent": "add_to_cart", "parameters": {"product_id": product_id, "quantity": quantity}}
    zips = re.findall(r"\b\d{5}\b", text)
    zip_code = zips[0] if zips else None
    if zip_code and any(x in t for x in ["find", "search", "buy", "show"]) and any(
        x in t for x in ["near", "in", "at"]
    ):
        search_term = t
        for w in ["find", "search", "product", "buy", "show", "me", "the", "near", "in", "at", zip_code]:
            search_term = search_term.replace(w, "")
        search_term = search_term.strip()
        if search_term and len(search_term) > 1:
            return {"intent": "full_search", "parameters": {"search_term": search_term, "zip_code": zip_code}}
    if any(x in t for x in ["location", "store", "near", "zip"]):
        return {"intent": "find_location", "parameters": {"zip_code": zip_code}}
    recipe_keywords = [
        "how to make",
        "recipe",
        "how do i make",
        "what do i need",
        "ingredients for",
        "groceries for",
        "what groceries",
        "what to buy for",
    ]
    if any(k in t for k in recipe_keywords):
        return {"intent": "recipe", "parameters": {"dish": text}}
    return {"intent": "search_product", "parameters": {"search_term": text}}
