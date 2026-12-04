"""CLI Interface for fme-mcp."""

from __future__ import annotations

from urllib.parse import urlparse, urlunparse

import typer
import uvicorn
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

from fme_mcp import __version__
from fme_mcp.core.config import settings
from fme_mcp.core.logging import get_logger
from fme_mcp.fme.fme_bridge import fme_bridge_server
from fme_mcp.fme.fme_form_client import fme_form_client
from fme_mcp.security.redaction import redaction_engine
from fme_mcp.server.mcp_server import create_http_app, mcp_server

cli = typer.Typer(
    name="fme-mcp",
    help="Model Context Protocol (MCP) server for Safe Software FME (2018.0 - 2026+).",
    add_completion=False,
    context_settings={"help_option_names": ["-h", "--help"]},
)
# Always write Rich diagnostics and banners to stderr so stdio MCP JSON-RPC stays clean
console = Console(stderr=True)
logger = get_logger("fme-mcp-cli")

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _start_bridge_safely() -> bool:
    """Start the local FME Live Bridge server if not already bound, logging any failure."""
    if fme_bridge_server.running:
        return False
    try:
        fme_bridge_server.start()
        return True
    except Exception as exc:
        logger.debug(
            f"FME Live Bridge did not start (port may already be in use): "
            f"{redaction_engine.redact_text(str(exc))}"
        )
        return False


def _stop_bridge_safely(started_by_us: bool) -> None:
    """Stop the local FME Live Bridge cleanly if started by this CLI invocation."""
    if not started_by_us:
        return
    try:
        fme_bridge_server.stop()
    except Exception as exc:
        logger.debug(f"FME Live Bridge stop error: {redaction_engine.redact_text(str(exc))}")


def _sanitize_url(url: str) -> str:
    """Strip embedded credentials and query tokens from a URL before terminal display."""
    try:
        parsed = urlparse(url)
        if parsed.scheme in ("http", "https"):
            netloc = parsed.hostname or ""
            if ":" in netloc:
                netloc = f"[{netloc}]"
            if parsed.port is not None:
                netloc = f"{netloc}:{parsed.port}"
            cleaned = urlunparse((parsed.scheme, netloc, parsed.path, "", "", ""))
            return redaction_engine.redact_text(cleaned)
    except Exception:
        pass
    return redaction_engine.redact_text(url)


def _validate_http_security(host: str) -> None:
    """Enforce fail-safe auth configuration before exposing an HTTP/SSE transport."""
    auth_mode = str(getattr(settings, "auth_mode", "none")).strip().lower()
    api_key = getattr(settings, "api_key", None)
    environment = str(getattr(settings, "environment", "production")).strip().lower()

    if auth_mode == "api_key" and not api_key:
        console.print(
            "[bold red]Configuration error: FME_MCP_AUTH_MODE=api_key requires FME_MCP_API_KEY to be set.[/bold red]"
        )
        raise typer.Exit(code=1)

    if auth_mode == "oauth2":
        console.print(
            "[bold red]Configuration error: FME_MCP_AUTH_MODE=oauth2 has no active OAuth2 token verifier.[/bold red]"
        )
        raise typer.Exit(code=1)

    if host not in _LOOPBACK_HOSTS and auth_mode == "none":
        if environment == "production":
            console.print(
                f"[bold red]Refusing to bind unauthenticated HTTP/SSE server to non-loopback host '{host}' "
                "in production. Set FME_MCP_AUTH_MODE=api_key and FME_MCP_API_KEY, or bind to 127.0.0.1.[/bold red]"
            )
            raise typer.Exit(code=1)
        console.print(
            f"[bold yellow]Security warning: binding unauthenticated HTTP/SSE server to non-loopback host '{host}'.[/bold yellow]"
        )


@cli.callback(invoke_without_command=True)
def default_callback(ctx: typer.Context) -> None:
    """Default handler: start stdio server if no subcommand is passed."""
    if ctx.invoked_subcommand is None:
        started_bridge = _start_bridge_safely()
        try:
            mcp_server.run(transport="stdio")
        finally:
            _stop_bridge_safely(started_bridge)


