"""Workflow Orchestration Tools: DAG creation and durable execution."""

from __future__ import annotations

import secrets
from collections import OrderedDict, deque
from collections.abc import Callable
from typing import Any

from fme_mcp.core.errors import FMEMCPError
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.path_guard import path_guard
from fme_mcp.security.redaction import redaction_engine

MAX_WORKFLOW_STEPS = 50
MAX_STORE_ENTRIES = 500

ALLOWED_WORKFLOW_TOOLS: frozenset[str] = frozenset(
    {
        "fme_discover_workspaces",
        "fme_get_workspace",
        "fme_get_workspace_parameters",
        "fme_run_workspace",
        "fme_compare_workspaces",
        "fme_inspect_canvas",
        "fme_preview_dataset",
        "fme_audit_performance",
        "fme_export_markdown_docs",
        "gis_reproject",
        "gis_buffer",
        "gis_validate_geometry",
        "gis_intersection",
        "gis_difference",
        "gis_simplify",
        "gis_bounding_box",
        "data_read_metadata",
        "data_profile",
        "quality_score_dataset",
        "quality_generate_data_contract",
        "catalog_search_assets",
        "catalog_get_lineage",
        "util_ping",
        "util_validate_coordinates",
    }
)

_PATH_ARG_KEYS = frozenset(
    {
        "workspace_path",
        "workspace_a",
        "workspace_b",
        "dataset_path",
        "output_file",
        "log_file",
        "directory",
        "source_csv",
        "output_geoloc_xlsx",
        "output_non_geoloc_xlsx",
        "output_gpkg",
    }
)

_WORKFLOWS_STORE: OrderedDict[str, dict[str, Any]] = OrderedDict()
_RUNS_STORE: OrderedDict[str, dict[str, Any]] = OrderedDict()


def _store_put(store: OrderedDict[str, dict[str, Any]], key: str, value: dict[str, Any]) -> None:
    """Insert into bounded FIFO OrderedDict."""
    if key in store:
        store.move_to_end(key)
    store[key] = value
    while len(store) > MAX_STORE_ENTRIES:
        store.popitem(last=False)


def _topological_sort_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate step IDs, dependencies, and absence of cycles; return topological order."""
    by_id: dict[str, dict[str, Any]] = {}
    order_ids: list[str] = []
    for idx, step in enumerate(steps):
        sid = str(step.get("step_id") or f"step_{idx + 1}")
        if sid in by_id:
            raise ValueError(f"Duplicate step_id '{sid}' in workflow steps.")
        by_id[sid] = step
        order_ids.append(sid)

    indegree: dict[str, int] = {sid: 0 for sid in order_ids}
    dependents: dict[str, list[str]] = {sid: [] for sid in order_ids}

    for sid in order_ids:
        deps = by_id[sid].get("depends_on") or []
        if not isinstance(deps, list):
            raise ValueError(f"Step '{sid}' depends_on must be a list.")
        for dep in deps:
            dep_id = str(dep)
            if dep_id not in by_id:
                raise ValueError(f"Step '{sid}' references unknown dependency '{dep_id}'.")
            if dep_id == sid:
                raise ValueError(f"Step '{sid}' cannot depend on itself.")
            indegree[sid] += 1
            dependents[dep_id].append(sid)

    queue: deque[str] = deque(sid for sid in order_ids if indegree[sid] == 0)
    sorted_steps: list[dict[str, Any]] = []
    while queue:
        cur = queue.popleft()
        sorted_steps.append(by_id[cur])
        for nxt in dependents[cur]:
            indegree[nxt] -= 1
            if indegree[nxt] == 0:
                queue.append(nxt)

    if len(sorted_steps) != len(order_ids):
        raise ValueError("Workflow DAG contains a dependency cycle.")
    return sorted_steps


def _validate_steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Validate workflow step definitions against allowlist, bounds, and PathGuard."""
    if not isinstance(steps, list) or len(steps) == 0:
        raise ValueError("steps must be a non-empty list of step specifications.")
    if len(steps) > MAX_WORKFLOW_STEPS:
        raise ValueError(f"Workflow exceeds maximum allowed steps ({MAX_WORKFLOW_STEPS}).")

    normalized: list[dict[str, Any]] = []
    for idx, raw_step in enumerate(steps):
        if not isinstance(raw_step, dict):
            raise ValueError(f"Step at index {idx} must be a dictionary.")
        tool = raw_step.get("tool")
        if not isinstance(tool, str) or tool not in ALLOWED_WORKFLOW_TOOLS:
            raise ValueError(
                f"Step {idx} tool '{tool}' is not in the authorised workflow tool allowlist."
            )
        args = raw_step.get("args", {})
        if not isinstance(args, dict):
            raise ValueError(f"Step {idx} 'args' must be a dictionary.")

        for k, v in args.items():
            if k in _PATH_ARG_KEYS and v is not None:
                if not isinstance(v, str):
                    raise ValueError(f"Step {idx} path argument '{k}' must be a string.")
                path_guard.validate_path(v, must_exist=False)

        step_id = str(raw_step.get("step_id") or f"step_{idx + 1}")
        depends_on = raw_step.get("depends_on", [])
        normalized.append(
            {
                "step_id": step_id,
                "tool": tool,
                "args": dict(args),
                "depends_on": list(depends_on) if isinstance(depends_on, list) else depends_on,
            }
        )

    _topological_sort_steps(normalized)
    return normalized


