import uuid
from typing import Any

from ops_mcp_server.clients.base import AuthenticatedServiceClient, UpstreamServiceError


def validate_uuid(raw_id: str, *, field_name: str = "request_id") -> str:
    """Validate and normalize a UUID string before interpolating into URLs."""
    try:
        return str(uuid.UUID(raw_id.strip()))
    except (ValueError, AttributeError) as exc:
        raise UpstreamServiceError(
            service="service-desk",
            status_code=422,
            code="INVALID_UUID",
            message=f"{field_name} must be a valid UUID.",
        ) from exc


class ServiceDeskClient(AuthenticatedServiceClient):
    """Typed client for Project 3 (service-desk) endpoints."""

    async def list_requests(
        self,
        *,
        status: str | None = None,
        unassigned: bool = False,
        query: str | None = None,
        limit: int = 20,
    ) -> dict[str, Any]:
        """List service requests with safe filters and bounded limit."""
        bounded_limit = max(1, min(limit, 50))
        params: dict[str, Any] = {"limit": bounded_limit, "offset": 0}
        if status and status.strip():
            params["status"] = status.strip()
        if unassigned:
            params["unassigned"] = "true"
        if query and query.strip():
            params["q"] = query.strip()[:100]

        payload = await self.request_json("GET", "/api/v1/requests", params=params)
        raw_items = payload.get("items", [])
        items = [
            {
                "id": item.get("id"),
                "title": item.get("title"),
                "status": item.get("status"),
                "priority": item.get("priority"),
                "category": item.get("category"),
                "created_at": item.get("created_at"),
            }
            for item in raw_items
            if isinstance(item, dict)
        ]
        return {
            "items": items,
            "total": int(payload.get("total", len(items))),
            "limit": bounded_limit,
        }

    async def get_request_with_comments(self, request_id: str) -> dict[str, Any]:
        """Fetch one service request plus public (non-internal) comments."""
        normalized_id = validate_uuid(request_id, field_name="request_id")
        req_data = await self.request_json("GET", f"/api/v1/requests/{normalized_id}")
        comments_payload = await self.request_json(
            "GET",
            f"/api/v1/requests/{normalized_id}/comments",
            params={"limit": 50, "offset": 0},
        )
        # Filter out internal admin notes defensively even if the service user has admin privileges.
        public_comments = [
            {
                "id": c.get("id"),
                "author_id": c.get("author_id"),
                "body": c.get("body"),
                "created_at": c.get("created_at"),
            }
            for c in comments_payload.get("items", [])
            if isinstance(c, dict) and not bool(c.get("is_internal", False))
        ]
        return {
            "id": req_data.get("id"),
            "title": req_data.get("title"),
            "description": req_data.get("description"),
            "status": req_data.get("status"),
            "priority": req_data.get("priority"),
            "category": req_data.get("category"),
            "created_at": req_data.get("created_at"),
            "comments": public_comments,
        }
