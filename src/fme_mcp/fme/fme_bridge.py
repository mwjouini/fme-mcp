"""FME Live Bridge: Loopback TCP socket bridge connecting FME Desktop and MCP clients.

Provides a secure local loopback socket (127.0.0.1:9877) enabling AI agents to
receive interactive translation notifications and status updates from FME sessions.
"""

from __future__ import annotations

import contextlib
import hmac
import json
import socket
import threading
import time
from collections.abc import Callable
from typing import Any

from fme_mcp.core.config import settings
from fme_mcp.core.logging import get_logger
from fme_mcp.fme.fme_form_client import fme_form_client
from fme_mcp.security.redaction import redaction_engine

logger = get_logger("fme-bridge")

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 9877
MAX_MESSAGE_BYTES = 1024 * 1024  # 1 MiB per NDJSON frame
MAX_CONCURRENT_CLIENTS = 32


class FMEBridgeServer:
    """Non-blocking TCP socket server handling NDJSON commands and events for FME."""

    def __init__(self, host: str = DEFAULT_BRIDGE_HOST, port: int = DEFAULT_BRIDGE_PORT) -> None:
        self.host = host
        self.port = port
        self.running = False
        self._server_sock: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._conn_semaphore = threading.BoundedSemaphore(MAX_CONCURRENT_CLIENTS)
        self.last_event: dict[str, Any] | None = None
        self.last_feature: dict[str, Any] | None = None
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
            "ping": self._handle_ping,
            "diagnose": self._handle_diagnose,
            "inspect_canvas": self._handle_inspect_canvas,
            "open_workbench": self._handle_open_workbench,
            "open_inspector": self._handle_open_inspector,
            "preview_dataset": self._handle_preview_dataset,
            "execute_code": self._handle_execute_code,
            "last_event": self._handle_last_event,
            "last_feature": self._handle_last_feature,
            "bridge_event": self._handle_bridge_event,
            "fme_feature_event": self._handle_fme_feature_event,
        }

    def start(self) -> None:
        """Start listening on the loopback port."""
        if self.running:
            return

        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind((self.host, self.port))
        self._server_sock.listen(16)
        self.running = True

        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()
        logger.info(f"FME Live Bridge server listening on {self.host}:{self.port}")

    def stop(self) -> None:
        """Stop the loopback server."""
        self.running = False
        if self._server_sock:
            with contextlib.suppress(Exception):
                self._server_sock.close()
        logger.info("FME Live Bridge server stopped.")

    def _accept_loop(self) -> None:
        while self.running and self._server_sock:
            try:
                client_sock, _addr = self._server_sock.accept()
                if not self._conn_semaphore.acquire(blocking=False):
                    logger.warning("FME Bridge connection limit reached; dropping client")
                    with contextlib.suppress(Exception):
                        client_sock.close()
                    continue
                threading.Thread(
                    target=self._handle_client, args=(client_sock,), daemon=True
                ).start()
            except Exception:
                break

    @staticmethod
    def _verify_token(req: dict[str, Any], params: dict[str, Any]) -> bool:
        expected = getattr(settings, "bridge_token", None)
        if not expected:
            return True
        provided = req.get("token") or params.get("token")
        if not isinstance(provided, str) or not provided:
            return False
        return hmac.compare_digest(provided, expected)

    def _process_request(self, req: dict[str, Any]) -> dict[str, Any]:
        params = req.get("params", {}) if isinstance(req.get("params"), dict) else {}
        if not self._verify_token(req, params):
            return {"status": "ERROR", "error": "Unauthorized bridge request"}

        cmd = req.get("command") or req.get("method", "")
        if cmd in ("bridge_event", "fme_feature_event") and cmd in self._handlers:
            resp_payload = self._handlers[cmd](params or req)
            return {"status": "SUCCESS", "result": resp_payload}

        event_name = req.get("event") or params.get("event")
        action = req.get("action") or params.get("action")

        if event_name or action:
            redacted_req = redaction_engine.redact_data(req)
            if event_name:
                self.last_event = redacted_req
                logger.info(f"FME Bridge received event: '{event_name}'")
            if action:
                self.last_feature = redacted_req
                logger.info(f"FME Bridge received feature action: '{action}'")
            return {
                "status": "SUCCESS",
                "event": event_name,
                "action": action,
                "received": True,
            }

        handler = self._handlers.get(cmd)
        if handler:
            resp_payload = handler(params)
            return {"status": "SUCCESS", "result": redaction_engine.redact_data(resp_payload)}
        return {"status": "ERROR", "error": f"Unknown command: '{cmd}'"}

    def _handle_client(self, client_sock: socket.socket) -> None:
        try:
            with client_sock:
                client_sock.settimeout(30.0)
                buffer = bytearray()

                while self.running:
                    try:
                        chunk = client_sock.recv(65536)
                    except TimeoutError:
                        break
                    if not chunk:
                        if buffer:
                            self._dispatch_raw_frame(client_sock, bytes(buffer))
                        break

                    buffer.extend(chunk)
                    if len(buffer) > MAX_MESSAGE_BYTES and b"\n" not in buffer:
                        err_resp = {"status": "ERROR", "error": "Message exceeds 1 MiB limit"}
                        with contextlib.suppress(Exception):
                            client_sock.sendall((json.dumps(err_resp) + "\n").encode("utf-8"))
                        break

                    while b"\n" in buffer:
                        line, _, rest = buffer.partition(b"\n")
                        buffer = bytearray(rest)
                        if len(line) > MAX_MESSAGE_BYTES:
                            err_resp = {"status": "ERROR", "error": "Message exceeds 1 MiB limit"}
                            with contextlib.suppress(Exception):
                                client_sock.sendall((json.dumps(err_resp) + "\n").encode("utf-8"))
                            return
                        if line.strip():
                            self._dispatch_raw_frame(client_sock, bytes(line))
        finally:
            self._conn_semaphore.release()

    def _dispatch_raw_frame(self, client_sock: socket.socket, raw_bytes: bytes) -> None:
        try:
            req = json.loads(raw_bytes.decode("utf-8"))
            if not isinstance(req, dict):
                response: dict[str, Any] = {
                    "status": "ERROR",
                    "error": "JSON payload must be an object",
                }
            else:
                response = self._process_request(req)
        except Exception as e:
            response = {"status": "ERROR", "error": redaction_engine.redact_text(str(e))}

        with contextlib.suppress(Exception):
            client_sock.sendall((json.dumps(response) + "\n").encode("utf-8"))

    def _handle_bridge_event(self, params: dict[str, Any]) -> dict[str, Any]:
        redacted = redaction_engine.redact_data(params)
        event_name = redacted.get("event")
        action = redacted.get("action")
        if event_name:
            self.last_event = redacted
        if action:
            self.last_feature = redacted
        return {"event": event_name, "action": action, "received": True}

    def _handle_fme_feature_event(self, params: dict[str, Any]) -> dict[str, Any]:
        redacted = redaction_engine.redact_data(params)
        self.last_feature = redacted
        return {
            "event": redacted.get("event", "feature_process"),
            "action": redacted.get("action"),
            "received": True,
        }

    def _handle_last_event(self, params: dict[str, Any]) -> dict[str, Any]:
        return redaction_engine.redact_data(self.last_event) or {}

    def _handle_last_feature(self, params: dict[str, Any]) -> dict[str, Any]:
        return redaction_engine.redact_data(self.last_feature) or {}

    def _handle_ping(self, params: dict[str, Any]) -> dict[str, Any]:
        return {"pong": True, "timestamp": time.time()}

    def _handle_diagnose(self, params: dict[str, Any]) -> dict[str, Any]:
        return fme_form_client.diagnose()

    def _handle_inspect_canvas(self, params: dict[str, Any]) -> dict[str, Any]:
        return fme_form_client.inspect_canvas(params.get("workspace_path", ""))

    def _handle_open_workbench(self, params: dict[str, Any]) -> dict[str, Any]:
        return fme_form_client.open_in_workbench(params.get("workspace_path", ""))

    def _handle_open_inspector(self, params: dict[str, Any]) -> dict[str, Any]:
        return fme_form_client.open_in_inspector(params.get("dataset_path", ""))

    def _handle_preview_dataset(self, params: dict[str, Any]) -> dict[str, Any]:
        return fme_form_client.preview_dataset(
            params.get("dataset_path", ""), params.get("limit", 10)
        )

    def _handle_execute_code(self, params: dict[str, Any]) -> dict[str, Any]:
        if not bool(getattr(settings, "allow_python_execution", False)):
            return {
                "success": False,
                "error": "Python code execution is disabled by configuration (FME_MCP_ALLOW_PYTHON_EXECUTION=false).",
            }
        return fme_form_client.execute_python(params.get("code", ""))


