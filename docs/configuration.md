# Configuration Reference

All settings can be configured via environment variables (prefixed with `FME_MCP_`), a `.env` file, or CLI parameters.

| Variable | Default | Description |
| :--- | :--- | :--- |
| `FME_MCP_HOST` | `127.0.0.1` | Host address to bind HTTP/SSE server |
| `FME_MCP_PORT` | `8000` | Port for HTTP/SSE transport |
| `FME_MCP_TRANSPORT` | `stdio` | Transport mechanism (`stdio`, `streamable-http`, or `sse`) |
| `FME_MCP_LOG_LEVEL` | `INFO` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`) |
| `FME_MCP_ENVIRONMENT` | `production` | Runtime environment (`production`, `development`, etc.) |
| `FME_MCP_AUTH_MODE` | `none` | Authentication mode (`none`, `api_key`, or `oauth2` via external reverse proxy) |
| `FME_MCP_DEFAULT_ROLE` | `platform_admin` | Default RBAC role (`platform_admin`, `tenant_admin`, `workspace_operator`, `spatial_analyst`, `data_analyst`, `auditor`, `read_only`) |
| `FME_MCP_API_KEY` | `None` | Static Bearer / `X-API-Key` token required when `FME_MCP_AUTH_MODE=api_key` |
| `FME_MCP_ENCRYPTION_KEY` | `None` | Shared key enabling HMAC-SHA256 audit chain signing |
| `FME_MCP_BRIDGE_TOKEN` | `None` | Optional shared secret token for loopback FME Desktop bridge (`127.0.0.1:9877`) |
| `FME_MCP_ALLOW_PYTHON_EXECUTION` | `false` | Gate for `fme_execute_python` and bridge `execute_code` (`false` by default) |
| `FME_MCP_TELEMETRY_ENABLED` | `false` | Outbound telemetry toggle (disabled by default; no built-in telemetry client) |
| `FME_MCP_AUDIT_LOG_PATH` | `None` | Optional JSONL file path for persistent tamper-evident audit logs |
| `FME_MCP_ALLOWED_DIRS` | `[cwd, tempdir, FME install dirs]` | File-system allowlist for `PathGuard` (JSON array, semicolon-, or comma-separated) |
| `FME_MCP_ALLOWED_OUTBOUND_DOMAINS` | `["safe.com", "github.com"]` | Domain allowlist for `SSRFGuard` (JSON array, semicolon-, or comma-separated) |
| `FME_MCP_FME_FORM_ENABLED` | `true` | Enable local FME Form engine execution |
| `FME_MCP_FME_DIR` | Auto-detected | Local FME Form installation directory (also accepts legacy `FME_DIR` fallback) |
| `FME_MCP_FME_TIMEOUT_SECONDS` | `600` | Maximum execution timeout for workspaces in seconds |
| `FME_MCP_FME_FLOW_ENABLED` | `false` | Enable remote FME Flow API integration |
| `FME_MCP_FME_FLOW_URL` | `None` | Base URL of enterprise FME Flow instance |
| `FME_MCP_FME_FLOW_TOKEN` | `None` | Token for FME Flow REST v3 (`fmetoken`) or v4 (`Bearer`) authentication |
| `FME_MCP_FME_FLOW_VERIFY_SSL` | `true` | Enforce SSL/TLS certificate verification for FME Flow requests |
| `FME_MCP_FME_FLOW_ALLOW_PRIVATE` | `false` | Allow private/internal network targets for self-hosted FME Flow |
