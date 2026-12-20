# OneCart OMS — Architecture, Lifecycle, Data Model & API Specification

OneCart OMS is a multi-location consolidated delivery Order Management System powering a **Customer App** (`apps/customer-mobile`, `com.onecart.customer`), a **Courier App** (`apps/courier-mobile`, `com.onecart.courier`), and an **Operations Admin Console** (`apps/admin-web`), backed by a modular FastAPI API, a durable PostgreSQL-backed dispatch worker, and PostgreSQL persistence.

The platform supports both **prepaid (`PREPAID`)** orders and **receipt-backed payment-after-collection (`AFTER_COLLECTION`)** orders, as well as **AI multi-store search** and **AI nearest customer-friendly hotel & restaurant discovery** (English, Tamil, and Tanglish).

---

## Tech Stack Choice Rationale & Alternatives

| Layer | Chosen Stack | Implemented Now (This Repo) | Target Production Evolution | Key Rationale & Alternatives Considered |
|---|---|---|---|---|
| **Customer & Courier Mobile** | Flutter + Dart | Implemented (`apps/customer-mobile`, `apps/courier-mobile`) with separate Android IDs (`com.onecart.customer`, `com.onecart.courier`), Material UI, REST polling (3s), Firebase Auth/FCM hooks | Same Flutter codebase + Flutter Web build served via NGINX + WebSocket live updates | Single cross-platform codebase for Android/iOS/Web with native camera, GPS, and push support. *Alternatives:* React Native (more JS bridge churn for maps/OCR), separate Kotlin/Swift (2x engineering cost for MVP). |
| **Admin Console** | React + TypeScript | Implemented (`apps/admin-web`) with React, Vite, TypeScript, and Leaflet maps (`styles.css`) | React + TypeScript + optional MUI component library served behind NGINX | Fast iteration for dense operational tables, fleet queues, map pins, pricing, refunds, and settlements. *Alternatives:* Flutter Web (heavier DOM/table ergonomics for ops consoles), Angular (higher boilerplate). |
| **Backend API** | Python + FastAPI + Pydantic | Implemented (`backend/app/main.py`, v0.3.0, 9 modular routers under `/api/v1`) | Same FastAPI ASGI app behind Gunicorn/Uvicorn workers and NGINX reverse proxy | Type-safe Pydantic validation, auto-generated OpenAPI (`/docs`), native Python ecosystem for AI parsing, OCR (`PyMuPDF`/Tesseract), and payments. *Alternatives:* Django REST (heavier boilerplate for async/AI), Node.js/Express (weaker OCR/AI tooling). |
| **Database & ORM** | PostgreSQL + SQLAlchemy + Alembic | Implemented (26 tables, partial unique indexes, `FOR UPDATE SKIP LOCKED`, 5 Alembic migrations through `20261219_customer_flow`) | Managed PostgreSQL (primary + read replica) + transactional outbox table | ACID transactions are critical for inventory reservation, single-offer dispatch locks, payments, settlements, and wallet ledgers. *Alternatives:* MongoDB (weaker multi-table locking), MySQL (less flexible partial unique indexes and `JSONB`). |
| **Async Jobs & Realtime** | REST + WebSockets + Redis + Celery | **Current MVP:** REST polling (3s) + durable PostgreSQL dispatch worker (`python -m app.worker`) handling FIFO offers and queued FCM push | **Target Prod:** WebSockets for live status/GPS + Redis broker/pub-sub/cache + Celery worker & beat scheduler | PostgreSQL-backed polling eliminates Redis/Celery operational overhead during MVP while preserving durability and atomic locking. Evolves cleanly to Redis + Celery + WebSockets as fleet concurrency grows. *Alternatives:* Kafka (overkill for MVP scale). |
| **AI Parser & Search** | OpenAI-compatible AI + Local Hybrid Catalog Matching | Implemented (`ai_search.py`, `discovery.py`, `intake.py`) with optional OpenAI-compatible LLM/Whisper + Google Places and deterministic English/Tamil/Tanglish local fallback | Dedicated AI parser worker + cached Places/geo index + ranking feedback loop | LLM extracts structured intent only; PostgreSQL catalog always governs IDs, stock, and authoritative prices so hallucinations can never create invalid orders or wrong bills. *Alternatives:* Pure keyword SQL (misses Tanglish/natural queries), pure LLM checkout (unsafe pricing/stock). |

---

## Manual Phone Process to OneCart Digital Flow

| # | Traditional Manual Phone Process | OneCart OMS Digital Flow | Primary Modules & Tables |
|---|---|---|---|
| **1** | Customer calls an operator to dictate a shopping list across multiple shops or asks for a nearby family-friendly hotel. | Customer enters natural-language text (English, Tamil, or Tanglish), uploads a private voice note or PDF for extraction, or uses **AI Hotel & Restaurant Finder**. The app returns an editable basket and ranked nearby places. | AI Search & Discovery, Intake (`POST /catalog/intake`, `/catalog/ai-search`, `/catalog/ai-hotels`) |
| **2** | Operator phones each shop to confirm availability and verbally quotes an approximate total. | Backend validates serviceable delivery city/PIN, checks shop inventory & `ordering_allowed` categories, and returns a server-authoritative itemized Pricing Engine quote (`items_subtotal`, `delivery_fee`, `platform_fee`, `tax_amount`, `discount_amount`, `total_amount`). | Product & Cart, Pricing Engine (`carts`, `shop_inventory`, `pricing_configs`) |
| **3** | Operator writes an order slip and phones available couriers one by one until someone accepts. | Idempotent checkout (`Idempotency-Key`) atomically reserves stock and creates **1 Order + N distinct-location Pickups**. For `PREPAID`, payment verifies first; for `AFTER_COLLECTION`, dispatch starts immediately. The dispatch worker offers the oldest queued job to one free courier via `FOR UPDATE SKIP LOCKED`. | Order Management, Courier Management (`orders`, `pickups`, `dispatch_jobs`, `courier_offers`) |
| **4** | Courier visits each shop, pays out of pocket or card, keeps paper bills, and calls the operator with updates. | Courier uses a **shop-wise pickup checklist**: marks arrival (`arrived_at`), scans/uploads receipt photo, records actual purchase spend (over-estimate held as `APPROVAL_REQUIRED` for Admin review), checks off each item, and confirms each pickup independently. | Pickup Management, Purchase Management, Scan Documents (`order_items`, `shop_purchases`, `scanned_documents`, `wallet_entries`) |
| **5** | Courier hands items over and phones the operator to close the order and reconcile cash later. | Completing all pickups moves the order to `OUT_FOR_DELIVERY`, freezes final bill (for `AFTER_COLLECTION`), and issues a **6-digit OTP**. Handover requires server-verified OTP (max 5 attempts) and verified payment. Completion consumes stock, releases courier, creates `Settlement`, and credits `WalletEntry`. | Payment Management, Refund/Settlement, Notification Service (`delivery_otps`, `payments`, `settlements`, `wallet_entries`, `notifications`) |

