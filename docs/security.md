# Security Architecture & Threat Model

`fme-mcp` applies layered **Default-Deny** security controls across file access, subprocess execution, outbound networking, output redaction, and role-based tool authorisation.

See also [Authentication & RBAC](authentication.md) and the [Privacy & GDPR Notice](https://github.com/mwjouini/fme-mcp/blob/main/PRIVACY.md).

---

## 🛡️ Core Defenses

### 1. PathGuard (Directory Sandboxing)
- Resolves file paths to their canonical absolute representation (`Path.resolve()`).
- Enforces strict containment within `FME_MCP_ALLOWED_DIRS` (defaulting to the current working directory, system temporary directory, and detected FME installation directory — **not** your home directory).
- Rejects `..` traversals, null bytes (`\0`), symlink/junction escapes outside `FME_MCP_ALLOWED_DIRS` (even when `must_exist=False`), Windows reserved device names (`CON`, `PRN`, `AUX`, `NUL`, `COM1`–`9`, `LPT1`–`9`), trailing dots/spaces, and NTFS alternate data streams (`:`).

### 2. CommandGuard (Subprocess Sandboxing)
- Forbids shell execution (`shell=False` across all subprocess calls) and passes a sanitized environment (`CommandGuard.sanitized_env()`).
- Restricts executables to the authorised binary allowlist (`fme`, `fme.exe`, `python`, `python.exe`, `python3`, `python3.10`–`python3.14`), blocking relative path-prefixed binaries (`./python`, `.\python`).
- Blocks shell metacharacters (`;`, `&`, `|`, `` ` ``, `$`, `>`, `<`, `\r`, `\n`), Python `-c`/`-m` inline execution flags, and dangerous FME directives (`COMMAND_FILE`, `PARAMETER_FILE`, `FME_CONFIG_FILE`, `--LOG_FILE`, `PYTHON*`, `TCL*`).
- Gates `fme_execute_python` and bridge `execute_code` behind `FME_MCP_ALLOW_PYTHON_EXECUTION=true` (`false` by default).

### 3. SSRFGuard (Network Defense)
- Pre-resolves outbound DNS hostnames before HTTP calls.
- Blocks loopback (`127.0.0.1`, `::1`), private networks (`10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12`, CGNAT `100.64.0.0/10`), link-local / cloud metadata IPs (`169.254.169.254`), unspecified (`0.0.0.0`), multicast, and IPv4-mapped IPv6 addresses (`::ffff:127.0.0.1`) unless `FME_MCP_FME_FLOW_ALLOW_PRIVATE=true` is explicitly enabled for internal FME Flow deployments.
- Enforces `FME_MCP_ALLOWED_OUTBOUND_DOMAINS` (exact, subdomain, or wildcard `*`) and requires HTTPS for authenticated outbound requests when private mode is off.
- *Operational Note:* Because standard Python HTTP clients perform DNS resolution per connection, pair `SSRFGuard` with network egress policies in multi-tenant environments to mitigate DNS rebinding.

### 4. RedactionEngine (PII & Secret Scrubbing)
- Automatically scrubs MCP tool outputs, structured JSON logs, error payloads, FME Flow logs, and audit parameters for Bearer tokens, JWTs, FME `fmetoken` strings, PEM private keys, credentialed URLs, API keys/passwords, emails, IBANs, international phone numbers, Luhn-validated payment cards, national IDs, and sensitive dictionary key names.

### 5. Role-Based Access Control (`RBACEngine`)
- Evaluates caller roles on every MCP tool invocation:
  - `platform_admin`: `*` (All tools)
  - `tenant_admin`: `fme_`, `data_`, `gis_`, `raster_`, `cad_`, `quality_`, `catalog_`, `workflow_`, `mcp_`, `ai_`, `gov_`, `util_`
  - `workspace_operator`: `fme_run_`, `fme_flow_`, `fme_get_`, `fme_list_`, `fme_search_`, `fme_stream_`, `fme_discover_`, `fme_inspect_`, `fme_compare_`, `fme_audit_`, `fme_preview_`, `data_`, `gis_`, `util_`
  - `spatial_analyst`: `gis_`, `raster_`, `cad_`, `data_read_`, `data_profile`, `fme_get_`, `fme_list_`, `fme_preview_`, `util_`
  - `data_analyst`: `data_`, `quality_`, `catalog_`, `fme_get_`, `fme_list_`, `fme_preview_`, `util_`
  - `auditor`: `gov_audit_`, `gov_list_`, `gov_export_`, `gov_get_`, `catalog_get_`, `fme_get_job`, `quality_get_`, `util_`
  - `read_only`: `fme_get_`, `fme_list_`, `fme_diagnose`, `fme_info`, `fme_discover_`, `fme_inspect_`, `fme_preview_`, `data_read_`, `catalog_get_`, `catalog_search_`, `util_`
