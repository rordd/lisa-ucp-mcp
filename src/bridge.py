"""UCP REST Bridge — transport-agnostic core.

Converts MCP tool call params into UCP REST API calls.
No SDK dependency. Pure dict pass-through.
"""

import uuid

import httpx


class UcpBridge:
    """Translates MCP tool params → UCP REST calls for a single merchant."""

    def __init__(self, merchant_url: str):
        self.merchant_url = merchant_url.rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(base_url=self.merchant_url)
        return self._client

    async def close(self):
        if self._client and not self._client.is_closed:
            await self._client.aclose()

    def _headers(self, meta: dict | None = None) -> dict:
        """Build required UCP HTTP headers from MCP meta object."""
        meta = meta or {}
        ucp_agent = meta.get("ucp-agent", {})
        profile = (
            ucp_agent.get("profile", "https://agent.example/profile")
            if isinstance(ucp_agent, dict)
            else "https://agent.example/profile"
        )
        return {
            "UCP-Agent": f'profile="{profile}"',
            "Request-Signature": meta.get("request-signature", "mcp-bridge"),
            "Idempotency-Key": meta.get("idempotency-key", str(uuid.uuid4())),
            "Request-Id": str(uuid.uuid4()),
            "Content-Type": "application/json",
        }

    async def discover(self) -> dict:
        """GET /.well-known/ucp — discover merchant capabilities."""
        client = await self._get_client()
        r = await client.get("/.well-known/ucp", headers=self._headers())
        r.raise_for_status()
        return r.json()

    async def create_checkout(self, meta: dict, checkout: dict) -> dict:
        """POST /checkout-sessions"""
        client = await self._get_client()
        r = await client.post(
            "/checkout-sessions", headers=self._headers(meta), json=checkout
        )
        r.raise_for_status()
        return r.json()

    async def get_checkout(self, meta: dict, checkout_id: str) -> dict:
        """GET /checkout-sessions/{id}"""
        client = await self._get_client()
        r = await client.get(
            f"/checkout-sessions/{checkout_id}", headers=self._headers(meta)
        )
        r.raise_for_status()
        return r.json()

    async def update_checkout(
        self, meta: dict, checkout_id: str, checkout: dict
    ) -> dict:
        """PUT /checkout-sessions/{id}"""
        client = await self._get_client()
        r = await client.put(
            f"/checkout-sessions/{checkout_id}",
            headers=self._headers(meta),
            json=checkout,
        )
        r.raise_for_status()
        return r.json()

    async def complete_checkout(
        self, meta: dict, checkout_id: str, payment_body: dict
    ) -> dict:
        """POST /checkout-sessions/{id}/complete

        payment_body must contain: {payment_data: {...}, risk_signals: {...}}
        """
        client = await self._get_client()
        r = await client.post(
            f"/checkout-sessions/{checkout_id}/complete",
            headers=self._headers(meta),
            json=payment_body,
        )
        r.raise_for_status()
        return r.json()

    async def cancel_checkout(self, meta: dict, checkout_id: str) -> dict:
        """POST /checkout-sessions/{id}/cancel (NOT DELETE)"""
        client = await self._get_client()
        r = await client.post(
            f"/checkout-sessions/{checkout_id}/cancel",
            headers=self._headers(meta),
        )
        r.raise_for_status()
        return r.json()
