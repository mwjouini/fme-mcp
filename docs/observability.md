# Observability & Audit Logging

`fme-mcp` provides HTTP health probes, redacted structured JSON logging on `stderr`, and a tamper-evident cryptographic audit chain.

---

## Health Probes

When running in Streamable HTTP or SSE mode, the server exposes liveness probe routes:

- `GET /health` — Returns `200 OK` with `{"status": "ok", "version": "<version>"}`.
- `GET /healthz` — Alias returning `200 OK` with `{"status": "ok", "version": "<version>"}`.

> **Roadmap Note:** Native Prometheus `/metrics` scraping, `/readyz` readiness probes, and OpenTelemetry distributed trace exporters are not implemented in `1.1.x` and are tracked on the [Roadmap](roadmap.md).

---

## Structured JSON Logging

Logs are emitted to `stderr` (never `stdout`, preserving MCP `stdio` framing) in single-line JSON via `JSONFormatter` (`src/fme_mcp/core/logging.py`). Every log entry includes:
- `timestamp`: UTC ISO-8601 timestamp.
- `level`: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL` (configured via `FME_MCP_LOG_LEVEL`).
- `logger`: Logger name (e.g., `fme-mcp`, `fme-form-client`, `fme-bridge`).
- `message`: Redacted log message (`RedactionEngine.redact_text`).
- `audit_id` / `principal` (optional): Attached when supplied via log `extra`.
- `exception` (optional): Redacted formatted traceback when an exception is logged.

---

## Tamper-Evident Security Audit Trail (`AuditLogger`)

Tool invocations and governance events are recorded by `AuditLogger` (`src/fme_mcp/security/audit_log.py`) after scrubbing `parameters` and `error` through `RedactionEngine`:

- **In-Memory Ring Buffer:** Thread-safe `deque(maxlen=10000)` retaining recent events for `gov_export_audit_log`.
- **Cryptographic Chaining:** Each entry links to `previous_hash` and seals the record with SHA-256, or **HMAC-SHA256** when `FME_MCP_ENCRYPTION_KEY` is configured.
- **Optional Persistent JSONL File:** Set `FME_MCP_AUDIT_LOG_PATH=/app/logs/audit.jsonl` to persist audit records line-by-line to disk. SIEM agents (Fluent Bit, Vector, Splunk Universal Forwarder, Datadog Agent) can tail this JSONL file or container `stderr`.
- **GDPR Controls:** Supports `gov_export_audit_log` (Art. 15 access & chain verification), `gov_erase_data` / `AuditLogger.erase_principal` (Art. 17 erasure with automatic chain resealing), and `AuditLogger.purge_before` (Art. 5(1)(e) retention cleanup).

Example audit record:
```json
{
  "timestamp": 1793961900.123456,
  "timestamp_iso": "2026-11-06T10:45:00.123456+00:00",
  "event_type": "RUN_WORKSPACE",
  "tenant_id": "default",
  "principal": "mcp-user",
  "tool_name": "fme_run_workspace",
  "parameters": {"path": "/data/pipeline.fmw"},
  "status": "SUCCESS",
  "error": null,
  "previous_hash": "0000000000000000000000000000000000000000000000000000000000000000",
  "hash": "a1b2c3d4..."
}
```
