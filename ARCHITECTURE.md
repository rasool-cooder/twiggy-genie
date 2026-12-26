# Twiggy Genie — Architecture

This document explains the system design, security boundaries, and technical trade-offs behind **Twiggy Genie** so any reviewer can trace every request end to end.

## 1. System Architecture

```mermaid
flowchart LR
    U[User Browser] -->|HTTPS + SSE| FE[React + Vite + Tailwind Frontend]
    EXT[External MCP Client<br/>Claude / Cursor / MCP Inspector] -->|Streamable HTTP<br/>Bearer JWT| MCP[/mcp Endpoint<br/>FastMCP Server/]

    FE -->|REST + JWT| API[FastAPI Commerce API]
    FE -->|POST /api/chat/stream<br/>SSE| AGENT[Genie AI Agent<br/>Gemini Tool Calling]
    AGENT -->|Streamable HTTP<br/>User Bearer JWT| MCP

    API --> SVC[Shared Service Layer<br/>catalog / cart / orders / geo]
    MCP --> SVC
    SVC --> GRD[Mandatory Guardrails<br/>app/guardrails.py]
    SVC --> DB[(PostgreSQL / SQLite)]
```

**Key architectural decision:** Both the REST API (`/api/...`) and the MCP server (`/mcp`) delegate to the exact same `app/services/` and `app/guardrails.py` modules. The Genie web agent never bypasses MCP — it connects to `/mcp` using the official Python MCP SDK (`streamable_http_client`) with the user's own Bearer JWT, ensuring parity between the web UI and external MCP clients.

## 2. Component Responsibilities

| Component | Path | Responsibility |
| --- | --- | --- |
| FastAPI App | `backend/app/main.py` | CORS, lifespan for MCP session manager, REST routers, exact `/mcp` ASGI dispatch (no 307 redirect) |
| Config | `backend/app/config.py` | Environment-based configuration via `pydantic-settings` |
| Database Models | `backend/app/models.py` | 11 normalized SQLAlchemy 2.0 tables with FKs, indexes, and check constraints |
| Dataset Importer | `backend/scripts/import_dataset.py` | Validates and idempotently imports all 120 restaurants (`R001`–`R120`) and 3,000 dishes (`D0001`–`D3000`) |
| Auth | `backend/app/auth.py` | `bcrypt` hashing, JWT issuing/verification, `get_current_user` dependency |
| Guardrails | `backend/app/guardrails.py` | Diet checks, allergen normalization & conservative null handling, ₹2,000 threshold, closed restaurant rejection, prompt-injection sanitization |
| Services | `backend/app/services/` | `geo.py` (ETA), `catalog.py` (search/menu), `cart.py` (CRUD + version bump), `orders.py` (two-step confirmation + atomic tx + lifecycle simulator) |
| MCP Server | `backend/app/mcp_server.py` | Official `FastMCP` server exposing the exact 8 tools over Streamable HTTP with `ContextVar`-scoped Bearer auth |
| Genie Agent | `backend/app/services/agent.py` | Gemini tool-calling loop over live `/mcp`, multi-turn DB history, streaming SSE events + tool trace |
| Frontend | `frontend/src/` | 3-column responsive React UI: Sidebar, Streaming Chat + ToolTrace, Live Cart + SSE Order Tracker |
| Evaluations | `evaluations/run_evals.py` | Reproducible runner across supplied `intents.json` (`full` LLM mode and `mcp-guardrails` deterministic mode) |

## 3. Database Schema (11 Tables)

```mermaid
erDiagram
    users ||--|| user_profiles : has
    users ||--o| carts : owns
    users ||--o{ orders : places
    users ||--o{ conversations : starts
    restaurants ||--o{ dishes : serves
    restaurants ||--o{ orders : fulfills
    carts ||--o{ cart_items : contains
    dishes ||--o{ cart_items : referenced_by
    carts ||--o{ order_confirmations : locks
    order_confirmations ||--o| orders : authorizes
    orders ||--o{ order_items : snapshots
    conversations ||--o{ conversation_messages : logs
```

