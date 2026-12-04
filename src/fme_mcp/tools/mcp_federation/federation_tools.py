"""MCP Federation Tools: Outbound MCP client allowing FME to call external MCP servers."""

from __future__ import annotations

import os
import re
import shlex
from typing import Any
from urllib.parse import urlparse, urlunparse

from fme_mcp.core.errors import CommandInjectionError, FMEMCPError, SSRFError
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.command_guard import command_guard
from fme_mcp.security.redaction import redaction_engine
from fme_mcp.security.ssrf_guard import ssrf_guard

_FEDERATED_SERVERS: dict[tuple[str, str], dict[str, Any]] = {}
_HTTP_TRANSPORTS = {"http", "https", "sse", "streamable-http"}
_ALLOWED_TRANSPORTS = _HTTP_TRANSPORTS | {"stdio"}
_SERVER_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
MAX_FEDERATED_SERVERS = 100


def _sanitize_url_for_display(url: str) -> str:
    """Strip userinfo/query credentials and redact any remaining tokens in a URL."""
    parsed = urlparse(url)
    if parsed.scheme in ("http", "https"):
        netloc = parsed.hostname or ""
        if ":" in netloc:
            netloc = f"[{netloc}]"
        if parsed.port is not None:
            netloc = f"{netloc}:{parsed.port}"
        cleaned = urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
        return redaction_engine.redact_text(cleaned)
    return redaction_engine.redact_text(url)


def _validate_http_url(url: str, has_auth: bool) -> str:
    """Validate HTTP-like federation URL with SSRFGuard and TLS enforcement."""
    parsed = urlparse(url)
    if parsed.username or parsed.password:
        raise SSRFError("Credentials embedded in URL are not permitted")
    if has_auth and parsed.scheme.lower() != "https":
        raise SSRFError("HTTPS is required when auth_token is provided")

    return ssrf_guard.validate_url(
        url,
        require_https_if_auth=True,
        has_auth=has_auth,
    )


def mcp_register_server(
    server_id: str,
    server_url: str,
    transport: str = "http",
    auth_token: str | None = None,
    allow_external_transfer: bool = False,
    overwrite: bool = False,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Register a remote federated MCP server.

    Args:
        server_id: Unique handle for the remote server.
        server_url: URL for HTTP/SSE/Streamable-HTTP endpoint or executable command for stdio.
        transport: Transport mechanism ('http', 'https', 'sse', 'streamable-http', or 'stdio').
        auth_token: Optional bearer token for authentication (never stored/returned in plaintext).
        allow_external_transfer: Explicit GDPR/governance consent for outbound federation.
        overwrite: Whether to overwrite an existing server registration with the same server_id.
        tenant_id: Tenant isolation scope identifier.
    """
    if not _SERVER_ID_RE.match(server_id):
        return MCPToolResponse(
            success=False,
            error={
                "code": "INVALID_SERVER_ID",
                "message": "server_id must be 1-64 alphanumeric, dot, underscore, or hyphen characters.",
            },
        ).to_dict()

    transport_norm = transport.strip().lower()
    if transport_norm not in _ALLOWED_TRANSPORTS:
        return MCPToolResponse(
            success=False,
            error={
                "code": "INVALID_TRANSPORT",
                "message": f"Unsupported transport '{transport}'. Allowed: {sorted(_ALLOWED_TRANSPORTS)}.",
            },
        ).to_dict()

    if not allow_external_transfer:
        audit_logger.record_event(
            "mcp-user",
            "mcp_register_server",
            parameters={
                "server_id": server_id,
                "transport": transport_norm,
                "tenant_id": tenant_id,
            },
            status="DENIED",
            tenant_id=tenant_id,
            event_type="FEDERATION_REGISTER",
        )
        return MCPToolResponse(
            success=False,
            error={
                "code": "CONSENT_REQUIRED",
                "message": "External MCP server registration requires allow_external_transfer=True consent.",
            },
        ).to_dict()

    key = (tenant_id, server_id)
    if key in _FEDERATED_SERVERS and not overwrite:
        return MCPToolResponse(
            success=False,
            error={
                "code": "SERVER_EXISTS",
                "message": f"Federated server '{server_id}' already exists; pass overwrite=True to replace.",
            },
        ).to_dict()

    if key not in _FEDERATED_SERVERS and len(_FEDERATED_SERVERS) >= MAX_FEDERATED_SERVERS:
        return MCPToolResponse(
            success=False,
            error={
                "code": "STORE_LIMIT_REACHED",
                "message": f"Maximum federated server limit ({MAX_FEDERATED_SERVERS}) reached.",
            },
        ).to_dict()

    try:
        if transport_norm in _HTTP_TRANSPORTS:
            validated_target = _validate_http_url(server_url, has_auth=bool(auth_token))
            display_target = _sanitize_url_for_display(validated_target)
        else:
            cmd_parts = shlex.split(server_url, posix=(os.name != "nt"))
            validated_cmd = command_guard.validate_command(cmd_parts)
            display_target = redaction_engine.redact_text(" ".join(validated_cmd))
    except (SSRFError, CommandInjectionError, FMEMCPError) as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except ValueError as err:
        return MCPToolResponse(
            success=False,
            error={
                "code": "INVALID_COMMAND",
                "message": redaction_engine.redact_text(str(err)),
            },
        ).to_dict()

    _FEDERATED_SERVERS[key] = {
        "server_id": server_id,
        "tenant_id": tenant_id,
        "url": display_target,
        "transport": transport_norm,
        "auth_configured": bool(auth_token),
        "consent_granted": True,
        "active": True,
    }

    audit_logger.record_event(
        "mcp-user",
        "mcp_register_server",
        parameters={
            "server_id": server_id,
            "transport": transport_norm,
            "target": display_target,
            "auth_configured": bool(auth_token),
        },
        tenant_id=tenant_id,
        event_type="FEDERATION_REGISTER",
    )

    return MCPToolResponse(
        success=True,
        data={
            "server_id": server_id,
            "registered": True,
            "transport": transport_norm,
            "auth_configured": bool(auth_token),
            "tenant_id": tenant_id,
        },
    ).to_dict()


def mcp_list_servers(tenant_id: str = "default") -> dict[str, Any]:
    """List all connected federated MCP servers for a tenant."""
    servers = [
        redaction_engine.redact_data(
            {
                "server_id": rec["server_id"],
                "url": _sanitize_url_for_display(str(rec.get("url", ""))),
                "transport": rec["transport"],
                "auth_configured": rec.get("auth_configured", False),
                "active": rec.get("active", True),
            }
        )
        for (t_id, _), rec in _FEDERATED_SERVERS.items()
        if t_id == tenant_id
    ]
    return MCPToolResponse(
        success=True,
        data={"count": len(servers), "tenant_id": tenant_id, "servers": servers},
    ).to_dict()


def mcp_remove_server(server_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Remove a registered federated MCP server for a tenant."""
    key = (tenant_id, server_id)
    removed = _FEDERATED_SERVERS.pop(key, None)
    if removed is None:
        return MCPToolResponse(
            success=False,
            error={"code": "SERVER_NOT_FOUND", "message": f"Server '{server_id}' not found."},
        ).to_dict()

    audit_logger.record_event(
        "mcp-user",
        "mcp_remove_server",
        parameters={"server_id": server_id},
        tenant_id=tenant_id,
        event_type="FEDERATION_REMOVE",
    )
    return MCPToolResponse(
        success=True,
        data={"server_id": server_id, "removed": True, "tenant_id": tenant_id},
    ).to_dict()
