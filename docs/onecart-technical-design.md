# OneCart OMS — Technical Design Document

**Repository:** `onecart-oms`  
**Schema Head (Alembic):** `20261220_secure_auth` (`30` PostgreSQL tables, `0` ORM-to-DB diffs)  
**API Surface:** `88` FastAPI OpenAPI operations (`backend/app/main.py`)  
**Primary Service Area:** Coimbatore, Tamil Nadu (default `641002`; Bengaluru retained as a secondary zone)

---

## 1. Overview & Tech Stack

OneCart OMS is a multi-location consolidated delivery Order Management System. A single customer order can combine items from multiple distinct shops (or hotels/errand points), generate one pickup task per shop, dispatch one courier atomically, stream live GPS tracking updates, record purchase bills/receipts, and finalize delivery via server-verified 6-digit OTP handover.

| Layer | Technology | Repository Evidence | Status |
|---|---|---|---|
| **Customer App** | Flutter + Dart (`com.onecart.customer`), `flutter_map`, `flutter_secure_storage`, `http` | `apps/customer-mobile/` | **Implemented** (verified on Chrome/web & unit/widget tests; physical Android unverified) |
| **Courier App** | Flutter + Dart (`com.onecart.courier`), `geolocator`, `image_picker`, `flutter_map`, `flutter_secure_storage` | `apps/courier-mobile/` | **Implemented** (verified on Chrome/web & widget tests; physical Android GPS/camera unverified) |
| **Admin Console** | React + TypeScript + Vite + Leaflet (`HttpOnly` cookie + CSRF + TOTP MFA) | `apps/admin-web/` | **Implemented** (`tsc -b && vite build` clean; browser QA passed) |
| **Backend API** | Python 3.11, FastAPI, Pydantic v2, Uvicorn | `backend/app/main.py`, `backend/app/routers/` | **Implemented** (`46/46` pytest passing; live `/health` HTTP `200`) |
| **Database & Migrations** | PostgreSQL 15+ (WSL2 local), SQLAlchemy 2.0, Alembic | `backend/app/models.py`, `backend/alembic/versions/` | **Implemented** (`20261220_secure_auth` head verified live) |
| **Dispatch Worker** | Durable PostgreSQL queue poller (`FOR UPDATE SKIP LOCKED`) | `backend/app/worker.py`, `backend/app/services/dispatch.py` | **Implemented** (live daemon running; poll `2.0s`, offer TTL `45s`) |
| **Auth & Security** | `argon2-cffi` (Argon2id), `PyJWT` (15m HS256), `pyotp` (TOTP MFA), `cryptography` (Fernet), `phonenumbers` (E.164) | `backend/app/security.py`, `backend/app/services/auth_service.py` | **Implemented** (`REQUIRE_ADMIN_MFA=true`, single active session, audit log) |
| **AI Search / Chat / OCR** | OpenAI-compatible HTTP client + local English/Tamil/Tanglish hybrid engine + PyMuPDF/Tesseract OCR | `backend/app/services/ai_search.py`, `backend/app/services/intake.py`, `backend/app/services/documents.py` | **Local hybrid implemented**; external LLM/transcription **configured, unverified** |
| **Payments** | Razorpay sandbox client + HMAC-SHA256 webhook verifier + local test fixtures | `backend/app/services/razorpay_client.py`, `backend/app/routers/payments.py` | **Fixtures verified**; live Razorpay sandbox keys **configured, unverified** |
| **Maps & Discovery** | OpenStreetMap tiles (`flutter_map` / Leaflet) + Google Places API (New) | `apps/admin-web/src/OrderMap.tsx`, `backend/app/services/discovery.py` | **OSM & catalog discovery implemented**; Google Places API **configured, unverified** |
| **SMS / Push / WhatsApp** | Durable in-app inbox + push gateway / FCM direct + HTTP SMS provider | `backend/app/services/notifications.py`, `backend/app/services/auth_service.py` | **In-app inbox implemented**; live SMS/FCM/WhatsApp **unverified** (test sink only) |
| **WebSockets / Redis / Celery / Caddy / NGINX** | Target production scaling tier | *(not present in repo)* | **Planned** (currently REST polling every `3–5s` + PostgreSQL queue worker) |

---

## 2. System Architecture Diagram

