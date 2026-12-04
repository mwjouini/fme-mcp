# Authentication & Authorisation

`fme-mcp` supports static API-key authentication for HTTP/SSE transports, FME Flow token forwarding, and Role-Based Access Control (`RBACEngine`).

---

## 1. Authentication Mechanisms

### A. Local `stdio` Mode (`FME_MCP_AUTH_MODE=none`)
For single-user desktop MCP clients (Claude Desktop, Cursor, Antigravity, VS Code) over `stdio`, authentication defaults to `none` and tool calls evaluate against `FME_MCP_DEFAULT_ROLE` (default: `platform_admin`; set `FME_MCP_DEFAULT_ROLE=read_only` or another restricted role to constrain local agent capabilities).

### B. Static API Key (`FME_MCP_AUTH_MODE=api_key`)
Required when exposing Streamable HTTP or SSE beyond localhost. Configure via `FME_MCP_AUTH_MODE=api_key` and `FME_MCP_API_KEY=<strong-random-token>`.
Clients must pass the token using constant-time validated `Authorization` or `X-API-Key` headers:
```http
Authorization: Bearer <your-api-key>
```
Or:
```http
X-API-Key: <your-api-key>
```

> **Fail-Safe Guard:** Starting Streamable HTTP or SSE with `FME_MCP_AUTH_MODE=api_key` without setting `FME_MCP_API_KEY` exits with an error. Binding HTTP/SSE to a non-loopback address (`0.0.0.0`) without authentication in production triggers a security error/warning.

### C. OAuth 2.1 / OIDC (External Reverse-Proxy / Roadmap)
`FME_MCP_AUTH_MODE=oauth2` is reserved in configuration for enterprise OIDC deployments, but **in-process JWT signature/JWKS validation is not yet implemented natively** (planned on the [Roadmap](roadmap.md)). Until native OIDC validation is released, deploy `fme-mcp` behind an authenticating reverse proxy (e.g., Envoy, Nginx, OAuth2 Proxy, or Keycloak Gatekeeper) that validates JWT Bearer tokens from Keycloak, Okta, or Microsoft Entra ID and forwards an internal `FME_MCP_API_KEY` to `fme-mcp` bound on `127.0.0.1`.

### D. FME Flow Token Forwarding
When communicating with FME Flow (`fme_flow_*` tools), `fme-mcp` authenticates to FME Flow using `FME_MCP_FME_FLOW_TOKEN`:
- **REST API v3** (`/fmerest/v3/`): `Authorization: fmetoken token=<token>`
- **REST API v4** (`/fmeapiv4/`): `Authorization: Bearer <token>`

---

## 2. Authorisation (`RBACEngine`)

Every MCP tool invocation is evaluated by `RBACEngine` (`src/fme_mcp/security/rbac.py`), matching exact tool names or underscore-delimited prefixes (`prefix_` matches `tool_name.startswith(prefix)`):

| Role | Authorised Tool Prefixes / Names |
| :--- | :--- |
| `platform_admin` | `*` (All tools) |
| `tenant_admin` | `fme_`, `data_`, `gis_`, `raster_`, `cad_`, `quality_`, `catalog_`, `workflow_`, `mcp_`, `ai_`, `gov_`, `util_` |
| `workspace_operator` | `fme_run_`, `fme_flow_`, `fme_get_`, `fme_list_`, `fme_search_`, `fme_stream_`, `fme_discover_`, `fme_inspect_`, `fme_compare_`, `fme_audit_`, `fme_preview_`, `data_`, `gis_`, `util_` |
| `spatial_analyst` | `gis_`, `raster_`, `cad_`, `data_read_`, `data_profile`, `fme_get_`, `fme_list_`, `fme_preview_`, `util_` |
| `data_analyst` | `data_`, `quality_`, `catalog_`, `fme_get_`, `fme_list_`, `fme_preview_`, `util_` |
| `auditor` | `gov_audit_`, `gov_list_`, `gov_export_`, `gov_get_`, `catalog_get_`, `fme_get_job`, `quality_get_`, `util_` |
| `read_only` | `fme_get_`, `fme_list_`, `fme_diagnose`, `fme_info`, `fme_discover_`, `fme_inspect_`, `fme_preview_`, `data_read_`, `catalog_get_`, `catalog_search_`, `util_` |

Unrecognised role strings fail closed to `{Role.READ_ONLY}`. Any request to invoke a tool outside the resolved roles raises a `SecurityError` with code `FORBIDDEN`.