---

## Module Responsibility Matrix

| # | Module | Responsibility | Key Capabilities |
|---|---|---|---|
| **1** | **Authentication** | Customer, courier, and admin sign-in | Email/password login (`PBKDF2-SHA256`, HS256 JWT), Firebase Google/phone sign-in with revocation checks (`firebase_uid`), PostgreSQL-backed sign-in rate limiting (`auth_rate_limits`), RBAC (`customer`, `courier`, `admin`), profile lookup |
| **2** | **Product & Cart** | Catalog, stock, and persistent basket | Multi-shop catalog browsing, product detail & per-shop offers, persistent customer cart, bulk basket replace (`PUT /cart/basket`), stock & category eligibility checks |
| **3** | **Order Management** | Order creation and lifecycle | Idempotent checkout (`Idempotency-Key` + `request_fingerprint`), atomic inventory reservation, `PREPAID` and `AFTER_COLLECTION` pricing modes, 1 order + N distinct-shop pickups, state machine, customer/admin cancellation, OTP renewal |
| **4** | **Pickup Management** | Multi-shop fulfillment checklists | Independent pickup records per shop, courier arrival timestamps (`arrived_at`), item-level checklist verification, per-shop confirmation, automatic transition to `OUT_FOR_DELIVERY` once all pickups complete |
| **5** | **Courier Management** | Dispatch, offers, GPS, and wallet | Availability toggle, FIFO `FOR UPDATE SKIP LOCKED` dispatch worker, single-offer TTL countdown, atomic accept/decline/expiry, monotonic live GPS tracking (`seq` + `recorded_at`), courier wallet ledger (`HELD`/`PENDING`/`SETTLED`), admin requeue |
| **6** | **Purchase Management** | Actual shop spend & variance control | Per-pickup estimated vs. actual amount, variance calculation, payment method (`COMPANY_CARD`, `COURIER_CASH`, `UPI`, `PARTNER_CREDIT`), `APPROVAL_REQUIRED` hold gate for overspend, admin approval workflow, receipt linkage |
| **7** | **Payment Management** | Customer payments & reconciliation | Razorpay sandbox & test-fixture order creation, HMAC-SHA256 signature verification, idempotent webhook ingestion (`payment_events`), final-bill collection payment, supplemental payment support (`purchase_id`), admin reconciliation |
| **8** | **Notification Service** | Durable inbox & multi-channel alerts | Deduplicated in-app notifications (`dedup_key`), FCM mobile push device registry (`push_devices`), queued worker push retries, delivery logs for `IN_APP`, `PUSH`, `SMS`, and `WHATSAPP` (`UNCONFIGURED` when absent) |
| **9** | **Pricing Engine** | Server-authoritative fee calculation | Configurable `base_delivery_fee`, `extra_shop_fee`, `platform_fee_percent`, `min_platform_fee`, `tax_percent`, and `free_delivery_threshold`; final bill freeze preserving quoted fees & discounts |
| **10** | **Refund Management** | Cancellation & refund auditing | Pre-delivery customer cancellation (blocked after purchase recorded) and admin cancellation, reserved stock release, offer/dispatch cancellation, full/partial refund workflow (`REQUESTED` -> `APPROVED` -> `PROCESSED` / `REJECTED` / `FAILED`) |
| **11** | **Reporting** | Revenue, ops funnel & settlements | Real-time KPIs, order status funnel, GMV, delivery/platform fee revenue, tax, refund totals, purchase variance, courier performance metrics, per-order settlement ledger (`PENDING` -> `SETTLED`) |
| **12** | **Scan Documents** | Receipt, POD & KYC document handling | Multipart upload (`SHOP_RECEIPT`, `PICKUP_PROOF`, `DELIVERY_POD`, `COURIER_KYC`, `OTHER`), metadata/OCR extraction, customer-safe receipt summary filtering, admin verification, separate private PDF/audio intake (`POST /catalog/intake`) |
| **13** | **AI Search & Hotel/Restaurant Discovery** | Natural-language shopping & dining finder | Multi-store AI shopping search (`POST /catalog/ai-search`), **AI Nearest Customer-Friendly Hotel & Restaurant Finder** (`POST/GET /catalog/ai-hotels`) with English/Tamil/Tanglish intent parsing, Haversine distance & customer-friendly scoring (0–100), Google Places discovery, and serviceable city/PIN zones |

---

## Section 1: System Architecture Diagrams

### 1(a). Target Production Deployment Architecture

```mermaid
flowchart LR
    subgraph Clients["Clients"]
        CM["Customer App (Flutter Mobile)"]
        RM["Courier App (Flutter Mobile)"]
        WEB["Admin Console (React) and Flutter Web"]
    end

    subgraph Edge["Ingress & Static Edge"]
        CAD["Caddy (HTTPS / TLS Termination)"]
        NGX["NGINX Reverse Proxy (:8080)"]
    end

    subgraph AppLayer["Application & Async Workers"]
        API["FastAPI Backend (REST + WebSockets)"]
        CEL["Celery Worker and Beat Scheduler"]
    end

    subgraph DataLayer["State & Messaging"]
        RED[("Redis (Broker, Pub/Sub, Cache)")]
        PG[("PostgreSQL (Core OMS + Outbox Events)")]
        OBJ["Object Storage (Receipts, PODs, KYC)"]
    end

    subgraph External["External Gateways"]
        AI["AI Parser & Transcription (OpenAI-compatible)"]
        PLC["Google Places API"]
        PAY["Payment Gateway (Razorpay)"]
        FCM["FCM Push / SMS / WhatsApp"]
    end

    CM -- "HTTPS REST / WSS" --> CAD
    RM -- "HTTPS REST / WSS" --> CAD
    WEB -- "HTTPS" --> CAD
    CAD -- "HTTP :8080" --> NGX
    NGX -- "Static SPA Assets" --> WEB
    NGX -- "/api/v1 & /ws" --> API

    API <--> PG
    API <--> RED
    API --> OBJ
    API --> AI
    API --> PLC
    API --> PAY
    PAY -- "Signed Webhook" --> CAD

    CEL <--> RED
    CEL <--> PG
    CEL --> FCM
    CEL --> AI
```

