"""Configuration management for fme-mcp."""

from __future__ import annotations

import json
import os
import sys
import tempfile
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import BeforeValidator, Field, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict


def _parse_str_list(value: Any) -> list[str]:
    """Parse list fields from JSON arrays or semicolon/comma-separated env strings."""
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        if raw.startswith("["):
            try:
                decoded = json.loads(raw)
                if isinstance(decoded, list):
                    return [str(item).strip() for item in decoded if str(item).strip()]
            except json.JSONDecodeError:
                pass
        sep = ";" if ";" in raw else ","
        return [part.strip() for part in raw.split(sep) if part.strip()]
    return [str(value).strip()] if str(value).strip() else []


def _default_allowed_dirs() -> list[str]:
    """Return safe default allowed directories without exposing home or parent cwd."""
    dirs: list[str] = [str(Path.cwd()), tempfile.gettempdir()]
    candidates = (
        [r"C:\Program Files\FME", r"C:\Program Files (x86)\FME"]
        if sys.platform == "win32"
        else ["/opt/fme"]
    )
    for candidate in candidates:
        if Path(candidate).exists():
            dirs.append(candidate)
    return dirs


class Settings(BaseSettings):
    """Global configuration settings for fme-mcp."""

    model_config = SettingsConfigDict(
        env_prefix="FME_MCP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # Server details
    host: str = Field(default="127.0.0.1", description="Host address to bind to")  # nosec B104
    port: int = Field(default=8000, description="Network port for HTTP/SSE transport")
    transport: str = Field(
        default="stdio", description="Default MCP transport (stdio, streamable-http, or sse)"
    )
    log_level: str = Field(default="INFO", description="Log level (DEBUG, INFO, WARNING, ERROR)")
    environment: str = Field(default="production", description="Runtime environment")

    # Security settings
    auth_mode: Literal["none", "api_key", "oauth2"] = Field(
        default="none", description="Authentication mode: none, api_key, oauth2"
    )
    default_role: str = Field(
        default="platform_admin", description="Default RBAC role for local unauthenticated stdio"
    )
    api_key: str | None = Field(default=None, description="Static API key if api_key auth is used")
    encryption_key: str | None = Field(
        default=None, description="32-byte base64 key for data-at-rest encryption"
    )
    bridge_token: str | None = Field(
        default=None, description="Optional shared secret token for loopback FME bridge"
    )
    allow_python_execution: bool = Field(
        default=False, description="Allow arbitrary Python execution via FME Form runtime"
    )
    telemetry_enabled: bool = Field(
        default=False, description="Enable outbound telemetry (disabled by default)"
    )
    audit_log_path: str | None = Field(
        default=None, description="Optional file path for persistent JSONL audit log"
    )

    # PathGuard file system allowlists
    allowed_dirs: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = Field(
        default_factory=_default_allowed_dirs,
        description="Directories permitted for file access",
    )

    # SSRF Guard domain allowlists
    allowed_outbound_domains: Annotated[list[str], NoDecode, BeforeValidator(_parse_str_list)] = (
        Field(
            default_factory=lambda: ["safe.com", "github.com"],
            description="Authorised outbound domains for federation and webhooks",
        )
    )

    # FME Form (Local Desktop) configuration
    fme_form_enabled: bool = Field(
        default=True, description="Enable local FME Form engine execution"
    )
    fme_dir: str | None = Field(
        default=None, description="Explicit directory for FME Form installation"
    )
    fme_timeout_seconds: int = Field(
        default=600, description="Default timeout for workspace execution in seconds"
    )

    # FME Flow (Remote Server) configuration
    fme_flow_enabled: bool = Field(
        default=False, description="Enable remote FME Flow API integration"
    )
    fme_flow_url: str | None = Field(
        default=None, description="FME Flow root URL (e.g. https://fme-flow.internal)"
    )
    fme_flow_token: str | None = Field(default=None, description="FME Flow Bearer API token")
    fme_flow_verify_ssl: bool = Field(
        default=True, description="Enforce SSL/TLS certificate verification"
    )
    fme_flow_allow_private: bool = Field(
        default=False, description="Allow private/internal network targets for FME Flow"
    )

    @model_validator(mode="after")
    def _apply_env_fallbacks(self) -> Settings:
        """Accept unprefixed FME_DIR fallback cleanly if FME_MCP_FME_DIR is unset."""
        if not self.fme_dir:
            fallback_dir = os.environ.get("FME_DIR")
            if fallback_dir:
                self.fme_dir = fallback_dir
        return self


# Singleton instance
settings = Settings()
