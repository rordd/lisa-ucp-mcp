# lisa-ucp-mcp

UCP (Universal Commerce Protocol) MCP Bridge for Lisa AI agent.

Translates between UCP REST merchants and MCP (Model Context Protocol) transport,
enabling Lisa to interact with UCP-compliant shopping services via standard MCP tool calls.

## Architecture

```
Lisa (LLM) → MCP tools/call → lisa-ucp-mcp → REST API → UCP Merchant Server
```

## MCP Tools (per UCP OpenRPC spec)

| Tool | Description |
|------|-------------|
| `discover` | Discover merchant capabilities via `/.well-known/ucp` |
| `create_checkout` | Create a new checkout session |
| `get_checkout` | Get checkout session by ID |
| `update_checkout` | Update checkout (full replace) |
| `complete_checkout` | Complete checkout and pay |
| `cancel_checkout` | Cancel checkout session |

## Quick Start

```bash
# 1. Start a UCP merchant server (e.g., flower shop sample)
cd ~/project/lisa-ucp-samples/rest/python/server
uv run server.py --products_db_path=/tmp/ucp_test/products.db \
  --transactions_db_path=/tmp/ucp_test/transactions.db --port=8182

# 2. Run tests
cd ~/project/lisa-ucp-mcp
uv run pytest tests/ -v
```

## Related Repos

- [lisa-ucp-sdk](https://github.com/rordd/lisa-ucp-sdk) — UCP Python SDK (upstream fork)
- [lisa-ucp-samples](https://github.com/rordd/lisa-ucp-samples) — UCP sample servers (upstream fork)
- [Lisa](https://github.com/rordd/lisa) — Lisa AI agent (ZeroClaw fork)

## Spec References

- [UCP Specification](https://ucp.dev/specification/overview)
- [OpenRPC Schema](https://ucp.dev/2026-01-23/services/shopping/openrpc.json)
- [UCP GitHub](https://github.com/Universal-Commerce-Protocol/ucp)

## License

Apache License 2.0