### 1(b). Implemented Modular Monolith Runtime Architecture (Current Repo)

```mermaid
flowchart LR
    subgraph Clients["Client Applications"]
        C["Customer App (Flutter, com.onecart.customer)"]
        R["Courier App (Flutter, com.onecart.courier)"]
        A["Admin Console (React + Vite + TS + Leaflet)"]
    end

    subgraph Backend["OneCart OMS Backend (FastAPI v0.3.0)"]
        API["FastAPI API (/api/v1) - 9 Routers"]
        AI["AI Search, Hotel Discovery & Intake (Local Hybrid + Optional LLM/Places)"]
        OCR["Document Scan & OCR (PyMuPDF + Tesseract)"]
        WK["Dispatch Worker (python -m app.worker, FOR UPDATE SKIP LOCKED)"]
        NOTIF["Notification & Push Dispatcher (In-App + FCM Queue)"]
    end

    subgraph Infra["Persistence & Gateways"]
        DB[("PostgreSQL (26 Tables, Alembic Head)")]
        FS["Local File Storage (backend/uploads/)"]
        RP["Razorpay Sandbox / Test Fixture"]
        FB["Firebase Auth & FCM Push (Optional)"]
        MSG["SMS / WhatsApp (Logged as UNCONFIGURED)"]
    end

    C -- "REST + Bearer JWT/Firebase (Poll 3s)" --> API
    R -- "REST + Bearer JWT (Poll 3s + GPS)" --> API
    A -- "REST + Bearer JWT (Poll 3s)" --> API

    API --> AI
    API --> OCR
    OCR <--> FS
    API <--> DB
    WK <--> DB
    WK --> NOTIF
    NOTIF --> DB
    NOTIF -. "Optional FCM" .-> FB
    NOTIF -. "Audit Log" .-> MSG
    API -. "Verify / Reconcile / Refund" .-> RP
    RP -- "Signed Webhook (X-Razorpay-Signature)" --> API
    C -. "Google / Phone Auth" .-> FB
```

### End-to-End Sequence Diagram

```mermaid
sequenceDiagram
    actor C as Customer
    participant API as FastAPI API
    participant DB as PostgreSQL
    actor A as Admin Console
    actor R as Courier

    C->>API: Submit shopping text, voice/PDF, or AI hotel query
    API->>DB: Match catalog SKUs, hotel traits, stock & zones
    DB-->>API: Inventory, prices & coordinates
    API-->>C: Editable basket, hotel results & authoritative quote
    C->>API: Confirm checkout (Idempotency-Key)
    API->>DB: Reserve stock + save Order + N Pickups + Dispatch/Payment
    DB-->>API: Order persisted (atomic transaction)
    API-->>C: Order confirmation & status timeline
    A->>API: Poll /api/v1/admin/overview
    API-->>A: Display new order, pickups & fleet state
    Note over API,DB: Prepaid verifies payment first; After-Collection enqueues immediately
    API->>DB: Dispatch worker locks oldest job (SKIP LOCKED)
    DB-->>R: Single courier offer (TTL countdown)
    R->>API: Accept offer before expiry
    API->>DB: Lock assignment (COURIER_ACCEPTED)
    loop For each distinct shop pickup
        R->>API: Mark arrival, checklist, receipt scan & purchase amount
        R->>API: Confirm shop pickup
        API->>DB: Update Pickup (PICKED_UP) & OrderEvent
        API-->>C: Live pickup progress & location update
        API-->>A: Live status & purchase variance update
    end
    API->>DB: All pickups confirmed -> OUT_FOR_DELIVERY + issue 6-digit OTP
    API-->>C: Final bill (if After-Collection) & Customer OTP
    opt After-Collection payment
        C->>API: Verify final bill payment
        API->>DB: Payment VERIFIED
    end
    R->>API: Submit customer OTP
    API->>DB: Verify OTP digest (<= 5 attempts)
    R->>API: Mark delivered
    API->>DB: Record DELIVERED, consume stock, release courier, Settlement & Wallet
    API-->>C: Delivered confirmation & receipt summary
    API-->>A: Completed order & settlement record
```

---

## Section 2: Complete Order Lifecycle & State Transition Diagram

```mermaid
stateDiagram-v2
    [*] --> PAYMENT_PENDING: PREPAID checkout creates Order + N Pickups + Payment (PENDING)
    [*] --> FINDING_COURIER: AFTER_COLLECTION checkout enqueues DispatchJob immediately

    PAYMENT_PENDING --> FINDING_COURIER: Payment verified (Client, Webhook, or Admin Reconcile)
    PAYMENT_PENDING --> PAYMENT_PENDING: Invalid signature or uncertain status
    PAYMENT_PENDING --> CANCELLED: Customer or Admin cancels -> Release reserved stock

    FINDING_COURIER --> AWAITING_COURIER_ACCEPTANCE: Dispatch worker offers oldest queued job to 1 free courier
    FINDING_COURIER --> CANCELLED: Customer or Admin cancels -> Release stock (+ refund if paid)

    AWAITING_COURIER_ACCEPTANCE --> FINDING_COURIER: Courier declines or Offer expires (TTL) -> Requeue
    AWAITING_COURIER_ACCEPTANCE --> COURIER_ACCEPTED: Courier accepts unexpired offer -> Lock assignment
    AWAITING_COURIER_ACCEPTANCE --> CANCELLED: Customer or Admin cancels -> Cancel offer + Release stock

    COURIER_ACCEPTED --> COURIER_ACCEPTED: Arrive at shop, check items, record purchase, confirm pickup
    COURIER_ACCEPTED --> OUT_FOR_DELIVERY: All N pickups confirmed -> Freeze bill + Issue 6-digit OTP
    COURIER_ACCEPTED --> CANCELLED: Admin cancels (or Customer before purchase recorded)

    OUT_FOR_DELIVERY --> OUT_FOR_DELIVERY: Live GPS updates, final payment (AFTER_COLLECTION), OTP check
    OUT_FOR_DELIVERY --> DELIVERED: Verified payment + verified OTP + all pickups -> Consume stock + Settle
    OUT_FOR_DELIVERY --> CANCELLED: Admin exception cancel -> Release courier & stock + Refund request

    DELIVERED --> REFUND_PENDING: Admin approves partial or full post-delivery refund
    CANCELLED --> REFUND_PENDING: Refund requested for verified payment
    REFUND_PENDING --> REFUNDED: Full refund processed
    REFUND_PENDING --> DELIVERED: Partial refund processed on delivered order

    DELIVERED --> [*]
    REFUNDED --> [*]
    CANCELLED --> [*]
```

