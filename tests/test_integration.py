"""Integration test — full happy path against a live UCP merchant server.

Requires: UCP flower shop server running on localhost:8182
  cd ~/project/lisa-ucp-samples/rest/python/server
  uv run server.py --products_db_path=/tmp/ucp_test/products.db \
    --transactions_db_path=/tmp/ucp_test/transactions.db --port=8182
"""

import os
import uuid

import httpx
import pytest

from src.bridge import UcpBridge

MERCHANT_URL = os.environ.get("UCP_MERCHANT_URL", "http://localhost:8182")


def server_available() -> bool:
    try:
        r = httpx.get(f"{MERCHANT_URL}/.well-known/ucp", timeout=2)
        return r.status_code == 200
    except Exception:
        return False


pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(not server_available(), reason="UCP merchant server not running"),
]


@pytest.fixture
async def bridge():
    b = UcpBridge(MERCHANT_URL)
    yield b
    await b.close()


def fresh_meta() -> dict:
    """Generate meta with fresh idempotency key each call."""
    return {
        "ucp-agent": {"profile": "https://lisa.test/profile.json"},
        "idempotency-key": str(uuid.uuid4()),
    }


class TestHappyPath:
    """Full checkout flow: discover → create → update → discount → fulfillment → complete."""

    async def test_discover(self, bridge):
        result = await bridge.discover()
        assert result["ucp"]["version"] == "2026-01-11"
        handlers = result["payment"]["handlers"]
        handler_ids = [h["id"] for h in handlers]
        assert "shop_pay" in handler_ids

    async def test_full_checkout_flow(self, bridge):
        # --- Step 1: Create checkout (Red Rose) ---
        checkout = {
            "line_items": [
                {"item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1}
            ],
            "currency": "USD",
            "buyer": {"full_name": "John Doe", "email": "john.doe@example.com"},
            "payment": {
                "instruments": [],
                "handlers": [{"id": "shop_pay", "name": "dev.shopify.shop_pay"}],
            },
        }
        created = await bridge.create_checkout(fresh_meta(), checkout)
        session_id = created["id"]
        assert session_id
        assert created["status"] == "ready_for_complete"
        li1_id = created["line_items"][0]["id"]
        total = next(t["amount"] for t in created["totals"] if t["type"] == "total")
        assert total == 3500  # $35.00

        # --- Step 2: Add Ceramic Pot (full replace) ---
        update_body = {
            "id": session_id,
            "line_items": [
                {"id": li1_id, "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
                {"item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2},
            ],
            "currency": "USD",
            "payment": {"instruments": [], "handlers": []},
        }
        updated = await bridge.update_checkout(fresh_meta(), session_id, update_body)
        assert len(updated["line_items"]) == 2
        total = next(t["amount"] for t in updated["totals"] if t["type"] == "total")
        assert total == 6500  # $35 + $30

        li2_id = updated["line_items"][1]["id"]

        # --- Step 3: Apply 10% discount ---
        discount_body = {
            "id": session_id,
            "line_items": [
                {"id": li1_id, "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
                {"id": li2_id, "item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2},
            ],
            "currency": "USD",
            "payment": {"instruments": [], "handlers": []},
            "discounts": {"codes": ["10OFF"]},
        }
        discounted = await bridge.update_checkout(fresh_meta(), session_id, discount_body)
        total = next(t["amount"] for t in discounted["totals"] if t["type"] == "total")
        assert total == 5850  # $65 - 10% = $58.50

        # --- Step 4: Trigger fulfillment (buyer required for address lookup) ---
        fulfill_body = {
            "id": session_id,
            "line_items": [
                {"id": li1_id, "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
                {"id": li2_id, "item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2},
            ],
            "currency": "USD",
            "buyer": {"full_name": "John Doe", "email": "john.doe@example.com"},
            "payment": {"instruments": [], "handlers": []},
            "fulfillment": {"methods": [{"type": "shipping"}]},
        }
        with_fulfillment = await bridge.update_checkout(fresh_meta(), session_id, fulfill_body)
        destinations = with_fulfillment["fulfillment"]["methods"][0]["destinations"]
        assert len(destinations) > 0
        dest_id = destinations[0]["id"]

        # --- Step 5: Select destination ---
        dest_body = {
            "id": session_id,
            "line_items": [
                {"id": li1_id, "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
                {"id": li2_id, "item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2},
            ],
            "currency": "USD",
            "payment": {"instruments": [], "handlers": []},
            "fulfillment": {
                "methods": [{"type": "shipping", "selected_destination_id": dest_id}]
            },
        }
        with_dest = await bridge.update_checkout(fresh_meta(), session_id, dest_body)
        groups = with_dest["fulfillment"]["methods"][0]["groups"]
        assert len(groups) > 0

        # --- Step 6: Select shipping option ---
        option_body = {
            "id": session_id,
            "line_items": [
                {"id": li1_id, "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
                {"id": li2_id, "item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2},
            ],
            "currency": "USD",
            "payment": {"instruments": [], "handlers": []},
            "fulfillment": {
                "methods": [
                    {
                        "type": "shipping",
                        "selected_destination_id": dest_id,
                        "groups": [{"selected_option_id": "std-ship"}],
                    }
                ]
            },
        }
        with_option = await bridge.update_checkout(fresh_meta(), session_id, option_body)
        total = next(t["amount"] for t in with_option["totals"] if t["type"] == "total")
        assert total == 5850  # free shipping

        # --- Step 7: Complete checkout ---
        complete_body = {
            "payment_data": {
                "id": "instr_card",
                "handler_id": "shop_pay",
                "type": "card",
                "billing_address": {
                    "street_address": "123 Main St",
                    "address_locality": "Anytown",
                    "address_region": "CA",
                    "address_country": "US",
                    "postal_code": "12345",
                },
                "credential": {"type": "token", "token": "success_token"},
                "brand": "Visa",
                "last_digits": "4242",
                "handler_name": "shop_pay",
            },
            "risk_signals": {"ip": "127.0.0.1", "browser": "lisa-ucp-mcp"},
        }
        completed = await bridge.complete_checkout(fresh_meta(), session_id, complete_body)
        assert completed["status"] == "completed"
        assert completed["order"]["id"]
        assert completed["order"]["permalink_url"]
