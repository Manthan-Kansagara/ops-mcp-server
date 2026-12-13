from typing import Any

from ops_mcp_server.clients.base import AuthenticatedServiceClient, UpstreamServiceError


class RagAssistantClient(AuthenticatedServiceClient):
    """Typed client for Project 1 (rag-knowledge-assistant) endpoints."""

    async def search_knowledge_base(
        self,
        *,
        query: str,
        top_k: int = 5,
        include_answer: bool = True,
    ) -> dict[str, Any]:
        """Search shared ready KB documents without creating conversation history."""
        cleaned = query.strip()
        if len(cleaned) < 3 or len(cleaned) > 500:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=422,
                code="INVALID_QUERY",
                message="query must be between 3 and 500 non-whitespace characters.",
            )
        bounded_top_k = max(1, min(top_k, 10))
        payload = await self.request_json(
            "POST",
            "/api/v1/knowledge/search",
            json_body={
                "query": cleaned,
                "top_k": bounded_top_k,
                "include_answer": include_answer,
            },
        )
        return {
            "query": str(payload.get("query", cleaned)),
            "abstained": bool(payload.get("abstained", True)),
            "answer": payload.get("answer"),
            "citations": list(payload.get("citations", [])),
            "latency_ms": payload.get("latency_ms"),
        }
