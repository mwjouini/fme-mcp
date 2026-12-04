"""Dataset Tools: Metadata extraction, profiling, encoding/delimiter detection, and PII flagging."""

from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path
from typing import Any

from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.path_guard import path_guard
from fme_mcp.tools.governance.governance_tools import (
    get_dataset_classification,
    gov_get_tenant_config,
    record_audit_event,
)

MAX_PROFILE_ROWS = 100_000
_PII_EXACT_TOKENS = {
    "email",
    "mail",
    "phone",
    "tel",
    "mobile",
    "iban",
    "ssn",
    "nir",
    "name",
    "dob",
    "address",
    "adresse",
    "street",
    "password",
    "passwd",
    "secret",
}
_PII_SUBSTRINGS = (
    "email",
    "e_mail",
    "phone",
    "iban",
    "national_id",
    "first_name",
    "last_name",
    "full_name",
    "birth_date",
    "date_of_birth",
    "address",
    "adresse",
    "password",
    "passwd",
)


def set_safe_csv_field_limit(target_limit: int = 10 * 1024 * 1024) -> None:
    """Increase csv.field_size_limit safely across platforms (e.g. 64-bit Windows C long)."""
    limit = min(sys.maxsize, target_limit)
    while limit > 131_072:
        try:
            csv.field_size_limit(limit)
            return
        except OverflowError:
            limit //= 2


def detect_pii_columns(columns: list[str]) -> list[str]:
    """Identify column names that likely contain GDPR personal data or secrets."""
    flagged: list[str] = []
    for col in columns:
        col_l = col.strip().lower()
        if not col_l:
            continue
        tokens = {tok for tok in re.split(r"[^a-z0-9]+", col_l) if tok}
        if (tokens & _PII_EXACT_TOKENS) or any(sub in col_l for sub in _PII_SUBSTRINGS):
            flagged.append(col)
    return flagged


def detect_csv_encoding_and_delimiter(path: Path, ext: str) -> tuple[str, str]:
    """Detect text encoding (UTF-8-BOM/UTF-8/UTF-16/CP1252/Latin-1) and CSV/TSV delimiter."""
    with open(path, "rb") as fb:
        raw = fb.read(65_536)

    encoding = "utf-8"
    if raw.startswith(b"\xef\xbb\xbf"):
        encoding = "utf-8-sig"
    elif raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        encoding = "utf-16"
    else:
        for candidate in ("utf-8", "cp1252", "latin-1"):
            try:
                raw.decode(candidate, errors="strict")
                encoding = candidate
                break
            except UnicodeDecodeError:
                continue

    if ext == ".tsv":
        return encoding, "\t"

    sample = raw.decode(encoding, errors="replace").lstrip("\ufeff")
    first_line = next((ln for ln in sample.splitlines() if ln.strip()), "")
    if not first_line:
        return encoding, ","

    try:
        dialect = csv.Sniffer().sniff(sample[:4096], delimiters=",;\t|")
        return encoding, dialect.delimiter
    except csv.Error:
        counts = {d: first_line.count(d) for d in (",", ";", "\t", "|")}
        best = max(counts, key=lambda k: counts[k])
        return encoding, best if counts[best] > 0 else ","


def validate_dataset_access(
    dataset_path: str, tenant_id: str = "default"
) -> tuple[Path, int, dict[str, Any] | None]:
    """Validate dataset path via PathGuard and enforce tenant max_file_size_mb ceiling."""
    path = path_guard.validate_path(dataset_path, must_exist=True)
    stat = path.stat()
    cfg = gov_get_tenant_config(tenant_id=tenant_id)
    max_mb = int(cfg.get("data", {}).get("max_file_size_mb", 500))
    max_bytes = max_mb * 1024 * 1024

    if path.is_file() and stat.st_size > max_bytes:
        err = MCPToolResponse(
            success=False,
            error={
                "code": "FILE_TOO_LARGE",
                "message": (
                    f"Dataset '{path.name}' ({stat.st_size} bytes) exceeds "
                    f"tenant limit of {max_mb} MB."
                ),
            },
        ).to_dict()
        return path, stat.st_size, err

    return path, stat.st_size, None


