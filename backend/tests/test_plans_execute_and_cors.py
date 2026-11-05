"""
Regression tests for:
- POST /api/plans/execute previously raised NameError (undefined `cart_adapter`
  and `household_activity`), so every call returned HTTP 500.
- The household-status briefing referenced leftover loop variables
  (`prod_name`, `act`) when building the plan / fallback cards.
- CORS previously allowed any origin together with credentials.
"""

import os

os.environ.setdefault("NOVA_TEST_MODE", "1")
os.environ.setdefault("COMMERCE_MODE", "mock")

from fastapi.testclient import TestClient

from api import main
from api.main import app

client = TestClient(app)


def _simulated_product():
    return main.commerce_adapter._get_simulated_catalog("")[0]


def test_execute_plan_adds_items_to_cart_and_logs_activity():
    product = _simulated_product()
    before = len(main.audit_service.logs)

    resp = client.post(
        "/api/plans/execute",
        json={
            "meal": "Maggi 2-Minute Masala Noodles",
            "items": [{"id": product["id"], "price": 56, "quantity": 2}],
        },
    )

    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["status"] == "success"
    assert body["decision"] == "AUTO"
    assert body["action"]["cost"] == 112
    assert body["action"]["product"] == "Maggi 2-Minute Masala Noodles"

    cart_id = list(main.commerce_adapter.carts.keys())[0]
    cart = main.commerce_adapter.get_cart(cart_id)
    assert any(
        i.get("id") == product["id"] or i.get("product_id") == product["id"]
        for i in cart["items"]
    )

    assert len(main.audit_service.logs) == before + 1
    event = main.audit_service.logs[0]
    assert event["type"] == "PURCHASE"
    assert event["metadata"]["action_id"] == body["action"]["id"]
    assert event["metadata"]["cart_id"] == cart_id

    activity = client.get("/api/audit/activity", params={"limit": 5}).json()
    assert activity[0]["metadata"]["action_id"] == body["action"]["id"]


def test_execute_plan_over_limit_asks_and_handles_items_without_id():
    resp = client.post(
        "/api/plans/execute",
        json={"items": [{"price": 2000, "quantity": 1}]},
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["decision"] == "ASK"


def test_execute_plan_with_no_items():
    resp = client.post("/api/plans/execute", json={})
    assert resp.status_code == 200, resp.text
    assert resp.json()["action"]["cost"] == 0


def test_household_status_without_any_activity():
    saved = list(main.audit_service.logs)
    try:
        main.audit_service.logs = []
        resp = client.get("/api/household-status")
        assert resp.status_code == 200, resp.text
    finally:
        main.audit_service.logs = saved


def test_cors_rejects_unlisted_origin():
    resp = client.options(
        "/api/audit/activity",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "GET",
        },
    )
    assert resp.headers.get("access-control-allow-origin") is None


def test_cors_allows_local_frontend_with_credentials():
    origin = "http://localhost:3000"
    pre = client.options(
        "/api/audit/activity",
        headers={"Origin": origin, "Access-Control-Request-Method": "GET"},
    )
    assert pre.status_code == 200
    assert pre.headers.get("access-control-allow-origin") == origin

    resp = client.get(
        "/api/audit/activity", headers={"Origin": origin, "Cookie": "a=b"}
    )
    assert resp.headers.get("access-control-allow-origin") == origin
    assert resp.headers.get("access-control-allow-credentials") == "true"
