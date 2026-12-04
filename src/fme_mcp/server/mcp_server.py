"""Model Context Protocol (MCP) Server for Safe Software FME (2018.0 - 2026+).

Exposes enterprise FME Form & Flow operations as standardized MCP tools with
centralized RBAC enforcement, PII/secret redaction, audit logging, and HTTP auth.
"""

from __future__ import annotations

import contextvars
import hmac
import threading
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from typing import Any
from urllib.parse import urlparse

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from pydantic import AnyHttpUrl
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.types import ASGIApp, Receive, Scope, Send

from fme_mcp import __version__
from fme_mcp.core.config import settings
from fme_mcp.core.errors import FMEMCPError, SecurityError
from fme_mcp.core.logging import get_logger
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.rbac import RBACEngine, Role
from fme_mcp.security.redaction import redaction_engine
from fme_mcp.tools.ai import ai_tools
from fme_mcp.tools.catalog import catalog_tools
from fme_mcp.tools.datasets import dataset_tools
from fme_mcp.tools.governance import governance_tools
from fme_mcp.tools.mcp_federation import federation_tools
from fme_mcp.tools.orchestration import workflow_tools
from fme_mcp.tools.quality import quality_tools
from fme_mcp.tools.spatial import spatial_tools
from fme_mcp.tools.utilities import util_tools
from fme_mcp.tools.workspaces import workspace_tools

logger = get_logger("fme-mcp-server")

# Request-scoped caller context populated by HTTP auth middleware
_CALLER_PRINCIPAL: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "fme_mcp_caller_principal", default=None
)
_CALLER_ROLE: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "fme_mcp_caller_role", default=None
)
_CALLER_TENANT: contextvars.ContextVar[str] = contextvars.ContextVar(
    "fme_mcp_caller_tenant", default="default"
)


class _APIKeyTokenVerifier:
    """Bearer token verifier validating against settings.api_key in constant time."""

    async def verify_token(self, token: str) -> AccessToken | None:
        expected = getattr(settings, "api_key", None)
        if not expected or not token:
            return None
        if not hmac.compare_digest(token, expected):
            return None
        return AccessToken(
            token=token,
            client_id="api-key-client",
            scopes=[],
            subject="api-key-user",
        )


def _initial_auth_kwargs() -> dict[str, Any]:
    """Build MCPServer auth kwargs when API key auth is configured at startup."""
    if getattr(settings, "auth_mode", "none") == "api_key" and getattr(settings, "api_key", None):
        return {
            "auth": AuthSettings(
                issuer_url=AnyHttpUrl("http://127.0.0.1:8000"),
                resource_server_url=None,
            ),
            "token_verifier": _APIKeyTokenVerifier(),
        }
    return {}


# Initialise standard MCP Server
mcp_server = MCPServer(
    name="fme-mcp",
    version=__version__,
    instructions=(
        "Model Context Protocol (MCP) server for Safe Software FME (2018.0 - 2026+). "
        "Allows AI agents to discover, inspect, and execute spatial data transformation workspaces, "
        "reproject coordinates, validate geometries, enforce data contracts, and query audit trails."
    ),
    **_initial_auth_kwargs(),
)


# ==============================================================================
# HEALTH ROUTES & HTTP SECURITY MIDDLEWARE
# ==============================================================================


@mcp_server.custom_route("/health", methods=["GET"])
async def health_check(_request: Request) -> Response:
    """Liveness health check endpoint returning 200 OK."""
    return JSONResponse({"status": "ok", "version": __version__})


@mcp_server.custom_route("/healthz", methods=["GET"])
async def healthz_check(_request: Request) -> Response:
    """Kubernetes-compatible health check endpoint returning 200 OK."""
    return JSONResponse({"status": "ok", "version": __version__})


