# FME MCP - Tools Reference Catalogue

Complete reference of tools provided by **FME MCP** (`fme-mcp`), organised by domain with exact parameter names and defaults.

---

## 🖥️ Desktop Interactivity & Bridge

### `fme_diagnose`
Runs system and environment diagnostics for FME Form and FME Flow, including a live probe of the loopback bridge (`127.0.0.1:9877`).
- **Arguments**: None (optional internal `principal`).
- **Returns**: Installation path, FME version, build number, embedded Python runtime, active desktop processes (`fmeworkbench.exe`, `fmedatainspector.exe`, or POSIX `ps` matches), and live loopback bridge status.

### `fme_inspect_canvas`
Parses the visual workspace canvas topology directly from `.fmw` XML (with entity unescaping and XXE/DTD protection).
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` workspace file.
- **Returns**: Transformer layout coordinates, feature types, port connection links, and automated warnings for unconnected output ports.

### `fme_open_in_workbench`
Launches or focuses FME Workbench GUI with the target workspace in a detached, non-blocking process (`CommandGuard`-validated).
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` workspace file.

### `fme_open_in_inspector`
Launches FME Data Inspector GUI directly on a spatial dataset for interactive visual exploration (`CommandGuard`-validated).
- **Arguments**:
  - `dataset_path` (*string, required*): Path to the spatial dataset (`.gpkg`, `.shp`, `.xlsx`, `.csv`, `.geojson`).

### `fme_preview_dataset`
Provides schema and sample feature preview without launching desktop GUIs (SQLite/GeoPackage opened read-only `?mode=ro`).
- **Arguments**:
  - `dataset_path` (*string, required*): Path to the dataset file (`.gpkg`, `.sqlite`, `.db`, `.xlsx`, `.xls`, `.csv`, `.tsv`, `.txt`).
  - `limit` (*integer, default `10`*, range `1..500`): Maximum sample records to return.

---

## 📁 Workspaces (FME Form)

### `fme_discover_workspaces`
Crawls an authorised directory to discover `.fmw` workspace files (re-validating resolved paths with `PathGuard`).
- **Arguments**:
  - `directory` (*string, optional*): Base path to scan (defaults to current working directory).
  - `recursive` (*boolean, default `true`*): Recursively scan subdirectories.
  - `max_results` (*integer, default `500`*): Maximum workspace entries to return.
  - `max_depth` (*integer, default `10`*): Maximum directory recursion depth.

### `fme_get_workspace`
Inspects an FME workspace without execution (uses `fmeobjects` when available, falling back to `<USER_PARAMETERS>` / `<GLOBAL_PARAMETER>` XML parsing).
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` file.
- **Returns**: Published parameters, transformer counts, readers, writers, file size.

### `fme_get_workspace_parameters`
Retrieves published parameters and default values for an FME workspace.
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` file.

### `fme_run_workspace`
Executes an FME workspace synchronously via `fme.exe` with `CommandGuard`-validated parameter overrides and redacted execution log summary.
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` file.
  - `parameters` (*object, optional*): Published parameter key-value mapping.
  - `log_file` (*string, optional*): Target path for execution log.
  - `timeout_seconds` (*integer, optional*): Execution timeout (defaults to `FME_MCP_FME_TIMEOUT_SECONDS`, `600`).

### `fme_compare_workspaces`
Compares two `.fmw` workspaces for differences in transformer counts, readers, and writers.
- **Arguments**:
  - `workspace_a` (*string, required*): Path to the first `.fmw` file.
  - `workspace_b` (*string, required*): Path to the second `.fmw` file.

### `fme_audit_performance`
Audits an FME workspace for heavy/blocking transformers, unindexed reader queries, unconnected rejected ports, and feature caching overhead.
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` workspace file.
  - `strict_mode` (*boolean, default `false`*): Apply stricter deductions to the score.
- **Returns**: Performance score (10–100), rating (`EXCELLENT`, `GOOD`, `FAIR`, `POOR - NEEDS_OPTIMIZATION`), bottlenecks, and recommendations.

### `fme_export_markdown_docs`
Extracts canvas bookmarks, developer annotations, published parameters, readers/writers, and transformer hierarchies from `.fmw` files and exports redacted Markdown documentation.
- **Arguments**:
  - `workspace_path` (*string, required*): Path to the `.fmw` workspace file.
  - `output_file` (*string, optional*): Output `.md` file path to write Markdown.
  - `include_canvas_summary` (*boolean, default `true`*): Include canvas connectivity statistics.