```mermaid
flowchart LR
    subgraph Clients["Client Applications"]
        C["Customer App\n(Flutter + Dart)"]
        R["Courier App\n(Flutter + Dart)"]
        A["Admin Console\n(React + TypeScript)"]
    end

    subgraph Core["OneCart OMS Backend & Worker"]
        API["FastAPI API\n(/api/v1)"]
        WK["Dispatch Worker\n(FOR UPDATE SKIP LOCKED)"]
        DB[("PostgreSQL\n30 Tables + Queue\n+ Sessions + Audit")]
    end

    subgraph Ext["External Providers (Optional / Sandbox)"]
        AI["AI LLM / STT\n(OpenAI-compat)"]
        PAY["Razorpay\nSandbox / Webhook"]
        MAP["OSM Tiles /\nGoogle Places"]
        MSG["SMS / FCM Push /\nWhatsApp"]
    end

    C -- "AI request, checkout,\norder status & tracking read" --> API
    C -. "Sandbox checkout" .-> PAY
    R -- "Offer accept/decline,\npickups, OTP, wallet" --> API
    R -- "Live GPS updates\n(monotonic seq)" --> API
    A -- "Order queue, assign courier,\nMFA, audit, tracking read" --> API

    API <--> DB
    WK <--> DB
    WK -. "Dispatches courier offer" .-> API

    API -. "Structured parse\n(local fallback)" .-> AI
    PAY -- "Signed webhook /\nverified payment" --> API
    API -. "Places bias" .-> MAP
    C -. "Map tiles" .-> MAP
    R -. "Map tiles" .-> MAP
    A -. "Map tiles" .-> MAP
    API -. "SMS OTP / Push /\nAlerts" .-> MSG
```

### Plain-English Explanation
- **Three role-specific clients** talk exclusively to one shared FastAPI API over REST (`/api/v1`): the **Customer App** (`apps/customer-mobile`), the **Courier App** (`apps/courier-mobile`), and the **Admin Console** (`apps/admin-web`).
- **PostgreSQL is the single source of truth** for catalog inventory, shopping carts, orders, shop pickups, durable dispatch jobs, courier offers, live GPS history, payments, refunds, wallet ledger entries, active sessions, OTP challenges, and security audit logs.
- **Live tracking data path:** The **Courier App** pushes monotonic GPS updates (`lat`, `lng`, `seq`, `recorded_at`) to `POST /api/v1/courier/orders/{order_id}/location`, which validates the active assignment and updates both `courier_locations` and the latest snapshot columns on `orders`. Both **Customer** (`GET /api/v1/orders/{order_id}`) and **Admin** (`GET /api/v1/admin/orders/{order_id}` / `/overview`) read that exact same snapshot from PostgreSQL, so status, coordinates, and `last_location_at` always match.
- **Durable asynchronous dispatch:** The standalone **Dispatch Worker** (`backend/app/worker.py`) polls `dispatch_jobs` every 2 seconds using `FOR UPDATE SKIP LOCKED`, creates single-courier time-limited `courier_offers` (`45s` TTL), expires unanswered offers with exponential backoff, and never blocks FastAPI request threads.
- **External providers fail gracefully:** When `AI_BASE_URL`/`AI_API_KEY`, `PLACES_API_KEY`, `RAZORPAY_*`, `SMS_PROVIDER_*`, or `FIREBASE_PROJECT_ID` are unset, the application stays functional locally via deterministic hybrid AI search/chat, catalog discovery, sandbox payment fixtures, and durable in-app notifications.

---

## 3. Backend Design Diagram

