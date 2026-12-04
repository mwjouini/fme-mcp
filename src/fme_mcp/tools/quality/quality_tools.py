"""Quality Tools: Data quality scoring, classification gates, PII detection, and data contracts."""

from __future__ import annotations

import csv
from typing import Any

from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.tools.datasets.dataset_tools import (
    MAX_PROFILE_ROWS,
    detect_csv_encoding_and_delimiter,
    detect_pii_columns,
    set_safe_csv_field_limit,
    validate_dataset_access,
)
from fme_mcp.tools.governance.governance_tools import (
    get_dataset_classification,
    record_audit_event,
)


def _format_yaml_scalar(value: Any) -> str:
    """Serialize a scalar value safely for YAML output."""
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (int, float)):
        return str(value)
    text = str(value).replace('"', '\\"')
    return f'"{text}"'


def _dict_to_yaml(obj: Any, indent: int = 0) -> str:
    """Serialize nested dict/list structures to clean YAML without external dependencies."""
    pad = "  " * indent
    if isinstance(obj, dict):
        if not obj:
            return f"{pad}{{}}"
        lines: list[str] = []
        for k, v in obj.items():
            if isinstance(v, (dict, list)) and v:
                lines.append(f"{pad}{k}:")
                lines.append(_dict_to_yaml(v, indent + 1))
            elif isinstance(v, list):
                lines.append(f"{pad}{k}: []")
            elif isinstance(v, dict):
                lines.append(f"{pad}{k}: {{}}")
            else:
                lines.append(f"{pad}{k}: {_format_yaml_scalar(v)}")
        return "\n".join(lines)
    if isinstance(obj, list):
        if not obj:
            return f"{pad}[]"
        lines = []
        for item in obj:
            if isinstance(item, (dict, list)):
                lines.append(f"{pad}-")
                lines.append(_dict_to_yaml(item, indent + 1))
            else:
                lines.append(f"{pad}- {_format_yaml_scalar(item)}")
        return "\n".join(lines)
    return f"{pad}{_format_yaml_scalar(obj)}"


def quality_score_dataset(
    dataset_path: str,
    max_rows: int = MAX_PROFILE_ROWS,
    allow_pii: bool = False,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Calculate an overall data quality index (0-100) based on data-row attribute completeness.

    Args:
        dataset_path: Path to dataset file (CSV/TSV).
        max_rows: Maximum data rows to evaluate (1-100,000).
        allow_pii: Explicit override to score datasets classified as CONFIDENTIAL_PII.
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
                "message": "Only CSV/TSV quality scoring supported natively",
            },
        ).to_dict()

    classification = get_dataset_classification(dataset_path, tenant_id=tenant_id)
    if (
        classification is not None
        and classification.get("classification") == "CONFIDENTIAL_PII"
        and not allow_pii
    ):
        record_audit_event(
            event_type="QUALITY_SCORE",
            principal="mcp-user",
            tool_name="quality_score_dataset",
            parameters={"dataset": path.name, "blocked_by": "CONFIDENTIAL_PII"},
            status="DENIED",
            tenant_id=tenant_id,
        )
        return MCPToolResponse(
            success=False,
            error={
                "code": "CLASSIFICATION_GATE_BLOCKED",
                "message": (
                    f"Dataset '{path.name}' is classified CONFIDENTIAL_PII. "
                    "Pass allow_pii=True after GDPR review to evaluate."
                ),
            },
        ).to_dict()

    set_safe_csv_field_limit()
    encoding, delimiter = detect_csv_encoding_and_delimiter(path, ext)

    total_cells = 0
    non_null_cells = 0
    data_rows = 0
    header: list[str] = []

    with open(path, encoding=encoding, errors="replace", newline="") as f:
        reader = csv.reader(f, delimiter=delimiter)
        raw_header = next(reader, None)
        if raw_header is not None:
            header = [col.lstrip("\ufeff") for col in raw_header]

        for row in reader:
            data_rows += 1
            for cell in row:
                total_cells += 1
                if cell.strip() != "":
                    non_null_cells += 1
            if data_rows >= effective_max_rows:
                break

    completeness = round((non_null_cells / total_cells * 100), 2) if total_cells else 0.0
    quality_score = completeness

    if data_rows == 0:
        warnings.append("Dataset contains no data rows; quality score is 0.0.")

    pii_cols = detect_pii_columns(header)
    if pii_cols:
        warnings.append(
            f"Potential PII columns detected ({', '.join(pii_cols)}); consider classifying via gov_classify_dataset."
        )

    data: dict[str, Any] = {
        "dataset": path.name,
        "overall_quality_score": quality_score,
        "completeness_score": completeness,
        "rows_checked": data_rows,
        "total_cells_checked": total_cells,
        "empty_dataset": data_rows == 0,
        "encoding_detected": encoding,
        "delimiter_detected": delimiter,
        "pii_columns_detected": pii_cols,
    }
    if classification is not None:
        data["classification"] = classification["classification"]

    record_audit_event(
        event_type="QUALITY_SCORE",
        principal="mcp-user",
        tool_name="quality_score_dataset",
        parameters={
            "dataset": path.name,
            "rows_checked": data_rows,
            "overall_quality_score": quality_score,
        },
        tenant_id=tenant_id,
    )

    return MCPToolResponse(success=True, warnings=warnings, data=data).to_dict()


