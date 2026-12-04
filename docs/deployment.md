# Deployment Overview

`fme-mcp` can be deployed across several topologies depending on your operational requirements:

1. **Local Desktop Stdio Mode**: Directly coupled with AI clients like Claude Desktop, Cursor, or Antigravity on a workstation with local FME Form installed (`FME_MCP_AUTH_MODE=none`, loopback IPC only).
2. **Containerised Streamable HTTP Server**: Deployed via Docker or container runtimes adjacent to an enterprise FME Flow cluster or spatial data volumes. Always enable `FME_MCP_AUTH_MODE=api_key` (with a strong `FME_MCP_API_KEY`) and terminate TLS at a reverse proxy or ingress controller.
3. **Hybrid Gateway**: Operating behind an OIDC-authenticating reverse proxy (Envoy, Nginx, OAuth2 Proxy) connected to shared FME Flow instances.

---

## Deployment Architectures

```mermaid
flowchart TD
    subgraph Workstation["Developer Workstation"]
        Client1["Claude Desktop / Cursor"] --> |stdio| LocalServer["fme-mcp (Local)"]
        LocalServer --> FMEForm["FME Form Engine (2018.0 - 2026+)"]
    end

    subgraph EnterpriseCloud["Enterprise Cloud / Container"]
        Client2["Enterprise AI Copilots"] --> |HTTPS + API Key / OIDC Proxy| CloudServer["fme-mcp (Container)"]
        CloudServer --> FMEFlow["FME Flow Engine Pool (REST v3/v4)"]
    end
```