def _resolve_tool_callable(tool_name: str) -> Callable[..., dict[str, Any]] | None:
    """Resolve an allowlisted workflow tool callable lazily."""
    from fme_mcp.tools.catalog import catalog_tools
    from fme_mcp.tools.datasets import dataset_tools
    from fme_mcp.tools.quality import quality_tools
    from fme_mcp.tools.spatial import spatial_tools
    from fme_mcp.tools.utilities import util_tools
    from fme_mcp.tools.workspaces import workspace_tools

    registry: dict[str, Callable[..., dict[str, Any]]] = {
        "fme_discover_workspaces": workspace_tools.fme_discover_workspaces,
        "fme_get_workspace": workspace_tools.fme_get_workspace,
        "fme_get_workspace_parameters": workspace_tools.fme_get_workspace_parameters,
        "fme_run_workspace": workspace_tools.fme_run_workspace,
        "fme_compare_workspaces": workspace_tools.fme_compare_workspaces,
        "fme_inspect_canvas": workspace_tools.fme_inspect_canvas,
        "fme_preview_dataset": workspace_tools.fme_preview_dataset,
        "fme_audit_performance": workspace_tools.fme_audit_performance,
        "fme_export_markdown_docs": workspace_tools.fme_export_markdown_docs,
        "gis_reproject": spatial_tools.gis_reproject,
        "gis_buffer": spatial_tools.gis_buffer,
        "gis_validate_geometry": spatial_tools.gis_validate_geometry,
        "gis_intersection": spatial_tools.gis_intersection,
        "gis_difference": spatial_tools.gis_difference,
        "gis_simplify": spatial_tools.gis_simplify,
        "gis_bounding_box": spatial_tools.gis_bounding_box,
        "data_read_metadata": dataset_tools.data_read_metadata,
        "data_profile": dataset_tools.data_profile,
        "quality_score_dataset": quality_tools.quality_score_dataset,
        "quality_generate_data_contract": quality_tools.quality_generate_data_contract,
        "catalog_search_assets": catalog_tools.catalog_search_assets,
        "catalog_get_lineage": catalog_tools.catalog_get_lineage,
        "util_ping": util_tools.util_ping,
        "util_validate_coordinates": util_tools.util_validate_coordinates,
    }
    return registry.get(tool_name)