### Sub-Entity State Machines

```mermaid
stateDiagram-v2
    state Pickup {
        [*] --> P_PENDING: Created at checkout
        P_PENDING --> PICKED_UP: Checklist & purchase rules satisfied
        PICKED_UP --> [*]
    }
    state ShopPurchase {
        [*] --> SP_PENDING: Created per pickup
        SP_PENDING --> PURCHASED: Actual <= estimated
        SP_PENDING --> APPROVAL_REQUIRED: Actual > estimated (overspend)
        APPROVAL_REQUIRED --> VERIFIED: Admin approves
        PURCHASED --> VERIFIED: Admin verifies
        VERIFIED --> SETTLED: Order settlement complete
    }
    state Payment {
        [*] --> PAY_PENDING: Order/final bill created
        PAY_PENDING --> PAY_VERIFIED: HMAC signature & amount matched
        PAY_PENDING --> PAY_FAILED: Confirmed failure
        PAY_VERIFIED --> [*]
    }
    state CourierOffer {
        [*] --> OFF_PENDING: Worker assigns TTL offer
        OFF_PENDING --> OFF_ACCEPTED: Accepted before TTL
        OFF_PENDING --> OFF_DECLINED: Courier declines
        OFF_PENDING --> OFF_EXPIRED: TTL elapsed
        OFF_PENDING --> OFF_CANCELLED: Order cancelled or requeued
        OFF_ACCEPTED --> OFF_COMPLETED: Order delivered
    }
    state Refund {
        [*] --> REF_REQUESTED: Cancellation or admin trigger
        REF_REQUESTED --> REF_APPROVED: Admin approves
        REF_REQUESTED --> REF_REJECTED: Admin rejects
        REF_APPROVED --> REF_PROCESSED: Gateway/fixture succeeds
        REF_APPROVED --> REF_FAILED: Gateway failure
    }
    state WalletEntry {
        [*] --> WAL_HELD: Purchase above estimate
        [*] --> WAL_PENDING: Eligible purchase or delivery earning
        WAL_HELD --> WAL_PENDING: Admin approves purchase
        WAL_PENDING --> WAL_SETTLED: Admin marks settled
        WAL_SETTLED --> [*]
    }
```

- **Dispatch Job (`dispatch_jobs.status`)**: `QUEUED` -> `OFFERED` -> `COMPLETED` | `CANCELLED` (returns to `QUEUED` on decline/expiry/requeue).
- **Settlement (`settlements.status`)**: `PENDING` -> `SETTLED`.
- **Delivery OTP (`delivery_otps`)**: Expires after `OTP_TTL_SECONDS` (default 600s), max `5` failed attempts. Customer can renew expired unverified codes via `POST /api/v1/orders/{order_id}/otp/refresh`.

---

## Section 3: Database ER Diagram

Reflects all **26 SQLAlchemy tables** defined in `backend/app/models.py` (migrations through `20261219_customer_flow`).

