# Kroger AI Agent

![tag:kroger](https://img.shields.io/badge/kroger-3D8BD3)
![tag:innovationlab](https://img.shields.io/badge/innovationlab-3D8BD3)

Kroger AI Agent is a conversational shopping assistant that helps users discover products, convert recipes into cart-ready items, locate nearby stores, and complete order scheduling from chat.

---

## Core Capabilities

| Capability | What it does |
|-----------|---------------|
| 🍳 **Recipe to Cart Queue** | Converts recipe intent into ingredient suggestions, then waits for confirmation before adding all items |
| 🔍 **Product Search** | Finds products with image, price, and Product ID |
| 📍 **Store Locator** | Finds nearby Kroger stores by ZIP code with map links |
| 🛒 **Cart Actions** | Adds items to cart using Product ID (OAuth required when needed) |
| 📦 **Order Scheduling** | Confirms order for a selected store and provides schedule CTA |

---

## Sample User Messages

### 1) Start Conversation
```text
Hi
What can you help me with?
Show available features
```

### 2) Recipe and Ingredient Flow
```text
How do I make an omelet?
Give me ingredients for pasta
What groceries do I need for chocolate cake?
```

Expected flow:
1. User signs in with Kroger (if not already authenticated)
2. Agent shares recipe + matched ingredients
3. User taps **Confirm Add All**
4. Agent asks for ZIP/store selection for fulfillment

### 3) Product Discovery
```text
Find organic milk
Search whole wheat bread
Show me eggs under 5 dollars
```

### 4) Add Items to Cart
```text
Add 0001111042315 to cart
Add 2 of 0000980051204
```

### 5) Store Lookup
```text
Find stores near 45202
Stores near 45044
```

### 6) Order and Scheduling
```text
What is my last order?
Book order on store 01400513
Open schedule
```

---

## End-to-End Example

| Step | User Message | Agent Behavior |
|------|--------------|----------------|
| 1 | `How do I make an omelet?` | Prompts Kroger sign-in if needed |
| 2 | *(User completes OAuth)* | Returns recipe + product cards + **Confirm Add All** |
| 3 | `45202` | Returns nearby stores with Location IDs |
| 4 | `01400513` | Confirms store for order and returns **Open Schedule** CTA |
| 5 | `Open schedule` | Redirects user to Kroger scheduling page |

---

## Frontend Response Contract (JSON)

All frontend-facing outputs are structured JSON payloads:

- **Products**: name, image, price, Product ID
- **Stores**: store name, address, phone, Location ID, maps link
- **Auth**: single login CTA
- **Order**: order ID, store details, schedule CTA
- **Recipe**: recipe details + queued products + confirm action

---

## OAuth UI Behavior

- **Success**: redirects back to the originating chat and closes window when possible
- **Error**: shows a clear and styled error message
- **Home**: root endpoint (`/`) is used as OAuth callback landing page

---

## Run with Docker

### Prerequisites
- Docker
- Docker Compose

### Quick Start
```bash
cp .env.example .env
# Update required vars:
# - AGENT_NAME
# - AGENT_SEED_PHRASE
# - ILABS_AGENTVERSE_API_KEY
# - STAGING_ILABS_AGENTVERSE_API_KEY (optional, preferred for staging)
# - OPENAI_API_KEY
# - KROGER_REDIRECT_URI=http://YOUR_VM_IP:8001/callback

docker compose up -d
docker compose logs -f
```

### Exposed Ports
- `8009`: Agent mailbox (uAgents)
- `8001`: OAuth callback endpoint

### OAuth on a VM
Set `KROGER_REDIRECT_URI` to a publicly reachable callback URL (example: `http://your-vm-ip:8001/callback`) and register the same URL in your Kroger Developer app.

---

## Environment Variables

| Variable | Purpose |
|----------|---------|
| `AGENT_NAME` | Display name for the uAgent |
| `AGENT_SEED_PHRASE` | Agent identity seed (required for Agentverse) |
| `ILABS_AGENTVERSE_API_KEY` | Agentverse API key (production fallback) |
| `STAGING_ILABS_AGENTVERSE_API_KEY` | Agentverse API key used first for staging registration |
| `OPENAI_API_KEY` | OpenAI API key for intent and recipe extraction |
| `KROGER_CLIENT_ID` | Kroger OAuth app client ID |
| `KROGER_CLIENT_SECRET` | Kroger OAuth app client secret |
| `KROGER_REDIRECT_URI` | OAuth callback URL (must match Kroger app config) |
| `KROGER_OAUTH2_BASE_URL` | Kroger OAuth base URL |
| `KROGER_API_BASE_URL` | Kroger API base URL |
| `KROGER_SCHEDULING_URL` | Kroger scheduling page URL |
| `KROGER_SCOPES` | OAuth scopes for user auth flow |
| `KROGER_SCOPES_SERVICE` | OAuth scope for service-to-service token |
| `CHAT_APP_BASE_URL` | Base URL used to build chat session links |

---

## Usage Tips

- Use **Product ID** shown in product cards when adding to cart
- Use **Location ID** shown in store cards when selecting fulfillment store
- Confirm recipe queues with **Confirm Add All** before cart operations
- Ask **What is my last order?** for quick order status lookup

---

## Support

- Kroger Developer Portal: [https://developer.kroger.com](https://developer.kroger.com)
