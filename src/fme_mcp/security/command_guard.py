"""CommandGuard: Subprocess security preventing shell and argument injection."""

from __future__ import annotations

import os
import re
from collections.abc import Sequence
from pathlib import Path

from fme_mcp.core.errors import CommandInjectionError

_SENSITIVE_ENV_VARS: frozenset[str] = frozenset(
    {
        "FME_MCP_API_KEY",
        "FME_FLOW_TOKEN",
        "FME_MCP_FLOW_TOKEN",
        "FME_MCP_FME_FLOW_TOKEN",
        "FME_MCP_ENCRYPTION_KEY",
        "FME_MCP_BRIDGE_TOKEN",
        "FME_MCP_OAUTH_CLIENT_SECRET",
        "PYTHONPATH",
        "PYTHONSTARTUP",
        "PYTHONHOME",
        "LD_PRELOAD",
        "LD_LIBRARY_PATH",
    }
)


class CommandGuard:
    """Validates executable binaries, flags, and sanitises argument vectors."""

    ALLOWED_BINARY_NAMES: frozenset[str] = frozenset(
        {
            "fme.exe",
            "fme",
            "python.exe",
            "python",
            "python3",
            "python3.10",
            "python3.11",
            "python3.12",
            "python3.13",
            "python3.14",
        }
    )
    FORBIDDEN_CHARS = re.compile(r"[;&|`$><\r\n]")
    FME_PARAM_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,127}$")
    DANGEROUS_FME_DIRECTIVES: frozenset[str] = frozenset(
        {
            "COMMAND_FILE",
            "PARAMETER_FILE",
            "LOG_FILE",
            "FME_CONFIG_FILE",
            "FME_DEBUG",
            "PYTHON_STARTUP",
            "FME_PYTHON_PATH",
        }
    )

    @classmethod
    def validate_fme_parameter_key(cls, key: str) -> str:
        """Validate an FME published parameter key against directive injection."""
        if not isinstance(key, str) or not cls.FME_PARAM_KEY_RE.match(key):
            raise CommandInjectionError(
                "FME parameter key must be non-empty alphanumeric/underscore."
            )
        upper = key.upper()
        if upper in cls.DANGEROUS_FME_DIRECTIVES or upper.startswith(
            ("TCL", "PYTHON", "FME_PYTHON", "FME_CONFIG", "FME_SECURITY")
        ):
            raise CommandInjectionError(
                f"FME parameter key '{key}' is a restricted engine directive."
            )
        return key

    @classmethod
    def sanitized_env(cls) -> dict[str, str]:
        """Return a copy of os.environ with MCP secrets and loader injection vars removed."""
        env = dict(os.environ)
        for key in list(env):
            upper = key.upper()
            if key in _SENSITIVE_ENV_VARS or upper in _SENSITIVE_ENV_VARS:
                env.pop(key, None)
            elif upper.startswith("FME_MCP_") and any(
                marker in upper for marker in ("SECRET", "TOKEN", "KEY", "PASSWORD")
            ):
                env.pop(key, None)
        return env

    @classmethod
    def _validate_python_args(cls, args: Sequence[str]) -> None:
        """Block inline/module execution flags (-c, -m, --command, --module) on Python."""
        for arg in args:
            if arg == "--":
                break
            lower = arg.lower()
            if lower in ("-c", "-m", "--command", "--module") or lower.startswith(
                ("--command=", "--module=")
            ):
                raise CommandInjectionError(
                    f"Python execution flag '{arg}' is forbidden by CommandGuard."
                )
            if arg.startswith("-") and not arg.startswith("--"):
                flag_body = arg[1:].split("=", 1)[0]
                if "c" in flag_body or "m" in flag_body:
                    raise CommandInjectionError(
                        f"Python execution flag '{arg}' is forbidden by CommandGuard."
                    )

    @classmethod
    def _validate_fme_args(cls, cmd: Sequence[str]) -> None:
        """Block dangerous FME directives in cmd[2:] while preserving safe --PARAM pairs."""
        for idx, arg in enumerate(cmd[2:], start=2):
            stripped = arg.lstrip("-")
            directive_name = stripped.split("=", 1)[0].upper()

            if directive_name == "LOG_FILE":
                # Allow only the single positional LOG_FILE pair at cmd[2] when not --prefixed
                if idx == 2 and arg == "LOG_FILE" and len(cmd) > 3:
                    continue
                raise CommandInjectionError("Directive 'LOG_FILE' is restricted in FME arguments.")

            if directive_name in cls.DANGEROUS_FME_DIRECTIVES or directive_name.startswith(
                ("TCL", "PYTHON", "FME_PYTHON", "FME_CONFIG", "FME_SECURITY")
            ):
                raise CommandInjectionError(
                    f"FME directive '{directive_name}' is forbidden by CommandGuard."
                )

            if arg.startswith("--") and "=" not in arg:
                cls.validate_fme_parameter_key(arg[2:])

    @classmethod
    def validate_command(cls, cmd: Sequence[str]) -> list[str]:
        """Validate command list before subprocess execution.

        Args:
            cmd: Command sequence where cmd[0] is the binary executable.

        Returns:
            Validated list of string arguments.

        Raises:
            CommandInjectionError: If binary is unauthorised or arguments contain injection vectors.
        """
        if not cmd:
            raise CommandInjectionError("Command sequence cannot be empty")

        sanitised: list[str] = []
        for arg in cmd:
            if not isinstance(arg, str):
                raise CommandInjectionError("Command arguments must be strings")
            if "\0" in arg:
                raise CommandInjectionError("Argument contains illegal null byte")
            if cls.FORBIDDEN_CHARS.search(arg):
                raise CommandInjectionError(
                    "Argument contains shell metacharacters which are strictly forbidden"
                )
            sanitised.append(arg)

        binary_path = Path(sanitised[0])
        if not binary_path.is_absolute() and (
            "/" in sanitised[0] or "\\" in sanitised[0] or bool(binary_path.drive)
        ):
            raise CommandInjectionError("Relative path-prefixed executables are not permitted.")

        binary_name = binary_path.name.lower()
        if binary_name not in cls.ALLOWED_BINARY_NAMES:
            raise CommandInjectionError(
                f"Binary '{binary_name}' is not in the authorised execution allowlist."
            )

        if binary_name.startswith("python"):
            cls._validate_python_args(sanitised[1:])
        elif binary_name.startswith("fme"):
            cls._validate_fme_args(sanitised)

        return sanitised


command_guard = CommandGuard()