### `fme_enrich_geolocalisation`
Executes a local geocoding/enrichment script (`ban_geocoder.py` / `run_geolocalisation.py`, if present in authorised paths) with `PathGuard` & `CommandGuard` checks.
- **Arguments**:
  - `source_csv` (*string, optional*): Input CSV path.
  - `output_geoloc_xlsx` / `output_xlsx` (*string, optional*): Output Excel path for geocoded rows.
  - `output_non_geoloc_xlsx` (*string, optional*): Output Excel path for unmatched rows.
  - `output_gpkg` / `output_geojson` (*string, optional*): Output GeoPackage / GeoJSON path.

---

## ☁️ FME Flow (REST API v3 & v4)

Requires `FME_MCP_FME_FLOW_URL` and `FME_MCP_FME_FLOW_TOKEN`.

### `fme_flow_list_repositories`
Lists accessible repositories on the configured FME Flow server.
- **Arguments**: None.

### `fme_flow_list_workspaces`
Lists workspaces inside a specific FME Flow repository.
- **Arguments**:
  - `repository` (*string, required*): Repository name.

### `fme_flow_submit_job`
Submits an asynchronous workspace transformation job to FME Flow.
- **Arguments**:
  - `repository` (*string, required*): Repository name.
  - `workspace` (*string, required*): Workspace item name (e.g. `job.fmw`).
  - `parameters` (*object, optional*): Published parameter key-value mapping.

### `fme_flow_get_job_status`
Queries execution status of an active or historical FME Flow job.
- **Arguments**:
  - `job_id` (*integer, required*): FME Flow job ID.

### `fme_flow_get_job_log`
Downloads and redacts the execution log text for an FME Flow job.
- **Arguments**:
  - `job_id` (*integer, required*): FME Flow job ID.

---

## 🌍 Spatial Intelligence

### `gis_reproject`
Transforms 2D coordinates between Coordinate Reference Systems (uses `pyproj` when installed, with built-in WGS84 `4326` ↔ Lambert-93 `2154` / Web Mercator `3857` fallback).
- **Arguments**:
  - `x` (*number, required*): Longitude / Easting.
  - `y` (*number, required*): Latitude / Northing.
  - `source_epsg` (*integer, default `4326`*): Source EPSG code.
  - `target_epsg` (*integer, default `2154`*): Target EPSG code.

### `gis_buffer`
Generates a geographic circular buffer polygon around a center coordinate as GeoJSON.
- **Arguments**:
  - `center_lon` (*number, required*): Longitude in degrees (`-180..180`).
  - `center_lat` (*number, required*): Latitude in degrees (`-90..90`).
  - `radius_metres` (*number, required*): Non-negative radius in metres.
  - `num_points` (*integer, default `32`*, range `3..1024`): Perimeter vertices.

### `gis_validate_geometry`
Validates GeoJSON geometry structural integrity, closed polygon rings, inner rings, and Shapely topology checks.
- **Arguments**:
  - `geojson_geometry` (*object, required*): GeoJSON geometry dict.

### `gis_intersection`
Computes the topological intersection between two 2D geometries (GeoJSON dict or WKT string).
- **Arguments**:
  - `geom1` (*string or object, required*): First geometry (GeoJSON dict or WKT string).
  - `geom2` (*string or object, required*): Second geometry (GeoJSON dict or WKT string).
  - `engine` (*string, default `"auto"`*): `'auto'`, `'shapely'`, or `'fme'` (uses Shapely fallback when `fmeobjects` is unavailable).
  - `crs` (*string, optional*): Optional CRS metadata tag (e.g. `'EPSG:4326'`).

### `gis_difference`
Computes the topological difference (`geom1` minus `geom2`).
- **Arguments**:
  - `geom1` (*string or object, required*): Base geometry (GeoJSON dict or WKT string).
  - `geom2` (*string or object, required*): Geometry to subtract (GeoJSON dict or WKT string).
  - `engine` (*string, default `"auto"`*): `'auto'`, `'shapely'`, or `'fme'`.
  - `crs` (*string, optional*): Optional CRS metadata tag.

