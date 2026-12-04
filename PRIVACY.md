# Privacy Notice & GDPR Compliance Guide

**Effective Version:** `fme-mcp` 1.1.x  
**Controller / Self-Hosted Operator:** You (the deploying organisation or workstation user)  
**Project Security & Privacy Contact:** Mohamed Wael JOUINI (`mohamed.wael.jouini@gmail.com`)

`fme-mcp` is an open-source Model Context Protocol (MCP) server that runs locally on your workstation or inside infrastructure you control. It is designed in accordance with **GDPR / UK-GDPR** principles, including transparency (Articles 12–14), data subject rights (Articles 15 & 17), privacy by design and default (Article 25), Records of Processing Activities (Article 30), security of processing (Article 32), and controlled external transfers (Articles 44–49).

---

## 1. Roles & Responsibilities (Articles 12–14)

- **When you self-host or run `fme-mcp` locally**, you (or your organisation) act as the **Data Controller** (or Processor under your own DPA) for all workspaces, geospatial datasets, parameters, and logs processed by the server.
- The `fme-mcp` maintainers do **not** operate a hosted SaaS backend for this package and do **not** receive any data from your local or containerized deployments.

---

## 2. Telemetry & Outbound Phone-Home

- **Zero Built-in Telemetry:** `FME_MCP_TELEMETRY_ENABLED` defaults to `false`. `fme-mcp` does not collect or transmit usage analytics, crash reports, IP addresses, or workspace telemetry to the maintainers.

---

## 3. Data Flows: Local Processing vs. External Transmission

Depending on which tools and integrations you configure, `fme-mcp` processes data locally or transmits subsets of data to endpoints **you explicitly configure**:

| Destination | When Data Is Sent | What Data May Be Processed / Sent | Safeguards in `fme-mcp` |
| :--- | :--- | :--- | :--- |
| **Local Workstation / Container** | Always (local FME Form, GIS, Data/Quality tools) | Workspace `.fmw` XML metadata, dataset headers/sample records (`fme_preview_dataset`, `data_profile`, `quality_score_dataset`), local `.log` files beside `.fmw` workspaces, optional JSONL audit log (`FME_MCP_AUDIT_LOG_PATH`). | `PathGuard` directory allowlist (`FME_MCP_ALLOWED_DIRS`), `RedactionEngine` automatic scrubbing of tool responses & structured logs, optional `CONFIDENTIAL_PII` quality gate (`gov_classify_dataset`). |
| **Your Configured MCP Client / LLM** (Claude Desktop, Cursor, Antigravity, VS Code, HTTP clients) | On every MCP tool invocation over `stdio`, `streamable-http`, or `sse` | Tool arguments and JSON tool responses returned to the MCP client, which the client may forward to your chosen LLM provider. | `RedactionEngine` automatically scrubs secrets, Bearer/JWT/FME tokens, PEM keys, credentialed URLs, emails, IBANs, international phone numbers, Luhn-valid payment cards, and sensitive dict keys before responses leave `mcp_server`. |
| **Remote FME Flow Server** (`FME_MCP_FME_FLOW_URL`) | Only when `FME_MCP_FME_FLOW_URL` and `FME_MCP_FME_FLOW_TOKEN` are configured and `fme_flow_*` tools are called | Repository names, workspace names, published parameters, job IDs, and job execution logs over REST v3 (`/fmerest/v3`) or v4 (`/fmeapiv4`). | `SSRFGuard` domain allowlist (`FME_MCP_ALLOWED_OUTBOUND_DOMAINS`), HTTPS enforcement for authenticated requests (unless `FME_MCP_FME_FLOW_ALLOW_PRIVATE=true`), SSL verification (`FME_MCP_FME_FLOW_VERIFY_SSL=true`), and log/error redaction. |
| **External Federated MCP Servers** (`mcp_register_server`) | Only when explicitly registered with `allow_external_transfer=True` | Target URL / command metadata and any future federated payloads routed by your workflows. | Requires explicit GDPR transfer consent flag (`allow_external_transfer=True`), `SSRFGuard` (HTTP/HTTPS/SSE) or `CommandGuard` (`stdio`), and never returns stored `auth_token`s. |
| **External Geocoding Endpoints** (`fme_enrich_geolocalisation`) | Only if you provide a local `ban_geocoder.py` / `run_geolocalisation.py` script and invoke `fme_enrich_geolocalisation` | Address fields passed by your local enrichment script to the French Base Adresse Nationale (BAN) or configured geocoder. | Script path validated via `PathGuard` & `CommandGuard`; `stdout`/`stderr` scrubbed via `RedactionEngine`. |

