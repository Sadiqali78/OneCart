# Customer app: collection, final billing and verified sign-in

The customer app now requests `pricing_mode: AFTER_COLLECTION`. Older API clients remain compatible with the existing `PREPAID` default; existing orders retain their original payment behavior.

## Customer journey

1. Sign in with Google, mobile OTP, or an existing email/password account. The server creates a private welcome notification. Demo account shortcuts require `--dart-define=ENABLE_DEMO_LOGIN=true` and are hidden by default.
2. Choose a supported city, delivery PIN and map location. Browse partner inventory or enter a shopping request. AI drafts are matched against available catalog products; unclear quantities, unavailable products and unsupported preferences require review. With a confirmed location, search validates the service area and favors nearby matching stores.
3. Review the estimate and fixed service fees, then place the order without paying. The courier assignment starts immediately.
4. Follow courier acceptance, arrival at each shop, receipt-backed purchase amounts, collection, and delivery in Orders and Alerts. Active screens poll every three seconds without overlapping refreshes. Background Android notifications use FCM when configured; polling and the durable inbox also work without push.
5. The courier marks arrival, attaches a receipt, records the actual shop amount, and checks every product before confirming pickup. Higher-than-estimated purchases need operations review. Receipt amounts cannot be silently overwritten. Customer cancellation is blocked after a purchase is recorded; operations handles these cases.
6. After every pickup is complete, the server freezes the final product subtotal, preserves the quoted delivery/platform fees and service tax, and creates one payment for the final amount. The quoted delivery discount is already included in the delivery fee. The original estimate stays visible.
7. The customer explicitly reviews and pays the final bill. Delivery handover requires verified payment and the delivery OTP. Expired delivery codes can be renewed by the order's customer; unexpired codes are reused, and verified/consumed codes cannot be renewed.

Arrival is a courier-reported action, not a GPS geofence attestation. Existing location tracking provides the courier position separately. The catalog still determines what can be fulfilled: arbitrary external shops, unknown products, fuel and prescription fulfillment are not supported.

## Backend setup

From `backend`, using the project's Python environment:

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m alembic upgrade head
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Run `python -m app.worker` in a second terminal for dispatch and queued push delivery. The migration `20261219_customer_flow` adds verified identity IDs, shared sign-in counters, original estimates, finalization timestamps and shop-arrival timestamps. It preserves existing orders.

Set `FIREBASE_PROJECT_ID` and supply Application Default Credentials to the backend. For local development, `GOOGLE_APPLICATION_CREDENTIALS` may point to a private service-account JSON file outside this repository. The service account needs Firebase Authentication access for token/revocation checks and permission to send FCM messages. Enable the corresponding APIs in that project. Never place service-account credentials or an AI secret in the app.

The server uses Firebase Admin SDK verification with revocation checking on every Firebase-authenticated request. Only verified Google and phone identities may create customer accounts. Roles come from the database. An existing email/mobile account is not automatically linked to a new Firebase identity; linking accounts is a separate, currently unsupported workflow. The Flutter Firebase SDK retains the provider session and refreshes its ID token. Legacy password tokens remain in memory.

Email/password login allows 10 attempts per normalized account per five minutes; all sign-in routes share a limit of 60 attempts per connecting IP per five minutes. Counters are stored in PostgreSQL and work across API workers. Configure trusted proxy forwarding explicitly in deployment so the connecting address is meaningful.

Set `ENVIRONMENT=production` in deployment. Startup rejects development JWT/OTP secrets and enabled payment fixtures, and requires gateway credentials. Automatic demo seeding is disabled in production. Deploy against a clean production database or explicitly retire any existing demo accounts: disabling seeding does not delete accounts already created. Use independent secrets, configured HTTPS origins and an HTTPS API URL. Customer Android release builds disallow cleartext HTTP; debug builds retain local HTTP access.

## Firebase customer app setup

1. Register Android package `com.onecart.customer` in Firebase. Configure the app's signing-certificate SHA-1/SHA-256 fingerprints. Enable Google and Phone providers, SMS regions/billing as needed, and authorized web domains if testing the web login.
2. Download the matching `google-services.json` to `apps/customer-mobile/android/app/`. The Gradle plugin is applied when that file exists, providing native resources for background notifications. Keep the file out of source control.
3. Provide the public application identifiers below through a local `firebase-config.json` (ignored by Git). Use the web OAuth client ID for `GOOGLE_WEB_CLIENT_ID` even when building Android. Values must all belong to the same project as the server and the Android config file.

```json
{
  "API_BASE_URL": "https://your-api.example.com",
  "PUSH_API_KEY": "your-firebase-public-api-key",
  "PUSH_APP_ID": "your-firebase-app-id",
  "PUSH_PROJECT_ID": "your-firebase-project-id",
  "PUSH_SENDER_ID": "your-project-number",
  "GOOGLE_WEB_CLIENT_ID": "your-web-oauth-client.apps.googleusercontent.com",
  "FIREBASE_AUTH_DOMAIN": "your-project.firebaseapp.com"
}
```

```powershell
cd apps\customer-mobile
flutter pub get
flutter run --dart-define-from-file=firebase-config.json
```

Accept notification permission on Android. The app registers the device after sign-in, refreshes its registration when the token changes, and removes/rotates it at logout. Notification taps refresh the inbox and orders. If `PUSH_GATEWAY_URL` is set, the existing authenticated gateway is used; otherwise `FIREBASE_PROJECT_ID` enables direct FCM delivery. Failed sends stay queued, and unregistered devices are removed. Delivery is retried and may be repeated after a partial failure. The durable inbox is the authoritative history. Web and iOS background push are not implemented here.

The current integration follows the official [Flutter Google sign-in](https://firebase.google.com/docs/auth/flutter/federated-auth), [phone authentication](https://firebase.google.com/docs/auth/flutter/phone-auth), [server ID-token verification](https://firebase.google.com/docs/auth/admin/verify-id-tokens), and [Android Firebase setup](https://firebase.google.com/docs/android/setup) guides.

## AI configuration and verification

Use the existing `AI_BASE_URL`, `AI_API_KEY` and `AI_MODEL` to connect an OpenAI-compatible pretrained model. No custom model was trained during these changes. The server parses structured output and resolves suggestions against the catalog; the model never sets the final price or places an order. With missing credentials, malformed model output or a provider outage, conservative local catalog extraction remains available. English number words one through ten are supported locally. Voice transcription requires `TRANSCRIPTION_MODEL`; multilingual behavior depends on the configured provider and needs acceptance testing with actual customer requests.

Automated checks cover legacy ordering, three-shop final billing both below and above the free-delivery threshold, receipt and price-review gates, payment replay, ownership checks, expired delivery-code renewal, identity-provider policy, sign-in rate limits, push retries and invalid-device cleanup. Provider boundaries are mocked. Real Google sign-in, SMS, push delivery and payment capture require configured accounts and an Android device acceptance run before launch.

During this session the backend Firebase Admin SDK download was declined. The dependency is declared in `backend/requirements.txt`; installing it and configuring Firebase are still required for live Google/mobile sign-in and direct FCM. No private credentials were changed.