class _HTTPSecurityMiddleware:
    """ASGI middleware enforcing API-key auth, Origin checks, and per-IP rate limiting."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        rate_limit_requests: int = 120,
        rate_limit_window_seconds: float = 60.0,
    ) -> None:
        self.app = app
        self.rate_limit_requests = rate_limit_requests
        self.rate_limit_window_seconds = rate_limit_window_seconds
        self._rate_lock = threading.Lock()
        self._request_log: dict[str, deque[float]] = defaultdict(deque)

    @staticmethod
    def _extract_headers(scope: Scope) -> dict[str, str]:
        headers: dict[str, str] = {}
        for k, v in scope.get("headers", []):
            key = k.decode("latin-1").lower()
            val = v.decode("latin-1")
            if key not in headers:
                headers[key] = val
        return headers

    @staticmethod
    async def _send_json_error(
        send: Send,
        status_code: int,
        error: str,
        description: str,
        *,
        www_authenticate: str | None = None,
    ) -> None:
        import json

        body = json.dumps({"error": error, "error_description": description}).encode("utf-8")
        resp_headers: list[tuple[bytes, bytes]] = [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode("ascii")),
            (b"x-content-type-options", b"nosniff"),
        ]
        if www_authenticate:
            resp_headers.append((b"www-authenticate", www_authenticate.encode("latin-1")))
        await send({"type": "http.response.start", "status": status_code, "headers": resp_headers})
        await send({"type": "http.response.body", "body": body})

    def _is_rate_limited(self, client_ip: str) -> bool:
        now = time.monotonic()
        cutoff = now - self.rate_limit_window_seconds
        with self._rate_lock:
            bucket = self._request_log[client_ip]
            while bucket and bucket[0] < cutoff:
                bucket.popleft()
            if len(bucket) >= self.rate_limit_requests:
                return True
            bucket.append(now)
            return False

    @staticmethod
    def _is_origin_allowed(origin: str, host_header: str | None) -> bool:
        try:
            parsed = urlparse(origin)
        except Exception:
            return False
        if parsed.scheme not in ("http", "https") or not parsed.hostname:
            return False
        origin_host = parsed.hostname.lower()
        if origin_host in ("127.0.0.1", "localhost", "::1"):
            return True
        if host_header:
            req_host = host_header.split(":", 1)[0].strip("[]").lower()
            if origin_host == req_host:
                return True
        return False

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        path = scope.get("path", "")
        method = str(scope.get("method", "GET")).upper()
        if method == "GET" and path in ("/health", "/healthz"):
            await self.app(scope, receive, send)
            return

        headers = self._extract_headers(scope)
        origin = headers.get("origin")
        if origin and not self._is_origin_allowed(origin, headers.get("host")):
            await self._send_json_error(
                send,
                403,
                "forbidden_origin",
                "Cross-origin request rejected by transport security policy.",
            )
            return

        client_info = scope.get("client")
        client_ip = (
            str(client_info[0]) if isinstance(client_info, tuple) and client_info else "unknown"
        )
        if self._is_rate_limited(client_ip):
            await self._send_json_error(
                send,
                429,
                "rate_limit_exceeded",
                "Too many requests; please retry shortly.",
            )
            return

        auth_mode = str(getattr(settings, "auth_mode", "none")).lower()
        configured_key = getattr(settings, "api_key", None)

        if auth_mode == "oauth2":
            # No standalone OAuth2 token verifier is wired; fail closed.
            await self._send_json_error(
                send,
                401,
                "oauth2_unconfigured",
                "OAuth2 token verification is not configured on this server.",
                www_authenticate="Bearer",
            )
            return

        if auth_mode == "api_key" or (auth_mode != "none" and configured_key):
            if not configured_key:
                await self._send_json_error(
                    send,
                    401,
                    "invalid_configuration",
                    "API key authentication enabled but FME_MCP_API_KEY is not configured.",
                    www_authenticate="Bearer",
                )
                return

            auth_header = headers.get("authorization", "")
            x_api_key = headers.get("x-api-key", "")
            provided_token = ""
            if auth_header.lower().startswith("bearer "):
                provided_token = auth_header[7:].strip()
            elif x_api_key:
                provided_token = x_api_key.strip()

            if not provided_token or not hmac.compare_digest(provided_token, configured_key):
                await self._send_json_error(
                    send,
                    401,
                    "invalid_token",
                    "Valid Bearer or X-API-Key token required.",
                    www_authenticate="Bearer",
                )
                return

            # Normalize X-API-Key to Authorization: Bearer for inner MCP RequireAuthMiddleware
            if not auth_header.lower().startswith("bearer "):
                raw_headers = list(scope.get("headers", []))
                raw_headers.append((b"authorization", f"Bearer {provided_token}".encode("latin-1")))
                scope = dict(scope)
                scope["headers"] = raw_headers

            p_tok = _CALLER_PRINCIPAL.set("api-key-user")
            r_tok = _CALLER_ROLE.set(str(getattr(settings, "default_role", "platform_admin")))
            try:
                await self.app(scope, receive, send)
            finally:
                _CALLER_PRINCIPAL.reset(p_tok)
                _CALLER_ROLE.reset(r_tok)
            return

        await self.app(scope, receive, send)


def create_http_app(
    transport: str = "streamable-http",
    host: str = "127.0.0.1",
) -> ASGIApp:
    """Build a hardened ASGI application for SSE or Streamable-HTTP MCP transport."""
    is_loopback = host in ("127.0.0.1", "localhost", "::1")
    transport_security = (
        TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*"],
            allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
        )
        if is_loopback
        else TransportSecuritySettings(enable_dns_rebinding_protection=False)
    )

    if transport == "sse":
        inner_app = mcp_server.sse_app(transport_security=transport_security, host=host)
    else:
        inner_app = mcp_server.streamable_http_app(transport_security=transport_security, host=host)
    return _HTTPSecurityMiddleware(inner_app)


# ==============================================================================
# CENTRALIZED SECURITY, RBAC, REDACTION & AUDIT WRAPPER
# ==============================================================================


def _resolve_caller_context() -> tuple[str, set[Role], str]:
    """Resolve current caller principal, RBAC role set, and tenant namespace."""
    principal = _CALLER_PRINCIPAL.get()
    role_name = _CALLER_ROLE.get()
    tenant_id = _CALLER_TENANT.get()

    access_token = get_access_token()
    if access_token is not None:
        principal = (
            principal or access_token.subject or access_token.client_id or "authenticated-user"
        )
        if access_token.claims and isinstance(access_token.claims, dict):
            claim_role = access_token.claims.get("role")
            if isinstance(claim_role, str) and claim_role:
                role_name = claim_role
            claim_tenant = access_token.claims.get("tenant_id")
            if isinstance(claim_tenant, str) and claim_tenant:
                tenant_id = claim_tenant

    if not principal:
        principal = "mcp-user"
    if not role_name:
        role_name = str(getattr(settings, "default_role", "platform_admin"))

    roles = RBACEngine.resolve_roles(role_name)
    return principal, roles, tenant_id


def _safe_audit(
    *,
    principal: str,
    tool_name: str,
    parameters: dict[str, Any],
    status: str,
    error: str | None = None,
    tenant_id: str = "default",
    event_type: str | None = None,
) -> None:
    """Record an audit log event safely without ever disrupting tool execution."""
    try:
        audit_logger.record_event(
            principal=principal,
            tool_name=tool_name,
            parameters=parameters,
            status=status,
            error=error,
            tenant_id=tenant_id,
            event_type=event_type or tool_name.upper(),
        )
    except Exception as exc:
        logger.warning(
            f"Audit log write skipped for '{tool_name}': {redaction_engine.redact_text(str(exc))}"
        )


def _finalize_error_response(
    *,
    tool_name: str,
    params: dict[str, Any],
    principal: str,
    tenant_id: str,
    err: Exception,
    status_label: str,
    audit: bool,
) -> dict[str, Any]:
    if isinstance(err, FMEMCPError):
        err_payload = err.to_dict()
        err_msg = err.message
    else:
        err_msg = redaction_engine.redact_text(str(err))
        err_payload = {"code": "INTERNAL_ERROR", "message": err_msg}
        logger.error(f"Tool '{tool_name}' failed: {err_msg}")

    if audit or isinstance(err, SecurityError):
        _safe_audit(
            principal=principal,
            tool_name=tool_name,
            parameters=params,
            status=status_label,
            error=err_msg,
            tenant_id=tenant_id,
        )

    resp = MCPToolResponse(success=False, error=err_payload).to_dict()
    return redaction_engine.redact_data(resp)


def _execute_tool(
    tool_name: str,
    params: dict[str, Any],
    handler: Callable[[], dict[str, Any]],
    *,
    audit: bool = False,
) -> dict[str, Any]:
    """Execute a synchronous MCP tool behind RBAC, error scrubbing, audit, and redaction."""
    principal, roles, tenant_id = _resolve_caller_context()
    try:
        RBACEngine.enforce_permission(roles, tool_name)
    except SecurityError as err:
        return _finalize_error_response(
            tool_name=tool_name,
            params=params,
            principal=principal,
            tenant_id=tenant_id,
            err=err,
            status_label="DENIED",
            audit=True,
        )

    try:
        result = handler()
    except Exception as err:
        return _finalize_error_response(
            tool_name=tool_name,
            params=params,
            principal=principal,
            tenant_id=tenant_id,
            err=err,
            status_label="FAILED",
            audit=audit,
        )

    if audit:
        ok = bool(result.get("success", True)) if isinstance(result, dict) else True
        _safe_audit(
            principal=principal,
            tool_name=tool_name,
            parameters=params,
            status="SUCCESS" if ok else "FAILED",
            tenant_id=tenant_id,
        )

    return redaction_engine.redact_data(result)


async def _execute_tool_async(
    tool_name: str,
    params: dict[str, Any],
    handler: Callable[[], Awaitable[dict[str, Any]]],
    *,
    audit: bool = False,
) -> dict[str, Any]:
    """Execute an asynchronous MCP tool behind RBAC, error scrubbing, audit, and redaction."""
    principal, roles, tenant_id = _resolve_caller_context()
    try:
        RBACEngine.enforce_permission(roles, tool_name)
    except SecurityError as err:
        return _finalize_error_response(
            tool_name=tool_name,
            params=params,
            principal=principal,
            tenant_id=tenant_id,
            err=err,
            status_label="DENIED",
            audit=True,
        )

    try:
        result = await handler()
    except Exception as err:
        return _finalize_error_response(
            tool_name=tool_name,
            params=params,
            principal=principal,
            tenant_id=tenant_id,
            err=err,
            status_label="FAILED",
            audit=audit,
        )

    if audit:
        ok = bool(result.get("success", True)) if isinstance(result, dict) else True
        _safe_audit(
            principal=principal,
            tool_name=tool_name,
            parameters=params,
            status="SUCCESS" if ok else "FAILED",
            tenant_id=tenant_id,
        )

    return redaction_engine.redact_data(result)


_READ_ONLY = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_READ_ONLY_REMOTE = ToolAnnotations(
    read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=True
)
_WRITE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=True, open_world_hint=False
)
_WRITE_NON_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=False, idempotent_hint=False, open_world_hint=False
)
_DESTRUCTIVE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=False
)
_DESTRUCTIVE_IDEMPOTENT = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=True, open_world_hint=False
)
_DESTRUCTIVE_REMOTE = ToolAnnotations(
    read_only_hint=False, destructive_hint=True, idempotent_hint=False, open_world_hint=True
)


# ==============================================================================
# WORKSPACE TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def fme_discover_workspaces(
    directory: str | None = None,
    recursive: bool = True,
    max_results: int = 500,
    max_depth: int = 10,
) -> dict[str, Any]:
    """Discover FME workspace files (.fmw) inside an authorised directory.

    Args:
        directory: Authorised directory path to scan (defaults to current working directory).
        recursive: Whether to scan subdirectories recursively.
        max_results: Maximum number of workspace entries to return (1-2000).
        max_depth: Maximum directory recursion depth (0-20).
    """
    return _execute_tool(
        "fme_discover_workspaces",
        {"directory": directory, "recursive": recursive, "max_results": max_results},
        lambda: workspace_tools.fme_discover_workspaces(
            directory=directory,
            recursive=recursive,
            max_results=max_results,
            max_depth=max_depth,
        ),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_get_workspace(workspace_path: str) -> dict[str, Any]:
    """Retrieve detailed inspection metadata, published parameters, transformers, and readers/writers.

    Args:
        workspace_path: Path to the local .fmw workspace file.
    """
    return _execute_tool(
        "fme_get_workspace",
        {"workspace_path": workspace_path},
        lambda: workspace_tools.fme_get_workspace(workspace_path=workspace_path),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_get_workspace_parameters(workspace_path: str) -> dict[str, Any]:
    """Retrieve published parameters and default values for an FME workspace.

    Args:
        workspace_path: Path to the local .fmw workspace file.
    """
    return _execute_tool(
        "fme_get_workspace_parameters",
        {"workspace_path": workspace_path},
        lambda: workspace_tools.fme_get_workspace_parameters(workspace_path=workspace_path),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE)
def fme_run_workspace(
    workspace_path: str,
    parameters: dict[str, Any] | None = None,
    log_file: str | None = None,
    timeout_seconds: int | None = None,
) -> dict[str, Any]:
    """Execute an FME workspace synchronously with parameter overrides and execution log analysis.

    Args:
        workspace_path: Path to the .fmw workspace file.
        parameters: Optional published parameter key-value overrides.
        log_file: Optional authorised file path to save the execution log.
        timeout_seconds: Optional maximum execution time in seconds.
    """
    return _execute_tool(
        "fme_run_workspace",
        {"workspace_path": workspace_path, "parameters": parameters, "log_file": log_file},
        lambda: workspace_tools.fme_run_workspace(
            workspace_path=workspace_path,
            parameters=parameters,
            log_file=log_file,
            timeout_seconds=timeout_seconds,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_compare_workspaces(workspace_a: str, workspace_b: str) -> dict[str, Any]:
    """Compare two FME workspaces to identify differences in parameters, transformers, and datasets.

    Args:
        workspace_a: Path to the first .fmw workspace file.
        workspace_b: Path to the second .fmw workspace file.
    """
    return _execute_tool(
        "fme_compare_workspaces",
        {"workspace_a": workspace_a, "workspace_b": workspace_b},
        lambda: workspace_tools.fme_compare_workspaces(
            workspace_a=workspace_a, workspace_b=workspace_b
        ),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE_REMOTE)
def fme_enrich_geolocalisation(
    source_csv: str | None = None,
    output_geoloc_xlsx: str | None = None,
    output_non_geoloc_xlsx: str | None = None,
    output_gpkg: str | None = None,
) -> dict[str, Any]:
    """Execute the enriched geolocalisation pipeline with automatic BAN geocoding and GeoPackage output.

    Args:
        source_csv: Optional input CSV file path.
        output_geoloc_xlsx: Optional Excel output path for geocoded rows.
        output_non_geoloc_xlsx: Optional Excel output path for ungeocoded rows.
        output_gpkg: Optional GeoPackage output path.
    """
    return _execute_tool(
        "fme_enrich_geolocalisation",
        {"source_csv": source_csv, "output_gpkg": output_gpkg},
        lambda: workspace_tools.fme_enrich_geolocalisation(
            source_csv=source_csv,
            output_geoloc_xlsx=output_geoloc_xlsx,
            output_non_geoloc_xlsx=output_non_geoloc_xlsx,
            output_gpkg=output_gpkg,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_diagnose() -> dict[str, Any]:
    """Run comprehensive system diagnostic for FME Form & Flow."""
    return _execute_tool("fme_diagnose", {}, lambda: workspace_tools.fme_diagnose())


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def fme_open_in_workbench(workspace_path: str) -> dict[str, Any]:
    """Launch or bring to focus FME Workbench GUI with the specified workspace.

    Args:
        workspace_path: Path to the .fmw workspace file.
    """
    return _execute_tool(
        "fme_open_in_workbench",
        {"workspace_path": workspace_path},
        lambda: workspace_tools.fme_open_in_workbench(workspace_path=workspace_path),
        audit=True,
    )


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def fme_open_in_inspector(dataset_path: str) -> dict[str, Any]:
    """Launch FME Data Inspector GUI with the specified dataset for visual feature/map inspection.

    Args:
        dataset_path: Path to the spatial or tabular dataset file.
    """
    return _execute_tool(
        "fme_open_in_inspector",
        {"dataset_path": dataset_path},
        lambda: workspace_tools.fme_open_in_inspector(dataset_path=dataset_path),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_inspect_canvas(workspace_path: str) -> dict[str, Any]:
    """Extract structured visual canvas graph from an FME workspace (.fmw).

    Args:
        workspace_path: Path to the .fmw workspace file.
    """
    return _execute_tool(
        "fme_inspect_canvas",
        {"workspace_path": workspace_path},
        lambda: workspace_tools.fme_inspect_canvas(workspace_path=workspace_path),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_preview_dataset(dataset_path: str, limit: int = 10) -> dict[str, Any]:
    """Preview features and schema from any dataset produced or consumed by FME (.gpkg, .xlsx, .csv).

    Args:
        dataset_path: Path to the dataset file.
        limit: Maximum number of sample rows/features to return (1-500).
    """
    return _execute_tool(
        "fme_preview_dataset",
        {"dataset_path": dataset_path, "limit": limit},
        lambda: workspace_tools.fme_preview_dataset(dataset_path=dataset_path, limit=limit),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_audit_performance(workspace_path: str, strict_mode: bool = False) -> dict[str, Any]:
    """Audit FME workspace for performance bottlenecks, heavy transformers, and unindexed inputs.

    Args:
        workspace_path: Path to the .fmw workspace file.
        strict_mode: Apply strict performance scoring penalties.
    """
    return _execute_tool(
        "fme_audit_performance",
        {"workspace_path": workspace_path, "strict_mode": strict_mode},
        lambda: workspace_tools.fme_audit_performance(
            workspace_path=workspace_path, strict_mode=strict_mode
        ),
    )


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def fme_export_markdown_docs(
    workspace_path: str,
    output_file: str | None = None,
    include_canvas_summary: bool = True,
) -> dict[str, Any]:
    """Generate clean markdown documentation from .fmw bookmarks, annotations, and metadata.

    Args:
        workspace_path: Path to the .fmw workspace file.
        output_file: Optional authorised .md file path to save the generated documentation.
        include_canvas_summary: Include canvas link connectivity statistics.
    """
    return _execute_tool(
        "fme_export_markdown_docs",
        {"workspace_path": workspace_path, "output_file": output_file},
        lambda: workspace_tools.fme_export_markdown_docs(
            workspace_path=workspace_path,
            output_file=output_file,
            include_canvas_summary=include_canvas_summary,
        ),
        audit=bool(output_file),
    )


# ==============================================================================
# FME FLOW TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY_REMOTE)
async def fme_flow_list_repositories() -> dict[str, Any]:
    """List all accessible repositories on the configured FME Flow server."""
    principal, _, _ = _resolve_caller_context()
    return await _execute_tool_async(
        "fme_flow_list_repositories",
        {},
        lambda: workspace_tools.fme_flow_list_repositories(principal=principal),
    )


@mcp_server.tool(annotations=_READ_ONLY_REMOTE)
async def fme_flow_list_workspaces(repository: str) -> dict[str, Any]:
    """List workspaces inside a specific FME Flow repository.

    Args:
        repository: FME Flow repository name.
    """
    principal, _, _ = _resolve_caller_context()
    return await _execute_tool_async(
        "fme_flow_list_workspaces",
        {"repository": repository},
        lambda: workspace_tools.fme_flow_list_workspaces(
            repository=repository, principal=principal
        ),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE_REMOTE)
async def fme_flow_submit_job(
    repository: str,
    workspace: str,
    parameters: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Submit an asynchronous translation job to FME Flow.

    Args:
        repository: Target FME Flow repository name.
        workspace: Workspace filename in the repository (e.g. 'process.fmw').
        parameters: Optional published parameter key-value dictionary.
    """
    principal, _, _ = _resolve_caller_context()
    return await _execute_tool_async(
        "fme_flow_submit_job",
        {"repository": repository, "workspace": workspace, "parameters": parameters},
        lambda: workspace_tools.fme_flow_submit_job(
            repository=repository,
            workspace=workspace,
            parameters=parameters,
            principal=principal,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY_REMOTE)
async def fme_flow_get_job_status(job_id: int) -> dict[str, Any]:
    """Query execution status of an active or historical FME Flow job.

    Args:
        job_id: Non-negative numeric FME Flow job ID.
    """
    principal, _, _ = _resolve_caller_context()
    return await _execute_tool_async(
        "fme_flow_get_job_status",
        {"job_id": job_id},
        lambda: workspace_tools.fme_flow_get_job_status(job_id=job_id, principal=principal),
    )


@mcp_server.tool(annotations=_READ_ONLY_REMOTE)
async def fme_flow_get_job_log(job_id: int) -> dict[str, Any]:
    """Retrieve redacted execution log text for an FME Flow job.

    Args:
        job_id: Non-negative numeric FME Flow job ID.
    """
    principal, _, _ = _resolve_caller_context()
    return await _execute_tool_async(
        "fme_flow_get_job_log",
        {"job_id": job_id},
        lambda: workspace_tools.fme_flow_get_job_log(job_id=job_id, principal=principal),
    )


# ==============================================================================
# SPATIAL TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def gis_reproject(
    x: float,
    y: float,
    source_epsg: int = 4326,
    target_epsg: int = 2154,
) -> dict[str, Any]:
    """Reproject 2D coordinates between CRS (EPSG:4326, EPSG:2154, EPSG:3857, and pyproj CRS).

    Args:
        x: X coordinate (e.g. longitude in WGS84).
        y: Y coordinate (e.g. latitude in WGS84).
        source_epsg: Source EPSG integer code (default 4326).
        target_epsg: Target EPSG integer code (default 2154).
    """
    return _execute_tool(
        "gis_reproject",
        {"x": x, "y": y, "source_epsg": source_epsg, "target_epsg": target_epsg},
        lambda: spatial_tools.gis_reproject(
            x=x, y=y, source_epsg=source_epsg, target_epsg=target_epsg
        ),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_buffer(
    center_lon: float,
    center_lat: float,
    radius_metres: float,
    num_points: int = 32,
) -> dict[str, Any]:
    """Generate a geographic circular buffer polygon as a standard GeoJSON geometry.

    Args:
        center_lon: Center longitude in WGS84 degrees.
        center_lat: Center latitude in WGS84 degrees.
        radius_metres: Buffer radius in metres (>= 0).
        num_points: Number of perimeter vertices (3-1024).
    """
    return _execute_tool(
        "gis_buffer",
        {
            "center_lon": center_lon,
            "center_lat": center_lat,
            "radius_metres": radius_metres,
            "num_points": num_points,
        },
        lambda: spatial_tools.gis_buffer(
            center_lon=center_lon,
            center_lat=center_lat,
            radius_metres=radius_metres,
            num_points=num_points,
        ),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_validate_geometry(geojson_geometry: dict[str, Any]) -> dict[str, Any]:
    """Validate a GeoJSON geometry for structural completeness, finite coordinates, and closed rings.

    Args:
        geojson_geometry: GeoJSON geometry or Feature dictionary.
    """
    return _execute_tool(
        "gis_validate_geometry",
        {},
        lambda: spatial_tools.gis_validate_geometry(geojson_geometry=geojson_geometry),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_intersection(
    geom1: dict[str, Any] | str,
    geom2: dict[str, Any] | str,
    engine: str = "auto",
) -> dict[str, Any]:
    """Compute the topological intersection between two geospatial geometries.

    Args:
        geom1: First geometry as GeoJSON dict, Feature dict, or WKT string.
        geom2: Second geometry as GeoJSON dict, Feature dict, or WKT string.
        engine: Processing engine ('auto', 'shapely', or 'fme').
    """
    return _execute_tool(
        "gis_intersection",
        {"engine": engine},
        lambda: spatial_tools.gis_intersection(geom1=geom1, geom2=geom2, engine=engine),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_difference(
    geom1: dict[str, Any] | str,
    geom2: dict[str, Any] | str,
    engine: str = "auto",
) -> dict[str, Any]:
    """Compute the topological difference between two geospatial geometries (geom1 minus geom2).

    Args:
        geom1: Base geometry as GeoJSON dict, Feature dict, or WKT string.
        geom2: Geometry to subtract as GeoJSON dict, Feature dict, or WKT string.
        engine: Processing engine ('auto', 'shapely', or 'fme').
    """
    return _execute_tool(
        "gis_difference",
        {"engine": engine},
        lambda: spatial_tools.gis_difference(geom1=geom1, geom2=geom2, engine=engine),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_simplify(
    geometry: dict[str, Any] | str,
    tolerance: float = 0.01,
    preserve_topology: bool = True,
    engine: str = "auto",
) -> dict[str, Any]:
    """Simplify a geometry using Douglas-Peucker while preserving general shape.

    Args:
        geometry: Input geometry as GeoJSON dict, Feature dict, or WKT string.
        tolerance: Simplification distance tolerance (>= 0.0).
        preserve_topology: Preserve valid topology and prevent self-intersections.
        engine: Processing engine ('auto', 'shapely', or 'fme').
    """
    return _execute_tool(
        "gis_simplify",
        {"tolerance": tolerance, "preserve_topology": preserve_topology, "engine": engine},
        lambda: spatial_tools.gis_simplify(
            geometry=geometry,
            tolerance=tolerance,
            preserve_topology=preserve_topology,
            engine=engine,
        ),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gis_bounding_box(
    geometry: dict[str, Any] | list[Any] | str,
    engine: str = "auto",
) -> dict[str, Any]:
    """Calculate the minimum bounding box envelope of a geometry, coordinate list, or WKT string.

    Args:
        geometry: GeoJSON dict, Feature dict, coordinate list, bbox array, or WKT string.
        engine: Processing engine ('auto', 'shapely', or 'fme').
    """
    return _execute_tool(
        "gis_bounding_box",
        {"engine": engine},
        lambda: spatial_tools.gis_bounding_box(geometry=geometry, engine=engine),
    )


# ==============================================================================
# DATASET TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def data_read_metadata(dataset_path: str, tenant_id: str = "default") -> dict[str, Any]:
    """Extract metadata, file size, line counts, PII column hints, and format characteristics.

    Args:
        dataset_path: Authorised path to dataset file.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "data_read_metadata",
        {"dataset_path": dataset_path, "tenant_id": tenant_id},
        lambda: dataset_tools.data_read_metadata(dataset_path=dataset_path, tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def data_profile(
    dataset_path: str,
    max_rows: int = 1000,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Profile tabular data (completeness, null counts, distinct values) up to max_rows.

    Args:
        dataset_path: Authorised path to CSV/TSV dataset.
        max_rows: Maximum data rows to scan (1-100,000).
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "data_profile",
        {"dataset_path": dataset_path, "max_rows": max_rows, "tenant_id": tenant_id},
        lambda: dataset_tools.data_profile(
            dataset_path=dataset_path, max_rows=max_rows, tenant_id=tenant_id
        ),
        audit=True,
    )


# ==============================================================================
# QUALITY TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def quality_score_dataset(
    dataset_path: str,
    max_rows: int = 100000,
    allow_pii: bool = False,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Calculate an overall data quality index (0-100) based on attribute completeness.

    Args:
        dataset_path: Authorised path to CSV/TSV dataset.
        max_rows: Maximum data rows to evaluate (1-100,000).
        allow_pii: Explicit override to score datasets classified as CONFIDENTIAL_PII.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "quality_score_dataset",
        {"dataset_path": dataset_path, "max_rows": max_rows, "allow_pii": allow_pii},
        lambda: quality_tools.quality_score_dataset(
            dataset_path=dataset_path,
            max_rows=max_rows,
            allow_pii=allow_pii,
            tenant_id=tenant_id,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def quality_generate_data_contract(
    dataset_name: str,
    schema_columns: dict[str, str],
    classification: str | None = None,
    contains_pii: bool | None = None,
    lawful_basis: str = "legitimate_interest",
    retention_days: int = 365,
    pii_columns: list[str] | None = None,
    owner: str = "Data Platform Team",
) -> dict[str, Any]:
    """Generate a machine-readable GDPR-aware Data Contract YAML specification.

    Args:
        dataset_name: Logical dataset name.
        schema_columns: Mapping of column names to data types.
        classification: Optional governance classification tag.
        contains_pii: Whether the dataset contains personal data (auto-detected if omitted).
        lawful_basis: GDPR Art. 6 lawful basis string.
        retention_days: Data retention horizon in days (default 365).
        pii_columns: Explicit list of PII column names (auto-detected if omitted).
        owner: Responsible data steward or team.
    """
    return _execute_tool(
        "quality_generate_data_contract",
        {"dataset_name": dataset_name, "contains_pii": contains_pii},
        lambda: quality_tools.quality_generate_data_contract(
            dataset_name=dataset_name,
            schema_columns=schema_columns,
            classification=classification,
            contains_pii=contains_pii,
            lawful_basis=lawful_basis,
            retention_days=retention_days,
            pii_columns=pii_columns,
            owner=owner,
        ),
    )


# ==============================================================================
# CATALOGUE & LINEAGE TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def catalog_register_asset(
    asset_id: str,
    asset_name: str,
    asset_type: str,
    description: str = "",
    owner: str = "GIS Team",
    tenant_id: str = "default",
    lawful_basis: str = "legitimate_interest",
    purpose: str = "",
    retention_days: int | None = None,
    contains_pii: bool = False,
    classification: str | None = None,
    parent_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Register a spatial dataset, table, or FME workspace in the enterprise catalogue.

    Args:
        asset_id: Unique asset identifier (URN or slug).
        asset_name: Human-readable asset name.
        asset_type: Asset category ('workspace', 'vector_layer', 'raster', 'table').
        description: Optional asset description.
        owner: Responsible team or steward.
        tenant_id: Tenant isolation namespace.
        lawful_basis: GDPR Art. 6 lawful basis.
        purpose: GDPR Art. 30 processing purpose.
        retention_days: Optional retention period in days.
        contains_pii: Whether the asset stores personal data.
        classification: Optional explicit data classification tag.
        parent_ids: Optional upstream asset IDs for lineage tracking.
    """
    return _execute_tool(
        "catalog_register_asset",
        {"asset_id": asset_id, "asset_type": asset_type, "tenant_id": tenant_id},
        lambda: catalog_tools.catalog_register_asset(
            asset_id=asset_id,
            asset_name=asset_name,
            asset_type=asset_type,
            description=description,
            owner=owner,
            tenant_id=tenant_id,
            lawful_basis=lawful_basis,
            purpose=purpose,
            retention_days=retention_days,
            contains_pii=contains_pii,
            classification=classification,
            parent_ids=parent_ids,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def catalog_search_assets(query: str, tenant_id: str = "default") -> dict[str, Any]:
    """Search registered assets by keyword matching in ID, name, type, or description.

    Args:
        query: Search keyword string.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "catalog_search_assets",
        {"query": query, "tenant_id": tenant_id},
        lambda: catalog_tools.catalog_search_assets(query=query, tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def catalog_get_lineage(asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve registered upstream and downstream dependency graph for an asset.

    Args:
        asset_id: Identifier of the registered asset.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "catalog_get_lineage",
        {"asset_id": asset_id, "tenant_id": tenant_id},
        lambda: catalog_tools.catalog_get_lineage(asset_id=asset_id, tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE_IDEMPOTENT)
def catalog_delete_asset(asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Delete a registered asset from the tenant catalogue (GDPR Art. 17 erasure).

    Args:
        asset_id: Identifier of the asset to remove.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "catalog_delete_asset",
        {"asset_id": asset_id, "tenant_id": tenant_id},
        lambda: catalog_tools.catalog_delete_asset(asset_id=asset_id, tenant_id=tenant_id),
        audit=True,
    )


# ==============================================================================
# WORKFLOW ORCHESTRATION TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_WRITE_NON_IDEMPOTENT)
def workflow_create(
    name: str,
    steps: list[dict[str, Any]],
    description: str = "",
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Define a multi-step execution workflow DAG chaining allowlisted FME and GIS tools.

    Args:
        name: Human-readable workflow name.
        steps: List of step specifications with 'tool', 'args', and optional 'depends_on'.
        description: Workflow purpose description.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "workflow_create",
        {"name": name, "step_count": len(steps) if isinstance(steps, list) else 0},
        lambda: workflow_tools.workflow_create(
            name=name, steps=steps, description=description, tenant_id=tenant_id
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def workflow_get(workflow_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve details and step graph of a defined workflow.

    Args:
        workflow_id: Unique workflow identifier.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "workflow_get",
        {"workflow_id": workflow_id, "tenant_id": tenant_id},
        lambda: workflow_tools.workflow_get(workflow_id=workflow_id, tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE)
def workflow_run(
    workflow_id: str,
    tenant_id: str = "default",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Validate or execute an orchestrated workflow DAG.

    Args:
        workflow_id: Unique workflow identifier.
        tenant_id: Tenant isolation namespace.
        dry_run: If True (default), validates DAG topology without side-effecting execution.
    """
    return _execute_tool(
        "workflow_run",
        {"workflow_id": workflow_id, "tenant_id": tenant_id, "dry_run": dry_run},
        lambda: workflow_tools.workflow_run(
            workflow_id=workflow_id, tenant_id=tenant_id, dry_run=dry_run
        ),
        audit=True,
    )


# ==============================================================================
# MCP FEDERATION TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def mcp_register_server(
    server_id: str,
    server_url: str,
    transport: str = "http",
    auth_token: str | None = None,
    allow_external_transfer: bool = False,
    overwrite: bool = False,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Register a remote federated MCP server with SSRF, CommandGuard, and consent checks.

    Args:
        server_id: Unique handle for the federated server.
        server_url: HTTP/HTTPS/SSE endpoint URL or allowlisted stdio command.
        transport: Transport type ('http', 'https', 'sse', 'streamable-http', or 'stdio').
        auth_token: Optional bearer token (requires HTTPS; never persisted or returned).
        allow_external_transfer: Explicit GDPR consent flag for outbound data transfer.
        overwrite: Allow replacing an existing server registration.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "mcp_register_server",
        {
            "server_id": server_id,
            "transport": transport,
            "allow_external_transfer": allow_external_transfer,
            "has_auth": bool(auth_token),
        },
        lambda: federation_tools.mcp_register_server(
            server_id=server_id,
            server_url=server_url,
            transport=transport,
            auth_token=auth_token,
            allow_external_transfer=allow_external_transfer,
            overwrite=overwrite,
            tenant_id=tenant_id,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def mcp_list_servers(tenant_id: str = "default") -> dict[str, Any]:
    """List all connected federated MCP servers for a tenant.

    Args:
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "mcp_list_servers",
        {"tenant_id": tenant_id},
        lambda: federation_tools.mcp_list_servers(tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_DESTRUCTIVE_IDEMPOTENT)
def mcp_remove_server(server_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Remove a registered federated MCP server for a tenant.

    Args:
        server_id: Identifier of the federated server to remove.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "mcp_remove_server",
        {"server_id": server_id, "tenant_id": tenant_id},
        lambda: federation_tools.mcp_remove_server(server_id=server_id, tenant_id=tenant_id),
        audit=True,
    )


# ==============================================================================
# AI ASSISTANCE TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def ai_explain_workspace(workspace_path: str) -> dict[str, Any]:
    """Generate an architectural summary of what an FME workspace does.

    Args:
        workspace_path: Path to the .fmw workspace file.
    """
    return _execute_tool(
        "ai_explain_workspace",
        {"workspace_path": workspace_path},
        lambda: ai_tools.ai_explain_workspace(workspace_path=workspace_path),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def ai_suggest_transformations(
    source_format: str, destination_format: str, objective: str
) -> dict[str, Any]:
    """Recommend optimal FME transformers and geometric operations for a data pipeline objective.

    Args:
        source_format: Source format name (e.g. 'CSV', 'SHP', 'DWG').
        destination_format: Target format name (e.g. 'GeoJSON', 'PostGIS', 'GPKG').
        objective: Natural language description of the transformation objective.
    """
    return _execute_tool(
        "ai_suggest_transformations",
        {"source_format": source_format, "destination_format": destination_format},
        lambda: ai_tools.ai_suggest_transformations(
            source_format=source_format,
            destination_format=destination_format,
            objective=objective,
        ),
    )


# ==============================================================================
# GOVERNANCE, PRIVACY & AUDIT TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def gov_get_tenant_config(tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve security configuration, active guards, and quotas for the current tenant.

    Args:
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "gov_get_tenant_config",
        {"tenant_id": tenant_id},
        lambda: governance_tools.gov_get_tenant_config(tenant_id=tenant_id),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gov_redact_pii(text: str) -> dict[str, Any]:
    """Scan and scrub sensitive personal data (emails, cards, IBANs) and authentication secrets.

    Args:
        text: Arbitrary text string to redact.
    """
    return _execute_tool(
        "gov_redact_pii",
        {"original_length": len(text) if isinstance(text, str) else 0},
        lambda: governance_tools.gov_redact_pii(text=text),
    )


@mcp_server.tool(annotations=_WRITE_IDEMPOTENT)
def gov_classify_dataset(
    dataset_name: str,
    contains_pii: bool = False,
    is_internal_only: bool = True,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Assign and persist data governance classification tags (PUBLIC, INTERNAL, CONFIDENTIAL_PII).

    Args:
        dataset_name: Dataset name or filesystem path.
        contains_pii: Whether the dataset contains identifiable personal data.
        is_internal_only: Whether the dataset is restricted from public release.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "gov_classify_dataset",
        {
            "dataset_name": dataset_name,
            "contains_pii": contains_pii,
            "is_internal_only": is_internal_only,
            "tenant_id": tenant_id,
        },
        lambda: governance_tools.gov_classify_dataset(
            dataset_name=dataset_name,
            contains_pii=contains_pii,
            is_internal_only=is_internal_only,
            tenant_id=tenant_id,
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_DESTRUCTIVE_IDEMPOTENT)
def gov_erase_data(subject_or_asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Erase catalogue records, classification tags, and audit entries (GDPR Art. 17).

    Args:
        subject_or_asset_id: Principal ID, asset ID, or dataset identifier to erase.
        tenant_id: Tenant isolation namespace.
    """
    return _execute_tool(
        "gov_erase_data",
        {"subject_or_asset_id": subject_or_asset_id, "tenant_id": tenant_id},
        lambda: governance_tools.gov_erase_data(
            subject_or_asset_id=subject_or_asset_id, tenant_id=tenant_id
        ),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def gov_export_audit_log(
    limit: int = 100,
    tenant_id: str = "default",
    verify_chain: bool = True,
) -> dict[str, Any]:
    """Export redacted audit log entries and verify cryptographic hash-chain integrity (GDPR Art. 15).

    Args:
        limit: Maximum number of audit events to return (1-1000).
        tenant_id: Tenant isolation namespace.
        verify_chain: Whether to verify hash-chain integrity across stored events.
    """
    return _execute_tool(
        "gov_export_audit_log",
        {"limit": limit, "tenant_id": tenant_id, "verify_chain": verify_chain},
        lambda: governance_tools.gov_export_audit_log(
            limit=limit, tenant_id=tenant_id, verify_chain=verify_chain
        ),
        audit=True,
    )


# ==============================================================================
# UTILITY TOOLS
# ==============================================================================


@mcp_server.tool(annotations=_READ_ONLY)
def fme_info() -> dict[str, Any]:
    """Retrieve full FME Form installation, build, licensing, and runtime details."""
    return _execute_tool("fme_info", {}, lambda: util_tools.fme_info())


@mcp_server.tool(annotations=_READ_ONLY)
def fme_list_transformers(search: str | None = None) -> dict[str, Any]:
    """List transformers installed in FME Form with optional keyword filtering.

    Args:
        search: Optional keyword filter (e.g. 'Buffer', 'Tester', 'Spatial').
    """
    return _execute_tool(
        "fme_list_transformers",
        {"search": search},
        lambda: util_tools.fme_list_transformers(search=search),
    )


@mcp_server.tool(annotations=_READ_ONLY)
def fme_list_packages() -> dict[str, Any]:
    """List official FME Hub packages installed on the local system."""
    return _execute_tool("fme_list_packages", {}, lambda: util_tools.fme_list_packages())


@mcp_server.tool(annotations=_DESTRUCTIVE)
def fme_execute_python(code: str, timeout_seconds: int = 120) -> dict[str, Any]:
    """Execute Python code inside FME Form's embedded Python runtime (requires opt-in flag).

    Args:
        code: Python script source code (<= 50,000 chars).
        timeout_seconds: Maximum execution timeout in seconds (1-300).
    """
    return _execute_tool(
        "fme_execute_python",
        {
            "code_chars": len(code) if isinstance(code, str) else 0,
            "timeout_seconds": timeout_seconds,
        },
        lambda: util_tools.fme_execute_python(code=code, timeout_seconds=timeout_seconds),
        audit=True,
    )


@mcp_server.tool(annotations=_READ_ONLY)
def util_ping() -> dict[str, Any]:
    """Health check ping verifying that fme-mcp server is active and responsive."""
    return _execute_tool("util_ping", {}, lambda: util_tools.util_ping())


@mcp_server.tool(annotations=_READ_ONLY)
def util_version() -> dict[str, Any]:
    """Retrieve current version and licensing metadata of fme-mcp."""
    return _execute_tool("util_version", {}, lambda: util_tools.util_version())


@mcp_server.tool(annotations=_READ_ONLY)
def util_validate_coordinates(latitude: float, longitude: float) -> dict[str, Any]:
    """Validate whether geographic coordinates fall within standard WGS84 ranges.

    Args:
        latitude: Latitude in decimal degrees (-90.0 to 90.0).
        longitude: Longitude in decimal degrees (-180.0 to 180.0).
    """
    return _execute_tool(
        "util_validate_coordinates",
        {"latitude": latitude, "longitude": longitude},
        lambda: util_tools.util_validate_coordinates(latitude=latitude, longitude=longitude),
    )