### `gis_simplify`
Simplifies geometry vertices using Douglas-Peucker while optionally preserving topology.
- **Arguments**:
  - `geometry` (*string or object, required*): Geometry to simplify (GeoJSON dict or WKT string).
  - `tolerance` (*number, default `0.01`*): Non-negative simplification tolerance in CRS units.
  - `preserve_topology` (*boolean, default `true`*): Preserve valid topology.
  - `engine` (*string, default `"auto"`*): `'auto'`, `'shapely'`, or `'fme'`.

### `gis_bounding_box`
Calculates the bounding envelope (`[minx, miny, maxx, maxy]`), dimensions, center, and 5-point GeoJSON Polygon of a geometry or coordinate list.
- **Arguments**:
  - `geometry` (*string, list, or object, required*): GeoJSON, coordinate list, `[minx, miny, maxx, maxy]` array, or WKT string.
  - `engine` (*string, default `"auto"`*): `'auto'`, `'shapely'`, or `'fme'`.
  - `crs` (*string, optional*): Optional CRS metadata tag.

---

## 📊 Data Engineering & Quality

### `data_read_metadata`
Inspects file metadata, encoding/delimiter, record/feature counts, and flags potential PII column names (`pii_columns_detected`).
- **Arguments**:
  - `dataset_path` (*string, required*): Path to dataset file (CSV, TSV, GeoJSON, JSON, etc.).
  - `tenant_id` (*string, default `"default"`*): Tenant namespace.

### `data_profile`
Profiles tabular CSV/TSV datasets (null counts, completeness percentages, approximate distinct counts, PII column warnings).
- **Arguments**:
  - `dataset_path` (*string, required*): Path to CSV/TSV file.
  - `max_rows` (*integer, default `1000`*, range `1..100000`): Sample row ceiling.
  - `tenant_id` (*string, default `"default"`*): Tenant namespace.

### `quality_score_dataset`
Computes data-row completeness score (`0.0–100.0`) for CSV/TSV datasets. Enforces a `CONFIDENTIAL_PII` classification gate unless `allow_pii=True`.
- **Arguments**:
  - `dataset_path` (*string, required*): Path to CSV/TSV dataset.
  - `max_rows` (*integer, default `100000`*, range `1..100000`): Maximum data rows to evaluate.
  - `allow_pii` (*boolean, default `false`*): Explicit override for datasets tagged `CONFIDENTIAL_PII`.
  - `tenant_id` (*string, default `"default"`*): Tenant namespace.

### `quality_generate_data_contract`
Generates a structured Data Contract specification (JSON and `contract_yaml`) including GDPR metadata.
- **Arguments**:
  - `dataset_name` (*string, required*): Name of the dataset.
  - `schema_columns` (*object, required*): Column-to-type mapping (e.g. `{"id": "integer", "geom": "geometry"}`).
  - `classification` (*string, default `"INTERNAL"`*): Governance classification.
  - `contains_pii` (*boolean, default `false`*): Whether dataset contains PII.
  - `lawful_basis` (*string, default `"legitimate_interest"`*): GDPR Art. 6 lawful basis.
  - `retention_days` (*integer, optional*): Retention period in days.
  - `pii_columns` (*list[string], optional*): Explicitly flagged PII columns.
  - `owner` (*string, default `"Data Platform Team"`*): Responsible owner.

---

## 📚 Catalogue, Lineage & Orchestration

### `catalog_register_asset`
Registers a spatial dataset, database table, or workspace into the tenant-scoped in-memory catalogue with GDPR Art. 30 RoPA metadata and `parent_ids` lineage edges.
- **Arguments**: `asset_id`, `asset_name`, `asset_type`, `description=""`, `owner="GIS Team"`, `tenant_id="default"`, `lawful_basis="legitimate_interest"`, `purpose=""`, `retention_days=None`, `contains_pii=False`, `classification=None`, `parent_ids=None`.

### `catalog_search_assets`
Searches registered assets in a tenant by keyword matching across ID, name, type, or description.
- **Arguments**: `query` (*string, required*), `tenant_id` (*string, default `"default"`*).

### `catalog_delete_asset`
Deletes a registered asset and its lineage references from the tenant catalogue (GDPR Art. 17).
- **Arguments**: `asset_id` (*string, required*), `tenant_id` (*string, default `"default"`*).