```mermaid
erDiagram
    USERS ||--o| CARTS : "owns"
    USERS ||--o{ ORDERS : "places as customer"
    USERS ||--o{ ORDERS : "fulfills as courier"
    USERS ||--o{ ORDERS : "cancels"
    USERS ||--o{ COURIER_OFFERS : "receives"
    USERS ||--o{ NOTIFICATIONS : "receives"
    USERS ||--o{ SCANNED_DOCUMENTS : "uploads"
    USERS ||--o{ WALLET_ENTRIES : "earns"
    USERS ||--o{ PUSH_DEVICES : "registers"

    SHOPS ||--o{ SHOP_INVENTORY : "stocks"
    PRODUCTS ||--o{ SHOP_INVENTORY : "listed in"
    SHOPS ||--o{ PICKUPS : "fulfills at"

    CARTS ||--o{ CART_ITEMS : "contains"
    SHOP_INVENTORY ||--o{ CART_ITEMS : "references"

    ORDERS ||--|{ PICKUPS : "has one or more"
    ORDERS ||--o{ PAYMENTS : "paid via"
    ORDERS ||--o{ REFUNDS : "refunded via"
    ORDERS ||--o| SETTLEMENTS : "settled in"
    ORDERS ||--o| DISPATCH_JOBS : "queued in"
    ORDERS ||--o{ COURIER_OFFERS : "offered via"
    ORDERS ||--o{ COURIER_LOCATIONS : "tracked by"
    ORDERS ||--o| DELIVERY_OTPS : "verified by"
    ORDERS ||--o{ SCANNED_DOCUMENTS : "attaches"
    ORDERS ||--o{ ORDER_EVENTS : "audits"
    ORDERS ||--o{ WALLET_ENTRIES : "credits"

    PICKUPS ||--|{ ORDER_ITEMS : "groups checklist"
    PICKUPS ||--o| SHOP_PURCHASES : "records spend"
    SHOP_PURCHASES ||--o| PAYMENTS : "supplemental payment"
    SHOP_PURCHASES ||--o{ SCANNED_DOCUMENTS : "evidence"
    SHOP_PURCHASES ||--o{ WALLET_ENTRIES : "reimburses"
    SHOP_INVENTORY ||--o{ ORDER_ITEMS : "supplies"
    COURIER_OFFERS ||--o{ COURIER_LOCATIONS : "scopes assignment"
    PAYMENTS ||--o{ REFUNDS : "refunds against"
    NOTIFICATIONS ||--o{ NOTIFICATION_LOGS : "dispatches across channels"

    AUTH_RATE_LIMITS {
        string key PK
        int attempts
        timestamp window_started
    }

    USERS {
        bigint id PK
        string full_name
        string email UK
        string phone
        string firebase_uid UK
        string password_hash
        string role "customer, courier, admin"
        boolean is_available
        timestamp last_assigned_at
        timestamp created_at
    }

    PRICING_CONFIGS {
        bigint id PK
        string name
        decimal base_delivery_fee
        decimal extra_shop_fee
        decimal platform_fee_percent
        decimal min_platform_fee
        decimal tax_percent
        decimal free_delivery_threshold
        boolean is_active
        timestamp updated_at
    }

    SHOPS {
        bigint id PK
        string name
        string address
        string pin_code
        string city
        string category
        double lat
        double lng
        string specialties
    }

    PRODUCTS {
        bigint id PK
        string sku UK
        string name
        string unit
        string category
        string description
    }

    SHOP_INVENTORY {
        bigint id PK
        bigint shop_id FK
        bigint product_id FK
        decimal unit_price
        int on_hand_qty
        int reserved_qty
    }

    CARTS {
        bigint id PK
        bigint customer_id FK
        timestamp updated_at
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
        string pricing_mode "PREPAID, AFTER_COLLECTION"
        decimal estimated_total
        timestamp price_finalized_at
        string idempotency_key "unique per customer"
        string request_fingerprint
        string status
        decimal items_subtotal
        decimal delivery_fee
        decimal platform_fee
        decimal tax_amount
        decimal discount_amount
        decimal total_amount
        string delivery_pin
        string delivery_address
        double delivery_lat
        double delivery_lng
        double last_lat
        double last_lng
        timestamp last_location_at
        bigint last_location_seq
        timestamp last_location_recorded_at
        timestamp paid_at
        timestamp accepted_at
        timestamp cancelled_at
        string cancellation_reason
        bigint cancelled_by_user_id FK
        timestamp created_at
        timestamp delivered_at
    }

    PICKUPS {
        bigint id PK
        bigint order_id FK
        bigint shop_id FK
        string status "PENDING, PICKED_UP"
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
        timestamp picked_at
    }

    SHOP_PURCHASES {
        bigint id PK
        bigint order_id FK
        bigint pickup_id UK
        bigint shop_id FK
        bigint courier_id FK
        decimal estimated_amount
        decimal actual_amount
        decimal variance_amount
        string payment_method
        string receipt_number
        string status "PENDING, PURCHASED, APPROVAL_REQUIRED, VERIFIED, SETTLED"
        string notes
        timestamp purchased_at
        timestamp created_at
    }

    SCANNED_DOCUMENTS {
        bigint id PK
        bigint order_id FK
        bigint pickup_id FK
        bigint purchase_id FK
        bigint uploaded_by_user_id FK
        string doc_type
        string filename
        string content_type
        int file_size
        string storage_path
        string ocr_status
        jsonb extracted_metadata
        bigint verified_by_admin_id FK
        timestamp verified_at
        timestamp created_at
    }

    PAYMENTS {
        bigint id PK
        bigint order_id FK
        bigint purchase_id UK
        timestamp customer_approved_at
        string provider
        string provider_order_id UK
        string provider_payment_id UK
        bigint amount_paise
        string currency
        string status "PENDING, VERIFIED, FAILED"
        string verification_mode
        string last_error
        timestamp created_at
        timestamp verified_at
    }

    PAYMENT_EVENTS {
        bigint id PK
        string event_id UK
        string event_type
        string provider_order_id
        string provider_payment_id
        string processing_status
        jsonb payload
        timestamp received_at
    }

    REFUNDS {
        bigint id PK
        bigint order_id FK
        bigint payment_id FK
        bigint requested_by_user_id FK
        bigint approved_by_admin_id FK
        string refund_type "FULL, PARTIAL"
        string reason
        bigint amount_paise
        string status
        string provider_refund_id UK
        timestamp processed_at
        timestamp created_at
    }

    SETTLEMENTS {
        bigint id PK
        bigint order_id UK
        bigint gross_customer_paise
        bigint items_subtotal_paise
        bigint shop_actual_cost_paise
        bigint delivery_fee_paise
        bigint platform_fee_paise
        bigint courier_payout_paise
        bigint refunded_paise
        bigint net_platform_paise
        string status "PENDING, SETTLED"
        timestamp settled_at
        timestamp created_at
    }

    DISPATCH_JOBS {
        bigint id PK
        bigint order_id UK
        string status "QUEUED, OFFERED, COMPLETED, CANCELLED"
        int attempt_count
        timestamp next_run_at
        timestamp created_at
        timestamp updated_at
    }

    COURIER_OFFERS {
        bigint id PK
        bigint order_id FK
        bigint courier_id FK
        string status
        timestamp offered_at
        timestamp expires_at
        timestamp responded_at
        timestamp completed_at
    }

    COURIER_LOCATIONS {
        bigint id PK
        bigint order_id FK
        bigint assignment_id FK
        bigint courier_id FK
        double lat
        double lng
        bigint seq
        timestamp recorded_at
        timestamp server_received_at
    }

    DELIVERY_OTPS {
        bigint id PK
        bigint order_id UK
        string code_digest
        string code_encrypted
        int failed_attempts
        int max_attempts
        timestamp expires_at
        timestamp verified_at
        timestamp consumed_at
        timestamp created_at
    }

    NOTIFICATIONS {
        bigint id PK
        bigint user_id FK
        bigint order_id FK
        string event_type
        string dedup_key UK
        string title
        text body
        boolean is_read
        timestamp created_at
    }

    NOTIFICATION_LOGS {
        bigint id PK
        bigint notification_id FK
        bigint user_id FK
        bigint order_id FK
        string channel "IN_APP, PUSH, SMS, WHATSAPP"
        string recipient
        string status
        string provider_ref
        string payload_preview
        timestamp created_at
    }

    ORDER_EVENTS {
        bigint id PK
        bigint order_id FK
        bigint actor_user_id FK
        string event_type
        text detail
        timestamp created_at
    }

    WALLET_ENTRIES {
        bigint id PK
        bigint courier_id FK
        bigint order_id FK
        bigint purchase_id FK
        string kind "PURCHASE_REIMBURSEMENT, DELIVERY_EARNING, ADJUSTMENT"
        bigint amount_paise
        string status "HELD, PENDING, SETTLED"
        string source_key UK
        string reason
        bigint actor_user_id FK
        bigint settled_by_user_id FK
        timestamp created_at
        timestamp settled_at
    }

    PUSH_DEVICES {
        bigint id PK
        bigint user_id FK
        string token UK
        timestamp updated_at
    }
```