def _inspect_spatial_format_note(path: Path, ext: str) -> dict[str, Any]:
    """Provide honest format capability metadata for binary/directory GIS datasets."""
    extra: dict[str, Any] = {}
    if ext == ".shp":
        sidecars = {sc: path.with_suffix(sc).exists() for sc in (".dbf", ".shx", ".prj", ".cpg")}
        extra["sidecar_files"] = sidecars
        extra["format_note"] = (
            "Shapefile attribute/geometry metadata requires GDAL/Fiona or FME Form; "
            "only filesystem and sidecar presence were inspected."
        )
    elif ext == ".gdb":
        extra["is_directory"] = path.is_dir()
        extra["format_note"] = (
            "Esri File Geodatabase (.gdb) is a multi-file directory container; "
            "size_bytes reflects directory entry only. Layer inspection requires FME Form or GDAL/Fiona."
        )
    elif ext == ".gpkg":
        extra["format_note"] = (
            "GeoPackage (.gpkg) detected; use fme_preview_dataset or FME Form for SQLite layer/CRS inspection."
        )
    elif ext == ".parquet":
        extra["format_note"] = (
            "Parquet/GeoParquet requires pyarrow/duckdb or FME Form; only filesystem metadata inspected."
        )
    elif ext in (".tif", ".tiff", ".img", ".jp2", ".ecw"):
        extra["format_note"] = (
            "Raster metadata (bands, CRS, resolution) requires rasterio/GDAL or FME Form; "
            "only filesystem metadata inspected."
        )
    return extra


def data_read_metadata(dataset_path: str, tenant_id: str = "default") -> dict[str, Any]:
    """Extract metadata, file size, record counts, and format characteristics of a dataset.

    Args:
        dataset_path: Path to dataset file (CSV, TSV, GeoJSON, JSON, etc.).
        tenant_id: Tenant isolation namespace.
    """
    path, size_bytes, size_err = validate_dataset_access(dataset_path, tenant_id=tenant_id)
    if size_err is not None:
        return size_err

    stat = path.stat()
    ext = path.suffix.lower()
    meta: dict[str, Any] = {
        "file_name": path.name,
        "extension": ext,
        "size_bytes": size_bytes,
        "last_modified": stat.st_mtime,
    }
    warnings: list[str] = []

    classification = get_dataset_classification(dataset_path, tenant_id=tenant_id)
    if classification is not None:
        meta["classification"] = classification["classification"]

    pii_cols: list[str] = []

    if ext in (".csv", ".tsv"):
        set_safe_csv_field_limit()
        encoding, delimiter = detect_csv_encoding_and_delimiter(path, ext)
        meta["encoding_detected"] = encoding
        meta["delimiter_detected"] = delimiter

        with open(path, encoding=encoding, errors="replace", newline="") as f:
            reader = csv.reader(f, delimiter=delimiter)
            header = next(reader, None)
            columns = [c.lstrip("\ufeff") for c in header] if header else []
            meta["columns"] = columns
            meta["estimated_records"] = sum(1 for _ in reader) if header is not None else 0
            pii_cols = detect_pii_columns(columns)

    elif ext in (".geojson", ".json"):
        encoding, _ = detect_csv_encoding_and_delimiter(path, ext)
        with open(path, encoding=encoding, errors="replace") as f:
            try:
                data = json.load(f)
                if isinstance(data, dict):
                    g_type = data.get("type")
                    meta["geojson_type"] = g_type
                    if g_type == "FeatureCollection":
                        features = data.get("features")
                        if isinstance(features, list):
                            meta["feature_count"] = len(features)
                            if features and isinstance(features[0], dict):
                                props = features[0].get("properties")
                                if isinstance(props, dict):
                                    sample_props = list(props.keys())
                                    meta["sample_properties"] = sample_props
                                    pii_cols = detect_pii_columns(sample_props)
                                else:
                                    meta["sample_properties"] = []
                        else:
                            meta["feature_count"] = 0
                            meta["json_error"] = (
                                "Invalid FeatureCollection: 'features' is not a list"
                            )
                    elif g_type == "Feature":
                        meta["feature_count"] = 1
                        props = data.get("properties")
                        if isinstance(props, dict):
                            sample_props = list(props.keys())
                            meta["sample_properties"] = sample_props
                            pii_cols = detect_pii_columns(sample_props)
                    else:
                        meta["top_level_keys"] = list(data.keys())[:25]
                elif isinstance(data, list):
                    meta["geojson_type"] = "json_array"
                    meta["record_count"] = len(data)
                    if data and isinstance(data[0], dict):
                        sample_props = list(data[0].keys())
                        meta["sample_properties"] = sample_props
                        pii_cols = detect_pii_columns(sample_props)
                else:
                    meta["json_error"] = f"Unexpected JSON root type: {type(data).__name__}"
            except Exception as e:
                meta["json_error"] = str(e)
    else:
        spatial_extra = _inspect_spatial_format_note(path, ext)
        meta.update(spatial_extra)
        if "format_note" in spatial_extra:
            warnings.append(spatial_extra["format_note"])

    if pii_cols:
        meta["pii_columns_detected"] = pii_cols
        gdpr_msg = (
            f"Potential GDPR personal data columns detected: {', '.join(pii_cols)}. "
            "Apply gov_classify_dataset and redaction before sharing."
        )
        meta["gdpr_warning"] = gdpr_msg
        warnings.append(gdpr_msg)

    record_audit_event(
        event_type="READ_METADATA",
        principal="mcp-user",
        tool_name="data_read_metadata",
        parameters={"dataset_path": dataset_path, "extension": ext, "pii_detected": bool(pii_cols)},
        tenant_id=tenant_id,
    )

    return MCPToolResponse(success=True, warnings=warnings, data=meta).to_dict()


