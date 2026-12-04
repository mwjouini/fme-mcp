"""FME Custom Transformer Bridge Implementation.

Designed to be executed directly inside FME Workbench via a PythonCaller
or embedded Custom Transformer (.fmx) using FME's built-in Python runtime.
Zero external dependencies required.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import subprocess
import sys
import time
from typing import Any

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 9877
MAX_PAYLOAD_BYTES = 512 * 1024

_SENSITIVE_KEY_NAMES = frozenset(
    {
        "password",
        "passwd",
        "pwd",
        "secret",
        "api_key",
        "apikey",
        "token",
        "auth_token",
        "access_token",
        "fme_flow_token",
        "encryption_key",
        "dsn",
        "connection_string",
        "email",
        "mail",
        "phone",
        "tel",
        "mobile",
        "iban",
        "ssn",
        "nir",
    }
)
_SCRUB_PATTERNS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9_.\-+/=]{8,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?([^'\"\s]+)['\"]?",
            re.IGNORECASE,
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"), "[REDACTED_CARD]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b"), "[REDACTED_EMAIL]"),
]


def _scrub_value(value: Any, depth: int = 0) -> Any:
    if depth > 16:
        return "[TRUNCATED]"
    if isinstance(value, str):
        out = value
        for pat, repl in _SCRUB_PATTERNS:
            out = pat.sub(repl, out)
        return out
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            k_str = str(k)
            if k_str.lower() in _SENSITIVE_KEY_NAMES:
                cleaned[k_str] = "[REDACTED]"
            else:
                cleaned[k_str] = _scrub_value(v, depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item, depth + 1) for item in value]
    return value


def is_bridge_running(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> bool:
    """Check if loopback bridge socket is listening."""
    try:
        with socket.create_connection((host, port), timeout=0.5):
            return True
    except OSError:
        return False


def ensure_bridge_started(host: str = DEFAULT_HOST, port: int = DEFAULT_PORT) -> bool:
    """Ensure the fme-mcp loopback bridge server is active; launch if offline."""
    if is_bridge_running(host, port):
        return True

    # Attempt to auto-start only the loopback bridge daemon if fme_mcp is importable
    try:
        bootstrap = (
            "import time; "
            "from fme_mcp.fme.fme_bridge import FMEBridgeServer; "
            f"srv = FMEBridgeServer(host={host!r}, port={int(port)}); "
            "srv.start(); "
            "exec('while srv.running:\\n time.sleep(1)')"
        )
        cmd = [sys.executable, "-c", bootstrap]
        subprocess.Popen(
            cmd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL,
            start_new_session=(sys.platform != "win32"),
        )
        for _ in range(6):
            time.sleep(0.5)
            if is_bridge_running(host, port):
                return True
    except Exception:
        pass
    return is_bridge_running(host, port)


class MCPConnectorTransformer:
    """FME PythonCaller Transformer class for AI Agent & MCP integration."""

    def __init__(self) -> None:
        self.host = DEFAULT_HOST
        self.port = DEFAULT_PORT
        self.connected = False
        self.sock: socket.socket | None = None
        self._setup_connection()

    def _setup_connection(self) -> None:
        """Connect to the local loopback bridge, closing any prior socket cleanly."""
        self.close()
        if not (1024 <= int(self.port) <= 65535):
            return
        if ensure_bridge_started(self.host, self.port):
            try:
                sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
                sock.settimeout(3.0)
                sock.connect((self.host, self.port))
                self.sock = sock
                self.connected = True
            except Exception:
                self.connected = False
                self.sock = None

    def _send_and_ack(self, msg: bytes) -> str | None:
        """Send NDJSON payload with single reconnect retry on broken pipe."""
        for attempt in range(2):
            if not self.connected or not self.sock:
                if attempt == 0:
                    self._setup_connection()
                if not self.connected or not self.sock:
                    return None
            try:
                self.sock.sendall(msg)
                with contextlib.suppress(TimeoutError, OSError):
                    raw_reply = self.sock.recv(4096)
                    if isinstance(raw_reply, (bytes, bytearray)) and raw_reply.strip():
                        line = bytes(raw_reply).split(b"\n", 1)[0]
                        parsed = json.loads(line.decode("utf-8"))
                        if isinstance(parsed, dict) and parsed.get("status") == "ERROR":
                            return f"BRIDGE_ERROR: {parsed.get('error', 'unknown')}"
                return "OK"
            except (BrokenPipeError, ConnectionResetError, OSError):
                self.close()
                if attempt == 0:
                    self._setup_connection()
                    continue
                raise
        return None

    def input(self, feature: Any) -> None:
        """Process an incoming FME feature.

        Compatible with both live fmeobjects.FMEFeature and test mock objects.
        """
        port_override = feature.getAttribute("_ai_bridge_port")
        if port_override is not None and port_override != "":
            try:
                target_port = int(port_override)
                if not (1024 <= target_port <= 65535):
                    raise ValueError("port out of range")
                if target_port != self.port:
                    self.port = target_port
                    self._setup_connection()
            except (TypeError, ValueError):
                feature.setAttribute("_mcp_status", "BRIDGE_ERROR")
                feature.setAttribute("_mcp_bridge_port", self.port)
                feature.setAttribute("_ai_response", "Invalid bridge port (expected 1024-65535)")
                if hasattr(self, "pyoutput"):
                    self.pyoutput(feature)
                return

        # 1. Read parameters or attributes
        action = feature.getAttribute("_ai_action") or "INSPECT"
        feature_type = (
            feature.getFeatureType()
            if hasattr(feature, "getFeatureType")
            else str(feature.getAttribute("fme_feature_type") or "Feature")
        )

        # 2. Collect user attributes (honour optional _ai_allowed_attrs allowlist + redact PII)
        allowed_raw = feature.getAttribute("_ai_allowed_attrs")
        allowed_set: set[str] | None = None
        if isinstance(allowed_raw, str) and allowed_raw.strip():
            allowed_set = {a.strip() for a in allowed_raw.split(",") if a.strip()}
        elif isinstance(allowed_raw, (list, tuple, set)):
            allowed_set = {str(a).strip() for a in allowed_raw if str(a).strip()}

        attrs: dict[str, Any] = {}
        if hasattr(feature, "getAllAttributeNames"):
            for name in feature.getAllAttributeNames():
                if name.startswith("fme_") or name.startswith("_mcp_") or name.startswith("_ai_"):
                    continue
                if allowed_set is not None and name not in allowed_set:
                    continue
                attrs[name] = feature.getAttribute(name)

        scrubbed_attrs = _scrub_value(attrs)

        params_payload: dict[str, Any] = {
            "event": "feature_process",
            "action": action,
            "feature_type": feature_type,
            "attributes": scrubbed_attrs,
            "timestamp": time.time(),
        }
        bridge_token = os.environ.get("FME_MCP_BRIDGE_TOKEN")
        if bridge_token:
            params_payload["token"] = bridge_token

        payload = {
            "jsonrpc": "2.0",
            "method": "bridge_event",
            "params": params_payload,
        }

        # 3. Transmit through loopback bridge
        response_text = ""
        status = "OFFLINE"
        if self.connected and self.sock:
            try:
                encoded = (json.dumps(payload, default=str) + "\n").encode("utf-8")
                if len(encoded) > MAX_PAYLOAD_BYTES:
                    status = "BRIDGE_ERROR"
                    response_text = "Feature payload exceeds 512 KiB safety limit"
                else:
                    ack = self._send_and_ack(encoded)
                    if ack and ack.startswith("BRIDGE_ERROR:"):
                        status = "BRIDGE_ERROR"
                        response_text = ack
                    elif ack == "OK":
                        status = "CONNECTED"
                        response_text = (
                            f"Feature '{feature_type}' streamed to AI Agent via port {self.port}"
                        )
                    else:
                        status = "BRIDGE_STANDALONE"
                        response_text = "FME processed feature locally (Bridge daemon offline)"
            except Exception as exc:
                status = f"ERROR: {exc}"
                self.connected = False
        else:
            status = "BRIDGE_STANDALONE"
            response_text = "FME processed feature locally (Bridge daemon offline)"

        # 4. Set enrichment attributes on feature
        feature.setAttribute("_mcp_status", status)
        feature.setAttribute("_mcp_bridge_port", self.port)
        feature.setAttribute("_ai_response", response_text)

        # Output feature to next transformer in pipeline
        if hasattr(self, "pyoutput"):
            self.pyoutput(feature)

    def close(self) -> None:
        """Close socket connection on translation termination."""
        if self.sock:
            with contextlib.suppress(Exception):
                self.sock.close()
            self.sock = None
            self.connected = False


# Backward compatibility alias
MCPAgentBridgeTransformer = MCPConnectorTransformer
