# OneCart OMS

OneCart OMS is a multi-location consolidated delivery Order Management System monorepo featuring a **Customer Flutter app** (`com.onecart.customer`), a **Courier Flutter app** (`com.onecart.courier`), and a **React + TypeScript Admin Console**, backed by a shared **FastAPI** API, a durable PostgreSQL-backed **dispatch worker**, and **PostgreSQL** persistence.

Key highlights:
- **Multi-location consolidated orders** — 1 Order -> N distinct-shop Pickups with independent arrival, checklists, receipt scans, purchase tracking, and OTP handover.
- **Prepaid & Payment-After-Collection** — Supports both `PREPAID` checkout and receipt-backed `AFTER_COLLECTION` final billing (see [docs/customer-app-setup.md](docs/customer-app-setup.md)).
- **AI Multi-Store Search** — Natural-language shopping requests (plus private PDF/voice intake) mapped to real catalog SKUs and inventory (`POST /api/v1/catalog/ai-search`).
- **AI Nearest Customer-Friendly Hotel & Restaurant Search** — Dedicated **Hotels** tab in the Customer app backed by `POST /api/v1/catalog/ai-hotels` and `GET /api/v1/catalog/ai-hotels` with English, Tamil, and Tanglish intent parsing, Haversine distance ranking, customer-friendly score (0–100), dietary/budget/family/rating/open-now filters, optional Google Places discovery, and orderable menu items.

---

## Documentation Index

| Document | Contents |
|---|---|
| [docs/onecart-technical-design.md](docs/onecart-technical-design.md) | Technical design documentation with System Architecture, Backend Design, and PostgreSQL ER Mermaid diagrams |
| [docs/system-design-and-er.md](docs/system-design-and-er.md) | Standalone System Design (Current MVP & Target Prod), End-to-End Sequence Diagram, Order Lifecycle State Machine, and Full Backend ER Diagram |
| [docs/mvp-design.md](docs/mvp-design.md) | Complete Tech Stack Rationale, Manual-to-Digital Flow, 12+1 Module Matrix, Architecture & ER Diagrams, Role Permissions, and Full v1 API Specification |
| [docs/mvp-test-report.md](docs/mvp-test-report.md) | QA test matrix and MVP verification report |
| [docs/customer-app-setup.md](docs/customer-app-setup.md) | Customer Payment-After-Collection flow, Firebase Google/Mobile Auth & FCM push setup, AI provider config, and production hardening notes |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development setup, branch naming, Conventional Commits, and pull request guidelines |

---

## Technology Stack

| Layer | Technology |
|---|---|
| **Customer & Courier Apps** | Flutter + Dart (`apps/customer-mobile`, `apps/courier-mobile`) |
| **Admin Console** | React + TypeScript + Vite (`apps/admin-web`) |
| **Backend API & Worker** | Python 3.11+ + FastAPI + Pydantic + SQLAlchemy + Alembic + PostgreSQL-backed dispatch worker |
| **Database** | PostgreSQL 15+ (`onecart_oms` / `onecart_oms_test`) |
| **Auth & Security** | JWT access/refresh sessions, single active session per account, SMS OTP challenges, Argon2id/password hashing, mandatory Admin TOTP MFA with recovery codes, `HttpOnly` cookies + CSRF header |
| **CI** | GitHub Actions (`.github/workflows/ci.yml`) |

---

## System Architecture Overview

1. **Clients**: Customer Flutter app, Courier Flutter app, and React Admin Console communicate with the shared **FastAPI** backend over REST (`/api/v1/*`).
2. **Backend API & Services**: Handles authentication/authorization, catalog & AI search, cart/quote pricing, checkout, payment verification, multi-shop pickup tracking, OTP-verified delivery handover, notifications, and admin operations.
3. **Database**: **PostgreSQL** stores users, sessions, shops, inventory, orders, per-shop pickups, payments, dispatch jobs/offers, tracking pings, receipts, wallet entries, and audit logs (managed via **Alembic** migrations).
4. **Dispatch Worker**: `python -m app.worker` polls the durable PostgreSQL dispatch queue to issue and expire courier offers safely across restarts.

See [docs/onecart-technical-design.md](docs/onecart-technical-design.md) and [docs/system-design-and-er.md](docs/system-design-and-er.md) for full Mermaid diagrams.

---

## Prerequisites

- **Python 3.11+**
- **PostgreSQL 15+** (local service, Docker, or WSL Ubuntu)
- **Node.js 20+** and `npm` (for `apps/admin-web`)
- **Flutter SDK 3.x** (for `apps/customer-mobile` and `apps/courier-mobile`; Chrome/Edge enabled for web runs)
- **VS Code** (recommended extensions: Python, Flutter/Dart, ESLint)

---

## Project Structure