```mermaid
flowchart TD
    REQ["HTTP Request (/api/v1/*)"] --> AUTH["Auth & Security Middleware\nPyJWT / HttpOnly Cookie + CSRF\nSession Check + Role/MFA Guard"]

    subgraph Routers["FastAPI Routers (backend/app/routers/)"]
        RA["auth.py\nLogin, OTP, MFA, Refresh"]
        RC["catalog.py & cart.py\nAI Chat, Hotels, Zones, Cart"]
        RO["orders.py & payments.py\nQuote, Checkout, Verify, Webhook"]
        RR["courier.py & documents.py\nOffers, GPS, Pickups, OTP, Scans"]
        RAD["admin.py & notifications.py\nOps, Dispatch, Audit, Inbox"]
    end

    subgraph Services["Domain Services (backend/app/services/)"]
        S_AUTH["auth_service.py & auth_limits.py\nArgon2id, 1-Session Lock, TOTP"]
        S_AI["ai_search.py & discovery.py\nEN/TA/Tanglish Parse, Quote Q&A"]
        S_ORD["orders.py & pricing.py\nOwnership Check, Stock Lock, Fees"]
        S_DSP["dispatch.py & tracking.py\nAssignment Check, Monotonic GPS"]
        S_FIN["razorpay_client.py, refunds.py,\nwallet.py, reporting.py"]
        S_NOT["notifications.py & documents.py\nInbox, OCR, Receipt Linking"]
    end

    WK["worker.py\n(2s poll loop)"]
    DB[("PostgreSQL\n(SQLAlchemy ORM + Alembic)")]

    AUTH --> Routers
    RA --> S_AUTH
    RC --> S_AI
    RO --> S_ORD
    RO --> S_FIN
    RR --> S_ORD
    RR --> S_DSP
    RR --> S_NOT
    RAD --> S_DSP
    RAD --> S_FIN
    RAD --> S_AUTH
    RAD --> S_NOT

    S_AI --> S_ORD
    S_ORD --> S_DSP
    S_ORD --> S_FIN
    S_DSP --> S_NOT
    Services <--> DB
    WK <--> S_DSP
```

### Main Request-to-Delivery Pipeline
`Customer chat` → `request interpretation (ai_search.py)` → `catalog & price estimate (pricing.py)` → `checkout (orders.py, expected_total + stock lock)` → `payment verification (razorpay_client.py)` → `dispatch queue (dispatch_jobs)` → `courier acceptance (dispatch.py)` → `shop pickups (orders.py)` → `delivery OTP verification` → **`DELIVERED`** (`wallet.py` + `settlements`).

### Ownership, Permissions & Resilience Mechanisms
| Concern | Exact Implementation | Evidence |
|---|---|---|
| **Order ownership check** | Customer order, cancel, OTP refresh, AI order Q&A, and document endpoints verify `Order.customer_id == customer.id` (`403` otherwise; AI chat returns `ORDER_NOT_FOUND_OR_UNAUTHORIZED`). | `routers/orders.py`, `services/ai_search.py`, `services/documents.py` |
| **Active courier assignment check** | Pickup arrival, purchase, checklist toggle, pickup confirm, GPS location update, OTP verify, and delivery completion verify `Order.courier_id == courier.id` **and** an `ACCEPTED` `courier_offers` row. | `services/orders.py`, `services/tracking.py` |
| **Single active session enforcement** | `create_single_active_session` locks the `users` row (`FOR UPDATE`), revokes any prior `ACTIVE` session (`SUPERSEDED`), deletes linked `push_devices`, and inserts one new `ACTIVE` row backed by partial unique index `uq_auth_sessions_one_active_per_user`. | `services/auth_service.py`, `alembic/versions/20261220_secure_auth.py` |
| **Checkout retries (idempotency)** | Locks customer row (`FOR UPDATE`), matches `(customer_id, idempotency_key)` + canonical SHA-256 `request_fingerprint`. Exact retry returns existing order (`200`); mismatched cart/PIN/coords returns `409`. | `services/orders.py` (`_fingerprint_checkout`) |
| **Price change before checkout** | Optional `expected_total` on `CheckoutRequest` revalidates live DB prices inside checkout; mismatch returns `409` forcing customer re-confirmation. | `schemas.py`, `services/orders.py` |
| **Duplicate payment callbacks / webhooks** | `payment_events.event_id` unique constraint + row lock on `payments`/`orders`. Already-verified payments stay `VERIFIED` and never enqueue duplicate `dispatch_jobs`. | `services/orders.py`, `models.py` |
| **Expired offers & starvation prevention** | `expire_stale_offers` marks timed-out offers `EXPIRED` and requeues with exponential cooldown (`min(60, 10 * attempt_count)`). `run_dispatch_cycle` sorts by `attempt_count ASC` and caps auto-dispatch at `attempt_count < 5`, emitting `ADMIN_ACTION_NEEDED` after 3 expiries. | `services/dispatch.py` |
| **Reconnection & stale GPS rejection** | Clients poll every `3–5s` and reload full authoritative state from PostgreSQL on reconnect. `record_courier_location` rejects out-of-order `seq <= order.last_location_seq` or older `recorded_at` (`409`). | `services/tracking.py`, `apps/customer-mobile`, `apps/courier-mobile`, `apps/admin-web` |

