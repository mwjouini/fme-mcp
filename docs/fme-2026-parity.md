# Comparison with FME 2026 Native MCP

Safe Software introduced Model Context Protocol (MCP) support in FME 2026:
1. **FME 2026.1**: `safe.mcp` / `MCPCaller` on FME Hub (Client mode, allowing FME workspaces to call external MCP tools).
2. **FME 2026.2**: FME Flow Native MCP Server (Server mode, exposing hosted workspaces as MCP tools).

---

## Feature Comparison

`fme-mcp` complements FME 2026 by bringing local FME Form desktop support, backward compatibility (2018.0–2025.x), and built-in security/GDPR guards to a single MCP server:

| Capability | FME 2026 Official | `fme-mcp` |
| :--- | :---: | :---: |
| **Server Mode (Expose Workspaces)** | ✅ Flow Only (2026.2+) | ✅ Local FME Form & Remote FME Flow (`fme_flow_*`) |
| **Client Mode (MCP Federation Registry)** | ✅ Via Hub Package (`MCPCaller`) | ✅ Built-in Server Registry (`mcp_register_server`) + Custom Transformer (`MCPConnector.fmx`) |
| **Streamable HTTP / SSE Transport** | ✅ Yes | ✅ Yes (MCP SDK / Starlette) |
| **Standard I/O (stdio) Transport** | ❌ Flow is HTTP only | ✅ Yes (Local desktop clients) |
| **Directory Sandboxing (`PathGuard`)** | ⚠️ Host/Flow permissions | ✅ Canonical `Path.resolve()`, symlink escape & device blocking |
| **Command Injection Guard (`CommandGuard`)** | ⚠️ Standard OS | ✅ Binary allowlist, directive blocking & sanitized env |
| **SSRF Network Protection (`SSRFGuard`)** | ❌ Not included | ✅ Pre-DNS IP blocking & `FME_MCP_ALLOWED_OUTBOUND_DOMAINS` |
| **PII & Secret Redaction (`RedactionEngine`)** | ❌ Not included | ✅ Automatic output, log & error scrubbing |
| **GDPR Governance Tools** | ❌ Not included | ✅ Classification gates, Art. 15 audit export, Art. 17 erasure, Art. 30 RoPA |
| **Built-in Vector GIS Tools** | ❌ None (must create FMW) | ✅ Built-in `gis_*` tools (Shapely / `pyproj` / `fmeobjects` bbox) |
| **Data Contracts & Scoring** | ❌ None | ✅ Data Contract YAML & CSV/TSV completeness scoring |
| **Support for Older Versions (2018.0 - 2025.x)** | ❌ Requires FME 2026+ | ✅ Full support for FME 2018.0 through 2026+ |
