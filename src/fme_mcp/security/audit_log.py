"""Cryptographic audit logger for compliance, non-repudiation, and GDPR controls."""

from __future__ import annotations

import hashlib
import hmac
import json
import sys
import threading
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from fme_mcp.core.config import settings
from fme_mcp.security.redaction import redaction_engine


def _parse_iso_utc(value: str) -> datetime:
    """Parse an ISO 8601 timestamp string into a timezone-aware UTC datetime."""
    normalized = value.strip()
    if normalized.endswith("Z"):
        normalized = normalized[:-1] + "+00:00"
    dt = datetime.fromisoformat(normalized)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class AuditLogger:
    """Maintains a thread-safe, tamper-evident audit chain with GDPR erasure & retention."""

    MAX_EVENTS = 10000

    def __init__(
        self,
        max_events: int = MAX_EVENTS,
        encryption_key: str | None = None,
        log_path: str | Path | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._encryption_key = encryption_key
        self._log_path = Path(log_path) if log_path else None
        self.last_hash = "0" * 64

    def _get_hmac_key(self) -> str | None:
        if self._encryption_key is not None:
            return self._encryption_key or None
        key = getattr(settings, "encryption_key", None)
        return str(key) if key else None

    def _get_log_path(self) -> Path | None:
        if self._log_path is not None:
            return self._log_path
        configured = getattr(settings, "audit_log_path", None)
        return Path(configured) if configured else None

    def _compute_hash(self, payload: dict[str, Any]) -> str:
        serialized = json.dumps(payload, sort_keys=True, default=str).encode("utf-8")
        key = self._get_hmac_key()
        if key:
            return hmac.new(key.encode("utf-8"), serialized, hashlib.sha256).hexdigest()
        return hashlib.sha256(serialized).hexdigest()

    def _append_to_file(self, record: dict[str, Any]) -> None:
        log_path = self._get_log_path()
        if log_path is None:
            return
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(record, sort_keys=True, default=str) + "\n")
        except OSError as exc:
            print(f"[audit_log] failed to write audit log: {exc}", file=sys.stderr)

    def _rewrite_file(self) -> None:
        log_path = self._get_log_path()
        if log_path is None:
            return
        try:
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("w", encoding="utf-8") as fh:
                for ev in self._events:
                    fh.write(json.dumps(ev, sort_keys=True, default=str) + "\n")
        except OSError as exc:
            print(f"[audit_log] failed to rewrite audit log: {exc}", file=sys.stderr)

    def _recompute_chain_locked(self) -> None:
        prev_hash = "0" * 64
        for ev in self._events:
            ev["previous_hash"] = prev_hash
            payload_without_hash = {k: v for k, v in ev.items() if k != "hash"}
            current_hash = self._compute_hash(payload_without_hash)
            ev["hash"] = current_hash
            prev_hash = current_hash
        self.last_hash = prev_hash

    def record_event(
        self,
        *args: Any,
        principal: str | None = None,
        tool_name: str | None = None,
        parameters: dict[str, Any] | None = None,
        status: str = "SUCCESS",
        error: str | None = None,
        tenant_id: str = "default",
        event_type: str | None = None,
    ) -> dict[str, Any]:
        """Record a redacted, tamper-evident audit entry."""
        resolved_principal = principal
        resolved_tool = tool_name
        resolved_params = parameters
        resolved_status = status
        resolved_error = error
        resolved_tenant = tenant_id
        resolved_event_type = event_type

        if args:
            # Legacy positional signature: (event_type, principal, tool_name, [parameters], [status])
            if len(args) >= 3 and isinstance(args[2], str):
                resolved_event_type = str(args[0])
                resolved_principal = str(args[1])
                resolved_tool = str(args[2])
                if len(args) >= 4 and resolved_params is None:
                    resolved_params = args[3]
                if len(args) >= 5:
                    resolved_status = str(args[4])
            else:
                # Current signature: (principal, tool_name, [parameters], [status], [error], [tenant_id])
                if len(args) >= 1 and resolved_principal is None:
                    resolved_principal = str(args[0])
                if len(args) >= 2 and resolved_tool is None:
                    resolved_tool = str(args[1])
                if len(args) >= 3 and resolved_params is None:
                    resolved_params = args[2]
                if len(args) >= 4:
                    resolved_status = str(args[3])
                if len(args) >= 5 and resolved_error is None:
                    resolved_error = str(args[4]) if args[4] is not None else None
                if len(args) >= 6:
                    resolved_tenant = str(args[5])

        final_principal = resolved_principal or "mcp-user"
        final_tool = resolved_tool or "unknown_tool"
        final_event_type = resolved_event_type or final_tool.upper()

        clean_parameters = redaction_engine.redact_data(resolved_params or {})
        clean_error = (
            redaction_engine.redact_text(resolved_error) if resolved_error is not None else None
        )
        now_utc = datetime.now(timezone.utc)

        with self._lock:
            record_payload: dict[str, Any] = {
                "timestamp": time.time(),
                "timestamp_iso": now_utc.isoformat(),
                "event_type": final_event_type,
                "tenant_id": resolved_tenant,
                "principal": final_principal,
                "tool_name": final_tool,
                "parameters": clean_parameters,
                "status": resolved_status,
                "error": clean_error,
                "previous_hash": self.last_hash,
            }
            current_hash = self._compute_hash(record_payload)
            self.last_hash = current_hash
            record_payload["hash"] = current_hash
            self._events.append(record_payload)
            self._append_to_file(record_payload)
            return dict(record_payload)

    def get_events(self, limit: int = 100, tenant_id: str | None = None) -> list[dict[str, Any]]:
        """Retrieve recorded audit events (optionally filtered by tenant_id)."""
        if limit <= 0:
            return []
        with self._lock:
            events = (
                [ev for ev in self._events if ev.get("tenant_id") == tenant_id]
                if tenant_id is not None
                else list(self._events)
            )
            return [dict(ev) for ev in events[-limit:]]

    def erase_principal(self, principal: str) -> int:
        """Remove all audit events for a principal (GDPR Art. 17) and reseal the chain."""
        with self._lock:
            original_len = len(self._events)
            retained = [ev for ev in self._events if ev.get("principal") != principal]
            removed = original_len - len(retained)
            if removed > 0:
                self._events.clear()
                self._events.extend(retained)
                self._recompute_chain_locked()
                self._rewrite_file()
            return removed

    def purge_before(self, cutoff_iso: str) -> int:
        """Purge audit events older than cutoff_iso (GDPR Art. 5(1)(e)) and reseal the chain."""
        cutoff_dt = _parse_iso_utc(cutoff_iso)
        with self._lock:
            original_len = len(self._events)
            retained: list[dict[str, Any]] = []
            for ev in self._events:
                ts_iso = ev.get("timestamp_iso")
                if isinstance(ts_iso, str):
                    ev_dt = _parse_iso_utc(ts_iso)
                else:
                    ev_dt = datetime.fromtimestamp(float(ev.get("timestamp", 0.0)), tz=timezone.utc)
                if ev_dt >= cutoff_dt:
                    retained.append(ev)
            removed = original_len - len(retained)
            if removed > 0:
                self._events.clear()
                self._events.extend(retained)
                self._recompute_chain_locked()
                self._rewrite_file()
            return removed

    def verify_chain(self) -> bool:
        """Verify cryptographic integrity of the in-memory audit chain."""
        with self._lock:
            expected_prev = "0" * 64
            for ev in self._events:
                if ev.get("previous_hash") != expected_prev:
                    return False
                payload_without_hash = {k: v for k, v in ev.items() if k != "hash"}
                expected_hash = self._compute_hash(payload_without_hash)
                stored_hash = str(ev.get("hash", ""))
                if not hmac.compare_digest(stored_hash, expected_hash):
                    return False
                expected_prev = expected_hash
            return hmac.compare_digest(self.last_hash, expected_prev)


audit_logger = AuditLogger()
