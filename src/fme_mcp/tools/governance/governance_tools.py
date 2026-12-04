"""Governance Tools: Compliance, redaction, data classification, erasure, and audit log inspection."""

from __future__ import annotations

import datetime
import inspect
import threading
from pathlib import Path
from typing import Any

from fme_mcp.core.config import settings
from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.audit_log import audit_logger
from fme_mcp.security.redaction import redaction_engine

_CLASSIFICATION_LOCK = threading.Lock()
_CLASSIFICATION_STORE: dict[tuple[str, str], dict[str, Any]] = {}


def _canonicalize_dataset_keys(dataset_id: str) -> list[str]:
    """Return normalized lookup keys for a dataset identifier or filesystem path."""
    raw = dataset_id.strip()
    if not raw:
        return []
    keys = [raw.lower()]
    if "/" in raw or "\\" in raw or Path(raw).suffix:
        try:
            resolved = str(Path(raw).resolve()).lower()
            if resolved not in keys:
                keys.append(resolved)
        except Exception:
            pass
        name_key = Path(raw).name.lower()
        if name_key and name_key not in keys:
            keys.append(name_key)
    return keys


def record_audit_event(
    event_type: str,
    principal: str,
    tool_name: str,
    parameters: dict[str, Any] | None = None,
    status: str = "SUCCESS",
    tenant_id: str = "default",
) -> dict[str, Any] | None:
    """Safely record an audit event across both legacy and updated AuditLogger signatures."""
    redacted_params = redaction_engine.redact_data(parameters or {})
    try:
        sig = inspect.signature(audit_logger.record_event)
        params = sig.parameters
        kwargs: dict[str, Any] = {
            "principal": principal,
            "tool_name": tool_name,
            "parameters": redacted_params
            if isinstance(redacted_params, dict)
            else {"value": redacted_params},
            "status": status,
        }
        if "event_type" in params:
            kwargs["event_type"] = event_type
        if "tenant_id" in params:
            kwargs["tenant_id"] = tenant_id
        return audit_logger.record_event(**kwargs)
    except Exception:
        return None


def get_dataset_classification(
    dataset_id: str, tenant_id: str = "default"
) -> dict[str, Any] | None:
    """Retrieve stored governance classification metadata for a dataset, if any."""
    keys = _canonicalize_dataset_keys(dataset_id)
    if not keys:
        return None
    with _CLASSIFICATION_LOCK:
        for key in keys:
            entry = _CLASSIFICATION_STORE.get((tenant_id, key))
            if entry is not None:
                return dict(entry)
    return None