```text
onecart-oms/
|-- .env.example
|-- .gitignore
|-- CONTRIBUTING.md
|-- README.md
|-- .github/
|   `-- workflows/
|       `-- ci.yml
|-- docs/
|   |-- customer-app-setup.md
|   |-- mvp-design.md
|   |-- mvp-test-report.md
|   |-- onecart-technical-design.md
|   `-- system-design-and-er.md
|-- scripts/
|   |-- demo-three-locations.ps1
|   `-- verify-dispatch-e2e.py
|-- backend/
|   |-- alembic.ini
|   |-- pytest.ini
|   |-- requirements.txt
|   |-- alembic/
|   |   |-- env.py
|   |   |-- script.py.mako
|   |   `-- versions/
|   |       |-- 42e4c2ac794f_initial_onecart_oms_schema.py
|   |       |-- 20261218_wallet.py
|   |       |-- 20261218_push.py
|   |       |-- 20261219_supplement.py
|   |       |-- 20261219_customer_flow.py
|   |       `-- 20261220_secure_auth.py  (head)
|   |-- app/
|   |   |-- __init__.py, config.py, db.py, main.py, models.py, schemas.py, security.py, seed.py, worker.py
|   |   |-- routers/
|   |   |   `-- auth.py, catalog.py, cart.py, orders.py, payments.py, courier.py, documents.py, notifications.py, admin.py
|   |   `-- services/
|   |       `-- ai_search.py, auth_limits.py, discovery.py, dispatch.py, documents.py, identity.py, intake.py, notifications.py, orders.py, pricing.py, razorpay_client.py, refunds.py, reporting.py, serializers.py, tracking.py, wallet.py
|   `-- tests/
|       |-- auth_helpers.py
|       |-- test_admin_dispatch.py
|       |-- test_ai_chat_flow.py
|       |-- test_ai_hotel_search.py
|       |-- test_customer_flow.py
|       |-- test_health.py
|       |-- test_identity_contract.py
|       |-- test_oms_integration.py
|       |-- test_qa_matrix.py
|       `-- test_secure_auth.py
`-- apps/
    |-- admin-web/
    |   |-- .env.example
    |   |-- package.json
    |   `-- src/
    |       `-- App.tsx, OrderMap.tsx, api.ts, main.tsx, styles.css, types.ts, vite-env.d.ts
    |-- customer-mobile/
    |   |-- android/  (com.onecart.customer)
    |   |-- pubspec.yaml
    |   |-- lib/
    |   |   |-- main.dart
    |   |   `-- src/  (api_client.dart, app.dart, customer_auth.dart, mobile_push.dart, models.dart)
    |   `-- test/
    |       `-- ai_hotel_search_test.dart, api_client_test.dart, widget_test.dart
    `-- courier-mobile/
        |-- android/  (com.onecart.courier)
        |-- pubspec.yaml
        |-- lib/
        |   |-- main.dart
        |   `-- src/  (api_client.dart, app.dart, mobile_push.dart, models.dart)
        `-- test/
            `-- widget_test.dart
```

---

## VS Code Quick Start

Extract the archive and open the `onecart-oms` folder in **VS Code**.

### 1. Copy Environment Files

```powershell
if (!(Test-Path .env)) { Copy-Item .env.example .env }
if (!(Test-Path apps\admin-web\.env)) { Copy-Item apps\admin-web\.env.example apps\admin-web\.env }
```

### 2. Ensure PostgreSQL Is Running

Make sure PostgreSQL is running on `localhost:5432` with databases `onecart_oms` and `onecart_oms_test` matching `.env`.

If PostgreSQL runs inside **WSL Ubuntu** on Windows, keep it awake in a dedicated terminal:

```powershell
wsl -d Ubuntu -- bash -lc 'pg_isready; sleep infinity'
```

### 3. One-Click VS Code Tasks & Debuggers

This repo includes ready-to-use VS Code configs:
- **Tasks** (`Terminal -> Run Task...`, defined in `.vscode/tasks.json`):
  - `Backend: Install Dependencies`
  - `Backend: Migrate DB (Alembic Head)`
  - `Backend: Seed Demo Data`
  - `Backend: Run API Server (:8000)`
  - `Backend: Run Dispatch Worker`
  - `Backend: Run Pytest`
  - `Admin Web: Install Dependencies`
  - `Admin Web: Run Dev Server (:5173)`
  - `Admin Web: Production Build`
  - `Customer App: Run Web (:8081)`
  - `Customer App: Analyze & Test`
  - `Courier App: Run Web (:8082)`
  - `Courier App: Analyze & Test`
  - `OneCart: Start Core Stack (API + Worker + Admin)`
- **Debug Launchers** (`Run and Debug`, defined in `.vscode/launch.json`):
  - `FastAPI Backend (:8000)`
  - `Dispatch Worker`
  - `Customer Flutter (Web Chrome)`
  - `Courier Flutter (Web Chrome)`

### 4. Manual PowerShell Commands (5 Terminals)

**Terminal 1 — FastAPI Backend (`http://localhost:8000`)**

