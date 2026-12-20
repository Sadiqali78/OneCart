# OneCart OMS — QA Test Report (Internal MVP Demo)

**Date:** 2026-12-20  
**Target Stack:** FastAPI + PostgreSQL (WSL Ubuntu) + SQLAlchemy + Alembic (`20261220_secure_auth`) + Dispatch Worker + React/TypeScript Admin Console (`:5173`) + Customer Flutter Web (`:8081`) + Courier Flutter Web (`:8082`)  
**Demo Order ID:** **Order #23** (2-shop Coimbatore order: *FreshMart Groceries* + *Annapoorna Pure Veg Bhavan*, Total `₹212.75`)  
**Devices Available:** Windows Desktop, Chrome 148, Edge 159 *(no physical Android device or emulator connected)*

---

## 1. Final Verdict

**Ready for internal demo** *(with test fixtures for external SMS, Razorpay sandbox, push notifications, and LLM/voice providers; physical Android GPS/Keystore/FCM checks remain unverified until an Android device is attached).*

All core MVP flows — AI chat/quote (including 2-shop plural requests & grounded Q&A), price-change confirmation, idempotent checkout, sandbox payment verification, dispatch & concurrency safety, courier acceptance, live GPS API sync, shop-by-shop pickup progress, wrong/expired/valid OTP delivery, single wallet ledger entry, RBAC, Admin mandatory TOTP MFA + cookie/CSRF, single-session latest-login-wins, and zero-error rendering across all three web UIs — passed cleanly.

---

## 2. Environment & Baseline Commands Run

| Command | Result | Notes |
|---|---|---|
| `alembic current` (in `backend/`) | **Pass** | `20261220_secure_auth (head)` |
| `python -m app.seed` (in `backend/`) | **Pass** | Idempotent; 9 shops + fuel point + 34 SKUs seeded in Coimbatore |
| `pytest -v` (in `backend/`, `onecart_oms_test` DB) | **Pass** | **44 passed, 0 failed** (1 Starlette `httpx2` deprecation warning) in `45.72s` |
| `pytest tests/test_qa_matrix.py -v` (in `backend/`) | **Pass** | **2 passed, 0 failed** in `9.21s` (**46 total backend tests passing**) |
| `npx.cmd tsc --noEmit; npm.cmd run build` (in `apps/admin-web`) | **Pass** | `0` TS errors, Vite built in `527ms` (`408.46 kB`) |
| `flutter analyze && flutter test` (in `apps/customer-mobile`) | **Pass** | `No issues found!`, **`+6: All tests passed!`** |
| `flutter analyze && flutter test` (in `apps/courier-mobile`) | **Pass** | `No issues found!`, **`+1: All tests passed!`** |
| `GET http://127.0.0.1:8000/health` | **Pass** | `HTTP 200 {"status":"ok"}` |
| Browser QA (`:5173`, `:8081`, `:8082`) | **Pass** | `0` console errors; `17/17`, `24/24`, `29/29` HTTP `200` requests |
| `flutter devices` | **Info** | Windows, Chrome 148, Edge 159 only (no Android device/emulator) |

*Note: `apps/admin-web/package.json` has `dev`, `build`, and `preview` scripts; no Jest/Vitest unit-test script is configured.*

---

## 3. Main End-to-End Demo Verification (Order #23)