def data_profile(
    dataset_path: str, max_rows: int = 1000, tenant_id: str = "default"
) -> dict[str, Any]:
    """Profile tabular data (completeness, null counts, distinct values) up to max_rows.

    Args:
        dataset_path: Path to CSV or TSV file.
        max_rows: Sample row ceiling for statistical computation (1-100,000).
        tenant_id: Tenant isolation namespace.
    """
    if max_rows < 1:
        return MCPToolResponse(
            success=False,
            error={"code": "VALIDATION_ERROR", "message": "max_rows must be >= 1"},
        ).to_dict()

    warnings: list[str] = []
    effective_max_rows = min(max_rows, MAX_PROFILE_ROWS)
    if max_rows > MAX_PROFILE_ROWS:
        warnings.append(f"max_rows capped to {MAX_PROFILE_ROWS} (requested {max_rows}).")

    path, _, size_err = validate_dataset_access(dataset_path, tenant_id=tenant_id)
    if size_err is not None:
        return size_err

    ext = path.suffix.lower()
    if ext not in (".csv", ".tsv"):
        return MCPToolResponse(
            success=False,
            error={
                "code": "UNSUPPORTED_FORMAT",
                "message": "Only CSV/TSV profiling currently supported natively",
            },
        ).to_dict()

    set_safe_csv_field_limit()
    encoding, delimiter = detect_csv_encoding_and_delimiter(path, ext)

    with open(path, encoding=encoding, errors="replace", newline="") as f:
        reader = csv.DictReader(f, delimiter=delimiter)
        if not reader.fieldnames:
            return MCPToolResponse(
                success=True,
                warnings=warnings,
                data={"rows_analysed": 0, "columns": {}},
            ).to_dict()

        clean_fields = [col.lstrip("\ufeff") for col in reader.fieldnames]
        reader.fieldnames = clean_fields

        total_counts = {col: 0 for col in clean_fields}
        null_counts = {col: 0 for col in clean_fields}
        unique_vals: dict[str, set[str]] = {col: set() for col in clean_fields}
        row_count = 0
        for row in reader:
            row_count += 1
            for k, v in row.items():
                if k in total_counts:
                    total_counts[k] += 1
                    if v is None or v.strip() == "":
                        null_counts[k] += 1
                    else:
                        if len(unique_vals[k]) < 100:
                            unique_vals[k].add(v)
            if row_count >= effective_max_rows:
                break

    profile_summary = {}
    for col in total_counts:
        tot = total_counts[col]
        nul = null_counts[col]
        profile_summary[col] = {
            "sampled_records": tot,
            "null_count": nul,
            "completeness_pct": round((tot - nul) / tot * 100, 2) if tot else 0.0,
            "approx_distinct_count": len(unique_vals[col]),
        }

    pii_cols = detect_pii_columns(clean_fields)
    data: dict[str, Any] = {
        "rows_analysed": row_count,
        "encoding_detected": encoding,
        "delimiter_detected": delimiter,
        "columns": profile_summary,
    }

    classification = get_dataset_classification(dataset_path, tenant_id=tenant_id)
    if classification is not None:
        data["classification"] = classification["classification"]

    if pii_cols or (classification and classification.get("classification") == "CONFIDENTIAL_PII"):
        data["pii_columns_detected"] = pii_cols
        gdpr_msg = f"GDPR notice: dataset contains potential PII columns ({', '.join(pii_cols) or 'classified CONFIDENTIAL_PII'})."
        data["gdpr_warning"] = gdpr_msg
        warnings.append(gdpr_msg)

    record_audit_event(
        event_type="PROFILE_DATASET",
        principal="mcp-user",
        tool_name="data_profile",
        parameters={
            "dataset_path": dataset_path,
            "rows_analysed": row_count,
            "pii_detected": bool(pii_cols),
        },
        tenant_id=tenant_id,
    )

    return MCPToolResponse(success=True, warnings=warnings, data=data).to_dict()


__all__ = [
    "data_profile",
    "data_read_metadata",
    "detect_csv_encoding_and_delimiter",
    "detect_pii_columns",
    "set_safe_csv_field_limit",
    "validate_dataset_access",
]