def quality_generate_data_contract(
    dataset_name: str,
    schema_columns: dict[str, str],
    classification: str | None = None,
    contains_pii: bool | None = None,
    lawful_basis: str = "legitimate_interest",
    retention_days: int = 365,
    pii_columns: list[str] | None = None,
    owner: str = "Data Platform Team",
) -> dict[str, Any]:
    """Generate a machine-readable Data Contract specification (JSON + YAML) with GDPR metadata.

    Args:
        dataset_name: Name of the dataset under contract.
        schema_columns: Dictionary mapping column names to expected types.
        classification: Data governance tier (PUBLIC, INTERNAL, CONFIDENTIAL_PII).
        contains_pii: Whether the dataset contains personal data.
        lawful_basis: GDPR Art. 6 lawful basis for processing.
        retention_days: Retention horizon in days (GDPR Art. 5(1)(e)).
        pii_columns: Explicit list of PII column names (auto-detected if omitted).
        owner: Responsible data steward or team.
    """
    detected_pii = detect_pii_columns(list(schema_columns.keys()))
    effective_pii_cols = list(pii_columns) if pii_columns is not None else detected_pii
    effective_contains_pii = contains_pii if contains_pii is not None else bool(effective_pii_cols)
    effective_classification = classification or (
        "CONFIDENTIAL_PII" if effective_contains_pii else "INTERNAL"
    )

    contract_core: dict[str, Any] = {
        "dataContractSpecification": "0.9.3",
        "id": f"urn:contract:{dataset_name}",
        "info": {
            "title": f"Data Contract for {dataset_name}",
            "version": "1.0.0",
            "owner": owner,
        },
        "gdpr": {
            "classification": effective_classification,
            "contains_pii": effective_contains_pii,
            "lawful_basis": lawful_basis,
            "retention_days": retention_days,
            "pii_columns": effective_pii_cols,
        },
        "models": {
            dataset_name: {
                "fields": {
                    col: {
                        "type": col_type,
                        "required": True,
                        "pii": col in effective_pii_cols,
                    }
                    for col, col_type in schema_columns.items()
                }
            }
        },
    }

    contract = {
        **contract_core,
        "contract_yaml": _dict_to_yaml(contract_core),
    }

    return MCPToolResponse(success=True, data=contract).to_dict()


__all__ = [
    "quality_generate_data_contract",
    "quality_score_dataset",
]