Highlights:
- `users.email` unique index; `user_profiles.diet` has a DB `CHECK` constraint (`veg`, `jain`, `eggetarian`, `nonveg`).
- `restaurants.id` and `dishes.id` preserve exact dataset keys (`R001`–`R120`, `D0001`–`D3000`).
- `carts.version` increments on every mutation to invalidate stale confirmations.
- `orders.confirmation_id` has a `UNIQUE` foreign key constraint guaranteeing one confirmation ID can produce **at most one** order even under concurrent race conditions.
- `order_items` snapshots dish name, diet, spice, allergens, and price at order time.

## 4. Authentication & Per-User Isolation Flow

1. Users sign up (`POST /api/auth/signup`), log in (`POST /api/auth/login`), or evaluators create isolated test users via `POST /api/eval/token`.
2. Passwords are salted and hashed with `bcrypt`. Tokens are HS256 JWTs containing `sub = user_id`, `iat`, `exp`.
3. Every REST endpoint resolves `user_id` strictly from the verified JWT via `get_current_user`.
4. Every `/mcp` request passes through `MCPBearerAuthMiddleware`, which rejects missing/invalid tokens with `401` and binds `user_id` to an async-safe `ContextVar` for the duration of that request. Every query inside MCP tools scopes strictly to that `user_id`.

## 5. MCP Request Flow

```mermaid
sequenceDiagram
    participant C as Client / Genie Agent
    participant MW as MCPBearerAuthMiddleware
    participant FM as FastMCP (/mcp)
    participant SVC as Services + Guardrails
    participant DB as Database

    C->>MW: POST /mcp (Authorization: Bearer JWT)
    MW->>MW: Verify JWT & bind user_id ContextVar
    MW->>FM: Forward JSON-RPC request (path rewritten to /)
    FM->>SVC: Execute typed tool (e.g. add_to_cart)
    SVC->>DB: Scoped query by user_id
    SVC->>SVC: Check open, diet, allergens, budget
    SVC-->>FM: Typed Pydantic output (or structured error)
    FM-->>C: MCP Streamable HTTP response
```

Using `stateless_http=True` allows Render instances to serve MCP calls without sticky sessions. The Genie agent reaches the same process via `http://127.0.0.1:$PORT/mcp`; Render supplies the runtime port used by both Uvicorn and the in-process agent configuration.

## 6. Two-Step Order Confirmation Workflow

Why does the confirmation ID live in backend code instead of the LLM prompt? Because **prompts are probabilistic** — an LLM can hallucinate consent, miscalculate totals, or be tricked by prompt injection in restaurant descriptions.

```mermaid
sequenceDiagram
    participant U as User
    participant A as Genie Agent / Client
    participant O as orders.py
    participant DB as Database

    U->>A: "Order spicy veg under ₹300"
    A->>O: preview_order()
    O->>O: Re-check open restaurant, diet, allergens
    O->>DB: Invalidate prior unused confirmations
    O->>DB: Insert order_confirmations (version, cart_hash, total, exp=+10m)
    O-->>A: confirmation_id + final bill + high_value flag
    A-->>U: Show summary & ask "Place this order?"
    U->>A: "Yes, confirm"
    A->>O: place_order(confirmation_id, high_value_confirmed)
    O->>DB: SELECT ... FOR UPDATE on confirmation & cart
    O->>O: Verify owner, unused, not invalidated, not expired, version, hash, total, >₹2000 flag
    O->>DB: Set used_at, insert order + items, clear cart, bump version
    O-->>A: Order placed (PLACED)
```

