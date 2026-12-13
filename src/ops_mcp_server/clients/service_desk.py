import uuid
from typing import Any

from ops_mcp_server.clients.base import AuthenticatedServiceClient, UpstreamServiceError

ALLOWED_STATUSES = frozenset({"open", "in_progress", "resolved", "closed"})
ALLOWED_PRIORITIES = frozenset({"low", "medium", "high", "urgent"})
ALLOWED_CATEGORIES = frozenset({"hardware", "software", "access", "network", "other"})
MAX_COMMENT_BODY_CHARS = 2000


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


def _validate_enum(value: str | None, *, allowed: frozenset[str], field_name: str) -> str | None:
    if value is None:
        return None
    normalized = value.strip().lower()
    if normalized not in allowed:
        raise UpstreamServiceError(
            service="service-desk",
            status_code=422,
            code="INVALID_FIELD_VALUE",
            message=f"{field_name} must be one of: {', '.join(sorted(allowed))}.",
        )
    return normalized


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

    async def post_comment(
        self,
        *,
        request_id: str,
        body: str,
        is_internal: bool = False,
    ) -> dict[str, Any]:
        """Post an approved comment onto a service request."""
        normalized_id = validate_uuid(request_id, field_name="request_id")
        cleaned_body = body.strip()
        if not cleaned_body or len(cleaned_body) > MAX_COMMENT_BODY_CHARS:
            raise UpstreamServiceError(
                service="service-desk",
                status_code=422,
                code="INVALID_COMMENT_BODY",
                message=f"body must be between 1 and {MAX_COMMENT_BODY_CHARS} characters.",
            )

        payload = await self.request_json(
            "POST",
            f"/api/v1/requests/{normalized_id}/comments",
            json_body={"body": cleaned_body, "is_internal": is_internal},
        )
        return {
            "id": payload.get("id"),
            "request_id": payload.get("request_id"),
            "body": payload.get("body"),
            "is_internal": bool(payload.get("is_internal", is_internal)),
            "created_at": payload.get("created_at"),
        }

    async def update_request(
        self,
        *,
        request_id: str,
        status: str | None = None,
        priority: str | None = None,
        category: str | None = None,
    ) -> dict[str, Any]:
        """Update allowed fields on a service request after human approval."""
        normalized_id = validate_uuid(request_id, field_name="request_id")
        update_body: dict[str, str] = {}

        norm_status = _validate_enum(status, allowed=ALLOWED_STATUSES, field_name="status")
        if norm_status is not None:
            update_body["status"] = norm_status

        norm_priority = _validate_enum(priority, allowed=ALLOWED_PRIORITIES, field_name="priority")
        if norm_priority is not None:
            update_body["priority"] = norm_priority

        norm_category = _validate_enum(category, allowed=ALLOWED_CATEGORIES, field_name="category")
        if norm_category is not None:
            update_body["category"] = norm_category

        if not update_body:
            raise UpstreamServiceError(
                service="service-desk",
                status_code=422,
                code="EMPTY_UPDATE",
                message="At least one of status, priority, or category must be provided.",
            )

        payload = await self.request_json(
            "PATCH",
            f"/api/v1/requests/{normalized_id}",
            json_body=update_body,
        )
        return {
            "id": payload.get("id"),
            "title": payload.get("title"),
            "status": payload.get("status"),
            "priority": payload.get("priority"),
            "category": payload.get("category"),
            "updated_at": payload.get("updated_at"),
        }