### Concise Core API Table (Verified Against Live OpenAPI)
| Method | Route | Allowed Role(s) | Purpose |
|---|---|---|---|
| `GET` | `/health` | Public | Liveness check (`{"status": "ok"}`) |
| `POST` | `/api/v1/auth/login` | Public (rate-limited) | Argon2id password login, single-session creation, Admin cookie/CSRF + MFA gate |
| `POST` | `/api/v1/auth/otp/request` | Public (rate-limited) | Generic anti-enumeration SMS OTP dispatch (purpose-scoped) |
| `POST` | `/api/v1/auth/customer/otp/verify` | Public (rate-limited) | Verify SMS OTP and sign up/in as `customer` (ignores client role) |
| `POST` | `/api/v1/auth/customer/phone/{request,verify}` | `customer` | Verify ownership of new E.164 number before updating account |
| `POST` | `/api/v1/auth/courier/enroll/{request,verify}` | Provisioned courier | Verify phone ownership and activate provisioned courier account |
| `POST` | `/api/v1/auth/admin/mfa/{enroll,confirm,verify,recover}` | `admin` / Recovery | Mandatory TOTP MFA setup, verification, and single-use recovery reset |
| `POST` | `/api/v1/auth/refresh` / `/logout` | Authenticated / Refresh | Rotate opaque refresh token; revoke active session & push device |
| `GET` | `/api/v1/auth/me` | Authenticated | Return current user profile (allows MFA-pending sessions) |
| `POST` | `/api/v1/catalog/ai-chat` | `customer` | Unified chat: shopping bundle + grouped quote + alternatives + own-order/fee Q&A |
| `POST` | `/api/v1/catalog/ai-search` | `customer`, `admin` | Natural-language multi-store search & checkout-ready bundle |
| `GET`/`POST` | `/api/v1/catalog/ai-hotels` | `customer`, `admin` | Nearest customer-friendly hotel/restaurant discovery (EN/TA/Tanglish) |
| `GET` | `/api/v1/catalog/{shops,products,zones,places}` | `customer`, `admin` | Catalog, service zones, and OSM/Google Places discovery |
| `POST` | `/api/v1/catalog/intake` | `customer` | PDF/OCR/voice intake returning editable request text |
| `GET`/`PUT`/`DELETE` | `/api/v1/cart`, `/cart/items`, `/cart/basket` | `customer` | Persistent server-side customer cart |
| `POST` | `/api/v1/orders/quote` | `customer` | Server-authoritative itemized pricing breakdown |
| `POST` | `/api/v1/orders/checkout` | `customer` | Idempotent checkout (`Idempotency-Key`, optional `expected_total`), stock reserve |
| `GET`/`POST` | `/api/v1/orders`, `/orders/{id}`, `/orders/{id}/cancel`, `/orders/{id}/otp/refresh` | `customer` (owner) | Track owned orders, cancel pre-delivery, renew expired delivery OTP |
| `POST` | `/api/v1/payments/razorpay/{verify,webhook,test-fixture/sign}` | `customer` / Signed webhook | Verify payment, handle replay-safe webhook, enqueue dispatch |
| `GET`/`POST` | `/api/v1/courier/workspace`, `/availability`, `/wallet` | `courier` | Pending offer, active assignment, online toggle, own ledger |
| `POST` | `/api/v1/courier/offers/{offer_id}/{accept,decline}` | `courier` | Atomic offer accept/decline |
| `POST` | `/api/v1/courier/orders/{id}/location` | `courier` (assigned) | Monotonic live GPS tracking ping |
| `POST` | `/api/v1/courier/orders/{id}/pickups/{pid}/{arrive,purchase,confirm}` | `courier` (assigned) | Shop arrival, bill/receipt record, pickup confirmation |
| `POST` | `/api/v1/courier/orders/{id}/pickups/{pid}/items/{iid}/check` | `courier` (assigned) | Toggle pickup checklist item |
| `POST` | `/api/v1/courier/orders/{id}/otp/verify`, `/deliver` | `courier` (assigned) | Server-verified delivery OTP & delivery completion |
| `POST`/`GET` | `/api/v1/documents/scan`, `/documents/{id}[/download]`, `/orders/{id}/documents` | Role-scoped owner | Receipt/POD/KYC upload, safe summaries, restricted downloads |
| `GET`/`POST`/`PUT`/`DELETE` | `/api/v1/notifications`, `/{id}/read`, `/devices` | Authenticated | Durable inbox & session-linked push registration |
| `GET`/`POST`/`PUT` | `/api/v1/admin/{overview,orders/*,couriers/*,dispatch/run-once,pricing,purchases,refunds,settlements,reports,wallet/*,users/*,audit-logs}` | `admin` (MFA-verified) | Full operations, manual dispatch, pricing, refunds, suspension, audit logs |

