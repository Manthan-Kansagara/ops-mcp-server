from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Configuration for the operations MCP server."""

    model_config = SettingsConfigDict(
        env_file=(".env",),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    service_desk_base_url: str = "http://localhost:8001"
    service_desk_email: str = ""
    service_desk_password: str = ""

    rag_base_url: str = "http://localhost:8002"
    rag_email: str = ""
    rag_password: str = ""

    http_timeout_seconds: float = Field(default=10.0, gt=0.5, le=60.0)
    mcp_transport: Literal["stdio", "streamable-http"] = "stdio"
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8010, ge=1, le=65535)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"] = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Return cached runtime settings."""
    return Settings()