### Critical Database Constraints & Partial Unique Indexes
- `uq_orders_customer_idempotency` on `orders (customer_id, idempotency_key)` WHERE `idempotency_key IS NOT NULL`.
- `uq_payments_original_order` on `payments (order_id)` WHERE `purchase_id IS NULL` (allows separate supplemental payments keyed by `purchase_id`).
- `uq_courier_one_open_or_active` on `courier_offers (courier_id)` WHERE `status IN ('PENDING', 'ACCEPTED')`.
- `uq_order_one_open_or_active` on `courier_offers (order_id)` WHERE `status IN ('PENDING', 'ACCEPTED')`.
- `uq_shop_inventory_shop_product` on `shop_inventory (shop_id, product_id)` with check constraints `on_hand_qty >= 0`, `reserved_qty >= 0`, `on_hand_qty >= reserved_qty`, `unit_price > 0`.
- `uq_pickups_order_shop` on `pickups (order_id, shop_id)`.
- `uq_cart_item_cart_inv` on `cart_items (cart_id, inventory_id)` with `quantity > 0`.
- `uq_carts_customer` (`carts.customer_id` unique), `shop_purchases.pickup_id` unique, `wallet_entries.source_key` unique, `notifications.dedup_key` unique, `push_devices.token` unique.

---

## Section 4: Complete API Specification (v1)

Base URL prefix: `/api/v1` (system `GET /` redirects to `/docs`; `GET /health` returns `{ "status": "ok" }`).

### Role Permissions Matrix

| Capability / Endpoint Group | Customer | Courier | Admin | Webhook |
|---|---|---|---|---|
| Auth & Profile (`/api/v1/auth/*`) | Own (+ Firebase) | Own | Own | N/A |
| Catalog, Zones, Places & AI Search (`/api/v1/catalog/*`) | Allowed | Forbidden | Allowed | N/A |
| Private Voice/PDF Intake (`POST /api/v1/catalog/intake`) | Allowed | Forbidden | Forbidden | N/A |
| Persistent Cart & Quote (`/api/v1/cart/*`, `/api/v1/orders/quote`) | Allowed | Forbidden | Forbidden | N/A |
| Checkout, Payments & OTP Refresh | Own | Forbidden | Forbidden | HMAC-SHA256 |
| Cancel Order (`POST .../cancel`) | Own (before pickup purchase / OFD) | Forbidden | Any non-delivered | N/A |
| View Order, Tracking & OTP | Own (OTP only when `OUT_FOR_DELIVERY`) | Assigned (no OTP) | All (no OTP) | N/A |
| Courier Workspace, Offers, Arrival, Checklists, Purchases, GPS, Deliver, Wallet | Forbidden | Assigned / Own | Forbidden | N/A |
| Documents (`/api/v1/documents/*`) | Own receipt summaries + uploads | Assigned + uploads | All + verify | N/A |
| Admin Ops, Pricing, Approvals, Refunds, Settlements, Reports, Wallet Admin | Forbidden | Forbidden | Allowed | N/A |
| Notifications & Push Devices (`/api/v1/notifications/*`) | Own | Own | Own | N/A |

### A. Shared Auth & Notifications
- `POST /api/v1/auth/login` — `{ email, password }` -> `{ access_token, token_type, user }`. Rate-limited via `auth_rate_limits`.
- `POST /api/v1/auth/firebase` — `{ id_token }` -> verifies Firebase Google/Phone ID token (with revocation check) and issues customer session.
- `GET /api/v1/auth/me` — Authenticated user summary (`id`, `full_name`, `email`, `phone`, `role`, `is_available`).
- `GET /api/v1/notifications` — `{ unread_count, items: [...] }` (latest 50).
- `POST /api/v1/notifications/{notification_id}/read` — Marks notification read (ownership enforced).
- `PUT /api/v1/notifications/devices` — `{ token }` -> registers/updates FCM push device token for the authenticated user.
- `DELETE /api/v1/notifications/devices` — `{ token }` -> unregisters current user's push token.

### B. Customer App APIs
- **Catalog, Zones, Places & Intake**
  - `GET /api/v1/catalog/shops` — All shops with `city`, `category`, `ordering_allowed`, and `items[]`.
  - `GET /api/v1/catalog/products` — Product catalog with per-shop offers and stock availability.
  - `GET /api/v1/catalog/products/{product_id}` — Single product detail with shop offers.
  - `GET /api/v1/catalog/zones` — Configured serviceable cities and PIN codes.
  - `GET /api/v1/catalog/places` — Query params: `city`, `query`, `lat`, `lng`. Returns catalog and optional Google Places discovery entries.
  - `POST /api/v1/catalog/intake` — Multipart PDF or audio file; returns extracted editable `text` and extraction method (never attached to courier orders).
- **AI Multi-Store Shopping Search**
  - `POST /api/v1/catalog/ai-search` — `{ query, city?, delivery_pin?, lat?, lng? }` -> validated requested items, `clarifications`, multi-shop catalog matches, and a proposed basket. Falls back cleanly to local matching when AI is unconfigured/fails.
