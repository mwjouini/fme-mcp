# FME Version Compatibility (2018.0 – 2026+)

Safe Software introduced official MCP features in FME 2026 (`safe.mcp` / `MCPCaller` on FME Hub in 2026.1 and native Flow MCP Server in 2026.2). However, many production GIS workflows still run on **FME 2018.0 through 2025**.

`fme-mcp` provides MCP capabilities across **all FME versions from 2018.0 to 2026+**.

---

## Why versions from 2018.0 to 2026+ work out-of-the-box

`fme-mcp` targets stable Safe Software interfaces maintained across releases:

### 1. FME Form (Desktop) — CLI, XML Schema & `fmeobjects`
- **Cross-Platform Engine Detection**: Locates FME Form via `FME_MCP_FME_DIR` / `FME_DIR` / `FME_HOME`, Windows Registry (`winreg`), `shutil.which("fme")`, versioned Windows (`C:\Program Files\FME*`, `FME Form*`), Linux (`/opt/fme*`), and macOS (`/Library/FME*`, `/Applications/FME*.app/Contents/MacOS`) directories.
- **Subprocess CLI Runner (`fme.exe` / `fme`)**: Uses `fme <workspace.fmw> LOG_FILE <path> --PARAM VALUE`, plus plain-text `INFO` fallback for FME 2018–2021 and legacy `PACKAGE` fallback for FME 2018–2019.
- **XML Canvas & Parameter Fallback**: Parses `.fmw` XML (`#! <WORKSPACE ...>`, `<USER_PARAMETERS FORM="...">`, `<GLOBAL_PARAMETER>`, `<TRANSFORMERS>`, `<FEAT_LINKS>`) with UTF-8 / `cp1252` / `latin-1` decoding and FME XML entity unescaping.
- **In-Memory C-Extension (`fmeobjects`)**: Dynamically checks versioned `fmeobjects/pythonXY` and `python` subdirectories and verifies `import fmeobjects`, falling back cleanly to XML/CLI when `fmeobjects` is absent.

### 2. FME Flow (Enterprise Server) — REST API v3 & v4
- **REST API v3 (`/fmerest/v3/`)**: Supported since FME Server 2018.0 using `fmetoken token=...` authentication.
- **REST API v4 (`/fmeapiv4/`)**: Supported for FME Flow 2024+ / 2026+ using `Bearer` authentication (`api_version="auto"` detects/handles v3 & v4).
- Exposed directly via `fme_flow_list_repositories`, `fme_flow_list_workspaces`, `fme_flow_submit_job`, `fme_flow_get_job_status`, and `fme_flow_get_job_log`.

---

## Compatibility Summary

| FME Release | Local FME Form | Remote FME Flow | Support Level | Notes |
| :--- | :---: | :---: | :---: | :--- |
| **FME 2026+** | ✅ | ✅ | Full | Interoperable with native FME 2026 MCP endpoints; adds local `stdio` transport and REST v3/v4 tools. |
| **FME 2025.x** | ✅ | ✅ | Full | Direct `fme.exe`, `fmeobjects` bindings, canvas XML parsing, Flow REST v3/v4. |
| **FME 2021 – 2024** | ✅ | ✅ | Full | CLI, XML parameter/canvas fallback, and Flow REST v3/v4 endpoints. |
| **FME 2018 – 2020** | ✅ | ✅ | Full | Standard Flow REST v3, plain-text `INFO` fallback, and local CLI execution. |
| **FME 2015 – 2017** | ⚠️ CLI only | ❌ | Partial | Command-line `fme.exe` works; legacy REST v2 is deprecated. |