```powershell
cd backend
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
alembic upgrade head
python -m app.seed
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload
```

Verify: `http://localhost:8000/health` (`{"status":"ok"}`) and `http://localhost:8000/docs` (Swagger UI).

**Terminal 2 — Durable Dispatch Worker**

```powershell
cd backend
.\.venv\Scripts\Activate.ps1
python -m app.worker
```

**Terminal 3 — Admin Console (`http://localhost:5173`)**

```powershell
cd apps\admin-web
npm.cmd install
npm.cmd run dev
```

**Terminal 4 — Customer Flutter Web App (`http://localhost:8081`)**

```powershell
cd apps\customer-mobile
flutter pub get
flutter run -d chrome --web-port 8081 --dart-define=API_BASE_URL=http://localhost:8000
```

**Terminal 5 — Courier Flutter Web App (`http://localhost:8082`)**

```powershell
cd apps\courier-mobile
flutter pub get
flutter run -d chrome --web-port 8082 --dart-define=API_BASE_URL=http://localhost:8000
```

### Android Emulator Runs

Use `10.0.2.2` to reach the Windows host from an Android emulator (or your LAN IP on a physical device):

```powershell
# Customer App (com.onecart.customer)
cd apps\customer-mobile
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000

# Courier App (com.onecart.courier)
cd apps\courier-mobile
flutter run --dart-define=API_BASE_URL=http://10.0.2.2:8000
```

---

## Demo Accounts (Seeded Automatically)

Default password for all seeded accounts: **`onecart-pass`** (override via `SEED_DEMO_PASSWORD`).

| Role | Email | Notes |
|---|---|---|
| **Customer** | `customer1@onecart.local` | Asha Customer |
| **Customer** | `customer2@onecart.local` | Vikram Customer |
| **Courier** | `courier1@onecart.local` | Rohan Courier (Available by default) |
| **Courier** | `courier2@onecart.local` | Meera Courier (Offline by default) |
| **Admin** | `admin@onecart.local` | Ops Admin |

The seed script is idempotent and populates 3 partner shops + 6 customer-friendly hotels/restaurants in Bengaluru (9 shops / 32 SKUs total).

---

## Running Tests & Builds

```powershell
# Backend integration & AI hotel search suite (uses onecart_oms_test on PostgreSQL)
cd backend
.\.venv\Scripts\Activate.ps1
pytest -v

# Admin Web TypeScript + Vite production build
cd apps\admin-web
npm.cmd run build

# Customer Flutter analyze & tests
cd apps\customer-mobile
flutter analyze
flutter test

# Courier Flutter analyze & tests
cd apps\courier-mobile
flutter analyze
flutter test
```

