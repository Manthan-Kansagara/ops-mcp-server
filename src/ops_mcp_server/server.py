import logging
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations

from ops_mcp_server.clients import (
    RagAssistantClient,
    ServiceDeskClient,
    UpstreamServiceError,
)
from ops_mcp_server.config import Settings, get_settings

READ_ONLY_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=False,
)


def _error_result(exc: UpstreamServiceError) -> dict[str, Any]:
    return {
        "ok": False,
        "error": {
            "service": exc.service,
            "code": exc.code,
            "status_code": exc.status_code,
            "message": exc.message,
        },
    }


def create_mcp_server(
    *,
    settings: Settings | None = None,
    service_desk: ServiceDeskClient | None = None,
    rag_assistant: RagAssistantClient | None = None,
) -> FastMCP:
    """Build and configure the FastMCP server with read-only ops bridge tools."""
    cfg = settings or get_settings()
    sd_client = service_desk or ServiceDeskClient(
        service_name="service-desk",
        base_url=cfg.service_desk_base_url,
        email=cfg.service_desk_email,
        password=cfg.service_desk_password,
        timeout_seconds=cfg.http_timeout_seconds,
    )
    rag_client = rag_assistant or RagAssistantClient(
        service_name="rag-knowledge-assistant",
        base_url=cfg.rag_base_url,
        email=cfg.rag_email,
        password=cfg.rag_password,
        timeout_seconds=cfg.http_timeout_seconds,
    )

    mcp = FastMCP(
        name="ops-mcp-server",
        instructions=(
            "Operations MCP server bridging service-desk and rag-knowledge-assistant. "
            "Read-only tools are safe for context gathering."
        ),
        host=cfg.mcp_host,
        port=cfg.mcp_port,
        log_level=cfg.log_level,
        json_response=True,
    )

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def ping_services() -> dict[str, Any]:
        """Check connectivity to service-desk and rag-knowledge-assistant health endpoints."""
        services: dict[str, Any] = {}
        for name, client in (
            ("service_desk", sd_client),
            ("rag_knowledge_assistant", rag_client),
        ):
            try:
                health_payload = await client.health()
                services[name] = {"ok": True, **health_payload}
            except UpstreamServiceError as exc:
                services[name] = {
                    "ok": False,
                    "code": exc.code,
                    "status_code": exc.status_code,
                    "message": exc.message,
                }
        return {"services": services}

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def list_service_requests(
        status: str | None = None,
        unassigned_only: bool = False,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List tickets from service-desk with optional status, unassigned, or search filters."""
        try:
            result = await sd_client.list_requests(
                status=status,
                unassigned=unassigned_only,
                query=query,
                limit=limit,
            )
        except UpstreamServiceError as exc:
            return _error_result(exc)
        return {"ok": True, **result}

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def get_service_request(request_id: str) -> dict[str, Any]:
        """Fetch one service-desk ticket and its public (non-internal) comments by UUID."""
        try:
            ticket = await sd_client.get_request_with_comments(request_id)
        except UpstreamServiceError as exc:
            return _error_result(exc)
        return {"ok": True, "request": ticket}

    @mcp.tool(annotations=READ_ONLY_ANNOTATIONS)
    async def search_knowledge_base(
        query: str,
        top_k: int = 5,
        include_answer: bool = True,
    ) -> dict[str, Any]:
        """Search shared knowledge-base runbooks and return grounded answer + verified citations."""
        try:
            result = await rag_client.search_knowledge_base(
                query=query,
                top_k=top_k,
                include_answer=include_answer,
            )
        except UpstreamServiceError as exc:
            return _error_result(exc)
        return {"ok": True, **result}

    return mcp


def main() -> None:
    """Entry point running the configured MCP transport."""
    cfg = get_settings()
    logging.basicConfig(level=cfg.log_level)
    server = create_mcp_server(settings=cfg)
    server.run(transport=cfg.mcp_transport)


if __name__ == "__main__":
    main()
