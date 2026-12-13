import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class UpstreamServiceError(Exception):
    """Sanitized error raised when an upstream API request fails."""

    def __init__(
        self,
        *,
        service: str,
        status_code: int,
        code: str,
        message: str,
    ) -> None:
        super().__init__(message)
        self.service = service
        self.status_code = status_code
        self.code = code
        self.message = message


def _extract_error_message(response: httpx.Response, fallback: str) -> tuple[str, str]:
    try:
        payload = response.json()
    except ValueError:
        return "UPSTREAM_ERROR", fallback

    if isinstance(payload, dict):
        err = payload.get("error")
        if isinstance(err, dict):
            code = str(err.get("code") or "UPSTREAM_ERROR")
            msg = str(err.get("message") or fallback)
            return code, msg
        if "detail" in payload:
            return "UPSTREAM_ERROR", str(payload["detail"])
    return "UPSTREAM_ERROR", fallback


class AuthenticatedServiceClient:
    """Async HTTP client managing bearer login and one 401 refresh-retry per upstream API."""

    def __init__(
        self,
        *,
        service_name: str,
        base_url: str,
        email: str,
        password: str,
        timeout_seconds: float = 10.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.service_name = service_name
        self._email = email.strip()
        self._password = password
        self._access_token: str | None = None
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"),
            timeout=timeout_seconds,
            transport=transport,
        )

    async def aclose(self) -> None:
        """Close the underlying HTTP connection pool."""
        await self._client.aclose()

    async def health(self) -> dict[str, Any]:
        """Probe unauthenticated /api/v1/health endpoint."""
        try:
            response = await self._client.get("/api/v1/health")
        except httpx.TimeoutException as exc:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=504,
                code="UPSTREAM_TIMEOUT",
                message=f"{self.service_name} health check timed out.",
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=503,
                code="UPSTREAM_UNAVAILABLE",
                message=f"{self.service_name} is unreachable.",
            ) from exc

        if response.status_code >= 400:
            code, msg = _extract_error_message(
                response, f"{self.service_name} health check returned {response.status_code}."
            )
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=response.status_code,
                code=code,
                message=msg,
            )
        data = response.json()
        if isinstance(data, dict):
            return data
        return {"status": "ok", "raw": data}

    async def _login(self) -> str:
        if not self._email or not self._password:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=500,
                code="MISSING_SERVICE_CREDENTIALS",
                message=f"Service credentials are not configured for {self.service_name}.",
            )

        try:
            response = await self._client.post(
                "/api/v1/auth/login",
                json={"email": self._email, "password": self._password},
            )
        except httpx.TimeoutException as exc:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=504,
                code="UPSTREAM_TIMEOUT",
                message=f"{self.service_name} login timed out.",
            ) from exc
        except httpx.HTTPError as exc:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=503,
                code="UPSTREAM_UNAVAILABLE",
                message=f"{self.service_name} login request failed.",
            ) from exc

        if response.status_code >= 400:
            logger.warning(
                "Service login failed service=%s status=%d",
                self.service_name,
                response.status_code,
            )
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=response.status_code,
                code="SERVICE_AUTH_FAILED",
                message=f"Authentication failed against {self.service_name}.",
            )

        payload = response.json()
        token = payload.get("access_token") if isinstance(payload, dict) else None
        if not isinstance(token, str) or not token:
            raise UpstreamServiceError(
                service=self.service_name,
                status_code=502,
                code="INVALID_AUTH_RESPONSE",
                message=f"{self.service_name} did not return a valid access token.",
            )
        self._access_token = token
        return token

    async def request_json(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        json_body: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Send an authenticated request, refreshing the token once on 401."""
        for attempt in range(2):
            token = self._access_token or await self._login()
            try:
                response = await self._client.request(
                    method,
                    path,
                    params=params,
                    json=json_body,
                    headers={"Authorization": f"Bearer {token}"},
                )
            except httpx.TimeoutException as exc:
                raise UpstreamServiceError(
                    service=self.service_name,
                    status_code=504,
                    code="UPSTREAM_TIMEOUT",
                    message=f"{self.service_name} request timed out.",
                ) from exc
            except httpx.HTTPError as exc:
                raise UpstreamServiceError(
                    service=self.service_name,
                    status_code=503,
                    code="UPSTREAM_UNAVAILABLE",
                    message=f"{self.service_name} is unreachable.",
                ) from exc

            if response.status_code == 401 and attempt == 0:
                self._access_token = None
                continue

            if response.status_code >= 400:
                code, msg = _extract_error_message(
                    response,
                    f"{self.service_name} returned HTTP {response.status_code}.",
                )
                raise UpstreamServiceError(
                    service=self.service_name,
                    status_code=response.status_code,
                    code=code,
                    message=msg,
                )

            data = response.json()
            if not isinstance(data, dict):
                raise UpstreamServiceError(
                    service=self.service_name,
                    status_code=502,
                    code="INVALID_RESPONSE",
                    message=f"{self.service_name} returned unexpected JSON structure.",
                )
            return data

        raise UpstreamServiceError(
            service=self.service_name,
            status_code=401,
            code="SERVICE_AUTH_FAILED",
            message=f"Authentication retry exhausted for {self.service_name}.",
        )
