"""Catalogue Tools: Tenant-isolated data asset registration, search, erasure, and lineage tracking."""

from __future__ import annotations

import datetime
import threading
from typing import Any

from fme_mcp.core.schema import MCPToolResponse
from fme_mcp.security.redaction import redaction_engine
from fme_mcp.tools.governance.governance_tools import record_audit_event

_CATALOGUE_LOCK = threading.Lock()
# Tenant-scoped in-memory catalogue storage: {tenant_id: {asset_id: record}}
_CATALOGUE_STORE: dict[str, dict[str, dict[str, Any]]] = {}


def catalog_register_asset(
    asset_id: str,
    asset_name: str,
    asset_type: str,
    description: str = "",
    owner: str = "GIS Team",
    tenant_id: str = "default",
    lawful_basis: str = "legitimate_interest",
    purpose: str = "",
    retention_days: int | None = None,
    contains_pii: bool = False,
    classification: str | None = None,
    parent_ids: list[str] | None = None,
) -> dict[str, Any]:
    """Register a spatial dataset, database table, or FME workspace into the tenant catalogue.

    Includes GDPR Art. 30 Record of Processing Activities (RoPA) metadata and lineage edges.
    """
    clean_description = redaction_engine.redact_text(description)
    clean_owner = redaction_engine.redact_text(owner)
    clean_purpose = redaction_engine.redact_text(purpose)
    resolved_classification = classification or ("CONFIDENTIAL_PII" if contains_pii else "INTERNAL")
    upstream_ids = [pid.strip() for pid in (parent_ids or []) if pid and pid.strip()]

    record: dict[str, Any] = {
        "tenant_id": tenant_id,
        "asset_id": asset_id,
        "name": asset_name,
        "type": asset_type,
        "description": clean_description,
        "owner": clean_owner,
        "classification": resolved_classification,
        "contains_pii": contains_pii,
        "ropa": {
            "lawful_basis": lawful_basis,
            "purpose": clean_purpose,
            "retention_days": retention_days,
        },
        "upstream": list(dict.fromkeys(upstream_ids)),
        "downstream": [],
        "registered_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
    }

    with _CATALOGUE_LOCK:
        tenant_bucket = _CATALOGUE_STORE.setdefault(tenant_id, {})
        existing = tenant_bucket.get(asset_id)
        if existing and isinstance(existing.get("downstream"), list):
            record["downstream"] = list(existing["downstream"])

        tenant_bucket[asset_id] = record

        # Maintain bidirectional lineage edges within the same tenant
        for parent_id in record["upstream"]:
            parent = tenant_bucket.get(parent_id)
            if parent is not None:
                downstream_list = parent.setdefault("downstream", [])
                if asset_id not in downstream_list:
                    downstream_list.append(asset_id)

        # Also preserve downstream references if any child already listed this asset as upstream
        for other_id, other_rec in tenant_bucket.items():
            if other_id != asset_id and asset_id in other_rec.get("upstream", []):
                if other_id not in record["downstream"]:
                    record["downstream"].append(other_id)

    record_audit_event(
        event_type="CATALOG_REGISTER",
        principal="mcp-user",
        tool_name="catalog_register_asset",
        parameters={"asset_id": asset_id, "asset_type": asset_type, "contains_pii": contains_pii},
        tenant_id=tenant_id,
    )

    return MCPToolResponse(
        success=True,
        data={"registered": True, "asset": dict(record)},
    ).to_dict()


def catalog_search_assets(query: str, tenant_id: str = "default") -> dict[str, Any]:
    """Search registered assets in a tenant by keyword matching in id, name, type, or description."""
    q_l = query.strip().lower()
    with _CATALOGUE_LOCK:
        tenant_bucket = _CATALOGUE_STORE.get(tenant_id, {})
        matches = [
            dict(item)
            for item in tenant_bucket.values()
            if (
                not q_l
                or q_l in item["asset_id"].lower()
                or q_l in item["name"].lower()
                or q_l in item.get("type", "").lower()
                or q_l in item.get("description", "").lower()
            )
        ]

    return MCPToolResponse(
        success=True,
        data={"tenant_id": tenant_id, "count": len(matches), "assets": matches},
    ).to_dict()


def catalog_delete_asset(asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Delete a registered asset from the tenant catalogue (GDPR Art. 17 erasure)."""
    deleted = False
    with _CATALOGUE_LOCK:
        tenant_bucket = _CATALOGUE_STORE.get(tenant_id, {})
        if asset_id in tenant_bucket:
            del tenant_bucket[asset_id]
            deleted = True
        for rec in tenant_bucket.values():
            if asset_id in rec.get("upstream", []):
                rec["upstream"] = [u for u in rec["upstream"] if u != asset_id]
            if asset_id in rec.get("downstream", []):
                rec["downstream"] = [d for d in rec["downstream"] if d != asset_id]

    record_audit_event(
        event_type="CATALOG_DELETE",
        principal="mcp-user",
        tool_name="catalog_delete_asset",
        parameters={"asset_id": asset_id, "deleted": deleted},
        tenant_id=tenant_id,
    )

    return MCPToolResponse(
        success=True,
        data={"tenant_id": tenant_id, "asset_id": asset_id, "deleted": deleted},
    ).to_dict()


def catalog_get_lineage(asset_id: str, tenant_id: str = "default") -> dict[str, Any]:
    """Retrieve real registered upstream and downstream dependency edges for an asset."""
    with _CATALOGUE_LOCK:
        tenant_bucket = _CATALOGUE_STORE.get(tenant_id, {})
        record = tenant_bucket.get(asset_id)

        if record is None:
            return MCPToolResponse(
                success=True,
                warnings=[f"Asset '{asset_id}' is not registered in tenant '{tenant_id}'."],
                data={
                    "tenant_id": tenant_id,
                    "asset_id": asset_id,
                    "upstream": [],
                    "downstream": [],
                    "lineage_available": False,
                    "status": "lineage_unavailable",
                    "note": "Asset not found in catalogue; register asset with parent_ids to track lineage.",
                },
            ).to_dict()

        upstream = list(record.get("upstream", []))
        downstream = list(record.get("downstream", []))

    has_lineage = bool(upstream or downstream)
    return MCPToolResponse(
        success=True,
        data={
            "tenant_id": tenant_id,
            "asset_id": asset_id,
            "upstream": upstream,
            "downstream": downstream,
            "lineage_available": has_lineage,
            "status": "available" if has_lineage else "lineage_unavailable",
            "note": (
                "Lineage graph derived from registered catalogue relationships."
                if has_lineage
                else "No upstream or downstream lineage edges registered for this asset."
            ),
        },
    ).to_dict()


__all__ = [
    "catalog_delete_asset",
    "catalog_get_lineage",
    "catalog_register_asset",
    "catalog_search_assets",
]
