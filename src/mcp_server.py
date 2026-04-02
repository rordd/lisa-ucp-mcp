#!/usr/bin/env python3
"""UCP MCP Server — stdio transport.

Exposes a UCP REST merchant as MCP tools per the official OpenRPC spec.
Usage: python -m src.mcp_server --merchant http://localhost:8182
"""

import argparse
import asyncio
import json
import sys
from typing import TYPE_CHECKING

from .bridge import UcpBridge

# --- MCP Tool Definitions (per UCP OpenRPC 2026-01-23) ---

TOOLS = [
    {
        "name": "discover",
        "description": "Discover merchant capabilities, payment handlers, and service endpoints via /.well-known/ucp",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "create_checkout",
        "description": "Create a new checkout session",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {
                    "type": "object",
                    "description": "Request metadata (ucp-agent, idempotency-key)",
                },
                "checkout": {
                    "type": "object",
                    "description": "Checkout payload: {line_items, currency, payment, buyer?, discounts?, fulfillment?}",
                },
            },
            "required": ["meta", "checkout"],
        },
    },
    {
        "name": "get_checkout",
        "description": "Get checkout session by ID",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {"type": "object"},
                "id": {"type": "string", "description": "Checkout session ID"},
            },
            "required": ["meta", "id"],
        },
    },
    {
        "name": "update_checkout",
        "description": "Update checkout session (full replace — must include all line_items, currency, payment)",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {"type": "object"},
                "id": {"type": "string", "description": "Checkout session ID"},
                "checkout": {
                    "type": "object",
                    "description": "Full checkout object (id, line_items, currency, payment required)",
                },
            },
            "required": ["meta", "id", "checkout"],
        },
    },
    {
        "name": "complete_checkout",
        "description": "Complete checkout and process payment",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {
                    "type": "object",
                    "description": "Must include idempotency-key",
                },
                "id": {"type": "string", "description": "Checkout session ID"},
                "checkout": {
                    "type": "object",
                    "description": "Payment completion: {payment_data: {...}, risk_signals: {...}}",
                },
            },
            "required": ["meta", "id", "checkout"],
        },
    },
    {
        "name": "cancel_checkout",
        "description": "Cancel a checkout session",
        "inputSchema": {
            "type": "object",
            "properties": {
                "meta": {
                    "type": "object",
                    "description": "Must include idempotency-key",
                },
                "id": {"type": "string", "description": "Checkout session ID"},
            },
            "required": ["meta", "id"],
        },
    },
]


# --- MCP Protocol Handling ---


def _send(msg: dict):
    """Write a JSON-RPC message to stdout with Content-Length header."""
    out = json.dumps(msg)
    sys.stdout.write(f"Content-Length: {len(out.encode('utf-8'))}\r\n\r\n{out}")
    sys.stdout.flush()


def _respond(msg_id, result):
    _send({"jsonrpc": "2.0", "id": msg_id, "result": result})


def _error(msg_id, code, message):
    _send({"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}})


async def _handle_tool_call(bridge: UcpBridge, name: str, args: dict) -> dict:
    """Dispatch MCP tool call to bridge method."""
    meta = args.get("meta", {})

    if name == "discover":
        return await bridge.discover()
    elif name == "create_checkout":
        return await bridge.create_checkout(meta, args["checkout"])
    elif name == "get_checkout":
        return await bridge.get_checkout(meta, args["id"])
    elif name == "update_checkout":
        return await bridge.update_checkout(meta, args["id"], args["checkout"])
    elif name == "complete_checkout":
        return await bridge.complete_checkout(meta, args["id"], args["checkout"])
    elif name == "cancel_checkout":
        return await bridge.cancel_checkout(meta, args["id"])
    else:
        raise ValueError(f"Unknown tool: {name}")


async def _handle_request(bridge: UcpBridge, req: dict):
    """Handle a single JSON-RPC request."""
    method = req.get("method")
    msg_id = req.get("id")
    params = req.get("params", {})

    if method == "initialize":
        _respond(msg_id, {
            "protocolVersion": "2024-11-05",
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {
                "name": "ucp-mcp-bridge",
                "version": "0.1.0",
            },
        })
    elif method == "notifications/initialized":
        pass  # no response
    elif method == "tools/list":
        _respond(msg_id, {"tools": TOOLS})
    elif method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        try:
            result = await _handle_tool_call(bridge, name, args)
            _respond(msg_id, {
                "content": [
                    {"type": "text", "text": json.dumps(result, ensure_ascii=False)}
                ]
            })
        except Exception as e:
            _respond(msg_id, {
                "content": [{"type": "text", "text": f"Error: {e}"}],
                "isError": True,
            })
    elif method == "ping":
        _respond(msg_id, {})
    else:
        if msg_id is not None:
            _error(msg_id, -32601, f"Method not found: {method}")


_MAX_CONTENT_LENGTH = 10 * 1024 * 1024  # 10MB


async def _read_line(reader: asyncio.StreamReader) -> str:
    """Read a line from async stdin, return as string."""
    data = await reader.readline()
    return data.decode("utf-8")


async def _read_exact(reader: asyncio.StreamReader, n: int) -> str:
    """Read exactly n bytes from async stdin (robust, handles short reads)."""
    buf = b""
    while len(buf) < n:
        chunk = await reader.read(n - len(buf))
        if not chunk:
            raise EOFError("stdin closed mid-message")
        buf += chunk
    return buf.decode("utf-8")


async def run(merchant_url: str):
    """Main loop — read JSON-RPC from async stdin, dispatch to bridge."""
    bridge = UcpBridge(merchant_url)

    # Wrap stdin as async StreamReader
    loop = asyncio.get_event_loop()
    reader = asyncio.StreamReader()
    transport, _ = await loop.connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin.buffer
    )

    content_length = None

    try:
        while True:
            line = await _read_line(reader)
            if not line:
                break

            if content_length is None:
                stripped = line.strip()
                if stripped.lower().startswith("content-length:"):
                    try:
                        content_length = int(stripped.split(":", 1)[1].strip())
                    except ValueError:
                        sys.stderr.write(f"Invalid Content-Length: {stripped}\n")
                        continue
                    if content_length > _MAX_CONTENT_LENGTH:
                        sys.stderr.write(
                            f"Content-Length {content_length} exceeds max {_MAX_CONTENT_LENGTH}\n"
                        )
                        content_length = None
                        continue
                continue

            if line.strip() == "":
                try:
                    body = await _read_exact(reader, content_length)
                except EOFError as e:
                    sys.stderr.write(f"Read error: {e}\n")
                    break
                content_length = None
                try:
                    req = json.loads(body)
                    await _handle_request(bridge, req)
                except json.JSONDecodeError as e:
                    sys.stderr.write(f"JSON parse error: {e}\n")
                except Exception as e:
                    sys.stderr.write(f"Request handler error: {e}\n")
                continue
    finally:
        transport.close()
        await bridge.close()


def main():
    parser = argparse.ArgumentParser(description="UCP MCP Bridge Server")
    parser.add_argument(
        "--merchant",
        required=True,
        help="UCP merchant REST endpoint (e.g. http://localhost:8182)",
    )
    args = parser.parse_args()
    asyncio.run(run(args.merchant))


if __name__ == "__main__":
    main()
