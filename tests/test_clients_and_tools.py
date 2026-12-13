import json
from typing import Any

import httpx
import pytest

from ops_mcp_server.clients import (
    RagAssistantClient,
    ServiceDeskClient,
    UpstreamServiceError,
)
from ops_mcp_server.config import Settings
from ops_mcp_server.server import create_mcp_server


def _extract_json_result(raw: Any) -> dict[str, Any]:
    """Normalize FastMCP call_tool output across tuple/list returns."""
    if isinstance(raw, tuple) and len(raw) == 2 and isinstance(raw[1], dict):
        return dict(raw[1])
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, list) and raw:
        first = raw[0]
        if hasattr(first, "text"):
            return dict(json.loads(first.text))
    raise AssertionError(f"Unexpected call_tool output: {raw!r}")


@pytest.mark.asyncio
async def test_authenticated_client_caches_token_and_retries_on_401() -> None:
    login_calls = 0
    seen_auth_headers: list[str | None] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal login_calls
        if request.url.path == "/api/v1/auth/login":
            login_calls += 1
            return httpx.Response(200, json={"access_token": f"token-{login_calls}"})
        if request.url.path == "/api/v1/requests":
            seen_auth_headers.append(request.headers.get("Authorization"))
            if (
                request.headers.get("Authorization") == "Bearer token-1"
                and len(seen_auth_headers) == 2
            ):
                return httpx.Response(
                    401, json={"error": {"code": "EXPIRED", "message": "Expired"}}
                )
            return httpx.Response(200, json={"items": [], "total": 0})
        return httpx.Response(404)

    client = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="bot@example.com",
        password="SecretPassword123!",
        transport=httpx.MockTransport(handler),
    )
    try:
        await client.list_requests()
        await client.list_requests()
    finally:
        await client.aclose()

    assert login_calls == 2
    assert seen_auth_headers == ["Bearer token-1", "Bearer token-1", "Bearer token-2"]


@pytest.mark.asyncio
async def test_client_maps_timeout_and_missing_credentials_without_leaking_secrets() -> None:
    def timeout_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out")

    secret = "SuperSecretPassword999!"
    client = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="bot@example.com",
        password=secret,
        transport=httpx.MockTransport(timeout_handler),
    )
    try:
        with pytest.raises(UpstreamServiceError) as exc_info:
            await client.list_requests()
        assert exc_info.value.code == "UPSTREAM_TIMEOUT"
        assert secret not in exc_info.value.message
    finally:
        await client.aclose()

    no_creds = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="",
        password="",
        transport=httpx.MockTransport(timeout_handler),
    )
    try:
        with pytest.raises(UpstreamServiceError) as missing_exc:
            await no_creds.list_requests()
        assert missing_exc.value.code == "MISSING_SERVICE_CREDENTIALS"
    finally:
        await no_creds.aclose()


@pytest.mark.asyncio
async def test_mcp_tools_list_and_read_only_execution() -> None:
    ticket_id = "11111111-2222-3333-4444-555555555555"

    def sd_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/health":
            return httpx.Response(200, json={"status": "ok", "database": "ok"})
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "sd-tok"})
        if request.url.path == "/api/v1/requests":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": ticket_id,
                            "title": "VPN access broken",
                            "status": "open",
                            "priority": "high",
                            "category": "network",
                            "created_at": "2026-12-13T10:00:00Z",
                        }
                    ],
                    "total": 1,
                },
            )
        if request.url.path == f"/api/v1/requests/{ticket_id}":
            return httpx.Response(
                200,
                json={
                    "id": ticket_id,
                    "title": "VPN access broken",
                    "description": "Cannot connect to office VPN.",
                    "status": "open",
                    "priority": "high",
                    "category": "network",
                    "created_at": "2026-12-13T10:00:00Z",
                },
            )
        if request.url.path == f"/api/v1/requests/{ticket_id}/comments":
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "c-public",
                            "author_id": "u-1",
                            "body": "Public reply",
                            "is_internal": False,
                            "created_at": "2026-12-13T10:05:00Z",
                        },
                        {
                            "id": "c-secret",
                            "author_id": "admin-1",
                            "body": "Internal admin investigation note",
                            "is_internal": True,
                            "created_at": "2026-12-13T10:06:00Z",
                        },
                    ],
                    "total": 2,
                },
            )
        return httpx.Response(404, json={"error": {"code": "NOT_FOUND", "message": "Not found"}})

    def rag_handler(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused")

    sd = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(sd_handler),
    )
    rag = RagAssistantClient(
        service_name="rag-knowledge-assistant",
        base_url="https://rag.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(rag_handler),
    )
    mcp = create_mcp_server(settings=Settings(), service_desk=sd, rag_assistant=rag)

    try:
        tools = await mcp.list_tools()
        by_name = {t.name: t for t in tools}
        read_tools = {
            "ping_services",
            "list_service_requests",
            "get_service_request",
            "search_knowledge_base",
        }
        side_effect_tools = {
            "post_service_desk_reply",
            "update_service_desk_request",
        }
        assert set(by_name.keys()) == read_tools | side_effect_tools
        for name in read_tools:
            ann = by_name[name].annotations
            assert ann is not None
            assert ann.readOnlyHint is True
            assert ann.destructiveHint is False
        for name in side_effect_tools:
            ann = by_name[name].annotations
            assert ann is not None
            assert ann.readOnlyHint is False
            assert ann.destructiveHint is True

        ping = _extract_json_result(await mcp.call_tool("ping_services", {}))
        assert ping["services"]["service_desk"]["ok"] is True
        assert ping["services"]["rag_knowledge_assistant"]["ok"] is False
        assert ping["services"]["rag_knowledge_assistant"]["code"] == "UPSTREAM_UNAVAILABLE"

        listed = _extract_json_result(
            await mcp.call_tool("list_service_requests", {"status": "open", "limit": 10})
        )
        assert listed["ok"] is True
        assert listed["total"] == 1
        assert listed["items"][0]["id"] == ticket_id

        detail = _extract_json_result(
            await mcp.call_tool("get_service_request", {"request_id": ticket_id})
        )
        assert detail["ok"] is True
        assert [c["id"] for c in detail["request"]["comments"]] == ["c-public"]

        bad_id = _extract_json_result(
            await mcp.call_tool("get_service_request", {"request_id": "not-a-uuid"})
        )
        assert bad_id["ok"] is False
        assert bad_id["error"]["code"] == "INVALID_UUID"
    finally:
        await sd.aclose()
        await rag.aclose()