def gov_get_tenant_config(tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve security configuration, active guards, and quotas for the current tenant."""
    auth_mode = str(getattr(settings, "auth_mode", "none"))
    auth_active = auth_mode != "none"
    default_role = str(getattr(settings, "default_role", "platform_admin"))
    fme_flow_enabled = bool(getattr(settings, "fme_flow_enabled", False))
    telemetry_enabled = bool(getattr(settings, "telemetry_enabled", False))
    allow_python_execution = bool(getattr(settings, "allow_python_execution", False))
    timeout_seconds = int(getattr(settings, "fme_timeout_seconds", 600))

    guards_active = [
        "PathGuard",
        "CommandGuard",
        "SSRFGuard",
        "RedactionEngine",
    ]
    if auth_active:
        guards_active.append("RBACEngine")

    return MCPToolResponse(
        success=True,
        data={
            "tenant_id": tenant_id,
            "auth_mode": auth_mode,
            "auth_active": auth_active,
            "rbac_active": auth_active,
            "default_role": default_role,
            "guards_active": guards_active,
            "redaction_enabled": True,
            "fme_flow_enabled": fme_flow_enabled,
            "telemetry_enabled": telemetry_enabled,
            "allow_python_execution": allow_python_execution,
            "max_file_size_mb": 500,
            "default_timeout_seconds": timeout_seconds,
        },
    ).to_dict()


def gov_redact_pii(text: str) -> dict[str, Any]:
    """Scan and scrub sensitive personal data (emails, credit cards) and authentication secrets.

    Args:
        text: Arbitrary text string to clean.
    """
    clean_text = redaction_engine.redact_text(text)
    return MCPToolResponse(
        success=True,
        data={"original_length": len(text), "redacted_text": clean_text},
    ).to_dict()


def gov_classify_dataset(
    dataset_name: str,
    contains_pii: bool = False,
    is_internal_only: bool = True,
    tenant_id: str = "default",
) -> dict[str, Any]:
    """Assign and persist data governance classification tags (PUBLIC, INTERNAL, CONFIDENTIAL_PII).

    Args:
        dataset_name: Name or URI of the data asset.
        contains_pii: Whether the dataset stores identifiable individual records.
        is_internal_only: Whether the dataset is restricted from external disclosure.
        tenant_id: Tenant isolation namespace.
    """
    if contains_pii:
        classification = "CONFIDENTIAL_PII"
    elif is_internal_only:
        classification = "INTERNAL"
    else:
        classification = "PUBLIC"

    record = {
        "tenant_id": tenant_id,
        "dataset": dataset_name,
        "classification": classification,
        "gdpr_scope": contains_pii,
        "updated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    keys = _canonicalize_dataset_keys(dataset_name)
    with _CLASSIFICATION_LOCK:
        for key in keys:
            _CLASSIFICATION_STORE[(tenant_id, key)] = dict(record)

    record_audit_event(
        event_type="CLASSIFY_DATASET",
        principal="mcp-user",
        tool_name="gov_classify_dataset",
        parameters={"dataset_name": dataset_name, "classification": classification},
        tenant_id=tenant_id,
    )

    return MCPToolResponse(success=True, data=record).to_dict()


def gov_erase_data(subject_or_asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Erase catalog metadata, classification tags, and audit entries for GDPR Art. 17 compliance.

    Args:
        subject_or_asset_id: Principal identifier, asset ID, or dataset identifier to erase.
        tenant_id: Tenant isolation namespace.
    """
    from fme_mcp.tools.catalog.catalog_tools import catalog_delete_asset

    catalog_res = catalog_delete_asset(subject_or_asset_id, tenant_id=tenant_id)
    catalog_deleted = bool(catalog_res.get("data", {}).get("deleted", False))

    keys = set(_canonicalize_dataset_keys(subject_or_asset_id))
    classifications_removed = 0
    with _CLASSIFICATION_LOCK:
        to_delete = [
            k
            for k in _CLASSIFICATION_STORE
            if k[0] == tenant_id and (k[1] in keys or k[1] == subject_or_asset_id.lower())
        ]
        for k in to_delete:
            del _CLASSIFICATION_STORE[k]
            classifications_removed += 1

    audit_erased = 0
    warnings: list[str] = []
    erase_fn = getattr(audit_logger, "erase_principal", None)
    if callable(erase_fn):
        try:
            audit_erased = int(erase_fn(subject_or_asset_id))
        except Exception as err:
            warnings.append(f"Audit log erasure failed: {err}")
    else:
        warnings.append("audit_logger does not support principal erasure in this runtime.")

    record_audit_event(
        event_type="GDPR_ERASURE",
        principal="governance-system",
        tool_name="gov_erase_data",
        parameters={
            "target_erased": True,
            "catalog_deleted": catalog_deleted,
            "classifications_removed": classifications_removed,
            "audit_entries_erased": audit_erased,
        },
        tenant_id=tenant_id,
    )

    return MCPToolResponse(
        success=True,
        warnings=warnings,
        data={
            "tenant_id": tenant_id,
            "subject_or_asset_id": subject_or_asset_id,
            "catalog_deleted": catalog_deleted,
            "classifications_removed": classifications_removed,
            "audit_entries_erased": audit_erased,
        },
    ).to_dict()


def gov_export_audit_log(
    limit: int = 100,
    tenant_id: str = "default",
    verify_chain: bool = True,
) -> dict[str, Any]:
    """Export redacted audit log entries and verify hash-chain integrity (GDPR Art. 15).

    Args:
        limit: Maximum number of audit entries to return (1-1000).
        tenant_id: Tenant isolation namespace.
        verify_chain: Whether to verify cryptographic hash-chain integrity.
    """
    bounded_limit = max(1, min(int(limit), 1000))
    warnings: list[str] = []

    events: list[dict[str, Any]] = []
    get_events_fn = getattr(audit_logger, "get_events", None)
    if callable(get_events_fn):
        try:
            sig = inspect.signature(get_events_fn)
            if "tenant_id" in sig.parameters:
                raw_events = get_events_fn(limit=bounded_limit, tenant_id=tenant_id)
            else:
                raw_events = get_events_fn(limit=bounded_limit)
            if isinstance(raw_events, list):
                events = [
                    e
                    for e in raw_events
                    if isinstance(e, dict) and (e.get("tenant_id") in (None, tenant_id))
                ]
        except Exception as err:
            warnings.append(f"Failed to retrieve audit events: {err}")
    else:
        warnings.append("audit_logger does not expose get_events() in this runtime.")

    chain_valid: bool | None = None
    if verify_chain:
        verify_fn = getattr(audit_logger, "verify_chain", None)
        if callable(verify_fn):
            try:
                chain_valid = bool(verify_fn())
            except Exception as err:
                warnings.append(f"Audit chain verification failed: {err}")
        else:
            warnings.append("audit_logger does not expose verify_chain() in this runtime.")

    redacted_events = redaction_engine.redact_data(events)

    return MCPToolResponse(
        success=True,
        warnings=warnings,
        data={
            "tenant_id": tenant_id,
            "count": len(events),
            "limit": bounded_limit,
            "chain_valid": chain_valid,
            "events": redacted_events,
        },
    ).to_dict()


__all__ = [
    "get_dataset_classification",
    "gov_classify_dataset",
    "gov_erase_data",
    "gov_export_audit_log",
    "gov_get_tenant_config",
    "gov_redact_pii",
    "record_audit_event",
]
