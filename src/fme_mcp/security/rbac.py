"""Role-Based Access Control (RBAC) engine."""

from __future__ import annotations

from enum import Enum

from fme_mcp.core.errors import SecurityError


class Role(str, Enum):
    """Authorisation roles for fme-mcp."""

    PLATFORM_ADMIN = "platform_admin"
    TENANT_ADMIN = "tenant_admin"
    WORKSPACE_OPERATOR = "workspace_operator"
    SPATIAL_ANALYST = "spatial_analyst"
    DATA_ANALYST = "data_analyst"
    AUDITOR = "auditor"
    READ_ONLY = "read_only"


_ROLE_NAME_MAP: dict[str, Role] = {role.value: role for role in Role}

# Map roles to permitted tool prefixes (ending with "_") or exact tool names
ROLE_PERMISSIONS: dict[Role, set[str]] = {
    Role.PLATFORM_ADMIN: {"*"},
    Role.TENANT_ADMIN: {
        "fme_",
        "data_",
        "gis_",
        "raster_",
        "cad_",
        "quality_",
        "catalog_",
        "workflow_",
        "mcp_",
        "ai_",
        "gov_",
        "util_",
    },
    Role.WORKSPACE_OPERATOR: {
        "fme_run_",
        "fme_get_",
        "fme_list_",
        "fme_search_",
        "fme_stream_",
        "fme_discover_",
        "fme_inspect_",
        "fme_preview_",
        "fme_audit_",
        "fme_compare_",
        "fme_flow_",
        "data_",
        "gis_",
        "util_",
    },
    Role.SPATIAL_ANALYST: {
        "gis_",
        "raster_",
        "cad_",
        "data_read_",
        "data_profile_",
        "fme_get_",
        "fme_list_",
        "fme_preview_",
        "util_",
    },
    Role.DATA_ANALYST: {
        "data_",
        "quality_",
        "gis_",
        "catalog_search_",
        "catalog_get_",
        "fme_get_",
        "fme_preview_",
        "fme_discover_",
        "util_",
    },
    Role.AUDITOR: {
        "fme_get_job_status",
        "fme_get_job_log",
        "fme_flow_get_job_status",
        "fme_flow_get_job_log",
        "fme_get_workspace",
        "fme_get_workspace_parameters",
        "fme_diagnose",
        "fme_info",
        "gov_get_tenant_config",
        "gov_export_audit_log",
        "util_ping",
        "util_version",
    },
    Role.READ_ONLY: {
        "fme_get_",
        "fme_list_",
        "fme_flow_get_",
        "fme_flow_list_",
        "data_read_",
        "catalog_get_",
        "catalog_search_",
        "util_",
    },
}


class RBACEngine:
    """Evaluates whether a principal possesses authorisation for a tool."""

    @classmethod
    def resolve_roles(cls, role_name: str | None) -> set[Role]:
        """Resolve a role name string into a Role set, failing closed to READ_ONLY."""
        if not role_name or not isinstance(role_name, str):
            return {Role.READ_ONLY}
        role = _ROLE_NAME_MAP.get(role_name.strip().lower())
        if role is None:
            return {Role.READ_ONLY}
        return {role}

    @classmethod
    def check_permission(cls, user_roles: set[Role], tool_name: str) -> bool:
        """Verify if any of the user roles permit executing the tool."""
        if not user_roles or not tool_name:
            return False

        for role in user_roles:
            allowed_entries = ROLE_PERMISSIONS.get(role, set())
            if "*" in allowed_entries:
                return True
            for entry in allowed_entries:
                if entry.endswith("_"):
                    if tool_name.startswith(entry):
                        return True
                elif tool_name == entry:
                    return True

        return False

    @classmethod
    def enforce_permission(cls, user_roles: set[Role], tool_name: str) -> None:
        """Enforce permission or raise SecurityError."""
        if not cls.check_permission(user_roles, tool_name):
            raise SecurityError(
                f"Authorisation failed: roles {[r.value for r in user_roles]} are not permitted to execute tool '{tool_name}'.",
                code="FORBIDDEN",
            )
