# Product Roadmap

This document outlines the strategic development milestones for `fme-mcp`.

## Version 1.0.0 (Released) ✅

- **Core MCP Server**: Streamable HTTP, SSE, and `stdio` transports.
- **Universal FME Engine (2018.0 - 2026+)**:
  - Local FME Form execution via `fme.exe` CLI and `fmeobjects` bindings.
  - FME Flow REST API client (`v3` & `v4`).
- **Security Engine**:
  - `PathGuard` directory containment, `CommandGuard` subprocess allowlisting, `SSRFGuard` IP/domain filtering, `RedactionEngine`, and `RBACEngine`.
- **Core Tool Suites**:
  - Workspace discovery, inspection, execution, spatial analysis (`gis_*`), data profiling, quality contracts, and catalogue tracking.

## Version 1.1.0 (Current Release) ✅

- **Desktop Interactivity & IPC Bridge**: `fme_diagnose`, `fme_inspect_canvas`, `fme_open_in_workbench`, `fme_open_in_inspector`, `fme_preview_dataset`, and loopback bridge (`127.0.0.1:9877`) with optional `FME_MCP_BRIDGE_TOKEN`.
- **FME Flow MCP Tools**: `fme_flow_list_repositories`, `fme_flow_list_workspaces`, `fme_flow_submit_job`, `fme_flow_get_job_status`, `fme_flow_get_job_log`.
- **Security & GDPR Hardening**:
  - Central RBAC, HTTP API-key auth (`FME_MCP_AUTH_MODE=api_key`), automatic response/log redaction, HMAC-SHA256 audit chain (`FME_MCP_ENCRYPTION_KEY`), and persistent JSONL audit log (`FME_MCP_AUDIT_LOG_PATH`).
  - GDPR Art. 15 audit export (`gov_export_audit_log`), Art. 17 erasure (`gov_erase_data`, `catalog_delete_asset`), Art. 30 RoPA fields, and `CONFIDENTIAL_PII` classification gates.

## Version 1.2.0 (Planned) 📋

- **Native OAuth 2.1 / OIDC JWT Validation**: In-process JWKS signature, issuer, and audience validation for `FME_MCP_AUTH_MODE=oauth2`.
- **Observability & Streaming**: Native Prometheus `/metrics`, `/readyz` readiness probe, OpenTelemetry distributed tracing, and SSE job log streaming for FME Flow.
- **Outbound Federated Execution**: Live MCP-over-HTTP/stdio tool invocation forwarding for servers registered via `mcp_register_server`.
- **Persistent Storage Backends**: Optional SQLite/PostgreSQL persistence for catalogue, RoPA metadata, and workflow DAG runs.
