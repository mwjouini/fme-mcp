"""Utility Tools: Diagnostics, environment introspection, and low-level FME execution."""

from __future__ import annotations

import hashlib
import math
import subprocess
from typing import Any

from fme_mcp import __version__
from fme_mcp.core.config import settings
from fme_mcp.core.errors import (
    CommandInjectionError,
    FMEMCPError,
    WorkspaceExecutionError,
)
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.fme.fme_form_client import fme_form_client
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.redaction import redaction_engine

MAX_PYTHON_CODE_CHARS = 50_000
MIN_PYTHON_TIMEOUT_SECONDS = 1
MAX_PYTHON_TIMEOUT_SECONDS = 300
MAX_SEARCH_TERM_CHARS = 256


def fme_info() -> dict[str, Any]:
    """Retrieve full FME Form installation, build, licensing, and runtime details."""
    audit_logger.record_event("mcp-user", "fme_info", event_type="FME_INFO")
    try:
        info = fme_form_client.get_info()
        return MCPToolResponse(
            success=True,
            data=redaction_engine.redact_data(info),
        ).to_dict()
    except FMEMCPError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INFO_ERROR", "message": redaction_engine.redact_text(str(err))},
        ).to_dict()


def fme_list_transformers(search: str | None = None) -> dict[str, Any]:
    """List transformers installed in FME Form with optional keyword filtering.

    Args:
        search: Optional search term (e.g. 'Buffer', 'Tester', 'Spatial').
    """
    if search is not None and len(search) > MAX_SEARCH_TERM_CHARS:
        return MCPToolResponse(
            success=False,
            error={
                "code": "VALIDATION_ERROR",
                "message": f"search term must not exceed {MAX_SEARCH_TERM_CHARS} characters",
            },
        ).to_dict()

    audit_logger.record_event(
        "mcp-user",
        "fme_list_transformers",
        parameters={"search": redaction_engine.redact_text(search) if search else None},
        event_type="FME_LIST_TRANSFORMERS",
    )
    try:
        tfs = fme_form_client.list_transformers(search=search)
        return MCPToolResponse(
            success=True,
            data=redaction_engine.redact_data(
                {"count": len(tfs), "search": search, "transformers": tfs}
            ),
        ).to_dict()
    except FMEMCPError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={
                "code": "LIST_TRANSFORMERS_ERROR",
                "message": redaction_engine.redact_text(str(err)),
            },
        ).to_dict()


def fme_list_packages() -> dict[str, Any]:
    """List official FME Hub packages installed on the local system."""
    audit_logger.record_event("mcp-user", "fme_list_packages", event_type="FME_LIST_PACKAGES")
    try:
        pkgs = fme_form_client.list_packages()
        return MCPToolResponse(
            success=True,
            data=redaction_engine.redact_data({"count": len(pkgs), "packages": pkgs}),
        ).to_dict()
    except FMEMCPError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={
                "code": "LIST_PACKAGES_ERROR",
                "message": redaction_engine.redact_text(str(err)),
            },
        ).to_dict()


