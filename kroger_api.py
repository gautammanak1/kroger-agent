"""Kroger API: auth, products, locations, cart, order, formatters."""
import base64
import random
import time
import requests
from datetime import datetime
from uuid import uuid4
from urllib.parse import quote

import config
import state


def get_basic_auth_header():
    credentials = f"{config.KROGER_CLIENT_ID}:{config.KROGER_CLIENT_SECRET}"
    encoded = base64.b64encode(credentials.encode("ascii")).decode("ascii")
    return f"Basic {encoded}"


def get_access_token():
    if state._access_token and state._token_expires_at:
        if datetime.now().timestamp() < state._token_expires_at - 300:
            return state._access_token
    try:
        r = requests.post(
            f"{config.KROGER_OAUTH2_BASE_URL}/token",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": get_basic_auth_header()},
            data={"grant_type": "client_credentials", "scope": config.KROGER_SCOPES_SERVICE},
        )
        r.raise_for_status()
        d = r.json()
        state._access_token = d.get("access_token")
        state._token_expires_at = datetime.now().timestamp() + d.get("expires_in", 1800)
        return state._access_token
    except Exception as e:
        print(f"Error getting access token: {e}")
        return None


def get_authorization_url(state_param=None, user_address=None):
    if state_param is None:
        state_param = str(uuid4())
    if user_address:
        state._user_state_map[state_param] = user_address
        session = state._user_sessions.get(user_address) or {}
        chat_url = session.get("chat_session_url")
        if isinstance(chat_url, str) and chat_url.strip():
            state._oauth_state_return_urls[state_param] = chat_url.strip()
    scope = quote(config.KROGER_SCOPES)
    redirect_uri = quote(config.KROGER_REDIRECT_URI)
    url = f"{config.KROGER_OAUTH2_BASE_URL}/authorize?scope={scope}&response_type=code&client_id={config.KROGER_CLIENT_ID}&redirect_uri={redirect_uri}&state={quote(state_param)}"
    return url, state_param


def exchange_code_for_tokens(auth_code):
    try:
        r = requests.post(
            f"{config.KROGER_OAUTH2_BASE_URL}/token",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": get_basic_auth_header()},
            data={"grant_type": "authorization_code", "code": auth_code, "redirect_uri": config.KROGER_REDIRECT_URI},
        )
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"Error exchanging code for tokens: {e}")
        return None


def refresh_user_token(user_address: str):
    ut = state._user_tokens.get(user_address)
    if not ut or not ut.get("refresh_token"):
        return False
    try:
        r = requests.post(
            f"{config.KROGER_OAUTH2_BASE_URL}/token",
            headers={"Content-Type": "application/x-www-form-urlencoded", "Authorization": get_basic_auth_header()},
            data={"grant_type": "refresh_token", "refresh_token": ut["refresh_token"]},
        )
        r.raise_for_status()
        d = r.json()
        state._user_tokens[user_address] = {
            "access_token": d.get("access_token"),
            "refresh_token": d.get("refresh_token", ut["refresh_token"]),
            "expires_at": datetime.now().timestamp() + d.get("expires_in", 1800),
        }
        return True
    except Exception as e:
        print(f"Error refreshing token: {e}")
        return False


def get_user_access_token(user_address: str):
    ut = state._user_tokens.get(user_address)
    if not ut:
        return None
    if datetime.now().timestamp() >= ut.get("expires_at", 0) - 300:
        if not refresh_user_token(user_address):
            return None
        return state._user_tokens[user_address].get("access_token")
    return ut.get("access_token")


def search_products(term, location_id=None, limit=10):
    t = get_access_token()
    if not t:
        return None
    try:
        params = {"filter.term": term, "filter.limit": limit}
        if location_id:
            params["filter.locationId"] = location_id
        r = requests.get(f"{config.KROGER_API_BASE_URL}/products", headers={"Accept": "application/json", "Authorization": f"Bearer {t}"}, params=params)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"Error searching products: {e}")
        return None


def search_locations(zip_code=None, lat=None, lon=None, radius_miles=10, limit=10):
    t = get_access_token()
    if not t:
        return None
    try:
        params = {"filter.limit": limit, "filter.radiusInMiles": radius_miles}
        if zip_code and len(str(zip_code)) == 5 and str(zip_code).isdigit():
            params["filter.zipCode.near"] = str(zip_code)
        elif lat and lon:
            params["filter.latLong.near"] = f"{lat},{lon}"
        else:
            return None
        r = requests.get(f"{config.KROGER_API_BASE_URL}/locations", headers={"Accept": "application/json", "Authorization": f"Bearer {t}"}, params=params)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"Error searching locations: {e}")
        return None


