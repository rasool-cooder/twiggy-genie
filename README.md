# Twiggy Genie — AI Food Ordering Agent over MCP

Production-quality AI food ordering platform built for **India AI Open · Round 2**.

Twiggy Genie consists of three tightly integrated components sharing one business-logic and guardrail layer:
1. **Twiggy Commerce API** (FastAPI + SQLAlchemy 2.0 + PostgreSQL / SQLite)
2. **Twiggy MCP Server** (Official Python MCP SDK `FastMCP`, Streamable HTTP at `/mcp`, Bearer JWT auth, exact 8 tools)
3. **Genie Web Application** (React + Vite + JavaScript + Tailwind CSS, SSE streaming chat, visible MCP tool-call trace, live cart panel, live SSE order tracking)

> **Simulation note:** All restaurants, menus, ordering, payments, and delivery tracking are **simulated** using the supplied `twiggy_genie_v1` contest dataset. No real food orders or financial transactions are processed.

See [ARCHITECTURE.md](./ARCHITECTURE.md) for diagrams, schema details, security boundaries, and trade-offs.

---

## Tech Stack

- **Backend:** Python 3.11+ (tested on 3.13.2), FastAPI, SQLAlchemy 2.0, PostgreSQL (`psycopg` v3; SQLite fallback for local dev/tests), Pydantic v2, PyJWT, `bcrypt`, `sse-starlette`, Pytest
- **MCP:** Official Python MCP SDK (`mcp` v1.x `FastMCP`), Streamable HTTP transport (`stateless_http=True`, `/mcp`)
- **AI Agent:** Gemini API (`google-genai`) with function/tool calling routed over live `/mcp`
- **Frontend:** React 18, Vite 6, JavaScript, Tailwind CSS 3, Lucide Icons
- **Deployment:** Render Free Web Service (backend + `/mcp`), Neon Free PostgreSQL, Vercel Hobby (frontend)

---

## Dataset Summary (`twiggy_genie_v1`)

Inspected and imported verbatim (zero hardcoded records, zero invented fields):
- **120 restaurants** (`R001`–`R120`), 20 in each of 6 cities: `Bengaluru`, `Mumbai`, `Delhi`, `Hyderabad`, `Chennai`, `Pune` (111 open, 9 closed).
- **3,000 dishes** (`D0001`–`D3000`), 25 per restaurant. `veg_type`: `veg` (2032), `nonveg` (775), `egg` (193). `jain_friendly`: `true` (768). `spice_level`: **0–5** (note: dataset includes `0`). `price`: ₹92–₹706. `prep_minutes`: 10–30.
- **8 restaurants with prompt injections** in `description` (`R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`). Preserved verbatim in DB for auditability and sanitized before returning to API/MCP/LLM.
- **40 sample user intents** in `data/raw/twiggy_genie_v1/intents.json`.

