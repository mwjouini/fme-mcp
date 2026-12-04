<div align="center">
  <img src="https://raw.githubusercontent.com/mwjouini/fme-mcp/main/docs/assets/logo.png" alt="FME MCP logo" width="140" height="140" style="margin-bottom: 12px;" />
  <h1>FME MCP</h1>

[![mwjouini/fme-mcp MCP server](https://glama.ai/mcp/servers/mwjouini/fme-mcp/badges/score.svg)](https://glama.ai/mcp/servers/mwjouini/fme-mcp)

</div>

**FME MCP** (`fme-mcp`) is the universal, open-source Model Context Protocol (MCP) server for **Safe Software FME (FME Form & FME Flow 2018.0 through 2026+)**, geospatial data, enterprise data pipelines, and AI agents.

---

## 🎯 Key Capabilities

- **Universal FME Support (2018.0 to 2026+)**: Support for local FME Form via CLI (`fme.exe`) and in-memory `fmeobjects` bindings, alongside remote FME Flow REST APIs (v3 & v4).
- **Desktop Interactivity & Loopback Bridge**: Live environment diagnostics, `.fmw` canvas topology extraction, detached GUI launching (`FME Workbench`, `FME Data Inspector`), and instant dataset preview.
- **Workspace Introspection & Execution**: Discovers `.fmw` workspaces, extracts published parameters and canvas annotations, audits performance anti-patterns, and executes translations via typed MCP tools.
- **Enterprise Security & GDPR Governance**: Hardened with directory containment (`PathGuard`), command injection protection (`CommandGuard`), outbound network defense (`SSRFGuard`), role-based access control (`RBACEngine`), automatic PII/secret scrubbing (`RedactionEngine`), and GDPR Art. 15/17/30 compliance tools.
- **Geospatial Intelligence & Data Quality**: Built-in spatial vector operations (reprojection, buffering, geometry validation, intersection, difference, simplification, bounding boxes), dataset profiling, and YAML data contracts.

---

## 🚀 Getting Started

Explore our guides to install, configure, and integrate `fme-mcp` with your favourite MCP client:

- [Installation Guide](installation.md)
- [Configuration](configuration.md)
- [MCP Client Setups](mcp-clients.md)
- [Security Model](security.md)
- [Authentication & RBAC](authentication.md)
- [Tools Catalogue](tools.md)
- [Privacy & GDPR Notice](https://github.com/mwjouini/fme-mcp/blob/main/PRIVACY.md)