@pytest.mark.asyncio
async def test_search_knowledge_base_grounded_abstained_and_error_cases() -> None:
    captured_requests: list[dict[str, Any]] = []

    def rag_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "rag-tok"})
        if request.url.path == "/api/v1/knowledge/search":
            body = json.loads(request.content.decode("utf-8"))
            captured_requests.append(body)
            if "unknown" in body["query"]:
                return httpx.Response(
                    200,
                    json={
                        "query": body["query"],
                        "abstained": True,
                        "answer": "I could not find an answer.",
                        "citations": [],
                        "latency_ms": 12,
                    },
                )
            if "down" in body["query"]:
                return httpx.Response(
                    503,
                    json={"error": {"code": "AI_UNAVAILABLE", "message": "Embedder sleeping."}},
                )
            return httpx.Response(
                200,
                json={
                    "query": body["query"],
                    "abstained": False,
                    "answer": "Credits above $100 require admin approval [1].",
                    "citations": [
                        {
                            "index": 1,
                            "chunk_id": "chk-1",
                            "document_id": "doc-1",
                            "document_title": "Credit Policy",
                            "page_number": 1,
                            "snippet": "Credits above $100 require admin approval.",
                            "score": 0.91,
                        }
                    ],
                    "latency_ms": 48,
                },
            )
        return httpx.Response(404)

    sd = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
    )
    rag = RagAssistantClient(
        service_name="rag-knowledge-assistant",
        base_url="https://rag.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(rag_handler),
    )
    mcp = create_mcp_server(settings=Settings(), service_desk=sd, rag_assistant=rag)

    try:
        hit = _extract_json_result(
            await mcp.call_tool(
                "search_knowledge_base",
                {"query": "What is the credit limit?", "top_k": 99, "include_answer": True},
            )
        )
        assert hit["ok"] is True
        assert hit["abstained"] is False
        assert hit["citations"][0]["document_title"] == "Credit Policy"
        assert captured_requests[0]["top_k"] == 10

        abstain = _extract_json_result(
            await mcp.call_tool("search_knowledge_base", {"query": "unknown internal policy"})
        )
        assert abstain["ok"] is True
        assert abstain["abstained"] is True
        assert abstain["citations"] == []

        short_err = _extract_json_result(
            await mcp.call_tool("search_knowledge_base", {"query": "hi"})
        )
        assert short_err["ok"] is False
        assert short_err["error"]["code"] == "INVALID_QUERY"

        down_err = _extract_json_result(
            await mcp.call_tool("search_knowledge_base", {"query": "service down check"})
        )
        assert down_err["ok"] is False
        assert down_err["error"]["code"] == "AI_UNAVAILABLE"
    finally:
        await sd.aclose()
        await rag.aclose()