Automated local three-location demo script (run while API and dispatch worker are up):

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\demo-three-locations.ps1
```

---

## CI/CD & Automated Dispatch

- **GitHub Actions CI ([.github/workflows/ci.yml](.github/workflows/ci.yml))** runs automatically on `push`, `pull_request`, and manual `workflow_dispatch`:
  1. `backend-tests` — PostgreSQL 16 service + `alembic upgrade head` + idempotent `python -m app.seed` (x2) + `pytest -v`.
  2. `admin-web-build` — Node 20 + `npm ci` + `npm run build` in `apps/admin-web`.
  3. `flutter-customer` — `flutter pub get`, `flutter analyze`, and `flutter test` in `apps/customer-mobile`.
  4. `flutter-courier` — `flutter pub get`, `flutter analyze`, and `flutter test` in `apps/courier-mobile`.
  5. `dispatch-e2e` — Boots FastAPI against PostgreSQL 16 and runs `scripts/verify-dispatch-e2e.py` in both offer (`--auto-accept` off) and direct-assign (`--auto-accept`) modes.
- **Admin -> Delivery Person Controls** — In the Admin Console (`Order Detail` panel), operations can inspect each courier's live status (`AVAILABLE`, `OFFER_PENDING`, `ON_DELIVERY`, `OFFLINE`), send a 120s offer (`Send Offer`), assign immediately (`Assign Directly`), trigger `Auto-Dispatch Now`, or toggle courier online/offline status from the **Couriers** tab (`POST /api/v1/admin/orders/{order_id}/assign-courier` and `POST /api/v1/admin/couriers/{courier_id}/availability`).
- **Standalone E2E Dispatch Verifier (`scripts/verify-dispatch-e2e.py`)** — Pure Python stdlib script (no extra dependencies) that verifies AI search (`dosai`, `chicken biryani`, `nearest veg hotel`), AI hotel grocery filtering (`2 milk, 1 bread`), Customer `AFTER_COLLECTION` checkout, Admin visibility, Admin courier assignment, and Courier workspace delivery offer/active order, then cancels its test order automatically on cleanup:

```powershell
python scripts/verify-dispatch-e2e.py --base-url http://127.0.0.1:8000
python scripts/verify-dispatch-e2e.py --base-url http://127.0.0.1:8000 --auto-accept
```

---

## Optional Integrations

- **AI & Voice (`AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, `TRANSCRIPTION_MODEL`)** — OpenAI-compatible structured extraction and transcription. Without credentials, deterministic local hybrid matching (English, Tamil, and Tanglish) remains active.
- **Google Places (`PLACES_API_KEY`)** — Enables external hotel/restaurant discovery alongside catalog shops.
- **Scanned PDF OCR** — PyMuPDF extracts native PDF text; optionally install `backend/tessdata/eng.traineddata` for raster-only OCR.
- **Razorpay Sandbox (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`)** — Blank keys use the signed test-fixture flow when `ALLOW_TEST_PAYMENT_FIXTURES=true`.
- **Firebase Auth & FCM Push** — See [docs/customer-app-setup.md](docs/customer-app-setup.md) for Google/Phone sign-in and push device setup.

---

## Verification Summary

- **Database & Migrations**: `alembic current` reports `20261220_secure_auth (head)`; FastAPI app import (`import app.main`) succeeded.
- **Backend Tests (`pytest -q`)**: **46 passed, 1 warning, 0 failed** (Starlette deprecation warning for `httpx`).
- **Admin Console (`apps/admin-web`)**: `npx.cmd tsc --noEmit` and `npm.cmd run build` (`tsc -b && vite build`) passed with **0 errors**.
- **Customer Flutter (`apps/customer-mobile`)**: `flutter analyze` **0 issues**; `flutter test` **6 passed, 0 failed**.
- **Courier Flutter (`apps/courier-mobile`)**: `flutter analyze` **0 issues**; `flutter test` **1 passed, 0 failed**.

---

## Screenshots

> Add captured screenshots from your local or staging environment here before public release.

| App / Console | Screenshot |
|---|---|
| Customer Mobile App (AI Search & Tracking) | _Pending_ |
| Courier Mobile App (Pickup Checklist & OTP Handover) | _Pending_ |
| Admin Web Console (Order Queue & Dispatch) | _Pending_ |

---

## Future Enhancements

- Real-time push status updates via WebSockets alongside the existing REST APIs.
- Redis + Celery background job/event bus for horizontal scaling beyond the PostgreSQL dispatch worker.
- Production reverse-proxy gateway (e.g., Caddy + NGINX) with TLS termination.
- Live verification of external SMS OTP, Razorpay sandbox/live webhooks, OpenAI-compatible AI provider, FCM push notifications, and physical-device background GPS.

---

## License

No license file has been added to this repository yet. All rights remain reserved by the repository owner until a license is selected and added.


## Secure Authentication & Authorization Setup

1. **Migration**: Run `alembic upgrade head` in `backend/` to apply `20261220_secure_auth` (adds `auth_sessions`, `otp_challenges`, `mfa_recovery_codes`, `auth_audit_logs`, and security columns on `users` and `push_devices`).
2. **Environment Configuration**: Copy `.env.example` → `.env` and configure:
   - `JWT_SECRET` & `OTP_SECRET` (independent 32+ char secrets in production)
   - `JWT_EXPIRE_MINUTES=15`, `REFRESH_TOKEN_EXPIRE_DAYS=7`
   - `REQUIRE_ADMIN_MFA=true` (mandatory TOTP enrollment + 8 single-use recovery codes)
   - `MFA_ENCRYPTION_KEY` (Fernet key in production)
   - `AUTH_COOKIE_SECURE=true` on HTTPS (`false` only for local HTTP dev)
   - `SMS_PROVIDER=http`, `SMS_PROVIDER_URL`, `SMS_PROVIDER_TOKEN` (`ALLOW_SIMULATED_SMS=false` everywhere except isolated automated tests)
3. **Sign-In Verification**:
   - **Customer**: SMS OTP (`POST /api/v1/auth/otp/request` → `/customer/otp/verify`) or email/password. Phone numbers normalized to E.164 via `phonenumbers`.
   - **Courier**: Admin provisions account (`Admin → Security & Audit → Provision Approved Courier`), courier verifies phone enrollment, suspension immediately revokes sessions without releasing active orders.
   - **Admin**: Sign in at `http://localhost:5173` → mandatory TOTP authenticator enrollment → save single-use recovery codes → access full Operations Console via `HttpOnly` cookie + CSRF header.