def get_location_details(location_id):
    t = get_access_token()
    if not t:
        return None
    try:
        r = requests.get(f"{config.KROGER_API_BASE_URL}/locations/{location_id}", headers={"Accept": "application/json", "Authorization": f"Bearer {t}"})
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"Error getting location details: {e}")
        return None


def get_product_details(product_id, location_id=None):
    t = get_access_token()
    if not t:
        return None
    try:
        params = {}
        if location_id:
            params["filter.locationId"] = location_id
        r = requests.get(f"{config.KROGER_API_BASE_URL}/products/{product_id}", headers={"Accept": "application/json", "Authorization": f"Bearer {t}"}, params=params)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        print(f"Error getting product details: {e}")
        return None


def format_product_details(product_data):
    if not product_data or "data" not in product_data:
        return "Product not found."
    p = product_data["data"]
    out = f"**{p.get('brand', 'N/A')} {p.get('description', 'N/A')}**\nProduct ID: {p.get('productId', 'N/A')}\nUPC: {p.get('upc', p.get('productId'))}\n\n"
    if "images" in p and p["images"]:
        out += "**Product Images:**\n"
        for img in p["images"]:
            for s in (img.get("sizes") or []):
                if s.get("url"):
                    out += f"- {img.get('perspective', '')} ({s.get('size', '')}): {s['url']}\n"
    if "items" in p and p["items"]:
        pr = p["items"][0].get("price", {})
        out += f"Price: ${pr.get('regular', 0):.2f}\n"
    return out


def format_product_response(products_data, include_price=True):
    if not products_data or "data" not in products_data:
        return "No products found."
    products = products_data["data"]
    if not products:
        return "No products found matching your search."
    result = "## Here are the products I found:\n\n"
    seen = set()
    unique = []
    for p in products:
        pid = p.get("productId")
        if pid not in (None, ""):
            if pid in seen:
                continue
            seen.add(pid)
        unique.append(p)
    for i, product in enumerate(unique[:10], 1):
        desc = product.get("description", "N/A")
        brand = product.get("brand", "N/A")
        pid = product.get("productId", "N/A")
        image_url = None
        for img in (product.get("images") or []):
            if img.get("perspective") == "front" and img.get("sizes"):
                for s in img["sizes"]:
                    if s.get("size") == "medium":
                        image_url = s.get("url")
                        break
            if image_url:
                break
        if not image_url and product.get("images"):
            for s in (product["images"][0].get("sizes") or []):
                if s.get("size") in ("medium", "large", "small"):
                    image_url = s.get("url")
                    break
        price_info = ""
        availability_info = ""
        if product.get("items") and len(product["items"]) > 0:
            item = product["items"][0]
            # Price only if include_price is True
            if include_price:
                pr = item.get("price", {})
                nat_pr = item.get("nationalPrice", {})
                promo = None
                reg = None
                if pr and (pr.get("regular") or pr.get("promo")):
                    promo = pr.get("promo")
                    reg = pr.get("regular")
                elif nat_pr and (nat_pr.get("regular") or nat_pr.get("promo")):
                    promo = nat_pr.get("promo")
                    reg = nat_pr.get("regular")
                if promo is not None and promo > 0:
                    if reg is not None and reg > 0 and abs(reg - promo) > 0.01:
                        price_info = f" **${promo:.2f}** ~~${reg:.2f}~~"
                    else:
                        price_info = f" **${promo:.2f}**"
                elif reg is not None and reg > 0:
                    price_info = f" **${reg:.2f}**"
            # Check availability - fulfillment options
            avail = []
            fulfillment = item.get("fulfillment", {})
            if fulfillment.get("instore"):
                avail.append("In-store")
            if fulfillment.get("curbside"):
                avail.append("Curbside")
            if fulfillment.get("delivery"):
                avail.append("Delivery")
            if fulfillment.get("shiptohome"):
                avail.append("Ship to home")
            # Check stock level
            inventory = item.get("inventory", {})
            stock_level = inventory.get("stockLevel")
            if stock_level:
                if stock_level == "HIGH":
                    avail.append("In stock")
                elif stock_level == "LOW":
                    avail.append("Low stock")
                elif stock_level == "TEMPORARILY_OUT_OF_STOCK":
                    avail.append("Out of stock")
            if avail:
                availability_info = f" • Available: {', '.join(avail)}"
        if not price_info and include_price:
            price_info = " • Price: Select a store location to see pricing"
        result += f"### {i}. {brand} {desc}{price_info}{availability_info}\n\n"
        if image_url:
            result += f"![{brand} {desc}]({image_url})\n\n"
        result += f"- **Product ID:** `{pid}`\n\n---\n\n"
    return result


