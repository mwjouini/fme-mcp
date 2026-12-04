"""Compatibility Layer: Bridges FME Form (2018.0 - 2026+), FME Flow, and native MCP runtimes."""

from __future__ import annotations

import asyncio
from collections.abc import Coroutine
from pathlib import Path
from typing import Any, TypeVar

from fme_mcp.fme.fme_flow_client import fme_flow_client
from fme_mcp.fme.fme_form_client import fme_form_client

_T = TypeVar("_T")


def _run_coro_sync(coro: Coroutine[Any, Any, _T]) -> _T:
    """Execute a coroutine from synchronous code when no event loop is running."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    coro.close()
    raise RuntimeError(
        "Cannot run async FME Flow operation synchronously inside an active event loop; "
        "await the async compatibility_layer method instead."
    )


def _split_flow_target(target: str, repository: str | None = None) -> tuple[str, str] | None:
    """Resolve a repository/workspace pair for FME Flow targets."""
    cleaned = target.strip().strip("/")
    if repository:
        return repository, cleaned.rsplit("/", 1)[-1]
    if "/" in cleaned:
        repo, ws = cleaned.split("/", 1)
        if repo and ws:
            return repo, ws
    return None


class FMECompatibilityLayer:
    """Intelligently routes workspace runs and queries to Form or Flow."""

    @classmethod
    def get_unified_info(cls) -> dict[str, Any]:
        """Aggregate installation and capability detection from both Form and Flow."""
        form_info = fme_form_client.get_info()
        flow_health: dict[str, Any] = {"configured": fme_flow_client.is_configured}
        if fme_flow_client.is_configured:
            try:
                flow_health = _run_coro_sync(fme_flow_client.get_health())
            except Exception as exc:
                flow_health = {"configured": True, "status": "UNREACHABLE", "error": str(exc)}

        return {
            "form": form_info,
            "flow_configured": fme_flow_client.is_configured,
            "flow_health": flow_health,
            "primary_backend": "form"
            if form_info.get("installed")
            else ("flow" if fme_flow_client.is_configured else "emulated"),
        }

    @classmethod
    async def aget_unified_info(cls) -> dict[str, Any]:
        """Async variant of get_unified_info probing FME Flow health directly."""
        form_info = fme_form_client.get_info()
        flow_health: dict[str, Any] = {"configured": fme_flow_client.is_configured}
        if fme_flow_client.is_configured:
            try:
                flow_health = await fme_flow_client.get_health()
            except Exception as exc:
                flow_health = {"configured": True, "status": "UNREACHABLE", "error": str(exc)}

        return {
            "form": form_info,
            "flow_configured": fme_flow_client.is_configured,
            "flow_health": flow_health,
            "primary_backend": "form"
            if form_info.get("installed")
            else ("flow" if fme_flow_client.is_configured else "emulated"),
        }

    @classmethod
    def inspect(cls, target: str, repository: str | None = None) -> dict[str, Any]:
        """Inspect a local workspace (.fmw/.fmwt) or FME Flow repository item."""
        p = Path(target)
        if p.exists() or (p.suffix.lower() in (".fmw", ".fmwt") and not repository):
            if p.exists():
                return fme_form_client.inspect_workspace(str(p))

        if fme_flow_client.is_configured:
            pair = _split_flow_target(target, repository=repository)
            if pair:
                repo, ws = pair
                items = _run_coro_sync(fme_flow_client.list_workspaces(repo))
                matched = next((item for item in items if item.get("name") == ws), None)
                if matched:
                    return {"backend": "flow", "repository": repo, "workspace": matched}
                return {"error": f"Workspace '{ws}' not found in FME Flow repository '{repo}'"}

        if p.suffix.lower() in (".fmw", ".fmwt"):
            return fme_form_client.inspect_workspace(str(p))
        return {"error": f"Target '{target}' cannot be located as a local or Flow workspace"}

    @classmethod
    async def ainspect(cls, target: str, repository: str | None = None) -> dict[str, Any]:
        """Async variant of inspect supporting FME Flow repositories."""
        p = Path(target)
        if p.exists():
            return fme_form_client.inspect_workspace(str(p))

        if fme_flow_client.is_configured:
            pair = _split_flow_target(target, repository=repository)
            if pair:
                repo, ws = pair
                items = await fme_flow_client.list_workspaces(repo)
                matched = next((item for item in items if item.get("name") == ws), None)
                if matched:
                    return {"backend": "flow", "repository": repo, "workspace": matched}
                return {"error": f"Workspace '{ws}' not found in FME Flow repository '{repo}'"}

        return {"error": f"Target '{target}' cannot be located as a local or Flow workspace"}

    @classmethod
    def run(
        cls,
        target: str,
        parameters: dict[str, Any] | None = None,
        log_file: str | None = None,
        timeout_seconds: int | None = None,
        repository: str | None = None,
    ) -> dict[str, Any]:
        """Execute a workspace via FME Form (.fmw/.fmwt) or FME Flow."""
        p = Path(target)
        if p.exists() and p.suffix.lower() in (".fmw", ".fmwt"):
            return fme_form_client.run_workspace(
                workspace_path=str(p),
                parameters=parameters,
                log_file=log_file,
                timeout_seconds=timeout_seconds,
            )

        if fme_flow_client.is_configured:
            pair = _split_flow_target(target, repository=repository)
            if pair:
                repo, ws = pair
                return _run_coro_sync(
                    fme_flow_client.submit_job(
                        repository=repo,
                        workspace=ws,
                        parameters=parameters,
                    )
                )

        if p.suffix.lower() in (".fmw", ".fmwt"):
            return fme_form_client.run_workspace(
                workspace_path=str(p),
                parameters=parameters,
                log_file=log_file,
                timeout_seconds=timeout_seconds,
            )
        raise FileNotFoundError(f"Local workspace '{target}' not found")

    @classmethod
    async def arun(
        cls,
        target: str,
        parameters: dict[str, Any] | None = None,
        log_file: str | None = None,
        timeout_seconds: int | None = None,
        repository: str | None = None,
    ) -> dict[str, Any]:
        """Async variant of run routing seamlessly between FME Form and FME Flow."""
        p = Path(target)
        if p.exists() and p.suffix.lower() in (".fmw", ".fmwt"):
            return fme_form_client.run_workspace(
                workspace_path=str(p),
                parameters=parameters,
                log_file=log_file,
                timeout_seconds=timeout_seconds,
            )

        if fme_flow_client.is_configured:
            pair = _split_flow_target(target, repository=repository)
            if pair:
                repo, ws = pair
                return await fme_flow_client.submit_job(
                    repository=repo,
                    workspace=ws,
                    parameters=parameters,
                )

        raise FileNotFoundError(f"Workspace '{target}' not found locally or on FME Flow")


compatibility_layer = FMECompatibilityLayer()