- **AI Nearest Customer-Friendly Hotel & Restaurant Search** *(Customer or Admin Bearer token)*
  - `POST /api/v1/catalog/ai-hotels` — JSON body (`HotelSearchRequest`).
  - `GET /api/v1/catalog/ai-hotels` — Equivalent query-parameter endpoint.
  - **Parameters / Body Fields:**
    - `query` (`string`, default `""` for browse mode; supports English, Tamil, and Tanglish)
    - `city` (`string`, e.g. `"Bengaluru"`), `delivery_pin` (`string | null`), `lat` (`float | null`), `lng` (`float | null`)
    - Filters: `veg_only` (`bool`), `budget_only` (`bool`), `price_tier` (`null | "budget" | "moderate" | "premium"`), `family_friendly` (`bool`), `customer_friendly` (`bool`), `open_now` (`bool`), `min_rating` (`float | null`), `max_distance_km` (`float | null`), `cuisine` (`string | null`), `category` (`null | "hotel" | "restaurant" | "cafe" | "bakery"`)
    - Controls: `sort_by` (`"smart" | "nearest" | "rating" | "customer_friendly" | "budget"`), `include_external_places` (`bool`, default `true`), `limit` (`int`, default `15`)
  - **Response (`200 OK`, `HotelSearchResponse`):**
    - `query`, `city`, `user_lat`, `user_lng`, `ai_summary`, `total_results`, `applied_filters`, `clarifications[]`, `extraction_mode` (e.g. `"local_hybrid"`), `fallback_used` (`bool`), `places_provider_status` (`"unconfigured"` / configured status)
    - `parsed_intent`: `{ raw_query, category, cuisines[], dietary, price_tier, family_friendly, customer_friendly, hygienic, ac_dining, open_now, min_rating, nearest_requested, dish_keywords[], area_hint, detected_language, summary }`
    - `results[]`: `{ id, shop_id, name, address, area, city, pin_code, category, cuisines[], lat, lng, distance_km, estimated_eta_min, rating, review_count, customer_friendly_score (0-100), price_tier, price_symbol, avg_item_price, is_veg, family_friendly, hygienic, ac_dining, dine_in, is_open, open_hours, highlights[], match_reasons[], specialties[], source ("catalog" | "places"), orderable, relevance_score, rank_score, menu_items[] }`
    - `menu_items[]`: `{ inventory_id, product_id, sku, name, unit, category, description, unit_price, available_qty, ordering_allowed, is_match }`
- **Persistent Cart & Pricing**
  - `GET /api/v1/cart` — Current cart items + live Pricing Engine breakdown.
  - `PUT /api/v1/cart/items` — `{ inventory_id, quantity }` (removes when `0`).
  - `PUT /api/v1/cart/basket` — `{ items: [{ inventory_id, quantity }] }` -> validates quote and replaces entire cart atomically.
  - `DELETE /api/v1/cart` — Clears customer cart.
- **Quote, Checkout, Tracking, Payments & Cancellation**
  - `POST /api/v1/orders/quote` — `{ items }` -> validates stock/eligibility and returns authoritative pricing + per-shop breakdown.
  - `POST /api/v1/orders/checkout` — Header `Idempotency-Key` + `{ items, delivery_pin, delivery_address, delivery_lat?, delivery_lng?, pricing_mode? }` (`PREPAID` default or `AFTER_COLLECTION`) -> atomically creates Order + N Pickups (+ Payment for `PREPAID` or DispatchJob for `AFTER_COLLECTION`) and clears cart.
  - `GET /api/v1/orders` — List customer's orders.
  - `GET /api/v1/orders/{order_id}` — Full order detail, pickups, checklist, purchases, documents, refund summary, live tracking, and decrypted `otp.customer_code` when `OUT_FOR_DELIVERY`.
  - `POST /api/v1/orders/{order_id}/otp/refresh` — Renews an expired, unverified delivery OTP for the order owner.
  - `POST /api/v1/orders/{order_id}/cancel` — `{ reason }` -> cancels eligible order, releases stock/dispatch/offer, and initiates refund if already paid.
  - `POST /api/v1/payments/razorpay/test-fixture/sign` — Signs a test-fixture payment payload when live Razorpay keys are disabled.
  - `POST /api/v1/payments/razorpay/verify` — Verifies signature & amount; transitions `PREPAID` orders to `FINDING_COURIER` and marks `AFTER_COLLECTION` final bill paid.
- **Documents (Customer-safe)**
  - `GET /api/v1/orders/{order_id}/documents` — Returns customer-safe `SHOP_RECEIPT` summaries for owned order.
  - `GET /api/v1/documents/{document_id}` — Metadata (restricted to `SHOP_RECEIPT` or own upload).
  - `GET /api/v1/documents/{document_id}/download` — Binary download (own uploads only).

### C. Courier App APIs
- **Availability, Workspace & Wallet**
  - `POST /api/v1/courier/availability` — `{ is_available }` -> updates availability.
  - `GET /api/v1/courier/workspace` — Returns courier profile, `pending_offer`, `pending_offer_order`, `active_assignment_id`, `active_order`, and deterministic `next_action` (`RESPOND_TO_OFFER`, `ARRIVE_AT_SHOP:{id}`, `RECORD_PURCHASE:{id}`, `WAIT_FOR_PRICE_REVIEW:{id}`, `CHECK_ITEMS:{id}`, `CONFIRM_PICKUP:{id}`, `WAIT_FOR_CUSTOMER_PAYMENT`, `VERIFY_OTP`, `MARK_DELIVERED`, `WAIT_FOR_OFFER`).
  - `GET /api/v1/courier/wallet` — `{ pending_paise, held_paise, settled_paise, transactions[] }`.
- **Offer Lifecycle & Live GPS**
  - `POST /api/v1/courier/offers/{offer_id}/accept` — Atomically accepts unexpired offer (`COURIER_ACCEPTED`).
  - `POST /api/v1/courier/offers/{offer_id}/decline` — Marks `DECLINED` and requeues `DispatchJob`.
  - `POST /api/v1/courier/orders/{order_id}/location` — `{ assignment_id, lat, lng, seq, recorded_at }` -> monotonic sequence/timestamp enforced (`409` on stale/mismatched).
- **Pickup Execution & Purchases**
  - `POST /api/v1/courier/orders/{order_id}/pickups/{pickup_id}/arrive` — Records courier arrival timestamp (`arrived_at`).
  - `POST /api/v1/courier/orders/{order_id}/pickups/{pickup_id}/items/{item_id}/check` — `{ is_picked }` -> toggles checklist item.
  - `POST /api/v1/courier/orders/{order_id}/pickups/{pickup_id}/purchase` — `{ actual_amount, payment_method, receipt_number?, notes?, document_id? }` -> records actual spend & variance (overspend enters `APPROVAL_REQUIRED`).
  - `POST /api/v1/courier/orders/{order_id}/pickups/{pickup_id}/confirm` — Marks pickup `PICKED_UP`; when all pickups complete, transitions to `OUT_FOR_DELIVERY`, freezes final bill (if `AFTER_COLLECTION`), and generates `DeliveryOtp`.
- **Document Scanning**
  - `POST /api/v1/documents/scan` — Multipart (`file`, `doc_type`, `order_id?`, `pickup_id?`, `purchase_id?`, `notes?`) -> stores file (max 10 MB) and extracts OCR metadata.
  - `GET /api/v1/orders/{order_id}/documents` / `GET /api/v1/documents/{document_id}` / `GET /api/v1/documents/{document_id}/download` — Assigned order access.
