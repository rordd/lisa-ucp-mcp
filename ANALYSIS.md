# UCP MCP Bridge — 스펙 + 코드 교차 분석

## 소스

1. **OpenRPC 스펙**: `https://ucp.dev/2026-01-23/services/shopping/openrpc.json`
2. **서버 코드**: `rest/python/server/` (FastAPI, SDK v0.1.0 `2023-01-11` 태그)
3. **Happy Path**: `rest/python/client/flower_shop/sample_output/happy_path_dialog.md`
4. **UCP 스펙**: `https://ucp.dev/specification/overview`

---

## REST ↔ MCP 매핑 (검증 완료)

### 1. create_checkout

| | REST | MCP (OpenRPC) |
|---|---|---|
| **Method** | `POST /checkout-sessions` | `create_checkout` |
| **Headers** | `UCP-Agent`, `Request-Signature`, `Idempotency-Key`, `Request-Id` | `params.meta` |
| **Body** | `{line_items, currency, payment, buyer?, discounts?, fulfillment?}` | `params.checkout` (동일 구조) |
| **Response** | `CheckoutResponse` (201) | `result` (동일 구조) |

**서버 필수 필드 (CheckoutCreateRequest):**
- `line_items`: `[{item: {id: str}, quantity: int}]` ← item.id만 필수, title은 optional
- `currency`: `"USD"`
- `payment`: `{instruments?: [], handlers?: []}` ← 비어있어도 OK

**Happy path 실제 body:**
```json
{
  "line_items": [{"item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1}],
  "buyer": {"full_name": "John Doe", "email": "john.doe@example.com"},
  "currency": "USD",
  "payment": {"instruments": [], "handlers": [...discovered handlers...]}
}
```

### 2. update_checkout

| | REST | MCP (OpenRPC) |
|---|---|---|
| **Method** | `PUT /checkout-sessions/{id}` | `update_checkout` |
| **Path param** | `{id}` in URL | `params.id` (top-level) |
| **Body** | `{id, line_items, currency, payment, ...}` | `params.checkout` |

**⚠️ 핵심: update는 FULL REPLACE**
- body에 `id` 필드 필수 (CheckoutUpdateRequest.id)
- `line_items`에 기존 아이템도 포함해야 함 (partial update 아님)
- 기존 line_item은 서버가 부여한 `id`를 포함해야 함
- 새 line_item은 `id` 없이 보냄

**Happy path Step 2 (아이템 추가) 실제 body:**
```json
{
  "id": "$CHECKOUT_ID",
  "line_items": [
    {"id": "$LINE_ITEM_1_ID", "item": {"id": "bouquet_roses", "title": "Red Rose"}, "quantity": 1},
    {"item": {"id": "pot_ceramic", "title": "Ceramic Pot"}, "quantity": 2}
  ],
  "currency": "USD",
  "payment": {"instruments": [], "handlers": []}
}
```

**Happy path Step 3 (할인 적용) 실제 body:**
```json
{
  "id": "$CHECKOUT_ID",
  "line_items": [... 기존 전부 ...],
  "currency": "USD",
  "payment": {"instruments": [], "handlers": []},
  "discounts": {"codes": ["10OFF"]}
}
```

**Happy path Step 4-6 (배송) 실제 body:**
```json
{
  "id": "$CHECKOUT_ID",
  "line_items": [... 기존 전부 ...],
  "currency": "USD",
  "payment": {"instruments": [], "handlers": []},
  "fulfillment": {
    "methods": [{"type": "shipping"}]                         // Step 4: trigger
    // → 서버가 destinations, groups 반환
    "methods": [{"type": "shipping", "selected_destination_id": "addr_1"}]  // Step 5
    // → 서버가 options 반환
    "methods": [..., "groups": [{"selected_option_id": "std-ship"}]]        // Step 6
  }
}
```

### 3. complete_checkout

| | REST | MCP (OpenRPC) |
|---|---|---|
| **Method** | `POST /checkout-sessions/{id}/complete` | `complete_checkout` |
| **Path param** | `{id}` | `params.id` |
| **Body** | `{payment_data: {...}, risk_signals: {...}}` | `params.checkout` |
| **Extra** | — | `params.idempotency_key` (필수) |

**⚠️ complete body는 checkout 객체가 아님!**

서버 시그니처: `complete_checkout(checkout_id, payment_data: dict, risk_signals: dict)`

**Happy path Step 7 실제 body:**
```json
{
  "payment_data": {
    "id": "instr_my_card",
    "handler_id": "shop_pay",        // ← 여기서 handler 선택
    "type": "card",
    "billing_address": {...},
    "credential": {"type": "token", "token": "success_token"},
    "brand": "Visa",
    "last_digits": "4242",
    "handler_name": "mock_payment_handler"
  },
  "risk_signals": {
    "ip": "127.0.0.1",
    "browser": "python-httpx"
  }
}
```

### 4. get_checkout

| | REST | MCP |
|---|---|---|
| **Method** | `GET /checkout-sessions/{id}` | `get_checkout` |
| **Params** | `{id}` in URL | `params.meta` + `params.id` |

### 5. cancel_checkout

| | REST | MCP |
|---|---|---|
| **Method** | `POST /checkout-sessions/{id}/cancel` | `cancel_checkout` |
| **Params** | `{id}` in URL | `params.meta` + `params.id` |

**⚠️ REST에서는 DELETE가 아니라 POST /cancel!** (generated_routes 확인)

---

## MCP 바인딩 핵심 규칙

### meta 구조 (모든 호출 필수)
```json
{
  "ucp-agent": {"profile": "https://agent.example/profiles/agent.json"},
  "idempotency-key": "uuid"
}
```

### REST 헤더 → MCP params 매핑
| REST Header | MCP param |
|---|---|
| `UCP-Agent: profile="..."` | `meta.ucp-agent.profile` |
| `Idempotency-Key` | `meta.idempotency-key` |
| `Request-Id` | JSON-RPC `id` 필드 |
| `Request-Signature` | `meta.request-signature` (또는 별도 인증) |

### MCP 호출 예시
```json
{
  "jsonrpc": "2.0",
  "method": "create_checkout",
  "params": {
    "meta": {
      "ucp-agent": {"profile": "https://agent.example/profile"},
      "idempotency-key": "550e8400-..."
    },
    "checkout": {
      "line_items": [{"item": {"id": "bouquet_roses"}, "quantity": 1}],
      "currency": "USD",
      "payment": {"instruments": []}
    }
  },
  "id": 1
}
```

---

## 이전 구현의 오류 목록

1. ❌ `cancel` = `DELETE` → 실제는 `POST /cancel`
2. ❌ `update` body에 `id` 필드 누락 → 필수
3. ❌ `update`에서 partial update 시도 → full replace 필수
4. ❌ `complete` body를 checkout 객체로 보냄 → `payment_data` + `risk_signals`
5. ❌ REST 필수 헤더 누락 → `UCP-Agent`, `Request-Signature`, `Idempotency-Key`, `Request-Id` 전부 필요
6. ❌ line_items 구조 오류 → `{item: {id, title?}, quantity}` (product_id 아님)
7. ❌ totals 파싱 오류 → 배열 `[{type, amount}]` 구조 (딕셔너리 아님)
