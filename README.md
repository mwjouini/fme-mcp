<div align="center">
  <img src="https://raw.githubusercontent.com/mwjouini/fme-mcp/main/docs/assets/logo.png" alt="FME MCP logo" width="160" height="160" style="margin-bottom: 12px;" />
  <h1>FME MCP</h1>
  <p><strong>Universal, secure, extensible Model Context Protocol (MCP) server for Safe Software FME (2018.0 – 2026+), FME Form, FME Flow, and spatial data engineering.</strong></p>

  <p>
    <a href="https://pypi.org/project/fme-mcp/"><img src="https://img.shields.io/pypi/v/fme-mcp.svg" alt="PyPI version" /></a>
    <a href="https://pypi.org/project/fme-mcp/"><img src="https://img.shields.io/pypi/dm/fme-mcp.svg" alt="PyPI Downloads" /></a>
    <a href="https://github.com/mwjouini/fme-mcp/actions/workflows/ci.yml"><img src="https://github.com/mwjouini/fme-mcp/actions/workflows/ci.yml/badge.svg" alt="CI" /></a>
    <a href="https://github.com/mwjouini/fme-mcp/actions/workflows/security.yml"><img src="https://github.com/mwjouini/fme-mcp/actions/workflows/security.yml/badge.svg" alt="Security Audit" /></a>
    <a href="https://opensource.org/licenses/Apache-2.0"><img src="https://img.shields.io/badge/Licence-Apache_2.0-blue.svg" alt="Licence: Apache-2.0" /></a>
    <a href="https://www.python.org/"><img src="https://img.shields.io/badge/Python-3.10%20%7C%203.11%20%7C%203.12%20%7C%203.13-blue.svg" alt="Python: 3.10+" /></a>
    <a href="https://modelcontextprotocol.io/"><img src="https://img.shields.io/badge/MCP-2025--2026_Compliant-green.svg" alt="Model Context Protocol" /></a>
    <a href="https://www.safe.com/"><img src="https://img.shields.io/badge/Safe_Software_FME-2018.0%20--%202026%2B%20(Form%20%26%20Flow)-orange.svg" alt="FME Compatibility" /></a>
  </p>

