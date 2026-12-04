#!/usr/bin/env bash
# Example cURL request invoking fme-mcp Streamable HTTP endpoint (JSON-RPC 2.0)

set -euo pipefail

FME_MCP_URL="${FME_MCP_URL:-http://127.0.0.1:8000/mcp}"
FME_MCP_API_KEY="${FME_MCP_API_KEY:?Set FME_MCP_API_KEY before calling an authenticated server}"

curl -fsS -X POST "${FME_MCP_URL}" \
  -H "Content-Type: application/json" \
  -H "Accept: application/json, text/event-stream" \
  -H "Authorization: Bearer ${FME_MCP_API_KEY}" \
  -d '{
    "jsonrpc": "2.0",
    "id": 1,
    "method": "tools/call",
    "params": {
      "name": "gis_reproject",
      "arguments": {
        "x": 2.3522,
        "y": 48.8566,
        "source_epsg": 4326,
        "target_epsg": 2154
      }
    }
  }'
