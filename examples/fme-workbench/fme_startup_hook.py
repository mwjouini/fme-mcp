"""FME Workbench Interactive Bridge Hook.

Copy and paste this script into FME Workbench:
Navigator -> Workspace Parameters -> Scripting -> Startup / Shutdown Python Script.

This sends non-blocking notifications to the local `fme-mcp` bridge server
(127.0.0.1:9877) when you run translations in FME Workbench. If the bridge server
is not active, it fails silently and has zero effect on your translation.
"""

from __future__ import annotations

import json
import os
import re
import socket
import time
from typing import Any

BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 9877

_SCRUB_PATTERNS = [
    (re.compile(r"([a-zA-Z][a-zA-Z0-9+.-]*://)([^:/@\s]+):([^/@\s]+)@"), r"\1[REDACTED]@"),
    (re.compile(r"Bearer\s+[A-Za-z0-9_.\-+/=]{8,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?([^'\"\s]+)['\"]?",
            re.IGNORECASE,
        ),
        r"\1=[REDACTED]",
    ),
]


def _redact_text(value: Any) -> str:
    text = str(value or "")
    for pat, repl in _SCRUB_PATTERNS:
        text = pat.sub(repl, text)
    return text


def _resolve_bridge_port() -> int:
    raw = os.environ.get("FME_MCP_BRIDGE_PORT", str(DEFAULT_BRIDGE_PORT))
    try:
        port = int(raw)
        if 1024 <= port <= 65535:
            return port
    except (TypeError, ValueError):
        pass
    return DEFAULT_BRIDGE_PORT


def _get_workspace_name(fme_mod: Any) -> str:
    macros = getattr(fme_mod, "macroValues", {})
    if isinstance(macros, dict):
        name = macros.get("FME_WORKSPACE_NAME") or macros.get("FME_MF_NAME") or "Unknown"
        return _redact_text(name)
    return "Unknown"


def send_bridge_event(event_type: str, details: dict[str, Any] | None = None) -> None:
    """Send a lightweight flat NDJSON event to fme-mcp over local loopback socket."""
    payload: dict[str, Any] = {
        "event": event_type,
        "timestamp": time.time(),
    }
    if details:
        for key, val in details.items():
            payload[key] = _redact_text(val) if isinstance(val, str) else val

    token = os.environ.get("FME_MCP_BRIDGE_TOKEN", "")
    if token:
        payload["token"] = token

    port = _resolve_bridge_port()
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.5)
        sock.connect((BRIDGE_HOST, port))
        sock.sendall((json.dumps(payload, default=str) + "\n").encode("utf-8"))
        try:
            sock.recv(4096)
        except Exception:
            pass
    except Exception:
        # Bridge server is not running or unreachable — proceed normally
        pass
    finally:
        if sock is not None:
            try:
                sock.close()
            except Exception:
                pass


def on_workspace_startup() -> None:
    """Notify fme-mcp that an FME translation has started."""
    try:
        import fme  # Built-in FME Python module

        workspace_name = _get_workspace_name(fme)
    except ImportError:
        workspace_name = "Unknown"

    send_bridge_event("translation_started", {"workspace": workspace_name})


def on_workspace_shutdown() -> None:
    """Notify fme-mcp of translation outcome and statistics."""
    details: dict[str, Any] = {}
    try:
        import fme

        details["status"] = "SUCCESS" if getattr(fme, "status", True) else "FAILED"
        details["failure_message"] = _redact_text(getattr(fme, "failureMessage", ""))
        details["features_read"] = getattr(fme, "featuresRead", 0)
        details["features_written"] = getattr(fme, "featuresWritten", 0)
        details["workspace"] = _get_workspace_name(fme)
    except ImportError:
        details["status"] = "UNKNOWN"
        details["workspace"] = "Unknown"

    send_bridge_event("translation_finished", details)


def _auto_dispatch() -> None:
    try:
        import fme

        if hasattr(fme, "status"):
            on_workspace_shutdown()
        else:
            on_workspace_startup()
    except ImportError:
        if __name__ == "__main__":
            send_bridge_event("ping", {"workspace": "standalone_test", "test": True})


_auto_dispatch()