> **Important:** Because `fme_form_client.run_workspace` passes `LOG_FILE` to `fme.exe`, FME Form itself writes a native `.log` file next to the workspace (or to the `log_file` path you specify). Configure `PathGuard` (`FME_MCP_ALLOWED_DIRS`) and OS file permissions appropriately, and periodically purge `.log` files according to your organisation's retention schedule.

---

## 4. Technical & Organisational Measures (Article 32)

1. **Data Minimisation & Scrubbing (`RedactionEngine`):**
   - `src/fme_mcp/security/redaction.py` automatically scans MCP tool outputs, structured JSON logs (`JSONFormatter`), error payloads, FME Flow logs, and audit parameters for secrets (Bearer tokens, JWTs, `fmetoken`, PEM private keys, credentialed URLs, API keys/passwords) and PII (emails, IBANs, international phone numbers, Luhn-validated payment cards, national IDs, and sensitive dict key names such as `first_name`, `last_name`, `dob`, `ssn`, `nir`).
   - Note: Automated regex/key-name redaction is a defence-in-depth control and cannot guarantee 100% detection of unstructured free-text personal data or raw geographic coordinates in arbitrary GIS datasets. Avoid passing unmasked personal datasets to cloud LLMs without a DPA with your LLM provider.
2. **Dataset Classification & Processing Gate (`gov_classify_dataset`):**
   - Datasets can be tagged `PUBLIC`, `INTERNAL`, or `CONFIDENTIAL_PII` (`gdpr_scope=true`).
   - `data_read_metadata`, `data_profile`, and `quality_score_dataset` flag likely PII column names (`pii_columns_detected`), and `quality_score_dataset` blocks scoring datasets tagged `CONFIDENTIAL_PII` unless `allow_pii=True` is explicitly provided after review.
3. **Authentication, RBAC & Transport Security:**
   - HTTP/SSE deployments support static API-key authentication (`FME_MCP_AUTH_MODE=api_key`, `FME_MCP_API_KEY`) using constant-time digest comparison and role-based tool prefix enforcement (`RBACEngine`, `FME_MCP_DEFAULT_ROLE`).
   - Loopback FME Desktop IPC (`127.0.0.1:9877`) supports optional shared-secret authentication (`FME_MCP_BRIDGE_TOKEN`).
4. **Tamper-Evident Audit Logging (`AuditLogger`):**
   - Tool invocations are recorded with redacted parameters in a thread-safe bounded ring buffer (`MAX_EVENTS = 10000`) and, when `FME_MCP_AUDIT_LOG_PATH` is set, appended to a JSONL file.
   - Setting `FME_MCP_ENCRYPTION_KEY` upgrades hash-chain sealing from SHA-256 to HMAC-SHA256.

---

## 5. Data Subject Rights & Retention (Articles 5, 15, 17, 30)

- **Right of Access / Audit Export (Article 15):**
  Call `gov_export_audit_log(limit=100, tenant_id="default", verify_chain=True)` to retrieve redacted audit entries scoped to a tenant and verify cryptographic chain integrity.
- **Right to Erasure (Article 17):**
  - Call `gov_erase_data(subject_or_asset_id="...", tenant_id="default")` to remove matching catalog assets, dataset classification entries, and audit log events for a principal (automatically resealing the hash chain and rewriting `FME_MCP_AUDIT_LOG_PATH` if configured).
  - Call `catalog_delete_asset(asset_id="...", tenant_id="default")` or `mcp_remove_server(server_id="...", tenant_id="default")` to delete individual catalog or federation records.
- **Storage Limitation & Retention (Article 5(1)(e)):**
  - In-memory catalog, workflow, classification, and audit stores are ephemeral (cleared on process restart) and bounded (`AuditLogger.MAX_EVENTS = 10000`).
  - `AuditLogger.purge_before(cutoff_iso)` purges historical audit entries older than an ISO-8601 UTC cutoff and reseals the chain.
  - Operators configuring `FME_MCP_AUDIT_LOG_PATH` or running local FME translations (`.log` files) must enforce OS/log-rotation retention policies aligned with their internal retention schedule.
- **Records of Processing Activities (Article 30):**
  `catalog_register_asset` records `lawful_basis`, `purpose`, `retention_days`, `contains_pii`, `classification`, and `tenant_id` in the `ropa` metadata block for registered data assets.

---

## 6. International Data Transfers (Articles 44–49)

`fme-mcp` itself stores and processes data locally on the host where it runs. Cross-border transfers occur only if **you** connect `fme-mcp` to:
- An external MCP client / LLM API hosted outside your jurisdiction,
- A remote FME Flow cluster (`FME_MCP_FME_FLOW_URL`) in another region, or
- A federated remote MCP server (`mcp_register_server` with `allow_external_transfer=True`).

Ensure appropriate transfer mechanisms (e.g., Standard Contractual Clauses, adequacy decisions, or EU-hosted/on-premises LLMs) are in place with those downstream service providers before processing personal data.
