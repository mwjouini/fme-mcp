"""Comprehensive regression tests for Security, Compatibility, and GDPR fixes."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from fme_mcp.core.config import Settings, settings
from fme_mcp.core.errors import CommandInjectionError, PathTraversalError, SecurityError, SSRFError
from fme_mcp.fme.compatibility_layer import FMECompatibilityLayer
from fme_mcp.fme.fme_bridge import FMEBridgeServer
from fme_mcp.fme.fme_flow_client import FMEFlowClient
from fme_mcp.fme.parameter_mapper import map_fme_param_to_json_schema
from fme_mcp.security.audit_log import AuditLogger
from fme_mcp.security.command_guard import CommandGuard
from fme_mcp.security.path_guard import PathGuard
from fme_mcp.security.rbac import RBACEngine, Role
from fme_mcp.security.redaction import RedactionEngine
from fme_mcp.security.ssrf_guard import SSRFGuard, ssrf_guard
from fme_mcp.server.mcp_server import create_http_app, mcp_server
from fme_mcp.tools.catalog.catalog_tools import (
    catalog_delete_asset,
    catalog_register_asset,
    catalog_search_assets,
)
from fme_mcp.tools.datasets.dataset_tools import data_profile, data_read_metadata
from fme_mcp.tools.governance.governance_tools import (
    gov_classify_dataset,
    gov_erase_data,
    gov_export_audit_log,
    gov_get_tenant_config,
)
from fme_mcp.tools.mcp_federation.federation_tools import mcp_list_servers, mcp_register_server
from fme_mcp.tools.orchestration.workflow_tools import workflow_create, workflow_run
from fme_mcp.tools.spatial.spatial_tools import gis_buffer, gis_reproject, gis_validate_geometry
from fme_mcp.tools.utilities.util_tools import fme_execute_python, util_validate_coordinates
from fme_mcp.tools.workspaces.workspace_tools import fme_preview_dataset

# ==============================================================================
# SECURITY REGRESSION TESTS
# ==============================================================================


def test_config_semicolon_allowed_dirs_does_not_crash(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FME_MCP_ALLOWED_DIRS", r"C:\Workspaces;D:\GIS_Data")
    cfg = Settings()
    assert cfg.allowed_dirs == [r"C:\Workspaces", r"D:\GIS_Data"]


def test_path_guard_empty_list_and_windows_device_blocks(tmp_path: Path) -> None:
    deny_all = PathGuard(allowed_dirs=[])
    with pytest.raises(PathTraversalError):
        deny_all.validate_path(str(tmp_path / "any.fmw"))

    guard = PathGuard(allowed_dirs=[str(tmp_path)])
    with pytest.raises(PathTraversalError):
        guard.validate_path(str(tmp_path / "NUL"))
    with pytest.raises(PathTraversalError):
        guard.validate_path(str(tmp_path / "file.txt:hidden"))
    with pytest.raises(PathTraversalError):
        guard.validate_path(str(tmp_path / "bad.txt."))


def test_command_guard_blocks_python_c_and_fme_directives() -> None:
    guard = CommandGuard()
    with pytest.raises(CommandInjectionError):
        guard.validate_command(["python", "-c", "print(1)"])
    with pytest.raises(CommandInjectionError):
        guard.validate_command(["fme.exe", "job.fmw", "--PARAMETER_FILE", "evil.txt"])
    with pytest.raises(CommandInjectionError):
        guard.validate_fme_parameter_key("COMMAND_FILE")
    assert guard.validate_fme_parameter_key("BUFFER_DIST") == "BUFFER_DIST"

    monkey_env = guard.sanitized_env()
    assert "FME_MCP_API_KEY" not in monkey_env
    assert "PYTHONPATH" not in monkey_env


def test_ssrf_guard_blocks_cgnat_mapped_v6_and_enforces_allowlist() -> None:
    guard = SSRFGuard(allowed_domains=["safe.com"])
    with pytest.raises(SSRFError):
        guard.validate_url("https://evil.example.org/api")
    with pytest.raises(SSRFError):
        guard.validate_url("http://100.64.0.1/status", allow_private=False)
    with pytest.raises(SSRFError):
        guard.validate_url("http://[::ffff:127.0.0.1]/admin", allow_private=False)
    with pytest.raises(SSRFError):
        guard.validate_url("http://user:pass@safe.com/api")

    # Allow private explicitly for on-prem FME Flow when domain matches
    priv_guard = SSRFGuard(allowed_domains=["*"])
    assert priv_guard.validate_url("https://192.168.1.50/fmerest/v3", allow_private=True)


def test_rbac_strict_prefix_and_server_enforcement(monkeypatch: pytest.MonkeyPatch) -> None:
    assert RBACEngine.check_permission({Role.DATA_ANALYST}, "catalog_search_assets") is True
    assert RBACEngine.check_permission({Role.DATA_ANALYST}, "catalog_register_asset") is False
    assert RBACEngine.check_permission({Role.AUDITOR}, "gov_export_audit_log") is True
    assert RBACEngine.check_permission({Role.AUDITOR}, "fme_execute_python") is False
    assert RBACEngine.resolve_roles("unknown_role") == {Role.READ_ONLY}

    monkeypatch.setattr(settings, "default_role", "read_only")
    res = util_validate_coordinates(48.85, float("nan"))
    assert res["success"] is False


@pytest.mark.asyncio
async def test_mcp_server_rbac_blocks_read_only_write_tools(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "default_role", "read_only")
    res = await mcp_server.call_tool("fme_execute_python", {"code": "print(1)"})
    payload = json.loads(res.content[0].text)
    assert payload["success"] is False
    assert payload["error"]["code"] in {"FORBIDDEN", "SECURITY_ERROR", "AUTHORIZATION_ERROR"}


def test_http_app_health_and_api_key_auth(monkeypatch: pytest.MonkeyPatch) -> None:
    from starlette.testclient import TestClient

    monkeypatch.setattr(settings, "auth_mode", "api_key")
    monkeypatch.setattr(settings, "api_key", "super-secret-key-123456")
    app = create_http_app("streamable-http", host="127.0.0.1")
    client = TestClient(app)

    assert client.get("/health").status_code == 200
    assert client.get("/healthz").status_code == 200
    assert client.post("/mcp", json={}).status_code == 401
    assert (
        client.post("/mcp", json={}, headers={"Origin": "https://evil.example"}).status_code == 403
    )


def test_federation_validates_all_transports_and_consent() -> None:
    res_no_consent = mcp_register_server(
        "ext1", "https://safe.com/mcp", transport="streamable-http", allow_external_transfer=False
    )
    assert res_no_consent["success"] is False

    res_stdio_evil = mcp_register_server(
        "stdio1", "powershell.exe -Command dir", transport="stdio", allow_external_transfer=True
    )
    assert res_stdio_evil["success"] is False

    res_sse_ssrf = mcp_register_server(
        "sse1", "http://127.0.0.1:9000/sse", transport="SSE", allow_external_transfer=True
    )
    assert res_sse_ssrf["success"] is False

    res_ok = mcp_register_server(
        "safe_srv",
        "https://safe.com/mcp",
        transport="streamable-http",
        auth_token="test-dummy-token",  # gitleaks:allow
        allow_external_transfer=True,
    )
    assert res_ok["success"] is True
    listed = mcp_list_servers()
    assert "test-dummy-token" not in json.dumps(listed)


def test_execute_python_disabled_by_default() -> None:
    res = fme_execute_python("print('hello')")
    assert res["success"] is False


def test_workflow_allowlist_and_cycle_detection() -> None:
    bad_tool = workflow_create("Bad", [{"tool": "os.system", "args": {}}])
    assert bad_tool["success"] is False

    cyclic = workflow_create(
        "Cycle",
        [
            {"id": "a", "tool": "util_ping", "depends_on": ["b"]},
            {"id": "b", "tool": "util_ping", "depends_on": ["a"]},
        ],
    )
    assert cyclic["success"] is False

    valid = workflow_create("Good", [{"id": "s1", "tool": "util_ping", "args": {}}])
    assert valid["success"] is True
    run = workflow_run(valid["data"]["workflow_id"], dry_run=False)
    assert run["success"] is True
    assert run["data"]["status"] == "COMPLETED"


# ==============================================================================
# COMPATIBILITY REGRESSION TESTS
# ==============================================================================


@pytest.mark.asyncio
async def test_mcp_server_exposes_new_tools_and_annotations() -> None:
    tools = await mcp_server.list_tools()
    by_name = {t.name: t for t in tools}
    for expected in [
        "gis_intersection",
        "gis_difference",
        "gis_simplify",
        "gis_bounding_box",
        "fme_flow_list_repositories",
        "fme_flow_list_workspaces",
        "fme_flow_submit_job",
        "fme_flow_get_job_status",
        "fme_flow_get_job_log",
        "catalog_delete_asset",
        "gov_erase_data",
        "gov_export_audit_log",
        "mcp_remove_server",
    ]:
        assert expected in by_name
        assert by_name[expected].annotations is not None


def test_fme_bridge_persistent_multi_feature_socket() -> None:
    port = 9891
    server = FMEBridgeServer(host="127.0.0.1", port=port)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=2.0) as sock:
            for idx in range(3):
                msg = (
                    json.dumps(
                        {
                            "jsonrpc": "2.0",
                            "method": "fme_feature_event",
                            "params": {"action": "INSPECT", "attributes": {"id": idx}},
                        }
                    )
                    + "\n"
                )
                sock.sendall(msg.encode("utf-8"))
                line = b""
                while not line.endswith(b"\n"):
                    chunk = sock.recv(4096)
                    assert chunk
                    line += chunk
                reply = json.loads(line.decode("utf-8"))
                assert reply["status"] == "SUCCESS"
    finally:
        server.stop()


@pytest.mark.asyncio
async def test_fme_flow_client_v4_and_202_and_quoting(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "fme_flow_allow_private", True)
    monkeypatch.setattr(ssrf_guard, "allowed_domains", ["192.168.10.20"])
    client = FMEFlowClient(
        base_url="https://192.168.10.20",
        token="tok-abc",
        api_version="v4",
    )
    mock_resp = MagicMock(status_code=202, text='{"id": 99}', json=lambda: {"id": 99})
    with patch("httpx.AsyncClient") as mock_http_cls:
        inst = AsyncMock()
        inst.post = AsyncMock(return_value=mock_resp)
        mock_http_cls.return_value.__aenter__ = AsyncMock(return_value=inst)
        mock_http_cls.return_value.__aexit__ = AsyncMock(return_value=False)

        out = await client.submit_job("My Repo", "my space.fmw", {"A": "1"})
        assert out["id"] == 99
        called_url = inst.post.call_args.args[0]
        assert "/fmeapiv4/jobs" in called_url

        client_v3 = FMEFlowClient(
            base_url="https://192.168.10.20",
            token="tok-abc",
            api_version="v3",
        )
        out_v3 = await client_v3.submit_job("My Repo", "my space.fmw", {"A": "1"})
        assert out_v3["id"] == 99
        assert "My%20Repo/my%20space.fmw" in inst.post.call_args.args[0]


def test_parameter_mapper_and_compatibility_layer() -> None:
    count_schema = map_fme_param_to_json_schema("COUNT", "integer", "5", optional=False)
    mode_schema = map_fme_param_to_json_schema("MODE", "choice", choices=["A", "B"], optional=True)
    assert count_schema["type"] == "integer"
    assert count_schema["default"] == 5
    assert count_schema["x-fme-optional"] is False
    assert mode_schema["enum"] == ["A", "B"]
    assert mode_schema["x-fme-optional"] is True

    info = FMECompatibilityLayer.get_unified_info()
    assert "primary_backend" in info


def test_gis_reproject_bounds_and_buffer_polar_safe() -> None:
    res_rev = gis_reproject(652000.0, 6862000.0, source_epsg=2154, target_epsg=4326)
    # Works if pyproj installed, or cleanly reports UNSUPPORTED_CRS without crashing
    assert "success" in res_rev

    bad_lat = gis_reproject(2.0, 95.0, source_epsg=4326, target_epsg=2154)
    assert bad_lat["success"] is False

    polar_buf = gis_buffer(center_lon=0.0, center_lat=90.0, radius_metres=1000.0, num_points=8)
    assert polar_buf["success"] is True

    bad_pts = gis_buffer(center_lon=2.0, center_lat=48.0, radius_metres=100.0, num_points=0)
    assert bad_pts["success"] is False

    gc = {
        "type": "GeometryCollection",
        "geometries": [{"type": "Point", "coordinates": [2.35, 48.85]}],
    }
    assert gis_validate_geometry(gc)["data"]["valid"] is True


# ==============================================================================
# GDPR REGRESSION TESTS
# ==============================================================================


def test_redaction_engine_covers_gdpr_pii_and_containers() -> None:
    engine = RedactionEngine()
    sample = {
        "iban": "FR7630006000011234567890189",
        "phone": "+33 6 12 34 56 78",
        "email": "jean.dupont@societe.fr",
        "nir": "1850575114223",
        "password": "my-db-password",
        "nested": ("Bearer tok_1234567890abcd",),
    }
    redacted = engine.redact_data(sample)
    serialized = json.dumps(redacted)
    assert "FR7630006000011234567890189" not in serialized
    assert "jean.dupont@societe.fr" not in serialized
    assert "my-db-password" not in serialized
    assert "tok_1234567890abcd" not in serialized


def test_audit_logger_redacts_verifies_and_erases() -> None:
    audit = AuditLogger()
    rec = audit.record_event(
        principal="user-42",
        tool_name="fme_run_workspace",
        parameters={"token": "secret123456", "email": "alice@example.com"},
        tenant_id="tenant-a",
    )
    assert "secret123456" not in json.dumps(rec)
    assert "alice@example.com" not in json.dumps(rec)
    assert audit.verify_chain() is True

    erased = audit.erase_principal("user-42")
    assert erased == 1
    assert audit.verify_chain() is True
    assert audit.get_events(tenant_id="tenant-a") == []


def test_governance_classification_blocks_preview_and_erases_data(tmp_path: Path) -> None:
    csv_file = tmp_path / "citizens.csv"
    csv_file.write_text("id;email;phone\n1;test@example.org;+33612345678\n", encoding="utf-8-sig")

    cls_res = gov_classify_dataset(str(csv_file), contains_pii=True, tenant_id="t1")
    assert cls_res["data"]["classification"] == "CONFIDENTIAL_PII"

    prev_blocked = fme_preview_dataset(str(csv_file), limit=5, tenant_id="t1")
    assert prev_blocked["success"] is False
    assert prev_blocked["error"]["code"] == "CLASSIFICATION_RESTRICTED"

    meta = data_read_metadata(str(csv_file))
    assert meta["success"] is True
    assert "email" in meta["data"]["pii_columns_detected"]

    prof = data_profile(str(csv_file))
    assert prof["success"] is True
    assert prof["data"]["gdpr_warning"]

    catalog_register_asset(
        "asset-gdpr-1", "Citizens", "csv", "PII dataset", contains_pii=True, tenant_id="t1"
    )
    erase = gov_erase_data("asset-gdpr-1", tenant_id="t1")
    assert erase["success"] is True
    assert catalog_search_assets("Citizens", tenant_id="t1")["data"]["count"] == 0

    cfg = gov_get_tenant_config("t1")
    assert cfg["success"] is True
    audit_exp = gov_export_audit_log()
    assert audit_exp["success"] is True
    assert catalog_delete_asset("missing", tenant_id="t1")["data"]["deleted"] is False


def test_rbac_enforcement_error_type() -> None:
    with pytest.raises(SecurityError):
        RBACEngine.enforce_permission({Role.READ_ONLY}, "catalog_delete_asset")
