"""Shared payload transformation helpers."""

import kroger_api as kroger


def to_keyed_list(items: list, prefix: str) -> dict:
    out = {}
    for i, item in enumerate(items, 1):
        out[f"{prefix}{i}"] = item
    return out


def build_search_products_payload(products_data: dict, limit: int = 10) -> list:
    data = (products_data or {}).get("data") or []
    if not data:
        return []

    unique = []
    seen = set()
    for p in data:
        pid = p.get("productId") or p.get("upc")
        if pid and pid in seen:
            continue
        if pid:
            seen.add(pid)
        unique.append(p)

    out = []
    for p in unique[:limit]:
        pid = p.get("productId") or p.get("upc")
        if not pid:
            continue
        brand = (p.get("brand") or "").strip()
        desc = (p.get("description") or "").strip()
        name = f"{brand} {desc}".strip() or str(pid)
        image_url = kroger.get_product_image_url(p) or ""

        price_text = ""
        availability_text = ""
        items = p.get("items") or []
        if items:
            item = items[0]
            pr = item.get("price", {}) or {}
            nat_pr = item.get("nationalPrice", {}) or {}
            promo = pr.get("promo") if pr.get("promo") not in (None, 0) else nat_pr.get("promo")
            regular = pr.get("regular") if pr.get("regular") not in (None, 0) else nat_pr.get("regular")
            amount = promo if promo not in (None, 0) else regular
            if amount not in (None, 0):
                try:
                    price_text = f"${float(amount):.2f}"
                except Exception:
                    price_text = str(amount)
            fulfillment = item.get("fulfillment", {}) or {}
            available = []
            if fulfillment.get("instore"):
                available.append("In-store")
            if fulfillment.get("curbside"):
                available.append("Curbside")
            if fulfillment.get("delivery"):
                available.append("Delivery")
            if available:
                availability_text = ", ".join(available)

        out.append(
            {
                "name": name,
                "product_id": str(pid),
                "image_url": image_url,
                "price_text": price_text,
                "availability_text": availability_text,
            }
        )
    return out


def build_products_from_ids(product_ids: list[str], limit: int = 20) -> list[dict]:
    out = []
    for pid in product_ids[:limit]:
        detail = kroger.get_product_details(pid, None)
        p = (detail or {}).get("data") or {}
        brand = (p.get("brand") or "").strip()
        desc = (p.get("description") or "").strip()
        name = f"{brand} {desc}".strip() or pid
        out.append(
            {
                "name": name,
                "product_id": pid,
                "image_url": kroger.get_product_image_url(p) or "",
                "price_text": "",
                "availability_text": "",
            }
        )
    return out


def build_locations_payload(locations_data: dict, limit: int = 5) -> list:
    locations = (locations_data or {}).get("data") or []
    out = []
    for loc in locations[:limit]:
        addr = loc.get("address") or {}
        full_address = (
            f"{addr.get('addressLine1','')}, {addr.get('city','')}, "
            f"{addr.get('state','')} {addr.get('zipCode','')}"
        ).strip()
        geo = loc.get("geolocation") or {}
        lat, lon = geo.get("latitude"), geo.get("longitude")
        maps_url = kroger._maps_url_for_address(full_address, lat, lon)
        out.append(
            {
                "name": loc.get("name", "Store"),
                "chain": loc.get("chain", ""),
                "address": full_address,
                "phone": loc.get("phone", "N/A"),
                "location_id": loc.get("locationId", ""),
                "maps_url": maps_url,
                "lat": lat,
                "lon": lon,
            }
        )
    return out


def build_location_cards(locations: list[dict]) -> list[dict]:
    cards = []
    for loc in locations[:5]:
        location_id = str(loc.get("location_id") or "").strip()
        if not location_id:
            continue
        cards.append(
            {
                "title": str(loc.get("name") or "Store"),
                "description": str(loc.get("address") or ""),
                "image": "",
                "actions": [{"label": "Select", "type": "postback", "value": f"{location_id}"}],
            }
        )
    return cards