### `catalog_get_lineage`
Retrieves registered `upstream` and `downstream` dependency edges for an asset.
- **Arguments**: `asset_id` (*string, required*), `tenant_id` (*string, default `"default"`*).

### `workflow_create`, `workflow_get`, `workflow_run`
Creates, inspects, and runs (with `dry_run=True` validation mode by default) multi-step workflows referencing allowlisted FME/GIS/data tools.
- **`workflow_create`**: `name`, `steps` (*list of `{step_id, tool, args}`*), `description=""`, `tenant_id="default"`.
- **`workflow_get`**: `workflow_id`, `tenant_id="default"`.
- **`workflow_run`**: `workflow_id`, `tenant_id="default"`, `dry_run=True`.

---

## 🌐 MCP Federation & AI Assistance

### `mcp_register_server`, `mcp_list_servers`, `mcp_remove_server`
Manages federated MCP server registrations (`SSRFGuard`-validated for HTTP/SSE transports, `CommandGuard`-validated for `stdio`, never echoing stored `auth_token`s).
- **`mcp_register_server`**: `server_id`, `server_url`, `transport="http"`, `auth_token=None`, `allow_external_transfer=False` (*must be `True` to confirm GDPR Art. 44+ external transfer consent*), `overwrite=False`, `tenant_id="default"`.
- **`mcp_list_servers`**: `tenant_id="default"`.
- **`mcp_remove_server`**: `server_id`, `tenant_id="default"`.

### `ai_explain_workspace`, `ai_suggest_transformations`
- **`ai_explain_workspace(workspace_path)`**: Summarises workspace readers, writers, and transformers with prompt-injection sanitization.
- **`ai_suggest_transformations(source_format, destination_format, objective)`**: Suggests FME transformers (`Bufferer`, `CsmapReprojector`, `Tester`, `FeatureJoiner`, `SpatialFilter`, `AttributeManager`) for a pipeline objective.

---

## 🔒 Governance, GDPR & Utilities

### `gov_get_tenant_config`
Retrieves active security guards, auth/RBAC status, telemetry state, and timeout quotas for a tenant.
- **Arguments**: `tenant_id` (*string, default `"default"`*).

### `gov_redact_pii`
Scrubs sensitive secrets and personal data from an arbitrary string using `RedactionEngine`.
- **Arguments**: `text` (*string, required*).

### `gov_classify_dataset`
Assigns and stores a governance classification (`PUBLIC`, `INTERNAL`, `CONFIDENTIAL_PII`) for a dataset.
- **Arguments**: `dataset_name` (*string, required*), `contains_pii` (*boolean, default `false`*), `is_internal_only` (*boolean, default `true`*), `tenant_id` (*string, default `"default"`*).

### `gov_erase_data`
Erases catalog assets, classification entries, and audit log events matching `subject_or_asset_id` (GDPR Art. 17) and reseals the audit chain.
- **Arguments**: `subject_or_asset_id` (*string, required*), `tenant_id` (*string, default `"default"`*).

### `gov_export_audit_log`
Exports redacted audit log events for a tenant and optionally verifies cryptographic hash-chain integrity (GDPR Art. 15).
- **Arguments**: `limit` (*integer, default `100`*, range `1..1000`), `tenant_id` (*string, default `"default"`*), `verify_chain` (*boolean, default `true`*).

### `fme_info`, `fme_list_transformers`, `fme_list_packages`, `fme_execute_python`, `util_ping`, `util_version`, `util_validate_coordinates`
- **`fme_info()`**: FME Form installation, version, licensing, and `fmeobjects` status.
- **`fme_list_transformers(search=None)`**: Lists installed FME transformers with optional case-insensitive filter.
- **`fme_list_packages()`**: Lists installed FME Hub packages.
- **`fme_execute_python(code, timeout_seconds=120)`**: Runs Python inside FME's embedded Python runtime (disabled unless `FME_MCP_ALLOW_PYTHON_EXECUTION=true`; `code` capped at 50,000 chars; `timeout_seconds` `1..300`).
- **`util_ping()`**, **`util_version()`**, **`util_validate_coordinates(latitude, longitude)`**: Health ping, version metadata, and WGS84 coordinate bounds validation.