def workflow_create(
    name: str,
    steps: list[dict[str, Any]],
    description: str = "",
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Define a multi-step execution workflow DAG chaining FME workspaces and validation checks.

    Args:
        name: Name of the workflow.
        steps: Ordered list of step specifications (e.g. [{'step_id': '1', 'tool': 'fme_run_workspace', 'args': {...}}]).
        description: Workflow purpose.
        tenant_id: Tenant isolation scope identifier.
    """
    try:
        validated_steps = _validate_steps(steps)
    except (ValueError, FMEMCPError) as err:
        return MCPToolResponse(
            success=False,
            error={
                "code": "INVALID_WORKFLOW",
                "message": redaction_engine.redact_text(str(err)),
            },
        ).to_dict()

    wf_id = f"wf-{secrets.token_hex(8)}"
    stored_steps = redaction_engine.redact_data(validated_steps)
    record = {
        "workflow_id": wf_id,
        "tenant_id": tenant_id,
        "name": redaction_engine.redact_text(name),
        "description": redaction_engine.redact_text(description),
        "steps": stored_steps,
        "_exec_steps": validated_steps,
    }
    _store_put(_WORKFLOWS_STORE, wf_id, record)

    audit_logger.record_event(
        "mcp-user",
        "workflow_create",
        parameters={
            "workflow_id": wf_id,
            "step_count": len(validated_steps),
        },
        tenant_id=tenant_id,
        event_type="WORKFLOW_CREATE",
    )

    public_record = {k: v for k, v in record.items() if not k.startswith("_")}
    return MCPToolResponse(success=True, data=public_record).to_dict()


def workflow_get(workflow_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve details and step graph of a defined workflow.

    Args:
        workflow_id: Workflow identifier.
        tenant_id: Tenant isolation scope identifier.
    """
    wf = _WORKFLOWS_STORE.get(workflow_id)
    if not wf or wf.get("tenant_id") != tenant_id:
        return MCPToolResponse(
            success=False,
            error={"code": "WORKFLOW_NOT_FOUND", "message": f"Workflow {workflow_id} not found"},
        ).to_dict()

    audit_logger.record_event(
        "mcp-user",
        "workflow_get",
        parameters={"workflow_id": workflow_id},
        tenant_id=tenant_id,
        event_type="WORKFLOW_GET",
    )
    public_record = {k: v for k, v in wf.items() if not k.startswith("_")}
    return MCPToolResponse(success=True, data=redaction_engine.redact_data(public_record)).to_dict()


def workflow_run(
    workflow_id: str,
    tenant_id: str = "default",
    dry_run: bool = True,
) -> dict[str, Any]:
    """Validate or execute an orchestrated workflow DAG.

    Args:
        workflow_id: Workflow identifier.
        tenant_id: Tenant isolation scope identifier.
        dry_run: If True (default), validates DAG topology without executing side-effecting steps.
    """
    wf = _WORKFLOWS_STORE.get(workflow_id)
    if not wf or wf.get("tenant_id") != tenant_id:
        return MCPToolResponse(
            success=False,
            error={"code": "WORKFLOW_NOT_FOUND", "message": f"Workflow {workflow_id} not found"},
        ).to_dict()

    exec_steps = wf.get("_exec_steps") or wf.get("steps", [])
    try:
        ordered_steps = _topological_sort_steps(exec_steps)
    except ValueError as err:
        return MCPToolResponse(
            success=False,
            error={"code": "INVALID_WORKFLOW_DAG", "message": str(err)},
        ).to_dict()

    run_id = f"run-{secrets.token_hex(8)}"
    ordered_ids = [s["step_id"] for s in ordered_steps]

    if dry_run:
        run_record = {
            "run_id": run_id,
            "workflow_id": workflow_id,
            "tenant_id": tenant_id,
            "dry_run": True,
            "status": "DRY_RUN_VALIDATED",
            "execution_order": ordered_ids,
            "completed_steps": 0,
            "total_steps": len(ordered_steps),
        }
        _store_put(_RUNS_STORE, run_id, run_record)
        audit_logger.record_event(
            "mcp-user",
            "workflow_run",
            parameters={"workflow_id": workflow_id, "run_id": run_id, "dry_run": True},
            tenant_id=tenant_id,
            event_type="WORKFLOW_RUN",
        )
        return MCPToolResponse(success=True, data=run_record).to_dict()

    step_results: list[dict[str, Any]] = []
    for step in ordered_steps:
        tool_name = step["tool"]
        if tool_name not in ALLOWED_WORKFLOW_TOOLS:
            fail_record = {
                "run_id": run_id,
                "workflow_id": workflow_id,
                "tenant_id": tenant_id,
                "dry_run": False,
                "status": "FAILED",
                "failed_step": step["step_id"],
                "completed_steps": len(step_results),
                "total_steps": len(ordered_steps),
            }
            _store_put(_RUNS_STORE, run_id, fail_record)
            return MCPToolResponse(
                success=False,
                error={"code": "RUN_FAILED", "message": f"Tool '{tool_name}' is not allowed."},
                data=fail_record,
            ).to_dict()

        fn = _resolve_tool_callable(tool_name)
        if fn is None:
            fail_record = {
                "run_id": run_id,
                "workflow_id": workflow_id,
                "tenant_id": tenant_id,
                "dry_run": False,
                "status": "FAILED",
                "failed_step": step["step_id"],
                "completed_steps": len(step_results),
                "total_steps": len(ordered_steps),
            }
            _store_put(_RUNS_STORE, run_id, fail_record)
            return MCPToolResponse(
                success=False,
                error={
                    "code": "RUN_FAILED",
                    "message": f"Tool '{tool_name}' could not be resolved.",
                },
                data=fail_record,
            ).to_dict()

        try:
            res = fn(**step.get("args", {}))
        except Exception as err:
            fail_record = {
                "run_id": run_id,
                "workflow_id": workflow_id,
                "tenant_id": tenant_id,
                "dry_run": False,
                "status": "FAILED",
                "failed_step": step["step_id"],
                "completed_steps": len(step_results),
                "total_steps": len(ordered_steps),
            }
            _store_put(_RUNS_STORE, run_id, fail_record)
            return MCPToolResponse(
                success=False,
                error={
                    "code": "RUN_FAILED",
                    "message": redaction_engine.redact_text(
                        f"Step '{step['step_id']}' ({tool_name}) failed: {err}"
                    ),
                },
                data=fail_record,
            ).to_dict()

        if not res.get("success", False):
            fail_record = {
                "run_id": run_id,
                "workflow_id": workflow_id,
                "tenant_id": tenant_id,
                "dry_run": False,
                "status": "FAILED",
                "failed_step": step["step_id"],
                "completed_steps": len(step_results),
                "total_steps": len(ordered_steps),
                "step_error": redaction_engine.redact_data(res.get("error")),
            }
            _store_put(_RUNS_STORE, run_id, fail_record)
            return MCPToolResponse(
                success=False,
                error={
                    "code": "RUN_FAILED",
                    "message": f"Step '{step['step_id']}' ({tool_name}) returned failure.",
                },
                data=fail_record,
            ).to_dict()

        step_results.append(
            {
                "step_id": step["step_id"],
                "tool": tool_name,
                "success": True,
            }
        )

    run_record = {
        "run_id": run_id,
        "workflow_id": workflow_id,
        "tenant_id": tenant_id,
        "dry_run": False,
        "status": "COMPLETED",
        "execution_order": ordered_ids,
        "completed_steps": len(step_results),
        "total_steps": len(ordered_steps),
        "steps": step_results,
    }
    _store_put(_RUNS_STORE, run_id, run_record)
    audit_logger.record_event(
        "mcp-user",
        "workflow_run",
        parameters={
            "workflow_id": workflow_id,
            "run_id": run_id,
            "dry_run": False,
            "completed_steps": len(step_results),
        },
        tenant_id=tenant_id,
        event_type="WORKFLOW_RUN",
    )
    return MCPToolResponse(success=True, data=redaction_engine.redact_data(run_record)).to_dict()