### Order Status Transitions
| From Status | To Status | Trigger | Key Side Effects |
|---|---|---|---|
| *(new)* | `PAYMENT_PENDING` | Checkout (`pricing_mode = PREPAID`) | Stock reserved; `pickups` + `payments (PENDING)` created |
| *(new)* | `FINDING_COURIER` | Checkout (`pricing_mode = AFTER_COLLECTION`) | Stock reserved; `dispatch_jobs (QUEUED)` created immediately |
| `PAYMENT_PENDING` | `FINDING_COURIER` | Payment verified (client / webhook / admin reconcile) | `payments.status = VERIFIED`; `dispatch_jobs (QUEUED)` created once |
| `FINDING_COURIER` | `AWAITING_COURIER_ACCEPTANCE` | Worker dispatch or Admin `assign-courier (auto_accept=false)` | `courier_offers (PENDING)` created with TTL |
| `AWAITING_COURIER_ACCEPTANCE` | `FINDING_COURIER` | Offer declined, expired, or admin requeue | Cooldown backoff applied; `ADMIN_ACTION_NEEDED` after 3 expiries |
| `FINDING_COURIER` / `AWAITING_COURIER_ACCEPTANCE` | `COURIER_ACCEPTED` | Courier accepts offer or Admin `assign-courier (auto_accept=true)` | `order.courier_id` set; `dispatch_jobs = COMPLETED`; GPS tracking active |
| `COURIER_ACCEPTED` | `OUT_FOR_DELIVERY` | Last pending `pickup` confirmed (`PICKED_UP`) | Final bill frozen (`AFTER_COLLECTION`); 6-digit `delivery_otps` issued |
| `OUT_FOR_DELIVERY` | `DELIVERED` | Valid OTP verified + all pickups confirmed + payment verified | Reserved stock consumed; courier released; `settlements` & `wallet_entries` credited |
| Pre-delivery states | `CANCELLED` | Customer (pre-pickup/pre-purchase) or Admin cancel | Stock released; open offer/job cancelled; refund initiated if paid |
| `CANCELLED` / `DELIVERED` | `REFUND_PENDING` → `REFUNDED` | Admin refund approval & processing | `refunds` updated; settlement adjusted |

---

## 4. PostgreSQL ER Diagram

*(All `30` tables verified directly against `backend/app/models.py` and live PostgreSQL at Alembic revision `20261220_secure_auth`.)*

