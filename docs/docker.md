# Docker Deployment Guide

`fme-mcp` is packaged as an OCI-compliant container image published on GitHub Container Registry:

```bash
docker pull ghcr.io/mwjouini/fme-mcp:latest
```

## Quick Start with Docker

### 1. Interactive Container Run

To run the containerised MCP server exposing Streamable HTTP on `127.0.0.1:8000` with API-key authentication enabled:

```bash
docker run -d \
  --name fme-mcp \
  -p 127.0.0.1:8000:8000 \
  -e FME_MCP_TRANSPORT=streamable-http \
  -e FME_MCP_HOST=0.0.0.0 \
  -e FME_MCP_PORT=8000 \
  -e FME_MCP_AUTH_MODE=api_key \
  -e FME_MCP_API_KEY="replace-with-strong-random-api-key" \
  -e FME_MCP_FME_FLOW_ENABLED=true \
  -e FME_MCP_FME_FLOW_URL="https://fme-flow.internal.acme.org" \
  -e FME_MCP_FME_FLOW_TOKEN="fme-flow-api-token" \
  -e FME_MCP_ALLOWED_DIRS="/app/data" \
  -e FME_MCP_AUDIT_LOG_PATH="/app/logs/audit.jsonl" \
  -v fme_data:/app/data \
  -v fme_logs:/app/logs \
  ghcr.io/mwjouini/fme-mcp:latest
```

> **Note:** `FME_MCP_TRANSPORT` uses a hyphen (`streamable-http`), and all environment variables use the `FME_MCP_` prefix.

### 2. Multi-Container Orchestration with Docker Compose

The repository root includes a hardened `docker-compose.yml` binding `127.0.0.1:8000:8000` with `cap_drop: [ALL]`, `no-new-privileges:true`, `read_only: true`, non-root user `10001`, and a `/tmp` tmpfs:

```yaml
services:
  fme-mcp:
    build:
      context: .
      dockerfile: Dockerfile
    image: ghcr.io/mwjouini/fme-mcp:latest
    container_name: fme-mcp
    restart: unless-stopped
    ports:
      - "127.0.0.1:8000:8000"
    environment:
      - FME_MCP_HOST=0.0.0.0
      - FME_MCP_PORT=8000
      - FME_MCP_TRANSPORT=streamable-http
      - FME_MCP_LOG_LEVEL=INFO
      - FME_MCP_AUTH_MODE=api_key
      - FME_MCP_API_KEY=${FME_MCP_API_KEY:?Set FME_MCP_API_KEY before starting}
      - FME_MCP_FME_FLOW_ENABLED=${FME_MCP_FME_FLOW_ENABLED:-false}
      - FME_MCP_FME_FLOW_URL=${FME_MCP_FME_FLOW_URL:-}
      - FME_MCP_FME_FLOW_TOKEN=${FME_MCP_FME_FLOW_TOKEN:-}
      - FME_MCP_ALLOWED_DIRS=/app/data
      - FME_MCP_AUDIT_LOG_PATH=/app/logs/audit.jsonl
    volumes:
      - ./data:/app/data
      - ./logs:/app/logs
    read_only: true
    tmpfs:
      - /tmp
    cap_drop:
      - ALL
    security_opt:
      - no-new-privileges:true
    healthcheck:
      test: ["CMD", "python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/health', timeout=3).read()"]
      interval: 30s
      timeout: 5s
      retries: 3
```

Set `FME_MCP_API_KEY` in `.env` (or export it in your shell), then start the stack with:

```bash
docker compose up -d
```

Both `/health` and `/healthz` return `200 OK` when the HTTP server is ready.