def fme_execute_python(code: str, timeout_seconds: int = 120) -> dict[str, Any]:
    """Execute arbitrary Python code inside FME Form's embedded Python runtime (with fmeobjects).

    Args:
        code: Python script content to run.
        timeout_seconds: Process execution timeout in seconds (1 to 300, default 120).
    """
    if not isinstance(code, str) or not code.strip():
        return MCPToolResponse(
            success=False,
            error={"code": "VALIDATION_ERROR", "message": "code must be a non-empty string"},
        ).to_dict()

    if len(code) > MAX_PYTHON_CODE_CHARS:
        return MCPToolResponse(
            success=False,
            error={
                "code": "VALIDATION_ERROR",
                "message": f"code exceeds maximum length of {MAX_PYTHON_CODE_CHARS} characters",
            },
        ).to_dict()

    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, int)
        or timeout_seconds < MIN_PYTHON_TIMEOUT_SECONDS
        or timeout_seconds > MAX_PYTHON_TIMEOUT_SECONDS
    ):
        return MCPToolResponse(
            success=False,
            error={
                "code": "VALIDATION_ERROR",
                "message": f"timeout_seconds must be an integer between {MIN_PYTHON_TIMEOUT_SECONDS} and {MAX_PYTHON_TIMEOUT_SECONDS}",
            },
        ).to_dict()

    if not settings.fme_form_enabled or not settings.allow_python_execution:
        audit_logger.record_event(
            "mcp-user",
            "fme_execute_python",
            parameters={
                "code_bytes": len(code.encode("utf-8")),
                "timeout_seconds": timeout_seconds,
            },
            status="DENIED",
            event_type="EXECUTE_PYTHON",
        )
        return MCPToolResponse(
            success=False,
            error={
                "code": "EXECUTION_DISABLED",
                "message": "Python execution is disabled (requires fme_form_enabled and FME_MCP_ALLOW_PYTHON_EXECUTION=true).",
            },
        ).to_dict()

    code_sha256 = hashlib.sha256(code.encode("utf-8")).hexdigest()
    audit_logger.record_event(
        "mcp-user",
        "fme_execute_python",
        parameters={
            "code_sha256": code_sha256,
            "code_chars": len(code),
            "timeout_seconds": timeout_seconds,
        },
        event_type="EXECUTE_PYTHON",
    )

    try:
        res = fme_form_client.execute_python(code, timeout_seconds=timeout_seconds)
    except CommandInjectionError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except WorkspaceExecutionError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except subprocess.TimeoutExpired:
        return MCPToolResponse(
            success=False,
            error={
                "code": "EXECUTION_TIMEOUT",
                "message": f"Python execution timed out after {timeout_seconds} seconds",
            },
        ).to_dict()
    except FMEMCPError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={
                "code": "PYTHON_EXECUTION_ERROR",
                "message": redaction_engine.redact_text(str(err)),
            },
        ).to_dict()

    redacted_res = redaction_engine.redact_data(res)
    success = bool(redacted_res.get("success", False))
    error_payload: dict[str, Any] | None = None
    if not success:
        stderr_msg = str(redacted_res.get("stderr") or "").strip()
        error_payload = {
            "code": "PYTHON_EXECUTION_FAILED",
            "message": stderr_msg
            or f"Execution failed with exit code {redacted_res.get('exit_code')}",
        }

    return MCPToolResponse(
        success=success,
        duration_seconds=redacted_res.get("duration_seconds"),
        data=redacted_res,
        error=error_payload,
    ).to_dict()


def util_ping() -> dict[str, Any]:
    """Health check ping verifying that fme-mcp server is active and responsive."""
    return MCPToolResponse(success=True, data={"status": "pong", "server": "fme-mcp"}).to_dict()


def util_version() -> dict[str, Any]:
    """Retrieve current version and licensing metadata of fme-mcp."""
    return MCPToolResponse(
        success=True,
        data={
            "version": __version__,
            "license": "Apache-2.0",
            "vendor": "Safe Software Partner Community",
        },
    ).to_dict()


def util_validate_coordinates(latitude: float, longitude: float) -> dict[str, Any]:
    """Validate whether geographic coordinates fall within standard WGS84 ranges.

    Args:
        latitude: Latitude (-90.0 to 90.0).
        longitude: Longitude (-180.0 to 180.0).
    """
    if (
        isinstance(latitude, bool)
        or isinstance(longitude, bool)
        or not isinstance(latitude, (int, float))
        or not isinstance(longitude, (int, float))
        or not math.isfinite(latitude)
        or not math.isfinite(longitude)
    ):
        return MCPToolResponse(
            success=False,
            error={
                "code": "INVALID_COORDINATES",
                "message": "Latitude and longitude must be finite numeric values.",
            },
        ).to_dict()

    valid_lat = -90.0 <= latitude <= 90.0
    valid_lon = -180.0 <= longitude <= 180.0
    return MCPToolResponse(
        success=valid_lat and valid_lon,
        data={
            "latitude": latitude,
            "longitude": longitude,
            "valid_latitude": valid_lat,
            "valid_longitude": valid_lon,
        },
    ).to_dict()