| Case | Steps | Expected | Actual | Status |
|---|---|---|---|---|
| **Two-shop AI chat request** | `POST /api/v1/catalog/ai-chat` as `customer1`: `"Get 2 idlis and 1 litre of milk near me"` (Coimbatore `641002`) | Extracts `2 × Steamed Idli Plate` + `1 × Organic Milk` from 2 shops, 0 clarifications | Matched **FreshMart Groceries** (`1 × Organic Milk`, `₹65.00`) + **Annapoorna Pure Veg Bhavan** (`2 × Steamed Idli Plate`, `₹90.00`), `clarifications: []`, est. `₹212.75` | **Pass** |
| **Quote matches backend math** | `POST /api/v1/orders/quote` for the 2 items | `items + delivery + platform + tax - discount = total` | `155.00 + 45.00 + 10.00 + 2.75 - 0.00 = 212.75` (exact match) | **Pass** |
| **Checkout & idempotent retry** | `POST /api/v1/orders/checkout` twice with same `Idempotency-Key` | First creates `201`; retry returns same order ID (`200`) with 2 pickups & 1 dispatch job | First `201` (`order_id=23`), retry `200` (`order_id=23`), `2` pickups | **Pass** |
| **Sandbox payment verify & replay** | `POST /payments/razorpay/test-fixture/sign` → `/verify` twice | Moves to `FINDING_COURIER` once; replay stays idempotent | Both calls returned `FINDING_COURIER` (fixture signature, **not live Razorpay**) | **Pass (Fixture)** |
| **Courier accept & Admin view** | Assign Order #23 to Meera Courier (`auto_accept=true`) after Rohan protected in transit on Order #15 | Order shows `COURIER_ACCEPTED` with 2 pickups in Courier & Admin | `200 COURIER_ACCEPTED`, `pickups=2` in both | **Pass** |
| **Live GPS tracking sync** | Courier posts `(11.0086, 76.9516)` `seq=1`; fetch Customer & Admin order detail | Same status, lat/lng, and `last_location_at` | Customer & Admin matched identically: `(11.0086, 76.9516)`, `status_match=True`, `updated_at_match=True` | **Pass (API)** |
| **Pickup progress & OTP handover** | Confirm Pickup 1/2 → Q&A → Confirm Pickup 2/2 → wrong OTP → valid OTP → Mark Delivered | Pickup 1/2 reported live; Pickup 2/2 unlocks `OUT_FOR_DELIVERY` & 6-digit OTP; wrong OTP `400`; valid OTP `200`; `DELIVERED` | Q&A reported `"1 of 2 pickup(s) completed · Meera Courier · FreshMart Groceries"`; wrong OTP `400`; valid OTP `200`; final status **`DELIVERED`** | **Pass** |

---

## 4. Full QA Test Matrix

### A. Authentication & Permissions
| Test Case | Expected | Actual | Status |
|---|---|---|---|
| Valid & failed sign-in for Customer, Courier, Admin | Valid succeeds (Argon2id upgrade); wrong password returns `401` | Verified in `test_secure_auth.py` | **Pass** |
| Admin mandatory TOTP MFA & recovery | Blocked (`403`) until enrolled/verified; single-use recovery code resets MFA; reuse fails (`401`) | Verified in `test_secure_auth.py` (`pyotp`, Fernet encryption) | **Pass (Fixture/Lib)** |
| Admin `HttpOnly` cookie + CSRF | Refresh token omitted from JSON; unsafe cookie POST without `X-CSRF-Token` returns `403` | Verified in `test_secure_auth.py` | **Pass (HTTP TestClient)** |
| Sign-out & session expiry | Revokes active session & invalidates push token | Verified in `test_secure_auth.py` | **Pass** |
| Dual-device login (latest login wins) | Old session immediately returns `401` (`SESSION_SUPERSEDED`) & old refresh fails; concurrent dual login leaves exactly 1 `ACTIVE` session | Verified with `ThreadPoolExecutor` in `test_secure_auth.py` | **Pass** |
| Suspended courier account | Access revoked (`401`/`403`) immediately without corrupting/releasing active order | Verified in `test_secure_auth.py` | **Pass** |
| RBAC & ownership isolation | Customer→Admin `403`, cross-order `403`, cross-order AI Q&A denied, other courier wallet/order `403`, login OTP rejected on delivery OTP endpoint | Verified in `test_secure_auth.py` & live Order #23 | **Pass** |
| Real SMS OTP & Firebase Google/Phone | Live SMS delivery & Firebase ID token verification | Unconfigured in local `.env`; verified via isolated test SMS sink & mocked Firebase claims | **Blocked (Unconfigured)** |