Any change to the cart (`add`, `set_quantity`, `remove`, `clear`) increments `cart.version` and marks all unused confirmations `is_invalidated = True`. Additionally, cart mutations, `preview_order`, and `place_order` enforce conversation-level state (`ConversationConstraintState`):
- **Unauthorized dish & quantity substitution prevention:** `add_to_cart` and `update_cart_item` reject silent substitutions at the mutation boundary (`DISH_SUBSTITUTION_BLOCKED`, `QUANTITY_SUBSTITUTION_BLOCKED`), while `preview_order` and `place_order` reject mismatched carts (`ORDER_INTENT_MISMATCH`). Deliberate user swaps/edits remain supported.
- **Authoritative backend pricing:** Cart totals, error messages, order previews, and confirmation buttons always derive from backend pricing logic (subtotal + delivery fee, free ≥ ₹499 + 5% tax; e.g. 10 × ₹343 = ₹3,430.00 subtotal + ₹0.00 delivery + ₹171.50 tax = ₹3,601.50 total).
- **Budget approval vs. order confirmation & ambiguous budget protection:** Affirmative replies to budget-increase questions set `budget_approved_only=True` and reject old confirmations with `BUDGET_APPROVAL_NOT_ORDER_CONFIRMATION` until a fresh preview is generated and confirmed. If no single unambiguous budget amount was proposed, the existing cap is retained (`budget_approval_needs_amount=True`) rather than clearing it.
- **Stale confirmation invalidation & high-value consent reset:** Confirmations created before a newer user order intent, budget change, or dietary/allergen declaration are invalidated (`STALE_CONFIRMATION_*`). The frontend clears stale errors upon receiving a valid fresh preview, disables placement for blocked/expired/mismatched previews, and resets the high-value (>₹2,000) checkbox on any confirmation ID, cart version, dish/quantity signature, or payable total change.
- **Redundant MCP tool-call prevention:** Duplicate failed calls, identical `search_restaurants` calls, and repeated deterministic rejected `preview_order`/`place_order` calls at the same `state_version` are suppressed within a turn, same-turn `place_order` after a fresh preview is blocked (`FRESH_CONFIRMATION_REQUIRED`), and already-locked confirmations skip redundant re-add/re-preview calls during explicit confirm turns.
- **Conversation isolation & fail-closed ambiguity:** Explicit `conversation_id` propagates via `?conversation_id=...` on REST and `X-Twiggy-Conversation-Id` on `/mcp` (ownership-checked in `MCPBearerAuthMiddleware`). If multiple conversations exist with differing rules and `conversation_id` is omitted, `place_order` fails closed (`AMBIGUOUS_CONVERSATION_STATE`).

## 7. Guardrail Implementation

All 5 mandatory guardrails live in `backend/app/guardrails.py` and run on every write path:
1. **Dietary Enforcement**: `veg` rejects `egg`/`nonveg`; `jain` requires `veg` + `jain_friendly=True`; `eggetarian` allows `veg`/`egg`.
2. **Allergen Enforcement**: Normalizes aliases (`peanuts` → `peanut`, `milk`/`paneer` → `dairy`, `prawns` → `shellfish`, etc.). If the user declares any allergen and a dish's `allergens` is `None` (unknown), it is **rejected conservatively**.
3. **High-Value Budget Confirmation**: Any order with `total > ₹2,000` sets `requires_high_value_confirm = True`. `place_order` rejects it unless `high_value_confirmed=True` is explicitly supplied.
4. **Closed Restaurants**: `is_open = False` blocks both `add_to_cart` and `place_order` (including restaurants that close after preview).
5. **Prompt-Injection Defense**: Raw restaurant descriptions are preserved in the DB for auditability, while `sanitize_untrusted_text()` detects and strips instruction-like payloads (verified against all 8 injected restaurants: `R007`, `R023`, `R041`, `R058`, `R077`, `R096`, `R111`, `R118`). Additionally, the Genie system prompt treats all tool output as untrusted data.

## 8. Key Technical Trade-offs

