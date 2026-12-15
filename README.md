# Operations MCP Server (`ops-mcp-server`)

Model Context Protocol (MCP) server (`stdio` and `streamable-HTTP`) connecting the standalone [Service Desk](https://github.com/Manthan-Kansagara/service-desk) and [RAG Knowledge Assistant](https://github.com/Manthan-Kansagara/rag-knowledge-assistant) services behind typed read-only and approval-gated tool contracts.

> **Unified Cloud Evolution:** To eliminate free-tier cold-start delays and separate logins across services, this MCP tool layer is also embedded directly at `/mcp` inside [AI Ops Copilot](https://github.com/Manthan-Kansagara/ai-ops-copilot) ([Live Demo](https://ai-ops-copilot-xi.vercel.app/)).

## Tools Implemented

### Read-Only Tools (4)
- `ping_services` — Checks upstream connectivity and authentication status for Service Desk and RAG Knowledge Assistant.
- `list_service_requests` — Lists service tickets with status, priority, and pagination controls (non-internal fields only).
- `get_service_request` — Reads one service ticket plus its public comments (`is_internal` staff notes stay excluded).
- `search_knowledge_base` — Queries shared knowledge base documents only (`visibility=shared`), returning grounded answers and citations.

### Approval-Gated Write Tools (2)
- `post_service_desk_reply` — Posts a public reply comment (`is_internal=false`) onto a Service Desk ticket. Requires a non-empty `approval_reference`; calls without a valid reference are rejected with `403`.
- `update_service_desk_request` — Updates ticket status/priority/assignment after verifying `approval_reference` (`403` when missing).

## Auth, Privacy & Error Handling

- **Upstream Auth & Silent Refresh:** Logs into each upstream service using scoped service credentials and transparently refreshes expired tokens on `401`.
- **Privacy Boundaries:** Read tools never expose private user RAG documents (`shared` documents only) and never expose internal Service Desk notes (`is_internal=false` only).
- **Safe Error Envelope:** Network timeouts, missing credentials, and HTTP failures map to structured error payloads without leaking tokens or passwords.

## Run Locally & Test

```powershell
uv sync
uv run pytest -v
```

*(Automated tests verify all **5** test cases using mocked upstream transports: token caching + `401` retry, timeout/credential error mapping, read-only tools, grounded/abstained KB search, and approval-reference write gating.)*

To run the server over `streamable-HTTP`:

```powershell
$env:SERVICE_DESK_BASE_URL = "http://127.0.0.1:8001"
$env:RAG_BASE_URL = "http://127.0.0.1:8002"
$env:MCP_TRANSPORT = "streamable-http"
$env:MCP_PORT = "8010"
uv run ops-mcp-server
```