[![mwjouini/fme-mcp MCP server](https://glama.ai/mcp/servers/mwjouini/fme-mcp/badges/score.svg)](https://glama.ai/mcp/servers/mwjouini/fme-mcp)

</div>

Usable by any standard MCP client: **Claude Desktop, Claude Code, Cursor, VS Code, Antigravity, Windsurf, LangChain, and OpenAI Agents SDK.**

---

## 🌟 Overview

Safe Software introduced native Model Context Protocol (MCP) support in FME 2026 (`safe.mcp` / `MCPCaller` in 2026.1 and native Flow MCP Server in 2026.2). However, many teams run on **FME 2018.0 through 2025**, which previously lacked a unified way to connect LLMs and AI agents with their spatial data pipelines.

**FME MCP** (`fme-mcp`) bridges this gap:
1. **Works with All FME Releases (2018.0 to 2026+)**: Works locally with FME Form (`fme.exe` and `fmeobjects` bindings) and remotely with FME Flow REST APIs (v3 & v4).
2. **Workspace Discovery, Inspection & Execution**: Discovers `.fmw` workspaces, extracts published parameters and canvas topology, audits performance anti-patterns, and executes local or remote workspaces through typed MCP tools.
3. **Desktop Interactivity**: Live environment diagnostics, XML canvas topology inspection, detached GUI launching (`FME Workbench`, `FME Data Inspector`), and dataset feature previews.
4. **Security by Default**: Directory sandboxing (`PathGuard`), shell command guards (`CommandGuard`), outbound URL/IP filtering (`SSRFGuard`), role-based access control (`RBACEngine`), and automatic secret/PII redaction (`RedactionEngine`).
5. **GDPR-Aligned Governance**: Dataset PII classification, Article 15 audit export, Article 17 erasure (`gov_erase_data`), Article 30 RoPA catalog metadata, and zero built-in telemetry (see [PRIVACY.md](PRIVACY.md)).
6. **Geospatial Utilities**: Built-in coordinate reprojection, buffering, geometry validation, intersection, difference, simplification, bounding box calculation, dataset profiling, and YAML data contracts.

---

## 🏛️ System Architecture

```mermaid
flowchart TB
    subgraph Clients["MCP Clients (LLMs & Agents)"]
        C1["Claude Desktop / Claude Code"]
        C2["Antigravity / Cursor / VS Code"]
        C3["AI Agents SDK / LangChain"]
    end

    subgraph CoreServer["FME MCP Server"]
        subgraph Transports["Transports"]
            T1["Standard I/O (stdio)"]
            T2["Streamable HTTP / SSE"]
        end

        subgraph Security["Security & Governance Layer"]
            S1["PathGuard (Directory Sandboxing)"]
            S2["CommandGuard (Subprocess Guard)"]
            S3["SSRFGuard (Allowlist & IP Blocking)"]
            S4["RedactionEngine (Secret & PII Scrubbing)"]
            S5["RBACEngine (Role Prefix Policy)"]
            S6["AuditLogger (HMAC/SHA-256 Chain)"]
        end

        subgraph Engine["FME Abstraction Engine"]
            E1["FME Form Local Runner (fme.exe & fmeobjects)"]
            E2["FME Flow REST Client (v3 / v4)"]
            E3["Parameter Mapper & XML Parser"]
            E4["Diagnostic & Log Parser"]
        end

        subgraph Tools["Tools Registry (50+ MCP Tools across 10 Domains)"]
            TL1["Workspaces & FME Flow Jobs"]
            TL2["Spatial & GIS (Reproject, Overlay, Simplify)"]
            TL3["Data Engineering & Profiling"]
            TL4["Quality & Data Contracts"]
            TL5["Catalogue, RoPA & Lineage"]
            TL6["Governance, Erasure & Federation"]
        end
    end

    subgraph Targets["Target Infrastructure"]
        FME_Form["Local FME Form Engine (2018.0 - 2026+)"]
        FME_Flow["Enterprise FME Flow Server"]
        Ext_MCP["Registered Federated MCP Endpoints"]
    end

    Clients --> Transports
    Transports --> Security
    Security --> Engine
    Engine --> Tools
    Engine --> FME_Form
    Engine --> FME_Flow
    Tools --> Ext_MCP
```

---

## ⚡ 1-Command Universal Installation (Recommended)

Get up and running with **FME MCP** — **ZERO dependencies** (no Python, no `uv`, and no `uvx` needed)!

The universal installer automatically discovers your local **FME Form** installation, verifies SHA-256 checksums for standalone binaries (or hooks into FME's Python runtime), and **automatically configures Claude Desktop, Cursor, Antigravity, VS Code, and Windsurf**:

### Windows (PowerShell)
```powershell
irm https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.ps1 | iex
```

### Linux / macOS (Bash)
```bash
curl -fsSL https://raw.githubusercontent.com/mwjouini/fme-mcp/main/scripts/install.sh | bash
```

> **Security Tip:** For air-gapped or high-assurance environments, inspect the script first or download the release binary and `.sha256` checksum directly from [GitHub Releases](https://github.com/mwjouini/fme-mcp/releases/latest).

> **✨ Key Highlights of the 1-Command Installer:**
> - **Zero External Dependencies**: Operates out-of-the-box on standard systems without requiring Python, uv, or build tools.
> - **Native FME Form Engine Detection**: Detects FME Form (2018.0 through 2026+) via Windows Registry, environment variables (`FME_MCP_FME_DIR`, `FME_DIR`, `FME_HOME`), standard directories (`C:\Program Files\FME`, `/opt/fme`), and system `PATH`.
> - **Auto-Configures AI Clients**: Detects and writes ready-to-run MCP configurations for **Claude Desktop**, **Cursor**, **Antigravity**, **VS Code**, and **Windsurf**.
> - **Instant Health Verification**: Runs `fme-mcp doctor` to verify installation, engine bindings, and FME Flow configuration.

---

## 📦 Alternative Installation Options

### Option A: Standalone Executable (GitHub Releases)
Download pre-compiled single-file binaries (`fme-mcp-windows-x64.exe`, `fme-mcp-linux-x64`, `fme-mcp-macos-arm64`) and matching `.sha256` checksum files directly from [GitHub Releases](https://github.com/mwjouini/fme-mcp/releases/latest) with no Python installation required.

### Option B: Run with `uvx` (For Python / uv Developers)
```bash
uvx fme-mcp serve --transport stdio
```

### Option C: Standard `pip` Installation
```bash
pip install fme-mcp
fme-mcp doctor
fme-mcp serve --transport stdio
```

---

## 🔌 MCP Client Configurations

> [!TIP]
> **Automatic Setup Available**: If you ran the [1-Command Universal Installation](#-1-command-universal-installation-recommended), your MCP clients (**Claude Desktop**, **Cursor**, **Antigravity**, **VS Code**, **Windsurf**) have already been auto-detected and configured! The manual configurations below are provided for custom setups or reference.

### 1. Claude Desktop
Add this to `%APPDATA%\Claude\claude_desktop_config.json` (Windows), `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS), or `~/.config/Claude/claude_desktop_config.json` (Linux):

**Option A — With `uvx` (If uv is installed):**
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "uvx",
      "args": ["fme-mcp", "serve", "--transport", "stdio"],
      "env": {
        "FME_MCP_ALLOWED_DIRS": "[\"C:\\\\Workspaces\", \"D:\\\\GIS_Data\"]"
      }
    }
  }
}
```

**Option B — With Python (`py` on Windows after `py -m pip install fme-mcp`):**
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "py",
      "args": ["-m", "fme_mcp.cli.main", "serve", "--transport", "stdio"]
    }
  }
}
```

**Option C — Standalone FME Form Engine (Uses FME's embedded Python runtime):**
```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "C:\\Program Files\\FME\\fme.exe",
      "args": ["python", "-m", "fme_mcp.cli.main", "serve", "--transport", "stdio"]
    }
  }
}
```

### 2. Antigravity / Cursor / VS Code
Add to your client's MCP configuration settings:

```json
{
  "mcpServers": {
    "fme-mcp": {
      "command": "fme-mcp",
      "args": ["serve", "--transport", "stdio"]
    }
  }
}
```

### 3. Streamable HTTP / Docker Deployment
```bash
docker run -d --name fme-mcp \
  -p 127.0.0.1:8000:8000 \
  -e FME_MCP_AUTH_MODE="api_key" \
  -e FME_MCP_API_KEY="replace-with-strong-random-token" \
  -e FME_MCP_FME_FLOW_ENABLED="true" \
  -e FME_MCP_FME_FLOW_URL="https://fme-flow.your-org.com" \
  -e FME_MCP_FME_FLOW_TOKEN="your-fme-flow-api-token" \
  ghcr.io/mwjouini/fme-mcp:latest
