"""FME Form Client: Interacts directly with local FME Form installations (2018.0 - 2026+)."""

from __future__ import annotations

import base64
import contextlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

from fme_mcp.core.config import settings
from fme_mcp.core.errors import (
    CommandInjectionError,
    WorkspaceExecutionError,
    WorkspaceNotFoundError,
)
from fme_mcp.core.logging import get_logger
from fme_mcp.security.command_guard import command_guard
from fme_mcp.security.path_guard import path_guard
from fme_mcp.security.redaction import redaction_engine

logger = get_logger("fme-form-client")

_MAX_XML_BYTES = 50 * 1024 * 1024  # 50 MB
_SENSITIVE_ENV_VARS = frozenset(
    {
        "FME_MCP_API_KEY",
        "FME_FLOW_TOKEN",
        "FME_MCP_FLOW_TOKEN",
        "FME_MCP_ENCRYPTION_KEY",
        "FME_MCP_BRIDGE_TOKEN",
        "PYTHONPATH",
        "PYTHONSTARTUP",
    }
)
_DANGEROUS_FME_DIRECTIVES = frozenset(
    {
        "COMMAND_FILE",
        "PARAMETER_FILE",
        "LOG_FILE",
        "FME_CONFIG_FILE",
        "PASSWORD",
    }
)
_FME_PARAM_KEY_RE = re.compile(r"^[A-Za-z0-9_.-]+$")
_FME_ENTITY_MAP = {
    "space": " ",
    "lf": "&#10;",
    "cr": "&#13;",
    "tab": "&#9;",
    "openparen": "(",
    "closeparen": ")",
    "comma": ",",
    "quote": "&quot;",
    "dollar": "$",
    "at": "@",
    "semicolon": ";",
    "percent": "%",
    "hash": "#",
    "tilde": "~",
}


def _sanitized_env() -> dict[str, str]:
    """Return subprocess environment stripped of sensitive MCP secrets."""
    fn = getattr(command_guard, "sanitized_env", None)
    if callable(fn):
        return fn()
    return {k: v for k, v in os.environ.items() if k not in _SENSITIVE_ENV_VARS}


def _validate_fme_parameter_key(key: str) -> str:
    """Validate an FME published parameter key against directive/argument injection."""
    fn = getattr(command_guard, "validate_fme_parameter_key", None)
    if callable(fn):
        return fn(key)
    if not isinstance(key, str) or not _FME_PARAM_KEY_RE.fullmatch(key):
        raise CommandInjectionError(f"Invalid FME parameter name: '{key}'")
    upper = key.upper()
    if upper in _DANGEROUS_FME_DIRECTIVES or upper.startswith("TCL") or upper.startswith("PYTHON"):
        raise CommandInjectionError(f"Forbidden FME directive parameter key: '{key}'")
    return key