@cli.command()
def serve(
    transport: str | None = typer.Option(
        None,
        "--transport",
        "-t",
        help="MCP transport: stdio, sse, streamable-http (defaults to FME_MCP_TRANSPORT)",
    ),
    host: str = typer.Option(
        settings.host, "--host", help="Host address for HTTP/SSE (defaults to FME_MCP_HOST)"
    ),
    port: int = typer.Option(
        settings.port, "--port", "-p", help="Port for HTTP/SSE (defaults to FME_MCP_PORT)"
    ),
) -> None:
    """Launch the fme-mcp server."""
    raw_transport = transport if transport is not None else settings.transport
    resolved_transport = raw_transport.strip().lower().replace("_", "-")

    if resolved_transport not in ("stdio", "sse", "streamable-http"):
        console.print(
            f"[bold red]Unknown transport '{raw_transport}'. Use stdio, sse, or streamable-http.[/bold red]"
        )
        raise typer.Exit(code=1)

    if resolved_transport in ("sse", "streamable-http"):
        _validate_http_security(host)

    started_bridge = _start_bridge_safely()
    try:
        if resolved_transport == "stdio":
            mcp_server.run(transport="stdio")
        else:
            console.print(
                f"[bold green]Starting fme-mcp {resolved_transport} server on {host}:{port}[/bold green]"
            )
            app = create_http_app(transport=resolved_transport, host=host)
            uvicorn.run(
                app,
                host=host,
                port=port,
                log_level=str(settings.log_level).lower(),
            )
    finally:
        _stop_bridge_safely(started_bridge)


@cli.command()
def doctor() -> None:
    """Diagnose FME Form, fmeobjects bindings, and environment readiness."""
    console.print(
        Panel.fit("[bold blue]fme-mcp Environment Diagnostic[/bold blue]", border_style="blue")
    )

    table = Table(title="Diagnostic Checks")
    table.add_column("Component", style="cyan")
    table.add_column("Status", style="magenta")
    table.add_column("Details", style="green")

    # 1. Server Version
    table.add_row("fme-mcp", "OK", f"v{__version__}")

    # 2. FME Form Local Detection
    info = fme_form_client.get_info()
    if info.get("installed"):
        table.add_row(
            "FME Form",
            "[bold green]DETECTED[/bold green]",
            redaction_engine.redact_text(str(info.get("Version", "FME Form"))),
        )
        table.add_row(
            "fme.exe Path",
            "OK",
            redaction_engine.redact_text(str(info.get("fme_executable", ""))),
        )
        table.add_row(
            "Licence",
            "OK",
            redaction_engine.redact_text(str(info.get("Registration", ""))),
        )
    else:
        table.add_row(
            "FME Form", "[bold red]NOT FOUND[/bold red]", "fme.exe not detected in standard paths"
        )

    # 3. fmeobjects C-API
    if info.get("fmeobjects_loaded"):
        table.add_row(
            "fmeobjects API", "[bold green]BOUND[/bold green]", "C-extension loaded successfully"
        )
    else:
        table.add_row(
            "fmeobjects API", "[bold yellow]FALLBACK[/bold yellow]", "Using subprocess CLI fallback"
        )

    # 4. FME Flow Configuration
    flow_cfg = bool(settings.fme_flow_url and settings.fme_flow_token)
    flow_display = (
        _sanitize_url(settings.fme_flow_url) if settings.fme_flow_url else "Not configured"
    )
    table.add_row(
        "FME Flow API",
        "[bold green]CONFIGURED[/bold green]" if flow_cfg else "[dim]DISABLED[/dim]",
        flow_display,
    )

    console.print(table)


@cli.command()
def inspect(
    workspace_path: str = typer.Argument(..., help="Path to FME workspace (.fmw) file"),
) -> None:
    """Inspect an FME workspace and display published parameters and transformers."""
    try:
        data = fme_form_client.inspect_workspace(workspace_path)
        safe_name = redaction_engine.redact_text(str(data.get("file_name", "")))
        console.print(Panel.fit(f"[bold green]Workspace: {safe_name}[/bold green]"))

        # Published Parameters Table
        params = data.get("published_parameters", [])
        if params:
            t_params = Table(title=f"Published Parameters ({len(params)})")
            t_params.add_column("Parameter Name", style="cyan")
            t_params.add_column("Type", style="yellow")
            t_params.add_column("Default Value", style="white")
            t_params.add_column("Optional", style="green")
            for p in params:
                redacted_param = redaction_engine.redact_data(
                    {"name": p.get("name", ""), "default_value": p.get("default_value", "")}
                )
                t_params.add_row(
                    str(redacted_param["name"]),
                    str(p.get("type", "")),
                    str(redacted_param["default_value"]),
                    str(p.get("optional", "")),
                )
            console.print(t_params)

        # Transformers Table
        tfs = data.get("transformers", [])
        if tfs:
            t_tfs = Table(title=f"Transformers Pipeline ({len(tfs)} types)")
            t_tfs.add_column("Transformer", style="cyan")
            t_tfs.add_column("Occurrences", style="magenta")
            for t in tfs:
                t_tfs.add_row(
                    redaction_engine.redact_text(str(t.get("name", ""))),
                    str(t.get("count", 0)),
                )
            console.print(t_tfs)

    except Exception as e:
        console.print(
            f"[bold red]Inspection error: {redaction_engine.redact_text(str(e))}[/bold red]"
        )
        raise typer.Exit(code=1) from e


@cli.command()
def version() -> None:
    """Display fme-mcp version and build info."""
    console.print(f"fme-mcp v{__version__} - Apache-2.0")


if __name__ == "__main__":
    cli()