class FMEBridgeClient:
    """Client that sends NDJSON commands to a running FMEBridgeServer."""

    def __init__(self, host: str = DEFAULT_BRIDGE_HOST, port: int = DEFAULT_BRIDGE_PORT) -> None:
        self.host = host
        self.port = port

    def is_bridge_active(self, timeout: float = 0.5) -> bool:
        """Check if the local FME Bridge daemon is reachable."""
        try:
            with socket.create_connection((self.host, self.port), timeout=timeout):
                return True
        except Exception:
            return False

    def send_command(
        self, command: str, params: dict[str, Any] | None = None, timeout: float = 30.0
    ) -> dict[str, Any]:
        """Send NDJSON command over loopback socket and return parsed response."""
        req: dict[str, Any] = {"command": command, "params": params or {}}
        token = getattr(settings, "bridge_token", None)
        if token:
            req["token"] = token
        payload = (json.dumps(req) + "\n").encode("utf-8")

        with socket.create_connection((self.host, self.port), timeout=timeout) as sock:
            sock.sendall(payload)
            chunks = bytearray()
            while len(chunks) < MAX_MESSAGE_BYTES:
                part = sock.recv(65536)
                if not part:
                    break
                chunks.extend(part)
                if b"\n" in chunks:
                    break
            raw_line = bytes(chunks).split(b"\n", 1)[0]
            return json.loads(raw_line.decode("utf-8"))


# Global singleton instances
fme_bridge_server = FMEBridgeServer()
fme_bridge_client = FMEBridgeClient()
