"""Unit tests for UcpBridge — mock HTTP, no server needed."""

import uuid
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from src.bridge import UcpBridge


@pytest.fixture
def bridge():
    return UcpBridge("http://merchant.test:8182")


class TestHeaders:
    """Verify MCP meta → REST headers mapping."""

    def test_default_headers(self, bridge):
        headers = bridge._headers()
        assert 'profile="https://agent.example/profile"' in headers["UCP-Agent"]
        assert headers["Request-Signature"] == "mcp-bridge"
        assert headers["Content-Type"] == "application/json"
        # Idempotency-Key and Request-Id should be UUIDs
        uuid.UUID(headers["Idempotency-Key"])
        uuid.UUID(headers["Request-Id"])

    def test_meta_ucp_agent_profile(self, bridge):
        meta = {
            "ucp-agent": {"profile": "https://lisa.example/profile.json"},
            "idempotency-key": "test-key-123",
            "request-signature": "sig-abc",
        }
        headers = bridge._headers(meta)
        assert 'profile="https://lisa.example/profile.json"' in headers["UCP-Agent"]
        assert headers["Idempotency-Key"] == "test-key-123"
        assert headers["Request-Signature"] == "sig-abc"

    def test_meta_none_uses_defaults(self, bridge):
        headers = bridge._headers(None)
        assert "UCP-Agent" in headers
        assert "Idempotency-Key" in headers

    def test_meta_ucp_agent_as_string(self, bridge):
        headers = bridge._headers({"ucp-agent": "not-a-dict"})
        assert 'profile="https://agent.example/profile"' in headers["UCP-Agent"]


class TestDiscover:
    """GET /.well-known/ucp"""

    @pytest.mark.asyncio
    async def test_discover_calls_correct_url(self, bridge):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"ucp": {"version": "2026-01-11"}}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        result = await bridge.discover()

        mock_client.get.assert_called_once()
        url = mock_client.get.call_args[0][0]
        assert url == "/.well-known/ucp"
        assert result["ucp"]["version"] == "2026-01-11"


class TestCreateCheckout:
    """POST /checkout-sessions"""

    @pytest.mark.asyncio
    async def test_create_sends_post_with_checkout_body(self, bridge):
        meta = {"ucp-agent": {"profile": "https://test/p"}}
        checkout = {
            "line_items": [{"item": {"id": "rose"}, "quantity": 1}],
            "currency": "USD",
            "payment": {"instruments": []},
        }

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"id": "session-1", "status": "ready_for_complete"}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        result = await bridge.create_checkout(meta, checkout)

        mock_client.post.assert_called_once()
        call_args = mock_client.post.call_args
        assert call_args[0][0] == "/checkout-sessions"
        assert call_args[1]["json"] == checkout
        assert "UCP-Agent" in call_args[1]["headers"]


class TestGetCheckout:
    """GET /checkout-sessions/{id}"""

    @pytest.mark.asyncio
    async def test_get_checkout_by_id(self, bridge):
        mock_resp = MagicMock()
        mock_resp.json.return_value = {"id": "session-1", "status": "ready_for_complete"}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        result = await bridge.get_checkout({}, "session-1")

        mock_client.get.assert_called_once()
        assert "/checkout-sessions/session-1" in mock_client.get.call_args[0][0]
        assert result["id"] == "session-1"


class TestUpdateCheckout:
    """PUT /checkout-sessions/{id} — full replace."""

    @pytest.mark.asyncio
    async def test_update_sends_put_with_id_in_url(self, bridge):
        meta = {}
        checkout = {
            "id": "session-1",
            "line_items": [{"id": "li-1", "item": {"id": "rose"}, "quantity": 1}],
            "currency": "USD",
            "payment": {"instruments": []},
        }

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"id": "session-1"}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.put.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        await bridge.update_checkout(meta, "session-1", checkout)

        call_args = mock_client.put.call_args
        assert call_args[0][0] == "/checkout-sessions/session-1"
        assert call_args[1]["json"]["id"] == "session-1"
        assert len(call_args[1]["json"]["line_items"]) == 1


class TestCompleteCheckout:
    """POST /checkout-sessions/{id}/complete — payment_data + risk_signals."""

    @pytest.mark.asyncio
    async def test_complete_sends_payment_data(self, bridge):
        meta = {"idempotency-key": "idem-123"}
        payment_body = {
            "payment_data": {
                "id": "instr_1",
                "handler_id": "shop_pay",
                "type": "card",
                "credential": {"type": "token", "token": "success_token"},
            },
            "risk_signals": {"ip": "127.0.0.1"},
        }

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": "completed", "order": {"id": "ord-1"}}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        result = await bridge.complete_checkout(meta, "session-1", payment_body)

        call_args = mock_client.post.call_args
        assert "/session-1/complete" in call_args[0][0]
        body = call_args[1]["json"]
        assert "payment_data" in body
        assert body["payment_data"]["handler_id"] == "shop_pay"
        assert result["status"] == "completed"


class TestCancelCheckout:
    """POST /checkout-sessions/{id}/cancel (NOT DELETE)."""

    @pytest.mark.asyncio
    async def test_cancel_is_post_not_delete(self, bridge):
        meta = {"idempotency-key": "idem-456"}

        mock_resp = MagicMock()
        mock_resp.json.return_value = {"status": "canceled"}
        mock_resp.raise_for_status = MagicMock()

        mock_client = AsyncMock()
        mock_client.post.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        await bridge.cancel_checkout(meta, "session-1")

        mock_client.post.assert_called_once()
        assert "/session-1/cancel" in mock_client.post.call_args[0][0]


class TestErrorHandling:
    """Error paths."""

    @pytest.mark.asyncio
    async def test_http_error_propagates(self, bridge):
        mock_resp = MagicMock()
        mock_resp.raise_for_status.side_effect = httpx.HTTPStatusError(
            "404", request=MagicMock(), response=MagicMock()
        )

        mock_client = AsyncMock()
        mock_client.get.return_value = mock_resp
        mock_client.is_closed = False
        bridge._client = mock_client

        with pytest.raises(httpx.HTTPStatusError):
            await bridge.get_checkout({}, "nonexistent")


class TestPathTraversal:
    """Prevent SSRF via malicious checkout IDs."""

    @pytest.mark.asyncio
    async def test_rejects_path_traversal(self, bridge):
        with pytest.raises(ValueError, match="Invalid resource ID"):
            await bridge.get_checkout({}, "../../admin/delete")

    @pytest.mark.asyncio
    async def test_rejects_slashes(self, bridge):
        with pytest.raises(ValueError, match="Invalid resource ID"):
            await bridge.get_checkout({}, "session/../../etc/passwd")

    @pytest.mark.asyncio
    async def test_rejects_empty(self, bridge):
        with pytest.raises(ValueError, match="Invalid resource ID"):
            await bridge.get_checkout({}, "")

    def test_allows_valid_uuid(self, bridge):
        from src.bridge import UcpBridge
        UcpBridge._validate_id("550e8400-e29b-41d4-a716-446655440000")

    def test_allows_alphanumeric_with_hyphens(self, bridge):
        from src.bridge import UcpBridge
        UcpBridge._validate_id("session-123_abc")