```

### 4. FME Workbench Desktop Live Hook
To allow FME Workbench to report live translation events (status, duration, features read/written) directly to your AI agent:
1. Open FME Workbench: **Navigator** -> **Workspace Parameters** -> **Scripting**.
2. Paste [`examples/fme-workbench/startup_script.py`](examples/fme-workbench/startup_script.py) into **Startup Python Script**.
3. Paste [`examples/fme-workbench/shutdown_script.py`](examples/fme-workbench/shutdown_script.py) into **Shutdown Python Script**.
4. Read the full [FME Desktop Integration Guide](docs/desktop-integration.md).

---

## 🧰 Highlighted Tools Catalogue

See [docs/tools.md](docs/tools.md) for the complete reference with exact parameter signatures.

| Domain | Key Tools | Description |
| :--- | :--- | :--- |
| **Desktop Interactivity** | `fme_diagnose`, `fme_inspect_canvas`, `fme_open_in_workbench`, `fme_open_in_inspector`, `fme_preview_dataset` | Live environment diagnosis, XML canvas graph parsing, detached GUI launching, and instant dataset feature preview. |
| **Workspaces (FME Form)** | `fme_discover_workspaces`, `fme_get_workspace`, `fme_get_workspace_parameters`, `fme_run_workspace`, `fme_compare_workspaces`, `fme_audit_performance`, `fme_export_markdown_docs` | Crawls authorised directories, extracts published parameters, audits performance bottlenecks, exports markdown documentation, and executes `.fmw` workspaces. |
| **FME Flow (REST v3 & v4)** | `fme_flow_list_repositories`, `fme_flow_list_workspaces`, `fme_flow_submit_job`, `fme_flow_get_job_status`, `fme_flow_get_job_log` | Lists repositories/workspaces, submits asynchronous FME Flow jobs, polls job status, and retrieves redacted execution logs. |
| **Spatial Intelligence** | `gis_reproject`, `gis_buffer`, `gis_validate_geometry`, `gis_intersection`, `gis_difference`, `gis_simplify`, `gis_bounding_box` | CRS conversion (`pyproj` when installed + built-in WGS84/Lambert-93/Web Mercator), circular buffering, geometry validation, topological intersection/difference, Douglas-Peucker simplification, and bounding boxes. |
| **Data Engineering** | `data_read_metadata`, `data_profile` | Encoding/delimiter auto-detection, null counts, distinct value distribution, format inspection, and PII column flagging. |
| **Data Quality** | `quality_score_dataset`, `quality_generate_data_contract` | Computes data-row completeness scores (respecting `CONFIDENTIAL_PII` classification gates) and generates Data Contract YAML specifications. |
| **Catalogue & Lineage** | `catalog_register_asset`, `catalog_search_assets`, `catalog_delete_asset`, `catalog_get_lineage` | Tenant-isolated asset registration with GDPR Art. 30 RoPA metadata, search, erasure, and `parent_ids` lineage graph. |
| **Orchestration** | `workflow_create`, `workflow_get`, `workflow_run` | Constructs and validates multi-step execution workflow definitions (supports `dry_run=True` validation or safe registered-tool execution). |
| **MCP Federation** | `mcp_register_server`, `mcp_list_servers`, `mcp_remove_server` | Registers federated MCP server endpoints with SSRF/CommandGuard checks and explicit `allow_external_transfer` GDPR consent gating. |
| **Governance & GDPR** | `gov_get_tenant_config`, `gov_redact_pii`, `gov_classify_dataset`, `gov_erase_data`, `gov_export_audit_log` | Reports active tenant security configuration, scrubs PII/secrets, tags datasets (`PUBLIC`/`INTERNAL`/`CONFIDENTIAL_PII`), and supports GDPR Art. 15 audit export and Art. 17 erasure. |
| **Diagnostics & Utilities** | `fme_info`, `fme_list_transformers`, `fme_list_packages`, `fme_execute_python`, `util_ping`, `util_version`, `util_validate_coordinates` | Queries FME build/licensing, lists transformers/packages, runs gated in-engine Python (`FME_MCP_ALLOW_PYTHON_EXECUTION=true`), and checks server health. |

---

## 🛡️ Enterprise Security & Privacy Model

**FME MCP** applies layered **Default-Deny** guards across tool execution (see [docs/security.md](docs/security.md), [SECURITY.md](SECURITY.md), and [PRIVACY.md](PRIVACY.md)):

- **PathGuard**: Enforces canonical path resolution (`Path.resolve()`), symlink/junction escape checks, Windows reserved device name blocking, and containment within `FME_MCP_ALLOWED_DIRS` (defaulting to the current working directory, system temp dir, and FME install directory — never your user home directory by default).
- **CommandGuard**: Zero shell invocations (`shell=False`), sanitised environment variables, binary allowlist (`fme`, `fme.exe`, `python*`), blocking of Python `-c`/`-m` flags and dangerous FME directives (`COMMAND_FILE`, `PARAMETER_FILE`, `PYTHON*`, `TCL*`). Arbitrary Python execution (`fme_execute_python`) is disabled unless `FME_MCP_ALLOW_PYTHON_EXECUTION=true`.
- **SSRFGuard**: Pre-resolves outbound DNS hostnames, blocks loopback (`127.0.0.1`, `::1`), private networks (`10.0.0.0/8`, `192.168.0.0/16`, `172.16.0.0/12`, CGNAT `100.64.0.0/10`), link-local/metadata APIs (`169.254.169.254`), IPv4-mapped IPv6 addresses, and enforces `FME_MCP_ALLOWED_OUTBOUND_DOMAINS` (plus HTTPS when credentials are sent, unless `FME_MCP_FME_FLOW_ALLOW_PRIVATE=true`).
- **RedactionEngine**: Automatically scrubs secrets (Bearer/JWT/FME tokens, PEM keys, credentialed URLs, API keys/passwords) and PII (emails, IBANs, international phone numbers, Luhn-validated payment cards, national IDs, sensitive dict keys) across tool outputs, JSON logs, error messages, and audit records.
- **Role-Based Access Control (`RBACEngine`)**: Evaluates role permissions (`platform_admin`, `tenant_admin`, `workspace_operator`, `spatial_analyst`, `data_analyst`, `auditor`, `read_only`) centrally on every tool invocation, alongside optional HTTP API-key authentication (`FME_MCP_AUTH_MODE=api_key`).
- **AuditLogger**: Maintains a thread-safe, SHA-256 (or HMAC-SHA256 when `FME_MCP_ENCRYPTION_KEY` is set) hash-chained audit trail with optional JSONL persistence (`FME_MCP_AUDIT_LOG_PATH`), Art. 15 export, and Art. 17 erasure.

---

## 📊 FME Version Compatibility

**FME MCP** is compatible with Safe Software FME from **2018.0 through 2026+**:

| FME Release | Compatibility | FME Form (Desktop) | FME Flow (Server) | How it works |
| :--- | :---: | :---: | :---: | :--- |
| **FME 2026+** | **Full** | ✅ Yes | ✅ Yes | Works alongside native FME 2026 MCP endpoints, adding `stdio` desktop transport, FME Flow REST v3/v4 tools, and security controls. |
| **FME 2025.x** | **Full** | ✅ Yes | ✅ Yes | Direct `fme.exe` execution, in-memory `fmeobjects` bindings, canvas XML topology parsing, FME Flow REST v3/v4. |
| **FME 2021 – 2024** | **Full** | ✅ Yes | ✅ Yes | `.fmw` XML canvas & parameter parsing, CLI execution, and FME Flow REST v3 API. |
| **FME 2018 – 2020** | **Full** | ✅ Yes | ✅ Yes | FME Server REST API v3 (introduced in 2018.0), plain-text `INFO` fallback, and local CLI execution. |
| **FME 2015 – 2017** | **Partial** | ⚠️ CLI Only | ❌ Legacy REST v2 | Command-line `fme.exe` workspace runner supported; REST API v2 deprecated. |

---

## 💻 CLI Usage

```bash
# Verify environment and FME installation
fme-mcp doctor

# Inspect a workspace file
fme-mcp inspect path/to/workspace.fmw

# Launch stdio server for desktop clients
fme-mcp serve --transport stdio

# Launch Streamable HTTP server (loopback default; enable API key auth if binding externally)
FME_MCP_AUTH_MODE=api_key FME_MCP_API_KEY="your-strong-secret" \
  fme-mcp serve --transport streamable-http --host 127.0.0.1 --port 8000
```

---

## 🤝 Contributing & Privacy

- Contributions are welcomed under our [Contributing Guide](CONTRIBUTING.md) and [Code of Conduct](CODE_OF_CONDUCT.md).
- For vulnerability reporting, see [SECURITY.md](SECURITY.md).
- For GDPR data handling, retention, erasure, and third-party transfer disclosures, see [PRIVACY.md](PRIVACY.md).

---

## 📄 Licence

Licensed under the **Apache License 2.0**. See [LICENSE](LICENSE) for details.  
Copyright © 2026 Mohamed Wael JOUINI and Contributors.
