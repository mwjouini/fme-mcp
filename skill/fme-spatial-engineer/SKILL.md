---
name: fme-spatial-engineer
description: Professional spatial data engineering skill for Safe Software FME (2018.0 - 2026+), FME Form, FME Flow, and GIS ETL pipelines. Automates workspace discovery, parameter introspection, headless execution, CRS reprojection, geometry validation, data quality scoring, and GDPR governance.
version: 1.1.0
author: Mohamed Wael JOUINI
homepage: https://github.com/mwjouini/fme-mcp
license: Apache-2.0
tags:
  - fme
  - safe-software
  - gis
  - geospatial
  - etl
  - data-engineering
  - spatial-analysis
  - mcp
---

# FME Spatial Data Engineer Skill

Expert AI agent skill to automate, inspect, and execute spatial data transformation pipelines using **Safe Software FME** (compatible with FME Form & FME Flow from 2018.0 through 2026+) via the `fme-mcp` Model Context Protocol (MCP) server.

---

## 🎯 When to Activate This Skill

Activate this skill whenever the user asks to:
1. **Discover or Inspect Workspaces**: Scan directories for `.fmw` files, inspect canvas connections, read published parameters, or list transformers.
2. **Execute Translations**: Run local FME Form workspaces (`fme.exe`) or submit enterprise jobs to remote FME Flow instances (`fme_flow_*`).
3. **Perform Geoprocessing**: Reproject coordinates (`gis_reproject`), generate circular buffers (`gis_buffer`), validate geometries (`gis_validate_geometry`), or run spatial overlays/simplification (`gis_intersection`, `gis_difference`, `gis_simplify`, `gis_bounding_box`).
4. **Audit Data Quality & GDPR Governance**: Profile tabular and geospatial datasets, detect potential PII columns, score completeness, generate Data Contract YAML, classify datasets (`gov_classify_dataset`), export audit logs (`gov_export_audit_log`), or execute Art. 17 erasure (`gov_erase_data`).
5. **Diagnose FME Environment**: Check installed FME version, licensing status, `fmeobjects` C-extension bindings, running desktop processes, and live loopback bridge status.

---

## 🔌 Required MCP Server Connection

This skill connects to the `fme-mcp` MCP server.

### Client Configuration (Claude Desktop, Cursor, Antigravity, Copilot)

Add to your agent's MCP configuration:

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

*(On Windows machines without `uvx`, replace `"command": "uvx"` with `"command": "py"` and `"args": ["-m", "fme_mcp.cli.main", "serve", "--transport", "stdio"]`)*.

---

## 🛠️ Step-by-Step Agent Workflows

### 1. Pre-Flight Diagnostic (Always Run First)
Before attempting workspace execution, verify that FME is available on the system:
1. Call `fme_diagnose` or `fme_info`.
2. Inspect the returned JSON:
   - Check `fme_installed: true`.
   - Verify `fme_version` and license status.
   - Note whether `fmeobjects_loaded` is `true` (in-memory mode) or `false` (CLI fallback mode).
3. If FME is missing, alert the user and guide them to set `FME_MCP_FME_DIR` (or `FME_DIR`) or configure remote FME Flow (`FME_MCP_FME_FLOW_URL` and `FME_MCP_FME_FLOW_TOKEN`).

### 2. Workspace Introspection Workflow
When a user asks about a workspace or pipeline:
1. **Discover**: Call `fme_discover_workspaces(directory="...")` to locate `.fmw` files inside `FME_MCP_ALLOWED_DIRS`.
2. **Inspect Canvas**: Call `fme_inspect_canvas(workspace_path="...")` to extract the visual canvas topology (transformers used, reader/writer feature types, port connections, unconnected port warnings).
3. **Inspect Parameters**: Call `fme_get_workspace_parameters(workspace_path="...")` to retrieve published parameters, default values, and data types.
4. **Performance Audit**: Call `fme_audit_performance(workspace_path="...")` to detect heavy/blocking transformers and unindexed inputs.

### 3. Safe Workspace Execution Workflow
When executing a translation:
1. Validate required parameter values against `fme_get_workspace_parameters`.
2. Ensure input dataset paths exist and fall within authorised directories (`FME_MCP_ALLOWED_DIRS` / `PathGuard`).
3. Call `fme_run_workspace(workspace_path="...", parameters={...})` for local FME Form, or `fme_flow_submit_job(repository="...", workspace="...", parameters={...})` for remote FME Flow.
4. Parse the execution summary:
   - Features read vs. features written.
   - Elapsed CPU/real time.
   - Redacted errors or warnings in the translation log.
5. If the translation fails, analyze the error message and propose actionable fixes (e.g., missing schema mapping, invalid source path, projection mismatch).

### 4. Direct Spatial Geoprocessing Workflow
When the user needs quick spatial operations without launching a full workspace:
- **Reprojection**: Use `gis_reproject(x=..., y=..., source_epsg=4326, target_epsg=2154)`.
- **Buffer**: Use `gis_buffer(center_lon=..., center_lat=..., radius_metres=500.0, num_points=32)`.
- **Topology Check**: Use `gis_validate_geometry(geojson_geometry={...})` to verify closed rings and detect self-intersections.
- **Intersection / Difference**: Use `gis_intersection(geom1=..., geom2=...)` or `gis_difference(geom1=..., geom2=...)`.
- **Simplification / Envelope**: Use `gis_simplify(geometry=..., tolerance=0.01)` or `gis_bounding_box(geometry=...)`.

### 5. Data Profiling, Quality Contracts & GDPR Governance
When evaluating datasets (CSV, TSV, GeoJSON, Excel, GeoPackage):
1. Call `data_read_metadata(dataset_path="...")` to extract columns, encoding/delimiter, record count, and `pii_columns_detected`.
2. Call `data_profile(dataset_path="...")` to calculate null counts, completeness percentages, and distinct value distributions.
3. If PII columns are detected, classify with `gov_classify_dataset(dataset_name="...", contains_pii=True)` before scoring (`quality_score_dataset(dataset_path="...", allow_pii=True)` only after GDPR review).
4. Call `quality_generate_data_contract(dataset_name="...", schema_columns={"id": "integer", "geom": "geometry"})` to produce a Data Contract specification with `contract_yaml`.
5. Use `gov_export_audit_log()` (Art. 15) and `gov_erase_data(subject_or_asset_id="...")` (Art. 17) when handling data subject requests.

---

## 💡 Best Practices for the AI Agent

- **Non-Destructive Execution**: Always confirm destination overwrite parameters before executing translations on production files.
- **Path Resolution**: Use absolute paths or forward slashes (`/`) within `FME_MCP_ALLOWED_DIRS`.
- **Redaction Awareness**: Never echo sensitive credentials or FME Flow API tokens (`fme-mcp` automatically scrubs secrets and PII via `RedactionEngine` before output delivery).
- **Graceful Fallbacks**: If `fmeobjects` is not compiled for the local Python version, `fme-mcp` automatically falls back to XML parsing and `fme.exe` subprocess execution.

---

## 💬 Example User Prompts

- *"Scan my GIS folder for FME workspaces and show me what parameters they accept."*
- *"Inspect geolocalisation.fmw and explain which transformers it uses."*
- *"Execute my geocoding workspace with the updated addresses CSV file."*
- *"Reproject these coordinates from WGS84 to Lambert-93 and validate the boundary polygon."*
- *"Profile this CSV dataset, check for PII columns, and generate a YAML data contract."*