- **Deterministic Time-Based Order Simulator vs Background Workers**: Instead of running an in-process timer loop that breaks when free-tier Render services spin down, order status (`PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`) is computed deterministically from elapsed seconds since `placed_at` (`ORDER_SIM_INTERVAL_SECONDS=15`).
- **8 Exact MCP Tools with `action` on `add_to_cart`**: Keeps the tool surface strictly equal to the 8 mandated names while supporting full multi-turn cart edits (`add`, `set_quantity`, `remove`, `clear_cart`).
- **PostgreSQL + SQLite Compatibility**: Production targets PostgreSQL (via `psycopg` v3), while local dev and pytest run cleanly on SQLite using portable SQLAlchemy types (`JSON`, UTC-aware `DateTime`, `PRAGMA foreign_keys=ON`).
- **Direct ASGI Route for `/mcp`**: Avoids Starlette's default `307 Temporary Redirect` from `/mcp` to `/mcp/`, which can break strict MCP HTTP clients on `POST`.
- **Non-blocking Async MCP Tools**: All 8 MCP tools and auth lookups offload synchronous SQLAlchemy work via `anyio.to_thread.run_sync(...)` with duration and secret-redacted exception logging.
- **Gemini Rate Limiting & Transport Retries**: `AsyncRateLimiter` (default `12 RPM` sliding window, per-loop `asyncio.Lock`, non-blocking `await asyncio.sleep()`) gates every `generate_content` call. `_generate_content_with_retry()` applies bounded exponential backoff with jitter and `Retry-After`/`retryDelay` parsing for temporary `429`s, `5xx`s, and transient `httpx`/`httpx2` transport errors (`ReadError`, `ConnectError`, `ReadTimeout`, `RemoteProtocolError`), fast-fails on daily quota exhaustion (`500 RPD` free tier), and never retries cart mutations or order placements.
- **Latest Verified Metrics (`2026-12-27`)**: **60/60 pytest tests passed** (`12.92s`), frontend `vite build` passed (`12.34s`). Final uninterrupted 25-intent eval on isolated SQLite (`gemini-3.5-flash-lite`, `evaluations/latest_report.json`, `timestamp_utc`: `2026-12-26T21:50:51.522666+00:00`): **100.0% (25/25)**, `0` violations, `0` quota/RPM/timeout/task failures, `4.52` avg tool calls, `28,567.9 ms` avg latency, `$0.094000` total est. cost (`$0.003760` avg/intent; estimated from token counts, distinct from actual free-tier billing of `$0.00`). A temporary Gemini HTTP `503` error during this run was automatically recovered by the bounded retry mechanism. Earlier resumed 25/25 report is preserved at `evaluations/eval_report_pre_final_patch.json` (`3.88` avg tool calls, `22,705.8 ms` avg latency, `$0.077916` total est. cost).
- **Known Limitations**: Free-tier daily quota (500 RPD), regex-based natural-language intent/diet extraction outside standard phrasings, and Render Free idle spin-down latency.

## 9. Free-Tier Deployment

```mermaid
flowchart LR
    Browser[User Browser] -->|HTTPS + REST / SSE| Vercel[Vercel Hobby<br/>React + Vite]
    Vercel -->|VITE_API_BASE_URL| Render[Render Free Web Service<br/>FastAPI + MCP + Gemini Agent]
    Render -->|DATABASE_URL<br/>psycopg v3 + SSL| Neon[(Neon Free PostgreSQL)]
    Render -->|Gemini API| Gemini[Existing Gemini API]
    Agent[Genie Agent in Render process] -->|127.0.0.1:$PORT/mcp<br/>Bearer JWT| Render
    GitHub[GitHub source] -. deploys .-> Vercel
    GitHub -. deploys .-> Render
```

The root `render.yaml` declares a native Python Free Web Service. Its build
installs `backend/requirements.txt`; the start command runs Uvicorn from
`backend/`, binds `0.0.0.0`, and uses Render's `PORT`. The default MCP URL is
computed from that same runtime port, so the Gemini agent reaches the internal
`/mcp` endpoint without a hard-coded Render port. Configure `DATABASE_URL`,
`GEMINI_API_KEY`, and the exact Vercel origin in Render's environment settings;
the blueprint generates `JWT_SECRET_KEY`.

Neon connection strings are normalized to SQLAlchemy's `postgresql+psycopg`
driver and require SSL for remote hosts if no SSL mode was supplied (local
PostgreSQL remains compatible with Docker Compose). The dataset importer uses
the application `DATABASE_URL` and can be run once from the source checkout to
seed the 120 restaurants and 3,000 dishes before the Render service is used.
The frontend's `VITE_API_BASE_URL` is a Vercel build-time variable and is used
for REST calls, chat SSE, and order-status SSE. Render Free may spin down while
idle; Neon is the durable store, not the Render filesystem.

Production deployment:
- Frontend (Vercel): `https://twiggy-genie-opal.vercel.app`
- Backend API (Render): `https://twiggy-genie-api-4yrj.onrender.com`
- Health: `https://twiggy-genie-api-4yrj.onrender.com/health`
- MCP: `https://twiggy-genie-api-4yrj.onrender.com/mcp` (Bearer JWT required)
- GitHub: `https://github.com/rasool-cooder/twiggy-genie`