```mermaid
erDiagram
    USERS ||--o| CARTS : "owns"
    USERS ||--o{ ORDERS : "places (customer_id)"
    USERS ||--o{ ORDERS : "delivers (courier_id)"
    USERS ||--o{ COURIER_OFFERS : "receives"
    USERS ||--o{ AUTH_SESSIONS : "has sessions"
    USERS ||--o{ OTP_CHALLENGES : "requests"
    USERS ||--o{ MFA_RECOVERY_CODES : "owns"
    USERS ||--o{ AUTH_AUDIT_LOGS : "actor/target"
    USERS ||--o{ PUSH_DEVICES : "registers"
    USERS ||--o{ NOTIFICATIONS : "receives"
    USERS ||--o{ WALLET_ENTRIES : "earns"
    USERS ||--o{ SCANNED_DOCUMENTS : "uploads"

    SHOPS ||--o{ SHOP_INVENTORY : "stocks"
    PRODUCTS ||--o{ SHOP_INVENTORY : "listed as"
    CARTS ||--o{ CART_ITEMS : "contains"
    SHOP_INVENTORY ||--o{ CART_ITEMS : "selected in"

    ORDERS ||--|{ PICKUPS : "has 1..N shops"
    SHOPS ||--o{ PICKUPS : "fulfills"
    PICKUPS ||--|{ ORDER_ITEMS : "groups"
    SHOP_INVENTORY ||--o{ ORDER_ITEMS : "supplies"
    PICKUPS ||--o| SHOP_PURCHASES : "records spend"
    ORDERS ||--o{ SHOP_PURCHASES : "tracks"
    ORDERS ||--o{ SCANNED_DOCUMENTS : "attaches"
    PICKUPS ||--o{ SCANNED_DOCUMENTS : "receipt/proof"
    SHOP_PURCHASES ||--o{ SCANNED_DOCUMENTS : "backs"

    ORDERS ||--o| DISPATCH_JOBS : "queued by"
    ORDERS ||--o{ COURIER_OFFERS : "offered via"
    COURIER_OFFERS ||--o{ COURIER_LOCATIONS : "tracks"
    ORDERS ||--o{ COURIER_LOCATIONS : "location trail"
    ORDERS ||--o| DELIVERY_OTPS : "verified by"
    ORDERS ||--o{ PAYMENTS : "paid by"
    SHOP_PURCHASES ||--o| PAYMENTS : "supplement"
    ORDERS ||--o{ REFUNDS : "refunded via"
    ORDERS ||--o| SETTLEMENTS : "settled in"
    ORDERS ||--o{ ORDER_EVENTS : "audits"
    ORDERS ||--o{ NOTIFICATIONS : "triggers"
    NOTIFICATIONS ||--o{ NOTIFICATION_LOGS : "dispatches"
    ORDERS ||--o{ WALLET_ENTRIES : "credits"
    SHOP_PURCHASES ||--o{ WALLET_ENTRIES : "reimburses"

    USERS {
        bigint id PK
        string email UK
        string phone_normalized UK
        string firebase_uid UK
        string password_hash
        string role
        string account_status
        boolean is_available
        boolean mfa_enabled
    }
    AUTH_SESSIONS {
        string id PK
        bigint user_id FK
        string status
        string refresh_token_hash UK
        boolean mfa_verified
        timestamp expires_at
    }
    OTP_CHALLENGES {
        string id PK
        bigint user_id FK
        string purpose
        string destination_normalized
        int attempts_used
        timestamp expires_at
        timestamp consumed_at
    }
    MFA_RECOVERY_CODES {
        bigint id PK
        bigint user_id FK
        string code_hash UK
        timestamp used_at
    }
    AUTH_AUDIT_LOGS {
        bigint id PK
        bigint actor_user_id FK
        bigint target_user_id FK
        string event_type
        text detail
    }
    AUTH_RATE_LIMITS {
        string key PK
        int attempts
        timestamp window_started
    }
    SHOPS {
        bigint id PK
        string name
        string address
        string pin_code
        string city
        string category
        float lat
        float lng
    }
    PRODUCTS {
        bigint id PK
        string sku UK
        string name
        string unit
        string category
    }
    SHOP_INVENTORY {
        bigint id PK
        bigint shop_id FK
        bigint product_id FK
        decimal unit_price
        int on_hand_qty
        int reserved_qty
    }
    PRICING_CONFIGS {
        bigint id PK
        decimal base_delivery_fee
        decimal extra_shop_fee
        decimal platform_fee_percent
        decimal min_platform_fee
        decimal tax_percent
        decimal free_delivery_threshold
    }
    CARTS {
        bigint id PK
        bigint customer_id FK
    }
    CART_ITEMS {
        bigint id PK
        bigint cart_id FK
        bigint inventory_id FK
        int quantity
    }
    ORDERS {
        bigint id PK
        bigint customer_id FK
        bigint courier_id FK
        string idempotency_key
        string status
        string pricing_mode
        decimal items_subtotal
        decimal delivery_fee
        decimal platform_fee
        decimal tax_amount
        decimal total_amount
        string delivery_pin
        float last_lat
        float last_lng
        int last_location_seq
        timestamp last_location_at
    }
    PICKUPS {
        bigint id PK
        bigint order_id FK
        bigint shop_id FK
        string status
        timestamp arrived_at
        timestamp picked_up_at
    }
    ORDER_ITEMS {
        bigint id PK
        bigint pickup_id FK
        bigint inventory_id FK
        int quantity
        decimal unit_price_at_checkout
        boolean is_picked
    }
    SHOP_PURCHASES {
        bigint id PK
        bigint order_id FK
        bigint pickup_id FK
        bigint shop_id FK
        decimal estimated_amount
        decimal actual_amount
        decimal variance_amount
        string status
    }
    SCANNED_DOCUMENTS {
        bigint id PK
        bigint order_id FK
        bigint pickup_id FK
        bigint purchase_id FK
        bigint uploaded_by_user_id FK
        string doc_type
        string ocr_status
    }
    DISPATCH_JOBS {
        bigint id PK
        bigint order_id FK
        string status
        int attempt_count
        timestamp next_run_at
    }
    COURIER_OFFERS {
        bigint id PK
        bigint order_id FK
        bigint courier_id FK
        string status
        timestamp offered_at
        timestamp expires_at
    }
    COURIER_LOCATIONS {
        bigint id PK
        bigint order_id FK
        bigint assignment_id FK
        bigint courier_id FK
        float lat
        float lng
        int seq
        timestamp recorded_at
    }
    DELIVERY_OTPS {
        bigint id PK
        bigint order_id FK
        string code_digest
        string code_encrypted
        int failed_attempts
        timestamp expires_at
        timestamp verified_at
        timestamp consumed_at
    }
    PAYMENTS {
        bigint id PK
        bigint order_id FK
        bigint purchase_id FK
        string provider_order_id
        string provider_payment_id UK
        bigint amount_paise
        string status
    }
    PAYMENT_EVENTS {
        bigint id PK
        string event_id UK
        string event_type
        string payload_digest
    }
    REFUNDS {
        bigint id PK
        bigint order_id FK
        string refund_type
        bigint amount_paise
        string status
    }
    SETTLEMENTS {
        bigint id PK
        bigint order_id FK
        bigint gross_amount_paise
        bigint net_platform_paise
        string status
    }
    WALLET_ENTRIES {
        bigint id PK
        bigint courier_id FK
        bigint order_id FK
        bigint purchase_id FK
        string kind
        bigint amount_paise
        string source_key UK
        string status
    }
    NOTIFICATIONS {
        bigint id PK
        bigint user_id FK
        bigint order_id FK
        string event_type
        string dedup_key UK
        boolean is_read
    }
    NOTIFICATION_LOGS {
        bigint id PK
        bigint notification_id FK
        bigint user_id FK
        string channel
        string status
    }
    PUSH_DEVICES {
        bigint id PK
        bigint user_id FK
        string session_id
        string token UK
    }
    ORDER_EVENTS {
        bigint id PK
        bigint order_id FK
        bigint actor_user_id FK
        string event_type
        text detail
    }
```