def _read_fmw_text(path: Path) -> str:
    """Read an .fmw file handling UTF-8 as well as legacy Windows-1252/Latin-1 encodings."""
    raw = path.read_bytes()
    for enc in ("utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def _is_encrypted_fmw(raw_head: bytes, text: str) -> bool:
    """Detect password-protected or encrypted FME workspaces."""
    if b"\x00" in raw_head[:512]:
        return True
    upper_head = text[:4096].upper()
    if "#! <?XML" not in upper_head and (
        "FME_ENCRYPTED" in upper_head
        or "ENCRYPTED_WORKSPACE" in upper_head
        or "#! PASSWORD" in upper_head
    ):
        return True
    return False


def _sanitize_fme_xml(raw_xml: str) -> str:
    """Reject DTD/ENTITY declarations and translate FME-specific XML entities."""
    if re.search(r"<!\s*(DOCTYPE|ENTITY)\b", raw_xml, re.IGNORECASE):
        raise ValueError("Unsafe XML DTD/ENTITY declaration rejected")

    def _replace_entity(match: re.Match[str]) -> str:
        ent = match.group(1)
        if ent in ("amp", "lt", "gt", "quot", "apos") or ent.startswith("#"):
            return match.group(0)
        return _FME_ENTITY_MAP.get(ent.lower(), " ")

    return re.sub(r"&([A-Za-z0-9_#]+);", _replace_entity, raw_xml)


def _parse_xml_root(xml_text: str) -> Any:
    """Parse XML safely using defusedxml when available, falling back to guarded stdlib ET."""
    sanitized = _sanitize_fme_xml(xml_text)
    try:
        import defusedxml.ElementTree as SafeET  # type: ignore

        return SafeET.fromstring(sanitized)
    except ImportError:
        import xml.etree.ElementTree as ET

        return ET.fromstring(sanitized)  # nosec B314


def _extract_workspace_xml(text: str) -> str | None:
    """Extract the #! <WORKSPACE>...</WORKSPACE> XML block from .fmw content."""
    xml_lines: list[str] = []
    in_workspace = False
    for line in text.splitlines(keepends=True):
        if line.startswith("#! <?xml"):
            in_workspace = True
        if in_workspace:
            if line.startswith("#! "):
                xml_lines.append(line[3:])
            elif line.startswith("#!"):
                xml_lines.append(line[2:])
            if line.strip() == "#! </WORKSPACE>":
                break
    return "".join(xml_lines) if xml_lines else None


def _flatten_user_parameters(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten FME 2021-2026 USER_PARAMETERS JSON items including nested parameter groups."""
    flattened: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        children = item.get("parameters") or item.get("children")
        if isinstance(children, list):
            flattened.extend(_flatten_user_parameters(children))
            continue
        name = item.get("name", "")
        if not name:
            continue
        required = item.get("required")
        optional_flag = (
            not bool(required)
            if required is not None
            else bool(item.get("optional", not item.get("validateExistence", False)))
        )
        default_val = item.get("defaultValue", "")
        if isinstance(default_val, (dict, list)):
            default_val = json.dumps(default_val)
        flattened.append(
            {
                "name": name,
                "label": item.get("prompt", name),
                "type": item.get("type", item.get("valueType", "string")),
                "default_value": "" if default_val is None else str(default_val),
                "optional": optional_flag,
            }
        )
    return flattened


def _parse_gui_line(gui_line: str, default_value: str) -> dict[str, Any] | None:
    """Parse FME 2018-2026 <GLOBAL_PARAMETER GUI_LINE=...> including OPTIONAL modifier."""
    try:
        tokens = shlex.split(gui_line)
    except ValueError:
        tokens = gui_line.split()
    if len(tokens) < 3 or tokens[0].upper() != "GUI":
        return None

    idx = 1
    optional = False
    if tokens[idx].upper() == "OPTIONAL":
        optional = True
        idx += 1
    if idx + 1 >= len(tokens):
        return None

    p_type = tokens[idx]
    p_name = tokens[idx + 1]
    p_label = tokens[-1] if len(tokens) > idx + 2 else p_name
    return {
        "name": p_name,
        "label": p_label,
        "type": p_type,
        "default_value": default_value,
        "optional": optional or ("OPTIONAL" in p_type.upper()),
    }


def _extract_published_parameters_from_root(root: Any) -> list[dict[str, Any]]:
    """Extract published parameters from <USER_PARAMETERS FORM=...> or <GLOBAL_PARAMETER>."""
    params: list[dict[str, Any]] = []
    user_parms = root.find(".//USER_PARAMETERS")
    if user_parms is not None and "FORM" in user_parms.attrib:
        with contextlib.suppress(Exception):
            form_json = base64.b64decode(user_parms.attrib["FORM"]).decode("utf-8")
            data = json.loads(form_json)
            raw_items = data.get("parameters", []) if isinstance(data, dict) else []
            if isinstance(raw_items, list):
                params.extend(_flatten_user_parameters(raw_items))

    if not params:
        for gp in root.findall(".//GLOBAL_PARAMETER"):
            gui_line = gp.get("GUI_LINE", "")
            d_val = gp.get("DEFAULT_VALUE", "")
            parsed = _parse_gui_line(gui_line, d_val)
            if parsed:
                params.append(parsed)

    return params


class FMEFormClient:
    """Manages local execution of FME Form workspaces via CLI and fmeobjects."""

    def __init__(self, fme_dir: str | None = None) -> None:
        self._dll_dir_handles: list[Any] = []
        self.fme_dir = self._locate_fme_dir(fme_dir)
        self.fme_exe = self.fme_dir / ("fme.exe" if sys.platform == "win32" else "fme")
        self._fmeobjects_available = self._init_fmeobjects()

    @staticmethod
    def _has_fme_exe(candidate: Path) -> bool:
        exe_name = "fme.exe" if sys.platform == "win32" else "fme"
        return (candidate / exe_name).exists()

    @classmethod
    def _discover_windows_registry_dirs(cls) -> list[Path]:
        """Query Windows Registry for installed FME Desktop / FME Form directories."""
        found: list[Path] = []
        if sys.platform != "win32":
            return found
        try:
            import winreg

            roots = [
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Safe Software Inc."),
                (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Safe Software Inc."),
                (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Safe Software Inc."),
            ]
            for hive, subkey in roots:
                try:
                    with winreg.OpenKey(hive, subkey) as key:
                        i = 0
                        while True:
                            try:
                                child_name = winreg.EnumKey(key, i)
                                i += 1
                            except OSError:
                                break
                            with contextlib.suppress(OSError):
                                with winreg.OpenKey(key, child_name) as child:
                                    for val_name in (
                                        "InstallDir",
                                        "FME_HOME",
                                        "InstallLocation",
                                        "Path",
                                    ):
                                        with contextlib.suppress(OSError):
                                            val, _ = winreg.QueryValueEx(child, val_name)
                                            if isinstance(val, str) and val.strip():
                                                found.append(Path(val.strip()))
                except OSError:
                    continue

            uninstall_key = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
            with contextlib.suppress(OSError):
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, uninstall_key) as ukey:
                    i = 0
                    while True:
                        try:
                            app_key_name = winreg.EnumKey(ukey, i)
                            i += 1
                        except OSError:
                            break
                        with contextlib.suppress(OSError):
                            with winreg.OpenKey(ukey, app_key_name) as app_key:
                                disp, _ = winreg.QueryValueEx(app_key, "DisplayName")
                                if isinstance(disp, str) and (
                                    "FME Form" in disp or "FME Desktop" in disp or "FME " in disp
                                ):
                                    loc, _ = winreg.QueryValueEx(app_key, "InstallLocation")
                                    if isinstance(loc, str) and loc.strip():
                                        found.append(Path(loc.strip()))
        except Exception:
            pass
        return found

    def _locate_fme_dir(self, override_dir: str | None) -> Path:
        """Find FME installation directory across Windows, Linux, and macOS (2018-2026+)."""
        explicit_candidates = [
            override_dir,
            settings.fme_dir,
            os.environ.get("FME_DIR"),
            os.environ.get("FME_HOME"),
            os.environ.get("SAFE_FME_HOME"),
        ]
        for raw in explicit_candidates:
            if raw:
                p = Path(raw)
                if p.exists():
                    return p

        # Check PATH via shutil.which (safe without external `where`/`which` binary)
        which_fme = shutil.which("fme")
        if which_fme:
            parent = Path(which_fme).resolve().parent
            if self._has_fme_exe(parent):
                return parent

        candidates: list[Path] = []
        if sys.platform == "win32":
            candidates.extend(self._discover_windows_registry_dirs())
            candidates.extend(
                [
                    Path(r"C:\Program Files\FME"),
                    Path(r"C:\Program Files (x86)\FME"),
                ]
            )
            for root_dir in (Path(r"C:\Program Files"), Path(r"C:\Program Files (x86)")):
                if root_dir.exists():
                    with contextlib.suppress(OSError):
                        candidates.extend(sorted(root_dir.glob("FME*"), reverse=True))
            local_app = os.environ.get("LOCALAPPDATA")
            if local_app:
                prog_dir = Path(local_app) / "Programs"
                if prog_dir.exists():
                    with contextlib.suppress(OSError):
                        candidates.extend(sorted(prog_dir.glob("FME*"), reverse=True))
        elif sys.platform == "darwin":
            candidates.append(Path("/Library/FME"))
            if Path("/Library/FME").exists():
                with contextlib.suppress(OSError):
                    candidates.extend(sorted(Path("/Library/FME").glob("*"), reverse=True))
            if Path("/Applications").exists():
                with contextlib.suppress(OSError):
                    for app_root in sorted(Path("/Applications").glob("FME*"), reverse=True):
                        candidates.append(app_root)
                        candidates.append(app_root / "Contents" / "MacOS")
                        candidates.append(app_root / "FME Workbench.app" / "Contents" / "MacOS")
        else:
            candidates.append(Path("/opt/fme"))
            for base in (Path("/opt"), Path("/usr/local")):
                if base.exists():
                    with contextlib.suppress(OSError):
                        candidates.extend(sorted(base.glob("fme*"), reverse=True))
                        if (base / "fme").exists():
                            candidates.extend(sorted((base / "fme").glob("*"), reverse=True))

        for p in candidates:
            if p.exists() and self._has_fme_exe(p):
                return p

        if sys.platform == "win32":
            return Path(r"C:\Program Files\FME")
        if sys.platform == "darwin":
            return Path("/Library/FME")
        return Path("/opt/fme")

    def _init_fmeobjects(self) -> bool:
        """Dynamically locate and genuinely import the fmeobjects C-extension."""
        try:
            py_tag = f"python{sys.version_info.major}{sys.version_info.minor}"
            candidate_dirs = [
                self.fme_dir / "fmeobjects" / py_tag,
                self.fme_dir / "fmeobjects" / "python",
                self.fme_dir / "python" / py_tag,
                self.fme_dir / "python",
            ]

            if sys.platform == "win32" and self.fme_dir.exists():
                for dll_dir in (self.fme_dir, self.fme_dir / "fmeobjects"):
                    if dll_dir.exists():
                        self._dll_dir_handles.append(os.add_dll_directory(str(dll_dir)))
            elif self.fme_dir.exists():
                os.environ.setdefault("FME_HOME", str(self.fme_dir))

            for py_dir in reversed(candidate_dirs):
                if py_dir.exists() and str(py_dir) not in sys.path:
                    sys.path.insert(0, str(py_dir))

            import fmeobjects  # type: ignore  # noqa: F401

            return True
        except Exception as e:
            logger.debug(
                f"fmeobjects C-binding could not be imported (Python {sys.version_info.major}.{sys.version_info.minor}): {e}"
            )
            return False

    @staticmethod
    def _parse_plain_info_output(output: str) -> dict[str, Any]:
        """Parse plain-text `fme.exe INFO` output from FME 2018-2021 builds."""
        parsed: dict[str, Any] = {}
        ver_match = re.search(r"FME\s+([0-9]{4}(?:\.[0-9]+)*)", output)
        if ver_match:
            parsed["version"] = ver_match.group(1)
        build_match = re.search(r"Build\s+([0-9]+)", output, re.IGNORECASE)
        if build_match:
            parsed["build_number"] = build_match.group(1)
        return parsed

    def get_info(self) -> dict[str, Any]:
        """Query FME Form build, licensing, and environment information."""
        if not self.fme_exe.exists():
            return {
                "installed": False,
                "version": "FME Form not detected",
                "fmeobjects_loaded": False,
            }

        cmd = command_guard.validate_command([str(self.fme_exe), "INFO", "JSON"])
        data: dict[str, Any] = {}
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.fme_timeout_seconds,
                env=_sanitized_env(),
            )
            txt = res.stdout.strip()
            idx = txt.find("{")
            if res.returncode == 0 and idx != -1:
                with contextlib.suppress(Exception):
                    data = json.loads(txt[idx:])
            if not data:
                plain_cmd = command_guard.validate_command([str(self.fme_exe), "INFO"])
                plain_res = subprocess.run(
                    plain_cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=settings.fme_timeout_seconds,
                    env=_sanitized_env(),
                )
                combined = f"{plain_res.stdout}\n{plain_res.stderr}"
                data = self._parse_plain_info_output(combined)
        except subprocess.TimeoutExpired:
            data = {"version": "Timeout querying FME INFO"}
        except Exception as exc:
            data = {"info_error": redaction_engine.redact_text(str(exc))}

        scrubbed = redaction_engine.redact_data(data)
        if not isinstance(scrubbed, dict):
            scrubbed = {}
        scrubbed["installed"] = True
        scrubbed["fme_executable"] = str(self.fme_exe)
        scrubbed["fmeobjects_loaded"] = self._fmeobjects_available
        return scrubbed

    def inspect_workspace(self, workspace_path: str) -> dict[str, Any]:
        """Inspect workspace metadata, published parameters, transformers, readers, and writers."""
        validated_path = path_guard.validate_path(workspace_path, must_exist=True)
        if not validated_path.exists():
            raise WorkspaceNotFoundError(str(validated_path))

        result: dict[str, Any] = {
            "workspace_path": str(validated_path),
            "file_name": validated_path.name,
            "size_bytes": validated_path.stat().st_size,
            "published_parameters": [],
            "transformers": [],
            "readers": [],
            "writers": [],
        }

        # 1. Use fmeobjects FMEWorkspaceRunner if genuinely available
        if self._fmeobjects_available:
            try:
                import fmeobjects  # type: ignore

                runner = fmeobjects.FMEWorkspaceRunner()
                param_names = runner.getPublishedParamNames(str(validated_path))
                for name in param_names:
                    try:
                        default_val = runner.getParamDefaultValue(str(validated_path), name)
                        label = runner.getParamLabel(str(validated_path), name)
                        p_type = runner.getParamType(str(validated_path), name)
                        opt = bool(runner.getParamOptional(str(validated_path), name))
                    except Exception:
                        default_val, label, p_type, opt = "", name, "string", False

                    result["published_parameters"].append(
                        {
                            "name": name,
                            "label": label,
                            "type": p_type,
                            "default_value": default_val,
                            "optional": opt,
                        }
                    )
            except Exception as e:
                result["fmeobjects_error"] = str(e)

        # 2. Parse .fmw structure (including XML fallback for published_parameters)
        try:
            raw_head = validated_path.read_bytes()[:4096]
            content = _read_fmw_text(validated_path)
            if _is_encrypted_fmw(raw_head, content):
                result["encrypted"] = True
                result["parse_warning"] = (
                    "Workspace appears encrypted or password-protected; XML structure unavailable."
                )
                return result

            xml_block = _extract_workspace_xml(content)
            root = None
            if xml_block and len(xml_block.encode("utf-8", errors="ignore")) <= _MAX_XML_BYTES:
                with contextlib.suppress(Exception):
                    root = _parse_xml_root(xml_block)

            if root is not None:
                if not result["published_parameters"]:
                    result["published_parameters"] = _extract_published_parameters_from_root(root)

                counts: dict[str, int] = {}
                for tf in root.findall(".//TRANSFORMER"):
                    tf_type = tf.get("TYPE", "")
                    if tf_type:
                        counts[tf_type] = counts.get(tf_type, 0) + 1
                result["transformers"] = [
                    {"name": k, "count": v} for k, v in sorted(counts.items())
                ]

                readers, writers = set(), set()
                for ds in root.findall(".//DATASET"):
                    role = (ds.get("ROLE") or "").upper()
                    fmt = ds.get("FORMAT") or ""
                    if fmt:
                        if role == "READER":
                            readers.add(fmt)
                        elif role == "WRITER":
                            writers.add(fmt)
                result["readers"] = sorted(readers)
                result["writers"] = sorted(writers)
            else:
                tf_types = re.findall(r'<TRANSFORMER[\s\S]*?TYPE="([^"]+)"[\s\S]*?>', content)
                if not tf_types:
                    tf_types = re.findall(r"TRANSFORMER_NAME\s+([A-Za-z0-9_]+)", content)
                counts = {}
                for t in tf_types:
                    counts[t] = counts.get(t, 0) + 1
                result["transformers"] = [
                    {"name": k, "count": v} for k, v in sorted(counts.items())
                ]

                dataset_blocks = re.findall(r"<DATASET[\s\S]*?>", content)
                readers, writers = set(), set()
                for b in dataset_blocks:
                    r_m = re.search(r'ROLE="([^"]+)"', b)
                    f_m = re.search(r'FORMAT="([^"]+)"', b)
                    if r_m and f_m:
                        role, fmt = r_m.group(1).upper(), f_m.group(1)
                        if role == "READER":
                            readers.add(fmt)
                        elif role == "WRITER":
                            writers.add(fmt)
                result["readers"] = sorted(readers)
                result["writers"] = sorted(writers)
        except Exception as e:
            result["parse_error"] = str(e)

        return result

    def run_workspace(
        self,
        workspace_path: str,
        parameters: dict[str, Any] | None = None,
        log_file: str | None = None,
        timeout_seconds: int | None = None,
        fme_password: str | None = None,
    ) -> dict[str, Any]:
        """Execute a workspace with parameters using fme.exe."""
        if not self.fme_exe.exists():
            raise WorkspaceExecutionError(
                f"FME executable not found at {self.fme_exe}",
                exit_code=-1,
                log_summary={"status": "FME_NOT_FOUND"},
            )

        validated_path = path_guard.validate_path(workspace_path, must_exist=True)
        timeout = timeout_seconds or settings.fme_timeout_seconds

        if not log_file:
            timestamp = time.strftime("%Y%m%d_%H%M%S")
            log_path = validated_path.parent / f"{validated_path.stem}_{timestamp}.log"
        else:
            log_path = path_guard.validate_path(log_file)

        raw_cmd = [str(self.fme_exe), str(validated_path), "LOG_FILE", str(log_path)]
        if fme_password:
            raw_cmd.extend(["PASSWORD", fme_password])
        if parameters:
            for k, v in parameters.items():
                safe_key = _validate_fme_parameter_key(str(k))
                raw_cmd.extend([f"--{safe_key}", str(v)])

        cmd = command_guard.validate_command(raw_cmd)
        start_time = time.time()
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout,
                env=_sanitized_env(),
            )
            duration = round(time.time() - start_time, 2)
            log_summary = self._parse_log_summary(log_path) if log_path.exists() else {}
            redacted_log_summary = redaction_engine.redact_data(log_summary)
            if fme_password:
                redacted_stdout = "\n".join(proc.stdout.splitlines()[-15:]).replace(
                    fme_password, "[REDACTED]"
                )
            else:
                redacted_stdout = "\n".join(proc.stdout.splitlines()[-15:])
            redacted_stdout = redaction_engine.redact_text(redacted_stdout)

            success = proc.returncode == 0 and redacted_log_summary.get("status") != "FAILED"
            if not success:
                raise WorkspaceExecutionError(
                    f"Workspace execution failed with exit code {proc.returncode}",
                    exit_code=proc.returncode,
                    log_summary=redacted_log_summary,
                )

            return {
                "success": True,
                "exit_code": proc.returncode,
                "duration_seconds": duration,
                "log_file": str(log_path),
                "log_summary": redacted_log_summary,
                "stdout_tail": redacted_stdout,
            }
        except subprocess.TimeoutExpired as e:
            raise WorkspaceExecutionError(
                f"Workspace execution timed out after {timeout} seconds",
                exit_code=-1,
                log_summary={"status": "TIMED_OUT"},
            ) from e

    def _parse_log_summary(self, log_path: Path) -> dict[str, Any]:
        """Parse execution log summary."""
        try:
            text = log_path.read_text(encoding="utf-8", errors="replace")
        except Exception:
            return {"status": "LOG_READ_ERROR"}

        lines = text.splitlines()
        errors, warnings, stats = [], [], []
        successful, failed = False, False

        for line in lines:
            if "Translation was SUCCESSFUL" in line:
                successful = True
            elif "Translation FAILED" in line or "Program Terminating" in line:
                failed = True
            elif "|ERROR |" in line or "|ERROR|" in line:
                errors.append(redaction_engine.redact_text(line.strip()))
            elif "|WARN  |" in line or "|WARN |" in line:
                warnings.append(redaction_engine.redact_text(line.strip()))
            elif "|INFORM|Features Read" in line or "|INFORM|Features Written" in line:
                stats.append(redaction_engine.redact_text(line.strip()))

        status = "SUCCESS" if successful else ("FAILED" if failed else "UNKNOWN")
        return {
            "status": status,
            "error_count": len(errors),
            "warning_count": len(warnings),
            "errors": errors[:10],
            "warnings": warnings[:10],
            "stats": stats,
        }

    def list_transformers(self, search: str | None = None) -> list[str]:
        """List available transformers."""
        if not self.fme_exe.exists():
            return []
        cmd = command_guard.validate_command([str(self.fme_exe), "LIST_TRANSFORMERS"])
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.fme_timeout_seconds,
                env=_sanitized_env(),
            )
        except subprocess.TimeoutExpired:
            return []

        if res.returncode != 0:
            return []

        lines = res.stdout.splitlines()
        transformers: list[str] = []
        capture = False
        for line in lines:
            clean = line.strip()
            if not clean:
                continue
            if "Safe Software Inc." in clean or set(clean) <= {"-", "="}:
                capture = True
                continue
            if "Translation was SUCCESSFUL" in clean:
                break
            if capture:
                transformers.append(clean)

        if search:
            search_l = search.lower()
            transformers = [t for t in transformers if search_l in t.lower()]

        return sorted(transformers)

    def list_packages(self) -> list[dict[str, Any]]:
        """List installed FME Hub packages (returns [] on pre-2019.2 FME versions)."""
        if not self.fme_exe.exists():
            return []
        cmd = command_guard.validate_command(
            [str(self.fme_exe), "PACKAGE", "LIST", "--format", "json"]
        )
        try:
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=settings.fme_timeout_seconds,
                env=_sanitized_env(),
            )
        except subprocess.TimeoutExpired:
            return []

        if res.returncode != 0:
            return []
        txt = res.stdout
        idx = txt.find("[")
        if idx != -1:
            with contextlib.suppress(Exception):
                last_idx = txt.rfind("]")
                if last_idx != -1:
                    parsed = json.loads(txt[idx : last_idx + 1])
                    if isinstance(parsed, list):
                        return redaction_engine.redact_data(parsed)
        return []

    def execute_python(self, code: str, timeout_seconds: int = 120) -> dict[str, Any]:
        """Execute arbitrary Python script in FME Form's embedded Python runtime."""
        if not settings.fme_form_enabled:
            raise WorkspaceExecutionError(
                "FME Form execution is disabled by configuration.",
                exit_code=-1,
                log_summary={"status": "DISABLED"},
            )
        if not bool(getattr(settings, "allow_python_execution", False)):
            raise WorkspaceExecutionError(
                "Python code execution is disabled by configuration (FME_MCP_ALLOW_PYTHON_EXECUTION=false).",
                exit_code=-1,
                log_summary={"status": "DISABLED"},
            )
        if not self.fme_exe.exists():
            raise WorkspaceExecutionError(
                f"FME executable not found at {self.fme_exe}",
                exit_code=-1,
                log_summary={"status": "FME_NOT_FOUND"},
            )

        import tempfile

        bounded_timeout = max(1, min(int(timeout_seconds), 600))
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False, encoding="utf-8") as f:
            f.write(code)
            temp_py = f.name

        try:
            cmd = command_guard.validate_command([str(self.fme_exe), temp_py])
            start_time = time.time()
            res = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=bounded_timeout,
                env=_sanitized_env(),
            )
            duration = round(time.time() - start_time, 2)
            return {
                "success": res.returncode == 0,
                "exit_code": res.returncode,
                "duration_seconds": duration,
                "stdout": redaction_engine.redact_text(res.stdout),
                "stderr": redaction_engine.redact_text(res.stderr),
            }
        finally:
            with contextlib.suppress(OSError):
                os.remove(temp_py)

    def _resolve_gui_executable(self, exe_base: str, mac_app_name: str, mac_bin_name: str) -> Path:
        """Locate FME Workbench or Data Inspector across Windows, Linux, and macOS."""
        if sys.platform == "win32":
            return self.fme_dir / f"{exe_base}.exe"
        if sys.platform == "darwin":
            mac_candidates = [
                self.fme_dir / f"{mac_app_name}.app" / "Contents" / "MacOS" / mac_bin_name,
                self.fme_dir / exe_base,
                Path("/Applications") / f"{mac_app_name}.app" / "Contents" / "MacOS" / mac_bin_name,
            ]
            for base_app in Path("/Applications").glob("FME*"):
                mac_candidates.append(
                    base_app / f"{mac_app_name}.app" / "Contents" / "MacOS" / mac_bin_name
                )
            for cand in mac_candidates:
                if cand.exists():
                    return cand
            return self.fme_dir / exe_base
        return self.fme_dir / exe_base

    @staticmethod
    def _validate_gui_launch(
        exe_path: Path, target_path: Path, allowed_names: set[str]
    ) -> list[str]:
        """Validate GUI executable name and sanitise argument vector via CommandGuard."""
        if exe_path.name.lower() not in allowed_names:
            raise CommandInjectionError(
                f"GUI binary '{exe_path.name}' is not in the authorised FME GUI allowlist."
            )
        # Run argument vector through command_guard to enforce metacharacter & null-byte checks
        validated_args = command_guard.validate_command(["fme", str(target_path)])
        return [str(exe_path), *validated_args[1:]]

    def open_in_workbench(self, workspace_path: str) -> dict[str, Any]:
        """Launch FME Workbench GUI with the specified workspace."""
        try:
            validated_path = path_guard.validate_path(workspace_path, must_exist=True)
        except Exception as e:
            return {"success": False, "error": str(e)}

        workbench_exe = self._resolve_gui_executable(
            "fmeworkbench", "FME Workbench", "FME Workbench"
        )
        if not workbench_exe.exists():
            return {
                "success": False,
                "error": f"FME Workbench executable not found at {workbench_exe}",
            }

        try:
            cmd = self._validate_gui_launch(
                workbench_exe,
                validated_path,
                {"fmeworkbench.exe", "fmeworkbench", "fme workbench"},
            )
            flags = 0
            if sys.platform == "win32":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008  # DETACHED_PROCESS
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_sanitized_env(),
                creationflags=flags,
                start_new_session=(sys.platform != "win32"),
            )
            return {
                "success": True,
                "message": f"Opened '{validated_path.name}' in FME Workbench",
                "pid": proc.pid,
                "executable": str(workbench_exe),
            }
        except Exception as e:
            return {"success": False, "error": redaction_engine.redact_text(str(e))}

    def open_in_inspector(self, dataset_path: str) -> dict[str, Any]:
        """Launch FME Data Inspector GUI with the specified dataset."""
        try:
            validated_path = path_guard.validate_path(dataset_path, must_exist=True)
        except Exception as e:
            return {"success": False, "error": str(e)}

        inspector_exe = self._resolve_gui_executable(
            "fmedatainspector", "FME Data Inspector", "FME Data Inspector"
        )
        if not inspector_exe.exists():
            return {
                "success": False,
                "error": f"FME Data Inspector executable not found at {inspector_exe}",
            }

        try:
            cmd = self._validate_gui_launch(
                inspector_exe,
                validated_path,
                {"fmedatainspector.exe", "fmedatainspector", "fme data inspector"},
            )
            flags = 0
            if sys.platform == "win32":
                flags = subprocess.CREATE_NEW_PROCESS_GROUP | 0x00000008
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                env=_sanitized_env(),
                creationflags=flags,
                start_new_session=(sys.platform != "win32"),
            )
            return {
                "success": True,
                "message": f"Opened '{validated_path.name}' in FME Data Inspector",
                "pid": proc.pid,
                "executable": str(inspector_exe),
            }
        except Exception as e:
            return {"success": False, "error": redaction_engine.redact_text(str(e))}

    @staticmethod
    def _list_running_fme_processes() -> list[dict[str, Any]]:
        """Detect running FME processes across Windows, Linux, and macOS."""
        running_procs: list[dict[str, Any]] = []
        if sys.platform == "win32":
            try:
                args = command_guard.validate_command(["fme", "/FO", "CSV", "/NH"])[1:]
                res = subprocess.run(
                    ["tasklist", *args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    env=_sanitized_env(),
                )
                for line in res.stdout.splitlines():
                    clean = line.strip().replace('"', "")
                    parts = clean.split(",")
                    if len(parts) >= 2:
                        pname, pid = parts[0].lower(), parts[1]
                        if "fme" in pname and pid.isdigit():
                            running_procs.append({"process_name": parts[0], "pid": int(pid)})
            except Exception:
                pass
            return running_procs

        # POSIX (Linux / macOS)
        try:
            ps_bin = shutil.which("ps")
            if ps_bin:
                res = subprocess.run(
                    [ps_bin, "-eo", "pid,comm"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=10,
                    env=_sanitized_env(),
                )
                for line in res.stdout.splitlines()[1:]:
                    parts = line.strip().split(None, 1)
                    if len(parts) == 2 and parts[0].isdigit():
                        pid_num = int(parts[0])
                        comm = parts[1]
                        if "fme" in comm.lower():
                            running_procs.append({"process_name": comm, "pid": pid_num})
        except Exception:
            pass
        return running_procs

    def diagnose(self) -> dict[str, Any]:
        """Deep system and environment diagnostic for FME Form & Flow."""
        from fme_mcp.fme.fme_bridge import FMEBridgeClient

        workbench_exe = self._resolve_gui_executable(
            "fmeworkbench", "FME Workbench", "FME Workbench"
        )
        inspector_exe = self._resolve_gui_executable(
            "fmedatainspector", "FME Data Inspector", "FME Data Inspector"
        )

        info = self.get_info()
        running_procs = self._list_running_fme_processes()
        bridge_ready = FMEBridgeClient("127.0.0.1", 9877).is_bridge_active(timeout=0.2)

        return {
            "fme_installed": self.fme_exe.exists(),
            "fme_version": info.get("version", "Unknown"),
            "fme_build": info.get("build_number", "Unknown"),
            "fme_directory": str(self.fme_dir),
            "fmeobjects_loaded": self._fmeobjects_available,
            "workbench_available": workbench_exe.exists(),
            "inspector_available": inspector_exe.exists(),
            "python_runtime": {
                "version": sys.version,
                "fme_python_path": str(self.fme_dir / "python"),
            },
            "desktop_processes": running_procs,
            "running_fme_instances": running_procs,
            "bridge_status": {
                "loopback_port": 9877,
                "ready": bridge_ready,
            },
            "bridge_active": bridge_ready,
        }

    def inspect_canvas(self, workspace_path: str) -> dict[str, Any]:
        """Extract structured visual canvas graph (nodes, transformers, links, unconnected ports)."""
        try:
            validated_path = path_guard.validate_path(workspace_path, must_exist=True)
        except Exception as e:
            return {"error": str(e)}

        if validated_path.stat().st_size > _MAX_XML_BYTES:
            return {"error": "Workspace file exceeds 50 MB safety limit."}

        raw_head = validated_path.read_bytes()[:4096]
        text = _read_fmw_text(validated_path)
        if _is_encrypted_fmw(raw_head, text):
            return {"error": "Workspace appears encrypted or password-protected."}

        xml_block = _extract_workspace_xml(text)
        if not xml_block:
            return {"error": "Could not find #! <WORKSPACE> XML block in file."}

        if len(xml_block.encode("utf-8", errors="ignore")) > _MAX_XML_BYTES:
            return {"error": "Workspace XML block exceeds 50 MB safety limit."}

        try:
            root = _parse_xml_root(xml_block)
        except Exception as e:
            return {"error": f"XML parse error: {e}"}

        transformers = []
        for t in root.findall(".//TRANSFORMER"):
            t_id = t.get("IDENTIFIER", "")
            t_type = t.get("TYPE", "")
            t_pos = t.get("POSITION", "")
            t_enabled = t.get("ENABLED", "true").lower() == "true"
            t_name = ""
            for p in t.findall("XFORM_PARM"):
                if p.get("PARM_NAME") == "XFORMER_NAME":
                    t_name = p.get("PARM_VALUE", "")
            out_ports = [p.get("NAME") for p in t.findall("OUTPUT_FEAT")]
            transformers.append(
                {
                    "id": t_id,
                    "name": t_name or t_type,
                    "type": t_type,
                    "position": t_pos,
                    "enabled": t_enabled,
                    "output_ports": out_ports,
                }
            )

        feature_types = []
        for ft in root.findall(".//FEATURE_TYPE"):
            feature_types.append(
                {
                    "id": ft.get("IDENTIFIER", ""),
                    "node_name": ft.get("NODE_NAME", ""),
                    "is_source": ft.get("IS_SOURCE", "false").lower() == "true",
                    "position": ft.get("POSITION", ""),
                    "format": ft.get("KEYWORD", ""),
                }
            )

        links = []
        for link in root.findall(".//FEAT_LINK"):
            links.append(
                {
                    "id": link.get("IDENTIFIER", ""),
                    "source_node": link.get("SOURCE_NODE", ""),
                    "source_port": link.get("SOURCE_PORT_DESC")
                    or link.get("SOURCE_PORT_NAME")
                    or "",
                    "target_node": link.get("TARGET_NODE", ""),
                    "target_port": link.get("TARGET_PORT_DESC")
                    or link.get("TARGET_PORT_NAME")
                    or "",
                    "enabled": link.get("ENABLED", "true").lower() == "true",
                }
            )

        connected_source_nodes = {str(lk["source_node"]) for lk in links}
        unconnected_warnings = []
        for tr in transformers:
            if tr["enabled"] and tr["id"] not in connected_source_nodes:
                unconnected_warnings.append(
                    f"Transformer '{tr['name']}' (ID {tr['id']}) has no connected outgoing ports."
                )

        return {
            "workspace": validated_path.name,
            "total_transformers": len(transformers),
            "total_links": len(links),
            "total_feature_types": len(feature_types),
            "transformers": transformers,
            "feature_types": feature_types,
            "links": links,
            "canvas_warnings": unconnected_warnings,
        }

    def preview_dataset(self, dataset_path: str, limit: int = 10) -> dict[str, Any]:
        """Read and preview features from any dataset produced or consumed by FME."""
        try:
            validated_path = path_guard.validate_path(dataset_path, must_exist=True)
        except Exception as e:
            return {"error": str(e), "features": []}

        bounded_limit = max(1, min(int(limit), 1000))
        ext = validated_path.suffix.lower()

        # Preview SQLite / GeoPackage
        if ext in (".gpkg", ".sqlite", ".db"):
            import sqlite3

            conn: sqlite3.Connection | None = None
            try:
                uri = f"{validated_path.resolve().as_uri()}?mode=ro"
                conn = sqlite3.connect(uri, uri=True)
                cursor = conn.cursor()

                tables: list[str] = []
                if ext == ".gpkg":
                    with contextlib.suppress(sqlite3.Error):
                        cursor.execute("SELECT table_name FROM gpkg_contents")
                        tables = [r[0] for r in cursor.fetchall() if r and r[0]]

                if not tables:
                    cursor.execute(
                        "SELECT name FROM sqlite_master WHERE type='table' "
                        "AND name NOT LIKE 'sqlite_%' "
                        "AND name NOT LIKE 'gpkg_%' "
                        "AND name NOT LIKE 'rtree_%'"
                    )
                    tables = [r[0] for r in cursor.fetchall()]
                if not tables:
                    cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
                    tables = [r[0] for r in cursor.fetchall()]

                table_name = tables[0] if tables else ""
                if not table_name:
                    return {"dataset": validated_path.name, "tables": [], "features": []}

                clean_table = re.sub(r"[^\w]", "", table_name)
                cursor.execute(f"PRAGMA table_info('{clean_table}')")  # nosec B608
                cols = [r[1] for r in cursor.fetchall()]

                cursor.execute(f"SELECT COUNT(*) FROM '{clean_table}'")  # nosec B608
                total_count = cursor.fetchone()[0]

                cursor.execute(f"SELECT * FROM '{clean_table}' LIMIT {bounded_limit}")  # nosec B608
                rows = cursor.fetchall()
                features = []
                for r in rows:
                    features.append(
                        {
                            cols[i]: ("<geometry bytes>" if isinstance(r[i], bytes) else r[i])
                            for i in range(len(cols))
                        }
                    )

                return {
                    "dataset": validated_path.name,
                    "format": "GeoPackage / SQLite",
                    "table": table_name,
                    "total_records": total_count,
                    "preview_limit": bounded_limit,
                    "columns": cols,
                    "sample_features": redaction_engine.redact_data(features),
                }
            finally:
                if conn is not None:
                    with contextlib.suppress(Exception):
                        conn.close()

        # Preview CSV
        if ext in (".csv", ".tsv", ".txt"):
            import csv

            content = _read_fmw_text(validated_path)
            lines = content.splitlines()
            first_line = lines[0] if lines else ""
            delimiter = "\t" if ext == ".tsv" else (";" if ";" in first_line else ",")
            reader = csv.reader(lines, delimiter=delimiter)
            rows = [r for idx, r in enumerate(reader) if idx < bounded_limit + 1]

            headers = rows[0] if rows else []
            data_rows = rows[1:] if len(rows) > 1 else []
            features = [dict(zip(headers, r, strict=False)) for r in data_rows]
            return {
                "dataset": validated_path.name,
                "format": "Delimited Text",
                "columns": headers,
                "preview_limit": bounded_limit,
                "sample_features": redaction_engine.redact_data(features),
            }

        # Preview Excel
        if ext in (".xlsx", ".xls"):
            wb = None
            try:
                import openpyxl  # type: ignore

                wb = openpyxl.load_workbook(str(validated_path), read_only=True)
                ws = wb.active
                if ws is None:
                    return {
                        "dataset": validated_path.name,
                        "format": "Microsoft Excel",
                        "columns": [],
                        "preview_limit": bounded_limit,
                        "sample_features": [],
                    }
                rows = list(ws.iter_rows(values_only=True, max_row=bounded_limit + 1))
                headers = [str(c or "") for c in rows[0]] if rows else []
                features = (
                    [dict(zip(headers, r, strict=False)) for r in rows[1:]] if len(rows) > 1 else []
                )
                return {
                    "dataset": validated_path.name,
                    "format": "Microsoft Excel",
                    "sheet": ws.title,
                    "columns": headers,
                    "preview_limit": bounded_limit,
                    "sample_features": redaction_engine.redact_data(features),
                }
            except ImportError:
                return {
                    "dataset": validated_path.name,
                    "format": "Excel",
                    "error": "openpyxl is not installed; install fme-mcp[spatial] or openpyxl.",
                }
            except Exception as e:
                return {
                    "dataset": validated_path.name,
                    "format": "Excel",
                    "error": redaction_engine.redact_text(str(e)),
                }
            finally:
                if wb is not None:
                    with contextlib.suppress(Exception):
                        wb.close()

        return {"dataset": validated_path.name, "message": f"Preview not implemented for {ext}"}


# Global singleton client
fme_form_client = FMEFormClient()
