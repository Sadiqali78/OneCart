"""Stdlib-only E2E verifier for OneCart OMS AI search and Admin -> Courier dispatch."""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
import uuid
from typing import Any


class CheckFailure(RuntimeError):
    """Raised when an E2E assertion fails."""


def request_json(
    base_url: str,
    method: str,
    path: str,
    *,
    body: dict[str, Any] | None = None,
    token: str | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 20.0,
) -> tuple[int, Any]:
    url = f"{base_url.rstrip('/')}{path}"
    req_headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if token:
        req_headers["Authorization"] = f"Bearer {token}"
    if headers:
        req_headers.update(headers)

    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            payload = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            payload = raw
        return exc.code, payload


def login(base_url: str, email: str, password: str) -> dict[str, Any]:
    status, data = request_json(
        base_url,
        "POST",
        "/api/v1/auth/login",
        body={"email": email, "password": password},
    )
    if status != 200 or not isinstance(data, dict) or not data.get("access_token"):
        raise CheckFailure(f"Login failed for {email}: HTTP {status} -> {data}")
    return data


def record_result(results: list[tuple[str, bool, str]], name: str, ok: bool, detail: str) -> None:
    results.append((name, ok, detail))
    label = "PASS" if ok else "FAIL"
    print(f"[{label}] {name}: {detail}")


def verify_ai_endpoints(base_url: str, customer_token: str, results: list[tuple[str, bool, str]]) -> None:
    # 1. Tanglish synonym: "dosai" -> Dosa items
    status, dosai = request_json(
        base_url,
        "POST",
        "/api/v1/catalog/ai-search",
        token=customer_token,
        body={"query": "dosai", "city": "Coimbatore"},
    )
    matched_dosai = [m.get("product_name", "") for m in (dosai or {}).get("matched_items", [])] if status == 200 else []
    ok = status == 200 and any("dosa" in name.lower() for name in matched_dosai)
    record_result(results, "AI search 'dosai'", ok, f"HTTP {status}, matched={matched_dosai[:4]}")

    # 2. Strict protein filter: "chicken biryani" -> only chicken biryani
    status, cb = request_json(
        base_url,
        "POST",
        "/api/v1/catalog/ai-search",
        token=customer_token,
        body={"query": "chicken biryani", "city": "Coimbatore"},
    )
    matched_cb = [m.get("product_name", "") for m in (cb or {}).get("matched_items", [])] if status == 200 else []
    bad_cb = [
        name for name in matched_cb
        if any(w in name.lower() for w in ("mutton", "veg", "paneer", "kuska"))
    ]
    ok = status == 200 and bool(matched_cb) and not bad_cb
    record_result(
        results,
        "AI search 'chicken biryani' strict filter",
        ok,
        f"HTTP {status}, matched={matched_cb}, unwanted={bad_cb}",
    )

    # 3. Clean clarifications: "nearest veg hotel"
    status, nvh = request_json(
        base_url,
        "POST",
        "/api/v1/catalog/ai-search",
        token=customer_token,
        body={"query": "nearest veg hotel", "city": "Coimbatore"},
    )
    clars = (nvh or {}).get("clarifications", []) if status == 200 else []
    noisy = [c for c in clars if "hotel" in c.lower() and "confirm preferences" in c.lower() or "nearest" in c.lower() and "confirm preferences" in c.lower()]
    ok = status == 200 and not noisy
    record_result(results, "AI search 'nearest veg hotel' clean clarifications", ok, f"HTTP {status}, clarifications={clars[:3]}")

    # 4. AI hotel search: "nearest veg hotel"
    status, hotels = request_json(
        base_url,
        "POST",
        "/api/v1/catalog/ai-hotels",
        token=customer_token,
        body={"query": "nearest veg hotel", "city": "Coimbatore", "lat": 11.0168, "lng": 76.9558},
    )
    h_results = (hotels or {}).get("results", []) if status == 200 else []
    non_veg = [h.get("name") for h in h_results if not h.get("is_veg", False)]
    ok = status == 200 and bool(h_results) and not non_veg
    record_result(results, "AI hotels 'nearest veg hotel'", ok, f"HTTP {status}, count={len(h_results)}, non_veg={non_veg}")

    # 5. AI hotel search rejects pure grocery list ("2 milk, 1 bread")
    status, grocery_hotels = request_json(
        base_url,
        "POST",
        "/api/v1/catalog/ai-hotels",
        token=customer_token,
        body={"query": "2 milk, 1 bread", "city": "Coimbatore"},
    )
    g_results = (grocery_hotels or {}).get("results", []) if status == 200 else []
    g_clars = " ".join((grocery_hotels or {}).get("clarifications", [])) if status == 200 else ""
    ok = status == 200 and len(g_results) == 0 and bool(g_clars)
    record_result(
        results,
        "AI hotels rejects grocery query '2 milk, 1 bread'",
        ok,
        f"HTTP {status}, count={len(g_results)}, clarification={g_clars[:120]}",
    )