@pytest.mark.asyncio
async def test_side_effect_tools_require_approval_validate_inputs_and_succeed() -> None:
    ticket_id = "11111111-2222-3333-4444-555555555555"
    write_requests: list[tuple[str, str, dict[str, Any]]] = []

    def sd_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/v1/auth/login":
            return httpx.Response(200, json={"access_token": "sd-tok"})
        if (
            request.url.path == f"/api/v1/requests/{ticket_id}/comments"
            and request.method == "POST"
        ):
            body = json.loads(request.content.decode("utf-8"))
            write_requests.append(("POST", request.url.path, body))
            return httpx.Response(
                201,
                json={
                    "id": "comment-1",
                    "request_id": ticket_id,
                    "body": body["body"],
                    "is_internal": body["is_internal"],
                    "created_at": "2026-12-13T11:00:00Z",
                },
            )
        if request.url.path == f"/api/v1/requests/{ticket_id}" and request.method == "PATCH":
            body = json.loads(request.content.decode("utf-8"))
            write_requests.append(("PATCH", request.url.path, body))
            return httpx.Response(
                200,
                json={
                    "id": ticket_id,
                    "title": "VPN access broken",
                    "status": body.get("status", "in_progress"),
                    "priority": body.get("priority", "high"),
                    "category": body.get("category", "network"),
                    "updated_at": "2026-12-13T11:01:00Z",
                },
            )
        return httpx.Response(404)

    sd = ServiceDeskClient(
        service_name="service-desk",
        base_url="https://sd.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(sd_handler),
    )
    rag = RagAssistantClient(
        service_name="rag-knowledge-assistant",
        base_url="https://rag.example.test",
        email="bot@example.com",
        password="pass",
        transport=httpx.MockTransport(lambda _r: httpx.Response(200, json={"status": "ok"})),
    )
    mcp = create_mcp_server(settings=Settings(), service_desk=sd, rag_assistant=rag)

    try:
        # Unapproved calls (blank approval_reference) must be rejected with zero HTTP calls.
        denied_reply = _extract_json_result(
            await mcp.call_tool(
                "post_service_desk_reply",
                {
                    "request_id": ticket_id,
                    "body": "Trying without approval",
                    "approval_reference": "  ",
                },
            )
        )
        assert denied_reply["ok"] is False
        assert denied_reply["error"]["code"] == "APPROVAL_REQUIRED"

        denied_update = _extract_json_result(
            await mcp.call_tool(
                "update_service_desk_request",
                {
                    "request_id": ticket_id,
                    "approval_reference": "",
                    "status": "resolved",
                },
            )
        )
        assert denied_update["ok"] is False
        assert denied_update["error"]["code"] == "APPROVAL_REQUIRED"
        assert write_requests == []

        # Validation failures must also stop before sending HTTP writes.
        bad_enum = _extract_json_result(
            await mcp.call_tool(
                "update_service_desk_request",
                {
                    "request_id": ticket_id,
                    "approval_reference": "exec-key-123",
                    "status": "unknown_state",
                },
            )
        )
        assert bad_enum["ok"] is False
        assert bad_enum["error"]["code"] == "INVALID_FIELD_VALUE"

        empty_update = _extract_json_result(
            await mcp.call_tool(
                "update_service_desk_request",
                {
                    "request_id": ticket_id,
                    "approval_reference": "exec-key-123",
                },
            )
        )
        assert empty_update["ok"] is False
        assert empty_update["error"]["code"] == "EMPTY_UPDATE"

        blank_body = _extract_json_result(
            await mcp.call_tool(
                "post_service_desk_reply",
                {
                    "request_id": ticket_id,
                    "body": "   ",
                    "approval_reference": "exec-key-123",
                },
            )
        )
        assert blank_body["ok"] is False
        assert blank_body["error"]["code"] == "INVALID_COMMENT_BODY"
        assert write_requests == []

        # Approved writes succeed cleanly.
        ok_reply = _extract_json_result(
            await mcp.call_tool(
                "post_service_desk_reply",
                {
                    "request_id": ticket_id,
                    "body": "Please reset your VPN profile per runbook KB-02.",
                    "approval_reference": "exec-key-123",
                },
            )
        )
        assert ok_reply["ok"] is True
        assert ok_reply["approval_reference"] == "exec-key-123"
        assert ok_reply["comment"]["is_internal"] is False

        ok_update = _extract_json_result(
            await mcp.call_tool(
                "update_service_desk_request",
                {
                    "request_id": ticket_id,
                    "approval_reference": "exec-key-124",
                    "status": "resolved",
                    "priority": "medium",
                },
            )
        )
        assert ok_update["ok"] is True
        assert ok_update["request"]["status"] == "resolved"
        assert len(write_requests) == 2
    finally:
        await sd.aclose()
        await rag.aclose()