### Schema Integrity & Concurrency Constraints
| Business Guarantee | PostgreSQL Constraint / Index | Table |
|---|---|---|
| One order with multiple distinct pickup shops | `uq_pickups_order_shop` UNIQUE `(order_id, shop_id)` | `pickups` |
| One active delivery / open offer per courier | `uq_courier_one_open_or_active` partial UNIQUE `(courier_id) WHERE status IN ('PENDING','ACCEPTED')` | `courier_offers` |
| One open offer per order at a time | `uq_order_one_open_or_active` partial UNIQUE `(order_id) WHERE status IN ('PENDING','ACCEPTED')` | `courier_offers` |
| Safe checkout retries (no duplicate orders) | `uq_orders_customer_idempotency` partial UNIQUE `(customer_id, idempotency_key) WHERE idempotency_key IS NOT NULL` | `orders` |
| One dispatch job per order | UNIQUE `order_id` | `dispatch_jobs` |
| One original payment per order | `uq_payments_original_order` partial UNIQUE `(order_id) WHERE purchase_id IS NULL` | `payments` |
| Single active session per account | `uq_auth_sessions_one_active_per_user` partial UNIQUE `(user_id) WHERE status = 'ACTIVE'` | `auth_sessions` |
| Unique normalized mobile number | `uq_users_phone_normalized` partial UNIQUE `(phone_normalized) WHERE phone_normalized IS NOT NULL` | `users` |
| Idempotent payment webhooks, notifications & wallet | UNIQUE `event_id` (`payment_events`), UNIQUE `dedup_key` (`notifications`), UNIQUE `source_key` (`wallet_entries`) | respective tables |
| Exact stock & price preservation | `unit_price_at_checkout` snapshot + `SELECT ... FOR UPDATE` ordered by `inventory.id` | `order_items`, `shop_inventory` |