- **OTP Verification & Handover**
  - `POST /api/v1/courier/orders/{order_id}/otp/verify` — `{ otp }` -> checks expiry and max attempts (`5`), requires verified payment on `AFTER_COLLECTION`.
  - `POST /api/v1/courier/orders/{order_id}/deliver` — Enforces all pickups `PICKED_UP`, verified payment, and verified OTP; marks `DELIVERED`, consumes stock, releases courier, creates `Settlement`, and credits delivery earning `WalletEntry`.

### D. Admin Console APIs
- **Operations Overview & Order Control**
  - `GET /api/v1/admin/overview` — KPIs, full order queue, courier fleet states (`AVAILABLE`, `OFFER_PENDING`, `ON_DELIVERY`, `OFFLINE`), and recent 40 `OrderEvent` rows.
  - `GET /api/v1/admin/orders/{order_id}` — Detailed operational inspection of one order.
  - `POST /api/v1/admin/orders/{order_id}/reconcile-payment` — Reconcile pending/uncertain payment.
  - `POST /api/v1/admin/orders/{order_id}/requeue` — Requeue stuck `FINDING_COURIER` or `AWAITING_COURIER_ACCEPTANCE` order.
  - `POST /api/v1/admin/orders/{order_id}/cancel` — `{ reason }` -> admin cancellation releasing stock/courier and requesting refund if paid.
  - `POST /api/v1/admin/dispatch/run-once` — Execute one immediate dispatch cycle.
- **Pricing Engine**
  - `GET /api/v1/admin/pricing` — Active pricing configuration.
  - `PUT /api/v1/admin/pricing` — Update delivery fees, extra-shop surcharge, platform fee %, tax %, and free-delivery threshold.
- **Purchases, Documents, Settlements & Wallet**
  - `GET /api/v1/admin/purchases` — All shop purchases with variance.
  - `POST /api/v1/admin/purchases/{purchase_id}/approve` — Approve `APPROVAL_REQUIRED` purchase variance and release `HELD` wallet entry to `PENDING`.
  - `POST /api/v1/admin/documents/{document_id}/verify` — Verify scanned receipt/POD/KYC document.
  - `GET /api/v1/admin/settlements` — Order settlement ledger.
  - `POST /api/v1/admin/settlements/{order_id}/settle` — Mark settlement `SETTLED`.
  - `GET /api/v1/admin/wallet` — All courier wallet totals and transactions.
  - `POST /api/v1/admin/wallet/{entry_id}/settle` — Mark a `PENDING` wallet entry `SETTLED`.
  - `POST /api/v1/admin/wallet/adjustments` — `{ courier_id, amount_paise, idempotency_key, reason }` -> record audited signed adjustment.
- **Refunds, Reporting & Notification Logs**
  - `GET /api/v1/admin/refunds` — List all refund requests and processed refunds.
  - `POST /api/v1/admin/orders/{order_id}/refund` — `{ refund_type, amount_paise?, reason, approve }` -> create/process/reject full or partial refund.
  - `GET /api/v1/admin/reports` — Revenue breakdown, order status funnel, purchase variance, and per-courier metrics.
  - `GET /api/v1/admin/notifications/logs` — Recent 80 multi-channel delivery logs (`IN_APP`, `PUSH`, `SMS`, `WHATSAPP`).

### E. Payment Webhook
- `POST /api/v1/payments/razorpay/webhook` — Verifies `X-Razorpay-Signature` HMAC over raw body, deduplicates via `X-Razorpay-Event-Id` in `payment_events`, validates order & amount, and atomically verifies payment + enqueues dispatch on `payment.captured` / `order.paid`.


## Secure Authentication & Authorization Matrix

| Capability / Endpoint | Customer | Courier | Admin (MFA-verified) | Unauthenticated |
|---|---|---|---|---|
| Mobile OTP Sign-Up / Sign-In (`POST /api/v1/auth/otp/request`, `/customer/otp/verify`) | ✅ (role forced `customer`) | ❌ (use provisioned flow) | ❌ | Public (rate-limited) |
| Customer Phone Change (`POST /api/v1/auth/customer/phone/*`) | ✅ (verifies NEW number) | ❌ | ❌ | `401` |
| Courier Provisioned Enrollment (`POST /api/v1/auth/courier/enroll/*`) | ❌ | ✅ (provisioned only) | ❌ | Public (generic response) |
| Admin Cookie + CSRF + TOTP MFA (`POST /api/v1/auth/admin/mfa/*`) | `403` | `403` | ✅ (mandatory before ops) | `401` |
| Own Orders, Cart, Quotes, Receipts, Tracking, Notifications | ✅ (own only) | ❌ (`403` on customer orders) | ✅ (all orders via `/admin/*`) | `401` |
| Courier Offers, Active Pickups, Live GPS, Own Wallet | `403` | ✅ (active assignment only) | ✅ (admin oversight endpoints) | `401` |
| Provision Courier, Suspend/Restore, Role Change, Revoke Sessions, MFA Reset, Audit Logs | `403` | `403` | ✅ (fully audited) | `401` |

- **One active session per account**: Latest successful login wins atomically via `SELECT ... FOR UPDATE` on `users` + partial unique index `uq_auth_sessions_one_active_per_user`. Previous session and linked `push_devices` are immediately revoked (`X-Auth-Reason: SESSION_SUPERSEDED`).
- **Password hashing**: Argon2id (`argon2-cffi`), with automatic upgrade from legacy PBKDF2-SHA256 on successful login.
- **Admin web sessions**: `HttpOnly; SameSite=Lax; Secure` (HTTPS/prod) cookies + double-submit `X-CSRF-Token` header (zero bearer tokens in `localStorage`).
- **Mobile sessions**: Platform-backed `flutter_secure_storage` + rotating opaque refresh tokens (`POST /api/v1/auth/refresh`).
- **OTP separation**: Login/enrollment/recovery OTPs (`otp_challenges`, HMAC-scoped to `auth_otp:{purpose}:{challenge_id}`) are completely separate from Delivery OTPs (`delivery_otps`, HMAC-scoped to `delivery_otp:{order_id}`). Resending preserves `attempts_used`.
