"""AI Tools: Intelligent diagnostics, transformer suggestions, and workspace planning."""

from __future__ import annotations

import re
from typing import Any

from fme_mcp.core.errors import FMEMCPError
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.fme.fme_form_client import fme_form_client
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.path_guard import path_guard
from fme_mcp.security.redaction import redaction_engine

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _sanitize_prompt_text(value: str, max_len: int = 120) -> str:
    """Strip control characters, redact secrets/PII, and truncate to mitigate prompt injection."""
    cleaned = _CONTROL_CHARS_RE.sub(" ", str(value))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    redacted = redaction_engine.redact_text(cleaned)
    if len(redacted) > max_len:
        return redacted[: max_len - 3] + "..."
    return redacted


def ai_explain_workspace(workspace_path: str) -> dict[str, Any]:
    """Generate an architectural summary of what an FME workspace does based on its readers, writers, and transformers.

    Args:
        workspace_path: Path to the .fmw workspace file.
    """
    try:
        validated_path = path_guard.validate_path(workspace_path, must_exist=True)
        inspection = fme_form_client.inspect_workspace(str(validated_path))
    except FMEMCPError as err:
        return MCPToolResponse(
            success=False,
            error=redaction_engine.redact_data(err.to_dict()),
        ).to_dict()
    except Exception as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INSPECT_ERROR", "message": redaction_engine.redact_text(str(err))},
        ).to_dict()

    safe_file_name = _sanitize_prompt_text(inspection.get("file_name", validated_path.name), 120)
    transformers = [
        _sanitize_prompt_text(t.get("name", ""), 80)
        for t in inspection.get("transformers", [])
        if t.get("name")
    ]
    readers = [_sanitize_prompt_text(r, 64) for r in inspection.get("readers", [])]
    writers = [_sanitize_prompt_text(w, 64) for w in inspection.get("writers", [])]

    summary = (
        f"Workspace '{safe_file_name}' reads data from {readers or ['unspecified']} sources, "
        f"processes features through {len(transformers)} unique transformer types ({', '.join(transformers[:8])}...), "
        f"and outputs results to {writers or ['unspecified']} formats."
    )

    redacted_path = redaction_engine.redact_text(str(validated_path))
    audit_logger.record_event(
        "mcp-user",
        "ai_explain_workspace",
        parameters={"path": redacted_path},
        event_type="AI_EXPLAIN_WORKSPACE",
    )

    return MCPToolResponse(
        success=True,
        data=redaction_engine.redact_data(
            {
                "workspace_path": redacted_path,
                "executive_summary": summary,
                "reader_formats": readers,
                "writer_formats": writers,
                "transformer_pipeline": transformers,
            }
        ),
    ).to_dict()


def ai_suggest_transformations(
    source_format: str, destination_format: str, objective: str
) -> dict[str, Any]:
    """Recommend optimal FME transformers and geometric operations for a data pipeline objective.

    Args:
        source_format: Origin format (e.g. 'CSV', 'SHP', 'DWG').
        destination_format: Target format (e.g. 'GeoJSON', 'PostGIS', 'GPKG').
        objective: Natural language task description (e.g. 'Geocode addresses, calculate 500m buffers, and filter active zones').
    """
    safe_source = _sanitize_prompt_text(source_format, 64)
    safe_dest = _sanitize_prompt_text(destination_format, 64)
    safe_objective = _sanitize_prompt_text(objective, 2000)

    suggestions = []
    obj_l = safe_objective.lower()

    if "buffer" in obj_l:
        suggestions.append(
            {
                "transformer": "Bufferer",
                "role": "Calculates geometric buffer zones around points/lines/polygons.",
            }
        )
    if "reproject" in obj_l or "coordinate" in obj_l:
        suggestions.append(
            {
                "transformer": "CsmapReprojector",
                "role": "Reprojects coordinates between national and global CRS.",
            }
        )
    if "filter" in obj_l or "test" in obj_l:
        suggestions.append(
            {
                "transformer": "Tester",
                "role": "Filters features based on attribute values and relational comparisons.",
            }
        )
    if "join" in obj_l or "merge" in obj_l:
        suggestions.append(
            {
                "transformer": "FeatureJoiner",
                "role": "Performs relational joins on shared attribute keys.",
            }
        )
    if "spatial" in obj_l or "intersect" in obj_l:
        suggestions.append(
            {
                "transformer": "SpatialFilter",
                "role": "Performs geometric spatial queries (within, intersects, contains).",
            }
        )

    if not suggestions:
        suggestions.append(
            {
                "transformer": "AttributeManager",
                "role": "Manages, renames, creates, and strips dataset attributes.",
            }
        )

    audit_logger.record_event(
        "mcp-user",
        "ai_suggest_transformations",
        parameters={"source_format": safe_source, "destination_format": safe_dest},
        event_type="AI_SUGGEST_TRANSFORMATIONS",
    )

    return MCPToolResponse(
        success=True,
        data=redaction_engine.redact_data(
            {
                "source_format": safe_source,
                "destination_format": safe_dest,
                "recommended_transformers": suggestions,
            }
        ),
    ).to_dict()