def get_product_image_url(product: dict):
    """Extract image URL from product (medium preferred, else large/small)."""
    for img in (product.get("images") or []):
        if img.get("perspective") == "front" and img.get("sizes"):
            for s in img["sizes"]:
                if s.get("size") == "medium" and s.get("url"):
                    return s.get("url")
    if product.get("images"):
        for s in (product["images"][0].get("sizes") or []):
            if s.get("size") in ("medium", "large", "small") and s.get("url"):
                return s.get("url")
    return None


def _maps_url_for_address(full_address: str, lat: float = None, lon: float = None) -> str:
    if lat is not None and lon is not None:
        return f"https://www.google.com/maps?q={lat},{lon}"
    return f"https://www.google.com/maps/search/?api=1&query={quote(full_address)}"


def format_location_response(locations_data):
    if not locations_data or "data" not in locations_data:
        return "No locations found."
    locations = locations_data["data"]
    if not locations:
        return "No locations found matching your search."
    result = "## Here are the Kroger locations I found:\n\n"
    for i, loc in enumerate(locations[:5], 1):
        addr = loc.get("address", {})
        full = f"{addr.get('addressLine1','')}, {addr.get('city','')}, {addr.get('state','')} {addr.get('zipCode','')}".strip()
        geo = loc.get("geolocation") or {}
        lat, lon = geo.get("latitude"), geo.get("longitude")
        maps_url = _maps_url_for_address(full, lat, lon)
        result += f"### {i}. {loc.get('name','N/A')} ({loc.get('chain','N/A')})\n\n- **Address:** {full}\n- **Phone:** {loc.get('phone','N/A')}\n- **Location ID:** `{loc.get('locationId','N/A')}`\n- **Map:** [Maps]({maps_url})\n"
        if lat is not None and lon is not None:
            result += f"- **Map (OpenStreetMap):** [Maps](https://www.openstreetmap.org/?mlat={lat}&mlon={lon}#map=17/{lat}/{lon})\n"
        result += "\n---\n\n"
    return result


def generate_kroger_order_id():
    ts = int(time.time() * 1000)
    suf = random.randint(100000, 999999)
    s = f"{ts}{suf:06d}"
    if len(s) > 19:
        s = s[:19]
    elif len(s) < 19:
        s = s.ljust(19, "0")
    return s


def confirm_order(user_address: str, location_id: str):
    at = get_user_access_token(user_address)
    if not at:
        return {"error": "User not authenticated or token expired", "requires_auth": True}
    loc = get_location_details(location_id)
    if not loc or "data" not in loc:
        return {"error": "Location not found"}
    info = loc["data"]
    addr = info.get("address", {})
    full = f"{addr.get('addressLine1','')}, {addr.get('city','')}, {addr.get('state','')} {addr.get('zipCode','')}"
    cart_items = (state._user_sessions.get(user_address) or {}).get("cart_items", [])
    oid = generate_kroger_order_id()
    if user_address not in state._user_sessions:
        state._user_sessions[user_address] = {}
    state._user_sessions[user_address]["order"] = {
        "order_id": oid, "location_id": location_id, "location_name": info.get("name", "Store"), "address": full,
        "cart_items": cart_items, "status": "confirmed", "scheduling_link_shown": True, "scheduled": False,
        "created_at": datetime.now().isoformat(),
    }
    return {"success": True, "order_id": oid, "location_name": info.get("name", "Store"), "address": full, "scheduling_url": config.KROGER_SCHEDULING_URL, "message": f"Order confirmed at {info.get('name','Store')}"}


def add_to_cart(user_address: str, upc: str, quantity: int = 1, modality: str = "DELIVERY"):
    at = get_user_access_token(user_address)
    if not at:
        return {"error": "User not authenticated or token expired", "requires_auth": True}
    try:
        r = requests.put(
            f"{config.KROGER_API_BASE_URL}/cart/add",
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {at}", "Accept": "application/json"},
            json={"items": [{"upc": upc, "quantity": quantity, "modality": modality}]},
        )
        if r.status_code == 204:
            ref = str(uuid4())[:8].upper()
            if user_address not in state._user_sessions:
                state._user_sessions[user_address] = {}
            state._user_sessions[user_address].setdefault("cart_items", []).append({"upc": upc, "quantity": quantity, "modality": modality, "cart_ref_id": ref})
            return {"success": True, "cart_ref_id": ref, "message": f"Item added to cart successfully! Cart Reference ID: {ref}"}
        return {"error": f"Failed to add item to cart: {r.status_code}", "details": r.json() if r.content else {}}
    except Exception as e:
        print(f"Error adding to cart: {e}")
        return {"error": str(e)}