### B. AI Chat, Search & Pricing
| Test Case | Expected | Actual | Status |
|---|---|---|---|
| Clear requests & Tamil/Tanglish/English | Accurate product/hotel matching (`dosai`, `chicken biryani`, `veg saapadu`, Tamil Unicode) | Verified in `test_ai_hotel_search.py` & `test_ai_chat_flow.py` | **Pass (Local Hybrid)** |
| Ambiguous quantities & unavailable items | Concise clarification + available produce alternatives (`dragonfruit` → `Fresh Apples`) | Verified in `test_ai_chat_flow.py` (fixed coffee/sanitizer leakage) | **Pass** |
| AI provider timeout fallback | Falls back to local deterministic search without `500` | Simulated `httpx.ReadTimeout` returned `200`, `extraction_mode=text_fallback`, 2 matched items (`test_qa_matrix.py`) | **Pass (Simulated)** |
| Grounded Q&A (`"Why is delivery ₹45?"`, `"Where is my order?"`) | Uses signed-in customer's real DB quote/order data | Verified live & in `test_ai_chat_flow.py` | **Pass** |
| Price change before checkout | `expected_total` mismatch returns `409` requiring re-confirmation | Verified live & in `test_qa_matrix.py` | **Pass** |
| Single-store vs. multi-store platform fee | Single store `platform_fee = ₹0.00`; 2+ stores `₹10.00` (+`₹15`/extra shop) | Verified live (`1 milk` → `₹0.00`; 2-shop Order #23 → `₹10.00`) | **Pass** |
| PDF & OCR & mocked voice intake | Editable extraction & text fallback | Verified in `test_oms_integration.py` (native PDF, raster OCR, mocked voice) | **Pass (Fixture/Local)** |
| Live external LLM & voice transcription | OpenAI-compatible API call | `AI_BASE_URL` / `AI_API_KEY` / `TRANSCRIPTION_MODEL` unconfigured locally | **Blocked (Unconfigured)** |

### C. Payments, Refunds & Courier Wallet
| Test Case | Expected | Actual | Status |
|---|---|---|---|
| Sandbox payment success, replay & webhook idempotency | Total matches order; enters dispatch once | Verified in `test_oms_integration.py` & live Order #23 | **Pass (Fixture)** |
| Cancellation, refunds & receipt variance | Pre-delivery cancel releases stock; overspend holds reimbursement (`APPROVAL_REQUIRED`); duplicate completion credits 1 wallet earning | Verified in `test_oms_integration.py`, `test_customer_flow.py`, `test_qa_matrix.py` | **Pass** |
| Live Razorpay sandbox checkout & webhooks | Real gateway payment capture & webhook | Blank sandbox keys in local `.env` | **Blocked (Unconfigured)** |

### D. Dispatch & Concurrency
| Test Case | Expected | Actual | Status |
|---|---|---|---|
| No courier available | Order stays `FINDING_COURIER` with `QUEUED` job | Verified in `test_qa_matrix.py` | **Pass** |
| 2 paid orders, 1 courier | 1 offered, 1 queued | Verified in `test_qa_matrix.py` | **Pass** |
| Worker restart while queued | Resumes with zero duplicate offers | Verified in `test_qa_matrix.py` | **Pass** |
| Decline cooldown & 2-courier distinct assignment | Cooldown enforced (`next_run_at > now`); after cooldown, 2 couriers get 2 distinct orders | Verified in `test_qa_matrix.py` | **Pass** |
| Simultaneous accept & expired offer late accept | Exactly 1 `ACCEPTED` offer; late accept rejected (`409`/`410`) | Verified with `ThreadPoolExecutor` in `test_qa_matrix.py` | **Pass** |
| Anti-starvation backoff & Admin manual assign | `attempt_count` ordering + `ADMIN_ACTION_NEEDED` alert + `assign-courier` & availability toggle | Verified in `test_admin_dispatch.py` | **Pass** |

### E. Tracking, Delivery & Notifications
| Test Case | Expected | Actual | Status |
|---|---|---|---|
| Deliver before all pickups | Rejected (`409`) | Verified in `test_qa_matrix.py` | **Pass** |
| Repeated pickup confirmation | Idempotent (`200`), single pickup | Verified in `test_qa_matrix.py` | **Pass** |
| Stale/delayed GPS update | Rejected (`409`) by monotonic `seq` & timestamp | Verified in `test_qa_matrix.py` | **Pass** |
| Tracking stops after `DELIVERED` | Post-delivery GPS rejected (`409`) | Verified in `test_qa_matrix.py` | **Pass** |
| Expired OTP & renewal | Expired rejected (`400`); customer `otp/refresh` issues valid new 6-digit OTP | Verified in `test_qa_matrix.py` | **Pass** |
| Repeated `Mark Delivered` | Idempotent (`200`), 1 `DELIVERY_EARNING` ledger entry | Verified in `test_qa_matrix.py` | **Pass** |
| In-app notifications & push retry/cleanup | Relevant inbox alerts created; invalid tokens deleted | Verified in `test_customer_flow.py` | **Pass (Fixture)** |
| Physical Android GPS, locked-screen GPS, FCM push | Hardware sensor & background push delivery | No Android device/emulator attached; FCM gateway unconfigured | **Blocked (No Device)** |

### F. UI & Usability (Browser Evidence)
| App / URL | Viewport(s) | Console / Network | Result |
|---|---|---|---|
| Admin Console (`http://localhost:5173`) | `767×800`, `412×900` | `0` console errors, `17/17` HTTP `200` | **Pass** |
| Customer Web (`http://localhost:8081`) | `1280×800`, `412×900` | `0` console errors, `24/24` HTTP `200` | **Pass** |
| Courier Web (`http://localhost:8082`) | `1280×800`, `412×900` | `0` console errors, `29/29` HTTP `200` | **Pass** |

---

## 5. Bugs Fixed During QA
1. **Plural quantity parsing bug** (`backend/app/services/ai_search.py`): `"Get 2 idlis and 1 litre of milk near me"` previously failed to extract `qty=2` for `idlis`. Fixed with plural-safe regex + single-number fallback.
2. **Irrelevant unavailable-item alternatives** (`backend/app/services/ai_search.py`): Fruit queries like `dragonfruit` previously included `Filter Coffee` and `Hand Sanitizer`. Restricted fruit queries to `Produce`/`Fruits` alternatives (`Fresh Apples`).
3. **Decline-cooldown test gap** (`backend/tests/test_qa_matrix.py`): Added full dispatch matrix regression test verifying no-courier, 1-courier, 2-courier, decline cooldown, worker restart, simultaneous accept, late accept, AI timeout fallback, stale GPS, OTP expiry/renewal, and duplicate delivery wallet safety.
4. *(Earlier in session)*: Single-store `platform_fee = ₹0.00`, Coimbatore zone/seed/map defaults, `ALLOW_MVP_QUICK_PICKUP` local demo toggle, Customer `Add Matched Items` unblocking, Courier auto digital receipt, `Places · Coimbatore` label fix, Argon2id/TOTP MFA/HttpOnly cookie/CSRF/single-session security layer.

## 6. Remaining Blockers / Unverified Live Integrations (Before Production)
1. **SMS provider** (`SMS_PROVIDER`, `SMS_PROVIDER_URL`, `SMS_PROVIDER_TOKEN`) — unconfigured locally.
2. **Firebase Auth & FCM push** (`FIREBASE_PROJECT_ID`, `google-services.json`, `PUSH_GATEWAY_*`) — unconfigured locally.
3. **Razorpay sandbox/live keys** (`RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`) — using test fixtures locally.
4. **External AI & transcription** (`AI_BASE_URL`, `AI_API_KEY`, `AI_MODEL`, `TRANSCRIPTION_MODEL`) — using local deterministic hybrid engine.
5. **Physical Android device testing** — locked-screen GPS, camera capture, microphone recording, hardware Keystore `flutter_secure_storage`, and background FCM push not yet tested on hardware.
6. **Production HTTPS cookies** — local HTTP uses `AUTH_COOKIE_SECURE=false`; production config strictly enforces `true`.
