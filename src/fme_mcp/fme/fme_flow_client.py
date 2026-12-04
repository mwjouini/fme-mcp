"""FME Flow REST API Client (v3 & v4) for enterprise orchestration."""

from __future__ import annotations

import inspect
from typing import Any
from urllib.parse import quote

import httpx

from fme_mcp.core.config import settings
from fme_mcp.core.errors import FMEMCPError
from fme_mcp.core.logging import get_logger
from fme_mcp.security.redaction import redaction_engine
from fme_mcp.security.ssrf_guard import ssrf_guard

logger = get_logger("fme-flow-client")

_MAX_PAGINATION_ITEMS = 1000


class FMEFlowClient:
    """Interacts with FME Flow (formerly FME Server) REST API v3 and v4."""

    def __init__(
        self,
        base_url: str | None = None,
        token: str | None = None,
        verify_ssl: bool | None = None,
        api_version: str = "auto",
    ) -> None:
        self.base_url = (base_url or settings.fme_flow_url or "").rstrip("/")
        self.token = token or settings.fme_flow_token
        self.verify_ssl = settings.fme_flow_verify_ssl if verify_ssl is None else verify_ssl
        self.api_version = api_version.lower() if api_version else "auto"
        self._resolved_version: str | None = (
            self.api_version if self.api_version in ("v3", "v4") else None
        )
        self.is_configured = bool(self.base_url and self.token)

    def _validate_url(self, url: str) -> str:
        """Validate outbound FME Flow URL via SSRFGuard with private-network opt-in."""
        allow_private = bool(getattr(settings, "fme_flow_allow_private", False))
        sig = inspect.signature(ssrf_guard.validate_url)
        if "allow_private" in sig.parameters:
            return ssrf_guard.validate_url(
                url,
                allow_private=allow_private,
                require_https_if_auth=not allow_private,
                has_auth=bool(self.token),
            )
        return ssrf_guard.validate_url(url)

    def _headers(
        self,
        version: str = "v3",
        accept: str = "application/json",
    ) -> dict[str, str]:
        auth_header = f"Bearer {self.token}" if version == "v4" else f"fmetoken token={self.token}"
        return {
            "Authorization": auth_header,
            "Accept": accept,
            "User-Agent": "fme-mcp/1.1.0",
        }

    async def _resolve_version(self, client: httpx.AsyncClient) -> str:
        """Determine whether the target FME Flow instance serves REST v4 or v3."""
        if self.api_version in ("v3", "v4"):
            return self.api_version
        if self._resolved_version:
            return self._resolved_version

        try:
            v4_url = self._validate_url(f"{self.base_url}/fmeapiv4/healthcheck")
            resp = await client.get(v4_url, headers=self._headers("v4"), timeout=5.0)
            if resp.status_code == 200:
                self._resolved_version = "v4"
                return "v4"
        except FMEMCPError:
            raise
        except Exception as exc:
            logger.debug(f"FME Flow v4 probe fell back to v3: {exc}")

        self._resolved_version = "v3"
        return "v3"

    @staticmethod
    def _raise_for_http_error(resp: httpx.Response, context: str) -> None:
        """Raise distinct FMEMCPError codes for auth, missing, and server errors."""
        body_preview = redaction_engine.redact_text(resp.text[:500])
        if resp.status_code in (401, 403):
            raise FMEMCPError(
                f"FME Flow authentication/authorisation failed during {context}: HTTP {resp.status_code}",
                code="FLOW_AUTH_FAILED",
                details={"status_code": resp.status_code},
            )
        if resp.status_code == 404:
            raise FMEMCPError(
                f"FME Flow resource not found during {context}",
                code="FLOW_NOT_FOUND",
                details={"status_code": 404, "response": body_preview},
            )
        if resp.status_code >= 500:
            raise FMEMCPError(
                f"FME Flow server error during {context}: HTTP {resp.status_code}",
                code="FLOW_SERVER_ERROR",
                details={"status_code": resp.status_code, "response": body_preview},
            )
        raise FMEMCPError(
            f"FME Flow request failed during {context}: HTTP {resp.status_code} - {body_preview}",
            code="FLOW_REQUEST_FAILED",
            details={"status_code": resp.status_code},
        )

    async def get_health(self) -> dict[str, Any]:
        """Check FME Flow health status."""
        if not self.is_configured:
            return {"configured": False, "status": "NOT_CONFIGURED"}

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            path = "/fmeapiv4/healthcheck" if version == "v4" else "/fmerest/v3/healthcheck"
            url = self._validate_url(f"{self.base_url}{path}")
            resp = await client.get(url, headers=self._headers(version), timeout=10.0)
            payload: Any = resp.json() if resp.status_code == 200 else resp.text
            return {
                "configured": True,
                "api_version": version,
                "status_code": resp.status_code,
                "data": redaction_engine.redact_data(payload),
            }

    async def list_repositories(
        self,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List accessible repositories on FME Flow with pagination support."""
        if not self.is_configured:
            return []

        page_size = max(1, min(int(limit), 500))
        current_offset = max(0, int(offset))
        collected: list[dict[str, Any]] = []

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            base_path = "/fmeapiv4/repositories" if version == "v4" else "/fmerest/v3/repositories"
            while len(collected) < _MAX_PAGINATION_ITEMS:
                url = self._validate_url(f"{self.base_url}{base_path}")
                resp = await client.get(
                    url,
                    headers=self._headers(version),
                    params={"limit": page_size, "offset": current_offset},
                    timeout=15.0,
                )
                if resp.status_code != 200:
                    if collected:
                        break
                    self._raise_for_http_error(resp, "list_repositories")

                body = resp.json()
                batch = body.get("items", []) if isinstance(body, dict) else []
                if not isinstance(batch, list) or not batch:
                    break
                collected.extend(redaction_engine.redact_data(batch))
                total_count = body.get("totalCount") if isinstance(body, dict) else None
                if len(batch) < page_size or (
                    isinstance(total_count, int) and current_offset + len(batch) >= total_count
                ):
                    break
                current_offset += len(batch)

        return collected[:_MAX_PAGINATION_ITEMS]

    async def list_workspaces(
        self,
        repository: str,
        limit: int = 100,
        offset: int = 0,
    ) -> list[dict[str, Any]]:
        """List workspaces inside a specific repository with pagination support."""
        if not self.is_configured:
            return []

        encoded_repo = quote(repository, safe="")
        page_size = max(1, min(int(limit), 500))
        current_offset = max(0, int(offset))
        collected: list[dict[str, Any]] = []

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            rel_path = (
                f"/fmeapiv4/repositories/{encoded_repo}/workspaces"
                if version == "v4"
                else f"/fmerest/v3/repositories/{encoded_repo}/items"
            )
            while len(collected) < _MAX_PAGINATION_ITEMS:
                url = self._validate_url(f"{self.base_url}{rel_path}")
                resp = await client.get(
                    url,
                    headers=self._headers(version),
                    params={"limit": page_size, "offset": current_offset},
                    timeout=15.0,
                )
                if resp.status_code != 200:
                    if collected:
                        break
                    self._raise_for_http_error(resp, f"list_workspaces({repository})")

                body = resp.json()
                batch = body.get("items", []) if isinstance(body, dict) else []
                if not isinstance(batch, list) or not batch:
                    break
                collected.extend(redaction_engine.redact_data(batch))
                total_count = body.get("totalCount") if isinstance(body, dict) else None
                if len(batch) < page_size or (
                    isinstance(total_count, int) and current_offset + len(batch) >= total_count
                ):
                    break
                current_offset += len(batch)

        return collected[:_MAX_PAGINATION_ITEMS]

    async def submit_job(
        self,
        repository: str,
        workspace: str,
        parameters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Submit an asynchronous job to FME Flow (v3 or v4)."""
        if not self.is_configured:
            raise FMEMCPError(
                "FME Flow is not configured with valid URL and token.",
                code="FLOW_NOT_CONFIGURED",
            )

        encoded_repo = quote(repository, safe="")
        encoded_ws = quote(workspace, safe="")
        param_list = [{"name": k, "value": v} for k, v in (parameters or {}).items()]

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            if version == "v4":
                url = self._validate_url(f"{self.base_url}/fmeapiv4/jobs")
                payload: dict[str, Any] = {
                    "repository": repository,
                    "workspace": workspace,
                    "publishedParameters": param_list,
                }
            else:
                url = self._validate_url(
                    f"{self.base_url}/fmerest/v3/transformations/submit/{encoded_repo}/{encoded_ws}"
                )
                payload = {"publishedParameters": param_list}

            resp = await client.post(
                url, headers=self._headers(version), json=payload, timeout=20.0
            )
            if resp.status_code in (200, 201, 202):
                return redaction_engine.redact_data(resp.json())
            self._raise_for_http_error(resp, f"submit_job({repository}/{workspace})")
        raise FMEMCPError("Unreachable submit_job state", code="FLOW_SUBMIT_FAILED")

    async def get_job_status(self, job_id: int) -> dict[str, Any]:
        """Query execution status of an active or historical job."""
        if not self.is_configured:
            raise FMEMCPError("FME Flow is not configured.", code="FLOW_NOT_CONFIGURED")

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            rel_path = (
                f"/fmeapiv4/jobs/{int(job_id)}"
                if version == "v4"
                else f"/fmerest/v3/transformations/jobs/id/{int(job_id)}"
            )
            url = self._validate_url(f"{self.base_url}{rel_path}")
            resp = await client.get(url, headers=self._headers(version), timeout=15.0)
            if resp.status_code == 200:
                return redaction_engine.redact_data(resp.json())
            if resp.status_code == 404:
                raise FMEMCPError(
                    f"Job {job_id} not found on FME Flow",
                    code="JOB_NOT_FOUND",
                    details={"job_id": job_id, "status_code": 404},
                )
            self._raise_for_http_error(resp, f"get_job_status({job_id})")
        raise FMEMCPError(f"Job {job_id} not found on FME Flow", code="JOB_NOT_FOUND")

    async def get_job_log(self, job_id: int) -> str:
        """Download complete text log for an executed job."""
        if not self.is_configured:
            raise FMEMCPError("FME Flow is not configured.", code="FLOW_NOT_CONFIGURED")

        async with httpx.AsyncClient(verify=self.verify_ssl) as client:
            version = await self._resolve_version(client)
            rel_path = (
                f"/fmeapiv4/jobs/{int(job_id)}/log"
                if version == "v4"
                else f"/fmerest/v3/transformations/jobs/id/{int(job_id)}/log"
            )
            url = self._validate_url(f"{self.base_url}{rel_path}")
            resp = await client.get(
                url,
                headers=self._headers(version, accept="text/plain, */*"),
                timeout=30.0,
            )
            if resp.status_code == 200:
                return redaction_engine.redact_text(resp.text)
            if resp.status_code == 404:
                raise FMEMCPError(
                    f"Could not retrieve log for job {job_id}",
                    code="LOG_NOT_FOUND",
                    details={"job_id": job_id, "status_code": 404},
                )
            self._raise_for_http_error(resp, f"get_job_log({job_id})")
        raise FMEMCPError(f"Could not retrieve log for job {job_id}", code="LOG_NOT_FOUND")


# Global singleton client
fme_flow_client = FMEFlowClient()
