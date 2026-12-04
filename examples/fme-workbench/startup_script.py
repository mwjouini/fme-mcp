# ==============================================================================
# FME Workbench Startup Python Script
# ==============================================================================
# Paste this entire script into FME Workbench:
# Navigator -> Workspace Parameters -> Scripting -> Startup Python Script
#
# This sends an interactive event to the local fme-mcp bridge (127.0.0.1:9877).
# If fme-mcp is not running, it fails silently with 0 overhead.
# ==============================================================================

import json
import os
import re
import socket
import time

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


def _redact_text(value):
    text = str(value or "")
    for pat, repl in _SCRUB_PATTERNS:
        text = pat.sub(repl, text)
    return text


try:
    import fme

    _macros = getattr(fme, "macroValues", {})
    _raw_name = (
        _macros.get("FME_WORKSPACE_NAME") or _macros.get("FME_MF_NAME") or "Unknown Workspace"
        if isinstance(_macros, dict)
        else "Unknown Workspace"
    )
    _workspace_name = _redact_text(_raw_name)
except ImportError:
    _workspace_name = "Unknown Workspace"

_port = 9877
try:
    _env_port = int(os.environ.get("FME_MCP_BRIDGE_PORT", "9877"))
    if 1024 <= _env_port <= 65535:
        _port = _env_port
except (TypeError, ValueError):
    pass

_payload = {
    "event": "translation_started",
    "timestamp": time.time(),
    "workspace": _workspace_name,
}
_token = os.environ.get("FME_MCP_BRIDGE_TOKEN", "")
if _token:
    _payload["token"] = _token

_sock = None
try:
    _sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    _sock.settimeout(0.3)
    _sock.connect(("127.0.0.1", _port))
    _sock.sendall((json.dumps(_payload) + "\n").encode("utf-8"))
    try:
        _sock.recv(4096)
    except Exception:
        pass
except Exception:
    pass  # Fail silently if bridge server is not active
finally:
    if _sock is not None:
        try:
            _sock.close()
        except Exception:
            pass