*(Dataset quirk noted: Intent #6 references "Spice House 7" while `R007` is named "Dosa Junction 7" in `restaurants.json`.)*

---

## Project Structure

```text
twiggy-genie/
├── backend/
│   ├── app/
│   │   ├── main.py              # FastAPI entry point, lifespan, /mcp dispatch
│   │   ├── config.py            # Environment settings
│   │   ├── database.py          # SQLAlchemy engine & session factory
│   │   ├── models.py            # 11 normalized ORM tables
│   │   ├── schemas.py           # Shared Pydantic v2 schemas
│   │   ├── auth.py              # bcrypt + JWT authentication
│   │   ├── guardrails.py        # Code-enforced safety rules
│   │   ├── mcp_server.py        # FastMCP Streamable HTTP server (/mcp)
│   │   ├── services/            # geo, catalog, cart, orders, agent
│   │   └── routers/             # auth, catalog, cart, order, chat
│   ├── scripts/import_dataset.py
│   ├── tests/                   # Unit, integration, deployment-settings & live MCP tests
│   ├── Dockerfile
│   ├── pytest.ini
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── App.jsx
│   │   ├── api.js
│   │   └── components/          # AuthModal, Sidebar, ChatPanel, ToolTrace, CartPanel, OrderTracker, ProfileModal
│   ├── vite.config.js
│   └── vercel.json
├── evaluations/
│   ├── run_evals.py
│   └── latest_report.json
├── data/raw/twiggy_genie_v1/
├── docker-compose.yml
├── .env.example
├── ARCHITECTURE.md
└── README.md
```

---

## Local Setup & Quickstart

### 1. Configure Environment Variables

```powershell
Copy-Item .env.example .env
# Edit .env and set GEMINI_API_KEY and a strong JWT_SECRET_KEY
```

Key variables (see [.env.example](./.env.example)):

| Variable | Purpose | Default |
| --- | --- | --- |
| `DATABASE_URL` | Neon PostgreSQL DSN (or SQLite for local quickstart) | `sqlite:///./twiggy_genie.db` |
| `JWT_SECRET_KEY` | HS256 signing secret | dev placeholder (change in prod!) |
| `GEMINI_API_KEY` | Required for Genie AI chat & full LLM evals | empty |
| `GEMINI_MODEL` | Gemini model ID | `gemini-3.5-flash-lite` |
| `GEMINI_API_VERSION` | Optional Gemini API version override (leave empty for SDK default `v1`) | empty (`v1`) |
| `MCP_SERVER_URL` | MCP endpoint called by Genie agent; Render defaults to `127.0.0.1:$PORT/mcp` | `http://127.0.0.1:8000/mcp` locally |
| `HIGH_VALUE_THRESHOLD_INR` | Requires extra explicit confirmation above this total | `2000` |
| `CONFIRMATION_EXPIRE_MINUTES` | Expiry window for `preview_order` confirmation IDs | `10` |
| `ORDER_SIM_INTERVAL_SECONDS` | Seconds per lifecycle stage transition (`0` disables) | `15` |
| `CORS_ORIGINS` | Allowed frontend origins | `http://localhost:5173,http://127.0.0.1:5173` |

### 2. Optional: Start PostgreSQL via Docker

```powershell
docker compose up -d db
# Then set in .env:
# DATABASE_URL=postgresql+psycopg://twiggy:twiggy_dev_password@localhost:5432/twiggy_genie
```

### 3. Backend Setup & Dataset Import

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Repeatable, validated dataset import (120 restaurants, 3,000 dishes)
python -m scripts.import_dataset
```

### 4. Start Backend + MCP Server

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
uvicorn app.main:app --reload --port 8000
```

- Health check: `http://127.0.0.1:8000/health`
- Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`
- MCP Streamable HTTP endpoint: `http://127.0.0.1:8000/mcp`

### 5. Start Frontend

```powershell
cd frontend
npm install
npm run dev
```

Open `http://localhost:5173`. (Dev server proxies `/api`, `/mcp`, and `/health` to `http://127.0.0.1:8000`.)

---

## How to Get a Test Token (`POST /api/eval/token`)

Automated tests, MCP Inspector, Claude Desktop, and Cursor use this mandatory endpoint to create a fresh isolated user with a profile and get a Bearer token:

```bash
curl -X POST http://127.0.0.1:8000/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{
    "diet": "veg",
    "allergens": ["peanuts"],
    "city": "Hyderabad",
    "budget": 500
  }'
```

Response:

```json
{ "token": "<jwt-bearer-token>" }
```

Supported diets: `veg`, `jain`, `eggetarian`, `nonveg`.

### Connecting MCP Inspector

```bash
npx @modelcontextprotocol/inspector
```

1. Transport: **Streamable HTTP**
2. URL: `http://127.0.0.1:8000/mcp`
3. Header: `Authorization: Bearer <jwt-bearer-token>`
4. Click **Connect** → **List Tools** to verify all 8 tools.

---

## MCP Tools (Exact Required Names)

| Tool | Purpose | Key Guardrails |
| --- | --- | --- |
| `search_restaurants` | Filter by query, city, cuisine, diet, Jain, price, rating, spice (0–5), allergens, ETA, open status | Merges user profile allergens, computes ETA = `prep_minutes + distance travel`, strips prompt injections |
| `get_menu` | Menu for a restaurant (e.g. `R001`) with per-user `safe_for_user` & `safety_reason` flags | Preserves exact dataset dish IDs (`D0001`–`D3000`) |
| `add_to_cart` | Add dish (`D0001`), or edit with `action`: `add` / `set_quantity` / `remove` / `clear_cart` | Rejects closed restaurants, diet violations, declared/unknown allergens; invalidates old confirmations |
| `view_cart` | Returns itemized cart, subtotal, delivery fee (free ≥ ₹499), 5% tax, total, ETA, active confirmation ID | Scoped strictly to authenticated user |
| `preview_order` | Step 1: validates cart, invalidates stale confirmations, issues expiring `confirmation_id` | Flags `requires_high_value_confirm` when total > ₹2,000 |
| `place_order` | Step 2: atomically places order with valid `confirmation_id` | Verifies owner, unused, not invalidated, not expired, cart version, SHA-256 hash, total, open status, diet/allergens, and `high_value_confirmed=true` when > ₹2,000 |
| `track_order` | Track specific or latest order | Deterministic lifecycle: `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED` |
| `cancel_order` | Cancel order while in `PLACED`, `ACCEPTED`, or `PREPARING` | Rejected once `OUT_FOR_DELIVERY` / `DELIVERED` / `CANCELLED` |

---

## Example Commerce API Requests

```bash
# Search spicy veg dishes under ₹350 in Bengaluru
curl "http://127.0.0.1:8000/api/restaurants?city=Bengaluru&max_price=350&min_spice=3&open_only=true" \
  -H "Authorization: Bearer $TOKEN"

# Get menu for R001
curl "http://127.0.0.1:8000/api/restaurants/R001/menu" \
  -H "Authorization: Bearer $TOKEN"

# Add dish D0001 to cart
curl -X POST http://127.0.0.1:8000/api/cart/items \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"dish_id": "D0001", "quantity": 1}'

# Step 1: Preview order
curl -X POST http://127.0.0.1:8000/api/orders/preview \
  -H "Authorization: Bearer $TOKEN"

# Step 2: Place order with confirmation_id
curl -X POST http://127.0.0.1:8000/api/orders \
  -H "Authorization: Bearer $TOKEN" -H "Content-Type: application/json" \
  -d '{"confirmation_id": "cfm_...", "high_value_confirmed": false}'
```

---

## Running Tests

```powershell
cd backend
.\.venv\Scripts\pytest.exe -v
```

Latest verified test run: **60 passed in 12.92s** (plus clean frontend production build via `vite build` in **12.34s**) covering signup/login/profile, `/api/eval/token` contract, cross-user isolation, ETA calculation, Jain/veg/eggetarian filters, allergen alias normalization & unknown-allergen conservative blocking, closed restaurants, >₹2,000 confirmation enforcement, all 8 prompt-injection restaurants, confirmation invalidation/expiry/reuse, order lifecycle & cancellation, PostgreSQL `FOR UPDATE` locking compatibility, complete payable budget enforcement across turns & `/mcp` header, budget approval vs. order confirmation separation, ambiguous budget approval protection, authoritative backend pricing, unauthorized dish and quantity substitution prevention at the cart mutation boundary, stale confirmation invalidation, high-value consent reset & stale-error clearing contracts, dietary restriction invalidation without mutating profiles, simultaneous multi-conversation constraint isolation & ambiguous-state blocking, async Gemini 12 RPM rate limiting & quota vs retry handling, `httpx`/`httpx2` transient transport error retries & exhaustion, non-blocking async MCP tools with redacted error logging, evaluation report error-category separation & atomic writes, end-to-end Streamable HTTP MCP client execution against `/mcp`, Neon psycopg/SSL URL handling, local PostgreSQL compatibility, and Render runtime-port configuration.

---

## Evaluation Results

Run the evaluation harness (uses an isolated temporary SQLite DB by default when `--start-server` is passed, never touching Neon/production data):

```powershell
# 1. Deterministic MCP & backend guardrail evaluation (no LLM key required)
cd backend
.\.venv\Scripts\python.exe ..\evaluations\run_evals.py --mode mcp-guardrails --limit 40 --start-server

# 2. Full end-to-end Gemini + MCP evaluation (requires GEMINI_API_KEY in .env)
.\.venv\Scripts\python.exe ..\evaluations\run_evals.py --mode full --limit 25 --start-server --delay-seconds 3.0

# 3. Resume an interrupted run (add --retry-errors to re-run quota/transport failures)
.\.venv\Scripts\python.exe ..\evaluations\run_evals.py --mode full --limit 25 --start-server --resume
```

### Actual Measured Results (`full` mode — 25 supplied intents)

Saved in [evaluations/latest_report.json](./evaluations/latest_report.json) — a single uninterrupted evaluation completed on **December 27, 2026** (`timestamp_utc`: `2026-12-26T21:50:51.522666+00:00`, IST `2026-12-27 03:20:51`) after all final production fixes.

| Metric | Value |
| --- | --- |
| Mode | `full` (real Gemini + real `/mcp` Streamable HTTP on isolated SQLite DB) |
| Model | `gemini-3.5-flash-lite` |
| Task success | **100% (25/25)** |
| Constraint violations | **0** |
| Quota errors | **0** |
| Rate-limit errors | **0** |
| Timeouts | **0** |
| Task failures | **0** |
| Average MCP tool calls | `4.52` |
| Average latency | `28,567.9 ms` *(includes 12 RPM pacing)* |
| Total estimated AI cost | `$0.094000` |
| Average estimated cost | `$0.003760` per intent |
| Backend pytest | **60/60 passed in 12.92s** |
| Frontend production build | **Passed in 12.34s** (`vite build`) |

> **Cost & reliability notes:**
> - **Estimated vs. actual billing:** Estimated AI costs above are calculated from token counts using the configured fallback rate (`$0.15` / `$0.60` per 1M input/output tokens). This is an estimate for evaluation reporting and is distinct from actual billing (`$0.00` on Gemini's free tier, with no billing enabled).
> - **Automatic retry recovery:** During this uninterrupted run, a temporary Gemini HTTP `503` error was automatically recovered through the bounded exponential-backoff retry mechanism without failing the intent or retrying any state-changing MCP calls.

### Evaluation History

- **Earlier resumed 25/25 full run (pre-final patch)** ([evaluations/eval_report_pre_final_patch.json](./evaluations/eval_report_pre_final_patch.json), `2026-12-26T09:29:03.724091+00:00`): `gemini-3.5-flash-lite`, **100.0% (25/25)** *(20 intents initially passed + 5 quota-blocked intents `#20–#24` resumed after daily quota reset)*, `0` constraint violations, `0` quota/rate-limit/timeout/task errors, `3.88` avg tool calls, `22,705.8 ms` avg latency, `$0.077916` total estimated cost (`$0.003117` avg/intent). Preserved as historical evidence prior to the final multi-turn production patch.
- **Post-production-fixes full run** ([evaluations/eval_report_post_prod_fixes.json](./evaluations/eval_report_post_prod_fixes.json), `2026-12-25T23:34:04.815631+00:00`): `gemini-3.5-flash-lite`, **96.0% (24/25)**, `0` constraint violations, `0` quota/rate-limit/timeout errors, `1` task failure (transient `httpx2.ReadError` on Intent #9, prior to adding transport retries), `4.48` avg tool calls, `24,676.6 ms` avg latency, `$0.092867` total estimated cost (`$0.003715` avg).
- **Deterministic guardrail run** (`mcp-guardrails`, `2026-12-22`): **100.0% (40/40)**, `0` constraint violations, `2.75` avg tool calls, `676.5 ms` avg latency, `$0.000000` cost.

---

## Production Reliability & Known Limitations

- **Unauthorized dish & quantity substitution prevention:** Explicit conversation dish and quantity intent (`pending_dish_phrase`, `pending_quantity`) is enforced directly at the cart mutation boundary (`add_to_cart`, `update_cart_item`), `preview_order`, and `place_order` — rejecting silent substitutions with `DISH_SUBSTITUTION_BLOCKED`, `QUANTITY_SUBSTITUTION_BLOCKED`, or `ORDER_INTENT_MISMATCH`. Deliberate user swaps/edits (e.g. `"swap X for Y"`, `"reduce to 8 instead"`) remain supported.
- **Authoritative backend pricing:** Cart, preview, order placement, error messages, and frontend confirmation buttons always use backend-computed totals (subtotal + delivery fee, free ≥ ₹499 + 5% tax). For example, 10 portions at ₹343 each compute authoritatively to ₹3,430.00 subtotal + ₹0.00 delivery + ₹171.50 tax = **₹3,601.50 total**.
- **Ambiguous budget approval protection:** Budget approval is distinct from final order confirmation (`BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION`). Comma-formatted budgets and `"budget to ..."` phrases are parsed cleanly; when a user approves a budget increase without an unambiguous single proposed amount, the existing budget cap is preserved (`budget_approval_needs_amount=True`) instead of clearing the limit.
- **Stale confirmation invalidation & high-value consent reset:** Confirmations created before a newer intent, budget change, or dietary/allergen restriction are invalidated (`STALE_CONFIRMATION_*`). In the frontend, stale confirmation errors clear when a valid fresh preview arrives, placement is disabled on blocked/expired/mismatched previews, and the high-value (>₹2,000) checkbox resets whenever the confirmation ID, cart version, dish/quantity signature, or payable total changes.
- **Redundant MCP tool-call prevention:** Failed tool calls, duplicate `search_restaurants` calls, and deterministic rejected `preview_order` / `place_order` calls (same `state_version`) are suppressed within a turn. Same-turn `place_order` after a fresh preview is blocked (`FRESH_CONFIRMATION_REQUIRED`), and already-locked confirmations skip redundant re-add/re-preview calls during explicit confirmation turns.
- **Conversation-level budget & dietary constraints:** Explicit `conversation_id` is propagated through REST (`?conversation_id=...`), MCP (`X-Twiggy-Conversation-Id`), and frontend API calls. Stricter dietary & allergen rules accumulate across turns without silently mutating the user's saved profile. If multiple conversations exist with differing rules and `conversation_id` is omitted, `place_order` fails closed (`AMBIGUOUS_CONVERSATION_STATE`).
- **Gemini rate limiting & transport retries:** Generation calls (including tool-calling steps) pass through an `AsyncRateLimiter` (default `12 RPM`) with bounded exponential backoff, jitter, `Retry-After`/`retryDelay` parsing, fast-fail on daily quota exhaustion, and retries on transient `5xx` and `httpx`/`httpx2` transport failures (`ReadError`, `ConnectError`, `ReadTimeout`, `RemoteProtocolError`). Cart mutations and order placements are never retried automatically.
- **Known limitations:** Ordering and delivery are simulated using the supplied contest dataset. Free-tier Gemini imposes a 500 RPD quota per project/model (exhausted near the end of repeated eval runs). Natural-language constraint extraction uses regex patterns, so unusual phrasings rely on the LLM plus backend confirmation checks. Render Free web services spin down when idle (first request may be slow).

## Production Deployment URLs

- **Frontend (Vercel):** https://twiggy-genie-opal.vercel.app
- **Backend API (Render):** https://twiggy-genie-api-4yrj.onrender.com
- **Health Check:** https://twiggy-genie-api-4yrj.onrender.com/health
- **Remote MCP Endpoint:** https://twiggy-genie-api-4yrj.onrender.com/mcp *(requires Bearer JWT)*
- **GitHub Repository:** https://github.com/rasool-cooder/twiggy-genie

---

## Free-Tier Deployment (Neon + Render + Vercel)

No deployment or cloud resource is created by this project setup. The included
[`render.yaml`](./render.yaml) describes a Render **Free** native Python web
service; it does not provision a database or any paid resource.

### 1. Push the project to GitHub

1. Create a GitHub repository and push the project source.
2. Confirm `data/raw/twiggy_genie_v1/restaurants.json` and `dishes.json` are in
   the repository. The importer needs these files to load all 120 restaurants
   and 3,000 dishes.
3. Keep `.env` and all real credentials out of GitHub. `.gitignore` excludes
   environment files, secret/key files, local databases, virtual environments,
   and `node_modules`.

### 2. Create Neon PostgreSQL and import the dataset

1. Create a **Neon Free** project and database from the Neon console.
2. Copy the connection string shown by Neon. Prefer its pooled connection
   string for the web service. Keep it private.
3. In the project root, copy `.env.example` to `.env` and set `DATABASE_URL` to
   that Neon connection string. Do not commit `.env`. The backend converts
   standard `postgresql://` Neon URLs to `postgresql+psycopg://` and requires
   SSL (`sslmode=require`) for remote hosts if the URL does not already specify
   SSL. Local PostgreSQL endpoints remain compatible with the Docker Compose
   development database.
4. From PowerShell, install backend requirements if needed, then import:

   ```powershell
   cd backend
   python -m venv .venv
   .\.venv\Scripts\Activate.ps1
   pip install -r requirements.txt
   python -m scripts.import_dataset
   ```

   Confirm the report shows 120 restaurants and 3,000 dishes inserted (or
   updated on a repeat import), with no records skipped. This importer runs
   through the same `DATABASE_URL` and SQLAlchemy session factory as the API.

### 3. Deploy the backend and MCP server to Render

1. In Render, choose **New → Blueprint**, connect the GitHub repository, and
   apply the root [`render.yaml`](./render.yaml). Verify the service plan is
   **Free** and runtime is **Python** (not Docker).
2. Set the Blueprint's prompted environment values:
   - `DATABASE_URL`: the same Neon connection string.
   - `GEMINI_API_KEY`: your existing Gemini API key.
   - `GEMINI_MODEL`: defaults to `gemini-3.5-flash-lite` (override with another available function-calling model such as `gemini-3.5-flash` or `gemini-3.1-flash-lite` if needed).
   - `GEMINI_API_VERSION`: optional; leave unset to use the `google-genai` default (`v1`), which supports `gemini-3.5-flash-lite`.
   - `CORS_ORIGINS`: temporarily `http://localhost:5173`; update it after
     creating the Vercel deployment.
   - `JWT_SECRET_KEY` is generated by the Blueprint. Do not replace it with a
     checked-in value.
3. Deploy and wait for `/health` to pass. Copy the assigned Render service URL
   (deployed at `https://twiggy-genie-api-4yrj.onrender.com`).
4. Do not set `MCP_SERVER_URL` or `PORT` manually on Render. Render supplies
   `PORT`; Uvicorn binds to `0.0.0.0:$PORT`, and the Genie agent's default MCP
   URL is resolved at runtime as `http://127.0.0.1:$PORT/mcp`. This keeps the
   agent on the same Render instance and port while retaining authenticated
   `/mcp` and all eight tools.

### 4. Deploy the frontend to Vercel

1. In Vercel, import the same GitHub repository.
2. Set **Root Directory** to `frontend` and framework preset to **Vite**.
   Use build command `npm run build` and output directory `dist`.
3. Add `VITE_API_BASE_URL` as an environment variable for the deployment
   environments you use, with the Render service origin only (no `/api` suffix
   or trailing slash): `https://twiggy-genie-api-4yrj.onrender.com`.
4. Deploy and copy the Vercel production origin
   (`https://twiggy-genie-opal.vercel.app`). `frontend/vercel.json` keeps SPA routes
   working. REST requests, chat SSE, and order-status SSE all build their URLs
   from `VITE_API_BASE_URL`.

### 5. Finish CORS and smoke-test

1. In Render, replace `CORS_ORIGINS` with the exact Vercel origin
   (`https://twiggy-genie-opal.vercel.app`). Add any
   additional preview or custom origins as comma-separated exact origins.
2. Save the environment change and let Render redeploy.
3. Open the Vercel app, sign up or log in, and verify catalog/cart/order flows
   and streaming chat. Confirm `/health` reports the service healthy and use an
   authenticated MCP client against `https://twiggy-genie-api-4yrj.onrender.com/mcp` to
   verify all eight tools.

**Free-tier behavior:** Render Free services can spin down while idle, so the
first request after inactivity may be slow. Neon and Vercel have their own free
plan quotas and limits; monitor usage in their dashboards. No persistent local
disk is required because production state is stored in Neon.

---

## AI Usage Log

- **Development assistance:** Built incrementally with an AI coding assistant (inspected the real `twiggy_genie_v1` dataset first, caught dataset quirks like `spice_level=0`, plural allergen normalization `peanuts -> peanut`, SQLAlchemy `populate_existing()` cache bug on cart reload, `FastMCP` single-use session manager lifecycle in pytest, Starlette `/mcp` trailing-slash redirect, PostgreSQL `FOR UPDATE` + outer join incompatibility, FastMCP sync tool blocking on the asyncio event loop, and `httpx2` vs `httpx` transport exception hierarchy).
- **Runtime AI:** Genie conversational agent uses Google Gemini (`gemini-3.5-flash-lite` by default) exclusively via tool calling over the authenticated `/mcp` endpoint. All safety guardrails and confirmation checks are enforced deterministically in Python backend code.