### ORM vs. Migration Alignment & Planned Schema Changes
- **Code vs. migrations check:** Verified programmatically against live PostgreSQL — **`30/30` tables match with `0` missing tables and `0` column diffs**.
- **Migration chain:** `42e4c2ac794f` → `20261218_wallet` → `20261218_push` → `20261219_supplement` → `20261219_customer_flow` → `20261220_secure_auth` *(head)*.
- **Proposed / Planned Schema Changes (NOT yet implemented):**
  - `outbox_events` table for Redis/WebSocket fan-out (target production architecture replacing 3–5s polling).
  - `webauthn_credentials` table for passkey-based Admin MFA alongside TOTP.

---

## 5. End-to-End Trace Example — Order #23

This trace captures a real verified execution against the running local stack (Coimbatore, `641002`):

1. **AI Chat Request** — `customer1@onecart.local` calls `POST /api/v1/catalog/ai-chat` with `"Get 2 idlis and 1 litre of milk near me"`, `city="Coimbatore"`, `delivery_pin="641002"`, `(11.0168, 76.9558)`.
   - `ai_search.py` parses plural `"2 idlis"` and `"1 litre of milk"` with **`0` clarifications**.
   - Returns `grouped_by_shop`: **FreshMart Groceries** (`1 × Organic Milk`, `₹65.00`) + **Annapoorna Pure Veg Bhavan** (`2 × Steamed Idli Plate`, `₹90.00`).
2. **Server-Authoritative Quote** — `POST /api/v1/orders/quote` returns `items_subtotal = ₹155.00`, `delivery_fee = ₹45.00` (`₹30` base + `₹15` extra shop), `platform_fee = ₹10.00` (applies because `shop_count = 2`; `₹0.00` for single-store orders), `tax_amount = ₹2.75` (`5%` on fees), **`total_amount = ₹212.75`**.
3. **Price Revalidation & Idempotent Checkout** — Passing stale `expected_total: "1.00"` is rejected (`409`). Calling `POST /api/v1/orders/checkout` with `expected_total: "212.75"` and `Idempotency-Key` creates **Order #23** (`201`) with **2 `pickups`** and **1 `payments (PENDING)`**; retrying the same key returns **Order #23** (`200`) with zero duplicates.
4. **Payment Verification & Dispatch** — Verifying the sandbox payment fixture moves **Order #23** to `FINDING_COURIER` and inserts 1 `dispatch_jobs (QUEUED)` row (replay returns the same state). **Meera Courier** is assigned (`COURIER_ACCEPTED`, `pickups = 2`).
5. **Live Tracking Sync** — Meera posts GPS ping `seq=1`, `(11.0086, 76.9516)` to `POST /api/v1/courier/orders/23/location`. Both `GET /api/v1/orders/23` (Customer) and `GET /api/v1/admin/orders/23` (Admin) return identical status, coordinates, and `last_location_at`.
6. **Shop Pickups & Grounded AI Q&A** — Meera confirms Pickup 1/2 (*FreshMart Groceries*). Asking AI chat `"Has the courier picked up order #23?"` returns *"Order #23 is currently Courier Accepted (1 of 2 pickup(s) completed). Assigned courier: Meera Courier. Picked up from: FreshMart Groceries. Last GPS update: (11.00860, 76.95160)..."*. Confirming Pickup 2/2 (*Annapoorna Pure Veg Bhavan*) transitions **Order #23** to `OUT_FOR_DELIVERY` and issues a 6-digit `delivery_otps` record.
7. **OTP Verification & Completion** — Wrong OTP returns `400`. Submitting the customer's valid 6-digit OTP returns `200`, and `POST /api/v1/courier/orders/23/deliver` marks **Order #23** **`DELIVERED`**, stops GPS tracking (`409` on further pings), releases Meera Courier for the next queued order, and credits her `wallet_entries` ledger once.