def choose_courier(overview: dict[str, Any]) -> tuple[dict[str, Any] | None, bool]:
    """Pick an AVAILABLE courier, or an OFFLINE courier (flagged to temporarily toggle online)."""
    couriers = overview.get("couriers", [])
    for c in couriers:
        if c.get("state") == "AVAILABLE":
            return c, False
    for c in couriers:
        if c.get("state") == "OFFLINE":
            return c, True
    return None, False


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify OneCart OMS AI search and Admin -> Courier dispatch E2E.")
    parser.add_argument("--base-url", default="http://127.0.0.1:8000", help="FastAPI base URL")
    parser.add_argument("--password", default="onecart-pass", help="Demo user password")
    parser.add_argument("--customer-email", default="customer1@onecart.local")
    parser.add_argument("--admin-email", default="admin@onecart.local")
    parser.add_argument("--courier-password", default=None, help="Courier password (defaults to --password)")
    parser.add_argument("--auto-accept", action="store_true", help="Assign courier with auto_accept=true")
    parser.add_argument("--skip-ai", action="store_true", help="Skip AI search/hotel checks")
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    courier_password = args.courier_password or args.password
    results: list[tuple[str, bool, str]] = []
    created_order_id: int | None = None
    toggled_courier_id: int | None = None
    admin_token: str | None = None

    try:
        # 1. Health check
        status, health = request_json(base_url, "GET", "/health")
        ok = status == 200 and isinstance(health, dict) and health.get("status") == "ok"
        record_result(results, "Health check", ok, f"HTTP {status} -> {health}")
        if not ok:
            raise CheckFailure("Backend health check failed")

        # 2. Authenticate customer & admin
        customer_auth = login(base_url, args.customer_email, args.password)
        customer_token = customer_auth["access_token"]
        admin_auth = login(base_url, args.admin_email, args.password)
        admin_token = admin_auth["access_token"]
        record_result(results, "Auth (customer & admin)", True, f"Logged in {args.customer_email} and {args.admin_email}")

        # 3. AI checks
        if not args.skip_ai:
            verify_ai_endpoints(base_url, customer_token, results)

        # 4. Find one orderable catalog item
        status, shops = request_json(base_url, "GET", "/api/v1/catalog/shops", token=customer_token)
        if status != 200 or not isinstance(shops, list):
            raise CheckFailure(f"Catalog shops failed: HTTP {status} -> {shops}")
        inv_item = None
        for shop in shops:
            if not shop.get("ordering_allowed", False):
                continue
            for item in shop.get("items", []):
                if item.get("ordering_allowed", False) and item.get("available_qty", 0) >= 1:
                    inv_item = item
                    break
            if inv_item is not None:
                break
        if inv_item is None:
            raise CheckFailure("No orderable in-stock catalog item found")

        # 5. Customer places AFTER_COLLECTION order
        idem_key = f"e2e-dispatch-{uuid.uuid4().hex}"
        status, order = request_json(
            base_url,
            "POST",
            "/api/v1/orders/checkout",
            token=customer_token,
            headers={"Idempotency-Key": idem_key},
            body={
                "pricing_mode": "AFTER_COLLECTION",
                "items": [{"inventory_id": inv_item["inventory_id"], "quantity": 1}],
                "delivery_pin": "641002",
                "delivery_address": "E2E Dispatch Test Address, RS Puram, Coimbatore",
                "delivery_lat": 11.0168,
                "delivery_lng": 76.9558,
            },
        )
        if status not in (200, 201) or not isinstance(order, dict) or not order.get("id"):
            raise CheckFailure(f"Checkout failed: HTTP {status} -> {order}")
        created_order_id = int(order["id"])
        record_result(
            results,
            "Customer checkout (AFTER_COLLECTION)",
            True,
            f"HTTP {status}, order_id={created_order_id}, status={order.get('status')}",
        )

        # 6. Admin sees new order in overview
        status, overview = request_json(base_url, "GET", "/api/v1/admin/overview", token=admin_token)
        if status != 200 or not isinstance(overview, dict):
            raise CheckFailure(f"Admin overview failed: HTTP {status} -> {overview}")
        order_ids = [o.get("id") for o in overview.get("orders", [])]
        in_overview = created_order_id in order_ids
        record_result(results, "Admin sees order in overview", in_overview, f"order_id={created_order_id} present={in_overview}")

        # 7. Pick a courier (mark offline courier online temporarily if none AVAILABLE)
        courier, needs_online = choose_courier(overview)
        if courier is None:
            record_result(
                results,
                "Select available courier",
                False,
                f"No AVAILABLE or OFFLINE courier found: {overview.get('couriers', [])}",
            )
            raise CheckFailure("No free courier available for non-destructive E2E assignment")
        courier_id = int(courier["id"])
        courier_email = courier["email"]
        if needs_online:
            status, toggled = request_json(
                base_url,
                "POST",
                f"/api/v1/admin/couriers/{courier_id}/availability",
                token=admin_token,
                body={"is_available": True},
            )
            if status != 200:
                raise CheckFailure(f"Failed to set courier {courier_id} available: HTTP {status} -> {toggled}")
            toggled_courier_id = courier_id
            record_result(results, "Admin toggles courier online", True, f"{courier_email} -> is_available=True")

        # 8. Admin assigns order to courier
        status, assigned = request_json(
            base_url,
            "POST",
            f"/api/v1/admin/orders/{created_order_id}/assign-courier",
            token=admin_token,
            body={"courier_id": courier_id, "force": False, "auto_accept": args.auto_accept},
        )
        expected_status = "COURIER_ACCEPTED" if args.auto_accept else "AWAITING_COURIER_ACCEPTANCE"
        actual_status = assigned.get("status") if isinstance(assigned, dict) else None
        ok_assign = status == 200 and actual_status == expected_status
        record_result(
            results,
            f"Admin assign-courier (auto_accept={args.auto_accept})",
            ok_assign,
            f"HTTP {status}, courier={courier_email}, status={actual_status} (expected {expected_status})",
        )

        # 9. Courier sees offer or active order in workspace
        courier_auth = login(base_url, courier_email, courier_password)
        courier_token = courier_auth["access_token"]
        status, workspace = request_json(base_url, "GET", "/api/v1/courier/workspace", token=courier_token)
        if status != 200 or not isinstance(workspace, dict):
            raise CheckFailure(f"Courier workspace failed: HTTP {status} -> {workspace}")
        if args.auto_accept:
            active_id = (workspace.get("active_order") or {}).get("id")
            ok_ws = active_id == created_order_id
            record_result(
                results,
                "Courier workspace shows active order",
                ok_ws,
                f"active_order_id={active_id}, next_action={workspace.get('next_action')}",
            )
        else:
            offer_order_id = (workspace.get("pending_offer_order") or {}).get("id")
            ok_ws = offer_order_id == created_order_id
            record_result(
                results,
                "Courier workspace shows pending offer",
                ok_ws,
                f"pending_offer_order_id={offer_order_id}, next_action={workspace.get('next_action')}",
            )

    except CheckFailure as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
    finally:
        # Always clean up the test order and restore courier availability
        if admin_token and created_order_id is not None:
            c_status, c_resp = request_json(
                base_url,
                "POST",
                f"/api/v1/admin/orders/{created_order_id}/cancel",
                token=admin_token,
                body={"reason": "E2E dispatch verification cleanup"},
            )
            ok_clean = c_status == 200
            print(f"[CLEANUP] Cancel order #{created_order_id}: HTTP {c_status}" + ("" if ok_clean else f" -> {c_resp}"))
        if admin_token and toggled_courier_id is not None:
            r_status, r_resp = request_json(
                base_url,
                "POST",
                f"/api/v1/admin/couriers/{toggled_courier_id}/availability",
                token=admin_token,
                body={"is_available": False},
            )
            print(
                f"[CLEANUP] Restore courier #{toggled_courier_id} offline: HTTP {r_status}"
                + ("" if r_status == 200 else f" -> {r_resp}")
            )

    passed = sum(1 for _, ok, _ in results if ok)
    failed = sum(1 for _, ok, _ in results if not ok)
    print(f"\nSummary: {passed} passed, {failed} failed (total {len(results)})")
    return 0 if results and failed == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
