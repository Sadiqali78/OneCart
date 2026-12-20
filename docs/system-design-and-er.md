# OneCart OMS — System Design, Lifecycle & Backend ER Diagram

Concise standalone reference extracted from the verified architecture specification in [mvp-design.md](mvp-design.md) and matching the real FastAPI + PostgreSQL implementation (`backend/app/models.py`, Alembic head `20261219_customer_flow`).

For the full tech stack rationale, module matrix, and complete v1 REST API specification, see [mvp-design.md](mvp-design.md). For Firebase Auth/FCM and AI provider setup, see [customer-app-setup.md](customer-app-setup.md).

---

## 1. System Design

### 1(a). Implemented Modular Monolith Runtime (Current Repo)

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

### 1(b). Target Production Deployment Architecture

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

---

## 2. End-to-End Sequence Diagram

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

## 3. Order Lifecycle State Machine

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

- **Dispatch Job (`dispatch_jobs.status`)**: `QUEUED` -> `OFFERED` -> `COMPLETED` | `CANCELLED` (requeued on decline/expiry/admin requeue).
- **Settlement (`settlements.status`)**: `PENDING` -> `SETTLED`.
- **Delivery OTP (`delivery_otps`)**: Expires after `OTP_TTL_SECONDS` (default `600s`), max `5` failed attempts; expired unverified codes can be renewed via `POST /api/v1/orders/{order_id}/otp/refresh`.

---

## 4. Full Backend ER Diagram (26 Tables)

Reflects all **26 SQLAlchemy tables** in `backend/app/models.py` (Alembic head `20261219_customer_flow`).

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

### Critical Constraints & Partial Unique Indexes
- `uq_orders_customer_idempotency`: `orders (customer_id, idempotency_key)` WHERE `idempotency_key IS NOT NULL`
- `uq_payments_original_order`: `payments (order_id)` WHERE `purchase_id IS NULL`
- `uq_courier_one_open_or_active`: `courier_offers (courier_id)` WHERE `status IN ('PENDING', 'ACCEPTED')`
- `uq_order_one_open_or_active`: `courier_offers (order_id)` WHERE `status IN ('PENDING', 'ACCEPTED')`
- `uq_shop_inventory_shop_product`: `shop_inventory (shop_id, product_id)` (`on_hand_qty >= 0`, `reserved_qty >= 0`, `on_hand_qty >= reserved_qty`, `unit_price > 0`)
- `uq_pickups_order_shop`: `pickups (order_id, shop_id)`
- `uq_cart_item_cart_inv`: `cart_items (cart_id, inventory_id)` (`quantity > 0`)
- Unique keys: `carts.customer_id`, `shop_purchases.pickup_id`, `wallet_entries.source_key`, `notifications.dedup_key`, `push_devices.token`, `users.email`, `users.firebase_uid`, `products.sku`.
