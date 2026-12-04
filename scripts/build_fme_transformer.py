"""Generator for MCPConnector FME Custom Transformer (.fmx)."""

from __future__ import annotations

import argparse
import base64
import json
import os
from pathlib import Path

FME_PYTHON_SOURCE = r"""# MCPConnector FME Custom Transformer Script
# Runs natively inside FME Form's embedded Python. Zero external setup.
import contextlib
import json
import os
import re
import socket
import time

try:
    import fme
except ImportError:
    fme = None

try:
    import fmeobjects
except ImportError:
    fmeobjects = None

MAX_PAYLOAD_BYTES = 512 * 1024  # 512 KiB safety cap

_SENSITIVE_KEY_NAMES = frozenset({
    "password",
    "passwd",
    "pwd",
    "secret",
    "api_key",
    "apikey",
    "token",
    "auth_token",
    "access_token",
    "fme_flow_token",
    "bridge_token",
    "encryption_key",
    "dsn",
    "connection_string",
    "email",
    "mail",
    "phone",
    "tel",
    "mobile",
    "iban",
    "ssn",
    "nir",
})

_SCRUB_PATTERNS = [
    (re.compile(r"Bearer\s+[A-Za-z0-9_.\-+/=]{8,}", re.IGNORECASE), "Bearer [REDACTED_TOKEN]"),
    (
        re.compile(
            r"(api[_-]?key|secret|password|token)\s*[:=]\s*['\"]?([^'\"\s]+)['\"]?",
            re.IGNORECASE,
        ),
        r"\1=[REDACTED]",
    ),
    (re.compile(r"\b(?:\d{4}[-\s]?){3}\d{4}\b"), "[REDACTED_CARD]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,24}\b"), "[REDACTED_EMAIL]"),
]


def _scrub_value(value, depth=0):
    if depth > 16:
        return "[TRUNCATED]"
    if isinstance(value, str):
        out = value
        for pat, repl in _SCRUB_PATTERNS:
            out = pat.sub(repl, out)
        return out
    if isinstance(value, dict):
        cleaned = {}
        for k, v in value.items():
            k_str = str(k)
            if k_str.lower() in _SENSITIVE_KEY_NAMES:
                cleaned[k_str] = "[REDACTED]"
            else:
                cleaned[k_str] = _scrub_value(v, depth + 1)
        return cleaned
    if isinstance(value, (list, tuple)):
        return [_scrub_value(item, depth + 1) for item in value]
    return value


def _lookup_macro(suffix, default=""):
    if fme is None:
        return default
    macros = getattr(fme, "macroValues", None)
    if not isinstance(macros, dict):
        return default
    if suffix in macros and macros[suffix] not in (None, ""):
        return str(macros[suffix])
    ctx = macros.get("WB_CURRENT_CONTEXT") or ""
    if ctx:
        ctx_key = f"{ctx}_{suffix}"
        if ctx_key in macros and macros[ctx_key] not in (None, ""):
            return str(macros[ctx_key])
    for key, val in macros.items():
        if key.endswith(f"_{suffix}") and val not in (None, ""):
            return str(val)
    return default


class MCPConnectorTransformer:
    def __init__(self):
        self.host = "127.0.0.1"
        self.port = self._parse_initial_port()
        self.sock = None
        self.connected = False
        self._init_connection()

    def _parse_initial_port(self):
        raw = _lookup_macro("BRIDGE_PORT", "9877")
        try:
            port = int(raw)
            if 1024 <= port <= 65535:
                return port
        except (TypeError, ValueError):
            pass
        return 9877

    def _init_connection(self):
        self.close()
        if not (1024 <= int(self.port) <= 65535):
            return
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(2.0)
            sock.connect((self.host, self.port))
            self.sock = sock
            self.connected = True
        except Exception:
            self.connected = False
            self.sock = None

    def _send_and_ack(self, msg):
        for attempt in range(2):
            if not self.connected or not self.sock:
                if attempt == 0:
                    self._init_connection()
                if not self.connected or not self.sock:
                    return None, None
            try:
                self.sock.sendall(msg)
                chunks = bytearray()
                while len(chunks) < 65536:
                    part = self.sock.recv(4096)
                    if not part:
                        break
                    chunks.extend(part)
                    if b"\n" in chunks:
                        break
                if not chunks:
                    raise ConnectionResetError("Bridge closed connection without reply")
                line = bytes(chunks).split(b"\n", 1)[0].decode("utf-8", errors="replace")
                parsed = json.loads(line)
                if isinstance(parsed, dict) and parsed.get("status") == "ERROR":
                    return "BRIDGE_ERROR", f"BRIDGE_ERROR: {parsed.get('error', 'unknown')}"
                return "AI_CONNECTED", f"ACK from port {self.port}: {line}"
            except (BrokenPipeError, ConnectionResetError, TimeoutError, OSError) as exc:
                self.close()
                if attempt == 0:
                    self._init_connection()
                    continue
                return "BRIDGE_ERROR", f"BRIDGE_ERROR: {exc}"
            except Exception as exc:
                self.close()
                return "BRIDGE_ERROR", f"BRIDGE_ERROR: {exc}"
        return None, None

    def _emit_rejected(self, feature, action, reason, code):
        feature.setAttribute("_mcp_status", "BRIDGE_ERROR")
        feature.setAttribute("_ai_action_used", action)
        feature.setAttribute("_ai_bridge_port", self.port)
        feature.setAttribute("_ai_response", reason)
        feature.setAttribute("fme_rejection_code", code)
        if hasattr(self, "pyoutput"):
            self.pyoutput(feature)

    def input(self, feature):
        action = (
            feature.getAttribute("_ai_action")
            or _lookup_macro("AI_ACTION", "INSPECT")
            or "INSPECT"
        )
        action = str(action).strip() or "INSPECT"

        port_raw = feature.getAttribute("_ai_bridge_port")
        if port_raw is None or str(port_raw).strip() == "":
            port_raw = _lookup_macro("BRIDGE_PORT", str(self.port))
        try:
            req_port = int(str(port_raw).strip())
            if not (1024 <= req_port <= 65535):
                raise ValueError("port out of range")
        except (TypeError, ValueError):
            self._emit_rejected(
                feature,
                action,
                f"Invalid bridge port '{port_raw}' (expected 1024-65535)",
                "INVALID_BRIDGE_PORT",
            )
            return

        if req_port != self.port:
            self.port = req_port
            self._init_connection()

        feature_type = (
            feature.getFeatureType()
            if hasattr(feature, "getFeatureType")
            else str(feature.getAttribute("fme_feature_type") or "Feature")
        )

        allowed_raw = feature.getAttribute("_ai_allowed_attrs")
        if allowed_raw is None or str(allowed_raw).strip() == "":
            allowed_raw = _lookup_macro("ALLOWED_ATTRIBUTES", "")
        allowed_set = None
        if isinstance(allowed_raw, str) and allowed_raw.strip():
            allowed_set = {a.strip() for a in allowed_raw.split(",") if a.strip()}
        elif isinstance(allowed_raw, (list, tuple, set)):
            allowed_set = {str(a).strip() for a in allowed_raw if str(a).strip()}

        attrs = {}
        if hasattr(feature, "getAllAttributeNames"):
            for name in feature.getAllAttributeNames():
                if name.startswith("fme_") or name.startswith("_mcp_") or name.startswith("_ai_"):
                    continue
                if allowed_set is not None and name not in allowed_set:
                    continue
                val = feature.getAttribute(name)
                if val is not None:
                    attrs[name] = val

        scrubbed_attrs = _scrub_value(attrs)

        params_payload = {
            "event": "feature_process",
            "action": action,
            "feature_type": feature_type,
            "attributes": scrubbed_attrs,
            "timestamp": time.time(),
        }
        token = (
            feature.getAttribute("_ai_bridge_token")
            or _lookup_macro("BRIDGE_TOKEN", "")
            or os.environ.get("FME_MCP_BRIDGE_TOKEN", "")
        )
        if token:
            params_payload["token"] = str(token)

        payload = {
            "jsonrpc": "2.0",
            "method": "fme_feature_event",
            "params": params_payload,
        }

        encoded = (json.dumps(payload, default=str) + "\n").encode("utf-8")
        if len(encoded) > MAX_PAYLOAD_BYTES:
            self._emit_rejected(
                feature,
                action,
                "Feature payload exceeds 512 KiB safety limit",
                "PAYLOAD_TOO_LARGE",
            )
            return

        ack_status, ack_resp = self._send_and_ack(encoded)
        if ack_status == "BRIDGE_ERROR":
            self._emit_rejected(feature, action, ack_resp, "MCP_BRIDGE_ERROR")
            return
        if ack_status == "AI_CONNECTED":
            status = "AI_CONNECTED"
            resp = ack_resp
        else:
            status = "STANDALONE_FME"
            resp = (
                f"Processed via FME Embedded Python (MCP bridge offline on port {self.port})"
            )

        feature.setAttribute("_mcp_status", status)
        feature.setAttribute("_ai_action_used", action)
        feature.setAttribute("_ai_bridge_port", self.port)
        feature.setAttribute("_ai_response", resp)

        if hasattr(self, "pyoutput"):
            self.pyoutput(feature)

    def close(self):
        if self.sock:
            with contextlib.suppress(Exception):
                self.sock.close()
            self.sock = None
            self.connected = False
"""


def encode_mapping_python(text: str) -> str:
    """Encode python code for FME mapping file syntax (SOURCE_CODE)."""
    encoded = text.replace("\\", "<backslash>")
    encoded = encoded.replace("(", "<openparen>").replace(")", "<closeparen>")
    encoded = encoded.replace("[", "<openbracket>").replace("]", "<closebracket>")
    encoded = encoded.replace("{", "<opencurly>").replace("}", "<closecurly>")
    encoded = encoded.replace(" ", "<space>")
    encoded = encoded.replace("\n", "<lf>")
    encoded = encoded.replace(",", "<comma>")
    encoded = encoded.replace("'", "<apos>")
    encoded = encoded.replace('"', "<quote>")
    return encoded


def encode_xml_python(text: str) -> str:
    """Encode python code for XML attribute values (escaped &lt;tags&gt;)."""
    mapping = encode_mapping_python(text)
    encoded = mapping.replace("&", "&amp;")
    encoded = encoded.replace("<", "&lt;").replace(">", "&gt;")
    encoded = encoded.replace('"', "&quot;")
    return encoded


def build_form_b64() -> str:
    """Build valid base64-encoded FORM JSON for FME 2020+ Parameter UI."""
    form_obj = {
        "parameters": [
            {
                "name": "AI_ACTION",
                "prompt": "AI Action:",
                "valueType": "stringEncoded",
                "defaultValue": "INSPECT",
                "type": "choice",
                "validValues": [
                    "INSPECT",
                    "VALIDATE_GEOMETRY",
                    "ANALYZE",
                    "GEOCODE_AUDIT",
                ],
            },
            {
                "name": "BRIDGE_PORT",
                "prompt": "Bridge Port (Default 9877):",
                "valueType": "integer",
                "defaultValue": "9877",
                "type": "text",
            },
            {
                "name": "ALLOWED_ATTRIBUTES",
                "prompt": "Allowed Attributes (comma-separated, blank=all):",
                "valueType": "stringEncoded",
                "defaultValue": "",
                "type": "text",
                "required": False,
            },
            {
                "name": "BRIDGE_TOKEN",
                "prompt": "Bridge Token (Optional):",
                "valueType": "password",
                "defaultValue": "",
                "type": "password",
                "required": False,
            },
        ]
    }
    raw = json.dumps(form_obj, separators=(",", ":")).encode("utf-8")
    return base64.b64encode(raw).decode("ascii")


def build_fmx_content() -> str:
    mapping_py = encode_mapping_python(FME_PYTHON_SOURCE)
    xml_py = encode_xml_python(FME_PYTHON_SOURCE)
    form_b64 = build_form_b64()
    guid = "08e5e6b1-4f32-4759-86ab-590d9841f231"

    return f"""#! <?xml version="1.0" encoding="UTF-8" ?>
#! <TRANSFORMER
# TRANSFORMER_BEGIN MCPConnector,1,Web,{guid},"Linked by Default",No,NO_PARALLELISM,,No,20200,YES,No,,No,
#
# <p style=" margin-top:0px; margin-bottom:0px; margin-left:0px; margin-right:0px;"><b>MCPConnector</b> connects FME Workbench directly to AI Agents &amp; MCP Servers (Claude, Antigravity, Cursor, ChatGPT). Runs entirely within FME Form's embedded Python runtime - no external Python installation required.</p>
# TRANSFORMER_END
#!   ARCGIS_COMPATIBILITY="ARCGIS_AUTO"
#!   ATTR_TYPE_ENCODING="SDF"
#!   BLOCKED_LOOPING="No"
#!   CATEGORY="Web"
#!   DESCRIPTION="&#10;&lt;p&gt;Connects FME Workbench directly to AI Agents and MCP servers using FME embedded Python.&lt;/p&gt;"
#!   DOC_EXTENTS="1200 450"
#!   DOC_TOP_LEFT="0 0"
#!   EXPLICIT_BOOKMARK_ORDER="false"
#!   FME_BUILD_NUM="20200"
#!   FME_DOCUMENT_GUID="{guid}"
#!   FME_LINKED_TRANSFORMER_VERSION="1"
#!   FME_NAMES_ENCODING="UTF-8"
#!   FME_PROCESS_COUNT="NO_PARALLELISM"
#!   FME_PROCESS_GROUPS_ORDERED="No"
#!   FME_SERVER_SERVICES=""
#!   FMX_ATTRIBUTE_PROPOGATION_MODE="AUTO"
#!   FMX_INSERT_MODE="Linked by Default"
#!   ITERATION_COUNT_ATTR=""
#!   LAST_SAVE_BUILD="FME(R) 2020.0.0.0 (20200310 - Build 20200 - WIN64)"
#!   LAST_SAVE_DATE="2025-11-20T12:00:00"
#!   MAX_LOOP_ITERATIONS=""
#!   PYTHON_COMPATIBILITY="38+"
#!   TITLE="MCPConnector"
#!   WORKSPACE_VERSION="1"
#!   XFORM_DEPRECATED="No"
#!   ZOOM_SCALE="100"
#! >
#! <DATASETS>
#! </DATASETS>
#! <DATA_TYPES>
#! </DATA_TYPES>
#! <GEOM_TYPES>
#! </GEOM_TYPES>
#! <FEATURE_TYPES>
#! </FEATURE_TYPES>
#! <FMESERVER>
#! </FMESERVER>
#! <GLOBAL_PARAMETERS>
#! <GLOBAL_PARAMETER
#!   GUI_LINE="GUI CHOICE_OR_ATTR AI_ACTION INSPECT%VALIDATE_GEOMETRY%ANALYZE%GEOCODE_AUDIT AI Action:"
#!   DEFAULT_VALUE="INSPECT"
#!   IS_STAND_ALONE="true"
#! />
#! <GLOBAL_PARAMETER
#!   GUI_LINE="GUI INTEGER BRIDGE_PORT Bridge Port (Default 9877):"
#!   DEFAULT_VALUE="9877"
#!   IS_STAND_ALONE="true"
#! />
#! <GLOBAL_PARAMETER
#!   GUI_LINE="GUI OPTIONAL TEXT_EDIT_OR_ATTR ALLOWED_ATTRIBUTES Allowed Attributes (comma-separated, blank=all):"
#!   DEFAULT_VALUE=""
#!   IS_STAND_ALONE="true"
#! />
#! <GLOBAL_PARAMETER
#!   GUI_LINE="GUI OPTIONAL PASSWORD BRIDGE_TOKEN Bridge Token (Optional):"
#!   DEFAULT_VALUE=""
#!   IS_STAND_ALONE="true"
#! />
#! </GLOBAL_PARAMETERS>
#! <USER_PARAMETERS
#!   FORM="{form_b64}"
#! >
#! <PARAMETER_INFO>
#!     <INFO NAME="AI_ACTION"
#!   DEFAULT_VALUE="INSPECT"
#!   SCOPE="DEPENDENT"
#!   GENERATED_GUI_LINE="true"
#!   GUI_LINE="GUI CHOICE_OR_ATTR AI_ACTION INSPECT%VALIDATE_GEOMETRY%ANALYZE%GEOCODE_AUDIT AI Action:"
#! />
#!     <INFO NAME="BRIDGE_PORT"
#!   DEFAULT_VALUE="9877"
#!   SCOPE="DEPENDENT"
#!   GENERATED_GUI_LINE="true"
#!   GUI_LINE="GUI INTEGER BRIDGE_PORT Bridge Port (Default 9877):"
#! />
#!     <INFO NAME="ALLOWED_ATTRIBUTES"
#!   DEFAULT_VALUE=""
#!   SCOPE="DEPENDENT"
#!   GENERATED_GUI_LINE="true"
#!   GUI_LINE="GUI OPTIONAL TEXT_EDIT_OR_ATTR ALLOWED_ATTRIBUTES Allowed Attributes (comma-separated, blank=all):"
#! />
#!     <INFO NAME="BRIDGE_TOKEN"
#!   DEFAULT_VALUE=""
#!   SCOPE="DEPENDENT"
#!   GENERATED_GUI_LINE="true"
#!   GUI_LINE="GUI OPTIONAL PASSWORD BRIDGE_TOKEN Bridge Token (Optional):"
#! />
#! </PARAMETER_INFO>
#! </USER_PARAMETERS>
#! <COMMENTS>
#! </COMMENTS>
#! <TRANSFORMERS>
#! <TRANSFORMER
#!   IDENTIFIER="1"
#!   TYPE="PythonCaller"
#!   VERSION="4"
#!   POSITION="500 200"
#!   BOUNDING_RECT="500 200 450 65"
#!   ORDER="500000000000001"
#!   PARMS_EDITED="true"
#!   ENABLED="true"
#!   LAST_PARM_EDIT="20200"
#! >
#!     <OUTPUT_FEAT NAME="OUTPUT"/>
#!     <FEAT_COLLAPSED COLLAPSED="0"/>
#!     <XFORM_ATTR ATTR_NAME="_mcp_status" IS_USER_CREATED="false" FEAT_INDEX="0" />
#!     <XFORM_ATTR ATTR_NAME="_ai_action_used" IS_USER_CREATED="false" FEAT_INDEX="0" />
#!     <XFORM_ATTR ATTR_NAME="_ai_bridge_port" IS_USER_CREATED="false" FEAT_INDEX="0" />
#!     <XFORM_ATTR ATTR_NAME="_ai_response" IS_USER_CREATED="false" FEAT_INDEX="0" />
#!     <XFORM_PARM PARM_NAME="NEW_ATTRIBUTES" PARM_VALUE="_mcp_status _ai_action_used _ai_bridge_port _ai_response"/>
#!     <XFORM_PARM PARM_NAME="PYTHONSOURCE" PARM_VALUE="{xml_py}"/>
#!     <XFORM_PARM PARM_NAME="PYTHONSYMBOL" PARM_VALUE="MCPConnectorTransformer"/>
#!     <XFORM_PARM PARM_NAME="XFORMER_NAME" PARM_VALUE="MCPConnector_Caller"/>
#! </TRANSFORMER>
#! <TRANSFORMER
#!   IDENTIFIER="2"
#!   TYPE="Tester"
#!   VERSION="2"
#!   POSITION="780 200"
#!   BOUNDING_RECT="780 200 350 65"
#!   ORDER="500000000000002"
#!   PARMS_EDITED="true"
#!   ENABLED="true"
#!   LAST_PARM_EDIT="20200"
#! >
#!     <OUTPUT_FEAT NAME="PASSED"/>
#!     <FEAT_COLLAPSED COLLAPSED="0"/>
#!     <OUTPUT_FEAT NAME="FAILED"/>
#!     <FEAT_COLLAPSED COLLAPSED="0"/>
#!     <XFORM_PARM PARM_NAME="BOOL_OP" PARM_VALUE="OR"/>
#!     <XFORM_PARM PARM_NAME="TEST_CLAUSE" PARM_VALUE="TEST &lt;at&gt;Value&lt;openparen&gt;_mcp_status&lt;closeparen&gt; = BRIDGE_ERROR"/>
#!     <XFORM_PARM PARM_NAME="XFORMER_NAME" PARM_VALUE="MCPConnector_StatusRouter"/>
#! </TRANSFORMER>
#! </TRANSFORMERS>
#! <SUBDOCUMENT_IOS>
#! <SUBDOCUMENT_IO
#!   IDENTIFIER="10"
#!   NAME="Input"
#!   POSITION="100 200"
#!   BOUNDING_RECT="100 200 431 71"
#!   COLLAPSED="true"
#!   PUBLISHED="true"
#!   IS_SOURCE="true"
#!   ATTR_MODE="0"
#! >
#! </SUBDOCUMENT_IO>
#! <SUBDOCUMENT_IO
#!   IDENTIFIER="11"
#!   NAME="Output"
#!   POSITION="1050 150"
#!   BOUNDING_RECT="1050 150 431 71"
#!   COLLAPSED="true"
#!   IS_SOURCE="false"
#!   ATTR_MODE="0"
#! >
#! </SUBDOCUMENT_IO>
#! <SUBDOCUMENT_IO
#!   IDENTIFIER="12"
#!   NAME="&lt;Rejected&gt;"
#!   POSITION="1050 320"
#!   BOUNDING_RECT="1050 320 431 71"
#!   COLLAPSED="true"
#!   IS_SOURCE="false"
#!   ATTR_MODE="1"
#! >
#!     <XFORM_ATTR ATTR_NAME="fme_rejection_code" />
#! </SUBDOCUMENT_IO>
#! </SUBDOCUMENT_IOS>
#! <FEAT_LINKS>
#! <FEAT_LINK
#!   IDENTIFIER="20"
#!   SOURCE_NODE="10"
#!   TARGET_NODE="1"
#!   SOURCE_PORT_DESC="0"
#!   TARGET_PORT_DESC="fi 0 "
#!   ENABLED="true"
#!   EXECUTION_IDX="0"
#!   HIDDEN="false"
#! />
#! <FEAT_LINK
#!   IDENTIFIER="21"
#!   SOURCE_NODE="1"
#!   TARGET_NODE="2"
#!   SOURCE_PORT_DESC="fo 0 OUTPUT"
#!   TARGET_PORT_DESC="fi 0 "
#!   ENABLED="true"
#!   EXECUTION_IDX="0"
#!   HIDDEN="false"
#! />
#! <FEAT_LINK
#!   IDENTIFIER="22"
#!   SOURCE_NODE="2"
#!   TARGET_NODE="11"
#!   SOURCE_PORT_DESC="fo 1 FAILED"
#!   TARGET_PORT_DESC="0"
#!   ENABLED="true"
#!   EXECUTION_IDX="0"
#!   HIDDEN="false"
#! />
#! <FEAT_LINK
#!   IDENTIFIER="23"
#!   SOURCE_NODE="2"
#!   TARGET_NODE="12"
#!   SOURCE_PORT_DESC="fo 0 PASSED"
#!   TARGET_PORT_DESC="0"
#!   ENABLED="true"
#!   EXECUTION_IDX="0"
#!   HIDDEN="false"
#! />
#! </FEAT_LINKS>
#! </TRANSFORMER>
# ============================================================================
FME_PYTHON_VERSION 38+
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_AI_ACTION INSPECT
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_AI_ACTION$encode INSPECT
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_BRIDGE_PORT 9877
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_BRIDGE_PORT$encode 9877
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_ALLOWED_ATTRIBUTES
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_ALLOWED_ATTRIBUTES$encode
DEFAULT_MACRO $(MCPConnector_WORKSPACE_NAME)_BRIDGE_TOKEN
DEFAULT_MACRO WB_CURRENT_CONTEXT
DEFAULT_MACRO MCPConnector_WORKSPACE_NAME ""
INCLUDE [puts {{MACRO WB_OLD_CONTEXT_$(MCPConnector_WORKSPACE_NAME) $(WB_CURRENT_CONTEXT)}}; \\
         puts {{MACRO WB_CURRENT_CONTEXT $(MCPConnector_WORKSPACE_NAME)}}]

FACTORY_DEF * TeeFactory \\
   FACTORY_NAME "$(MCPConnector_WORKSPACE_NAME)_Input_Splitter" \\
   INPUT FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Input" \\
   OUTPUT FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Python_Input" \\
   "@EvaluateExpression(ATTR_CREATE_EXPR_PROPAGATE_MISSING_FDIV_TYPED,_ai_action,$($(MCPConnector_WORKSPACE_NAME)_AI_ACTION$encode),UTF8,$(MCPConnector_WORKSPACE_NAME)_Input_Splitter)" \\
   "@EvaluateExpression(ATTR_CREATE_EXPR_PROPAGATE_MISSING_FDIV_TYPED,_ai_bridge_port,$($(MCPConnector_WORKSPACE_NAME)_BRIDGE_PORT$encode),UTF8,$(MCPConnector_WORKSPACE_NAME)_Input_Splitter)" \\
   "@EvaluateExpression(ATTR_CREATE_EXPR_PROPAGATE_MISSING_FDIV_TYPED,_ai_allowed_attrs,$($(MCPConnector_WORKSPACE_NAME)_ALLOWED_ATTRIBUTES$encode),UTF8,$(MCPConnector_WORKSPACE_NAME)_Input_Splitter)"

FACTORY_DEF * PythonFactory \\
   FACTORY_NAME "$(MCPConnector_WORKSPACE_NAME)_MCPConnector_Caller" \\
   INPUT FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Python_Input" \\
   SYMBOL_NAME MCPConnectorTransformer \\
   PYTHON_NAMESPACE FMEOBJECTS \\
   SOURCE_CODE {mapping_py} \\
   OUTPUT PYOUTPUT FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Python_Output"

FACTORY_DEF * TestFactory \\
   FACTORY_NAME "$(MCPConnector_WORKSPACE_NAME)_StatusRouter" \\
   INPUT FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Python_Output" \\
   TEST @EvaluateExpression(STRING_ENCODED,<at>Value<openparen>_mcp_status<closeparen>,$(MCPConnector_WORKSPACE_NAME)_StatusRouter) = BRIDGE_ERROR ENCODED \\
   BOOLEAN_OPERATOR OR \\
   OUTPUT PASSED FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_<Rejected>" \\
   OUTPUT FAILED FEATURE_TYPE "$(MCPConnector_WORKSPACE_NAME)_Output"

INCLUDE [puts {{MACRO WB_CURRENT_CONTEXT $(WB_OLD_CONTEXT_$(MCPConnector_WORKSPACE_NAME))}}]
"""


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Generate MCPConnector.fmx custom transformer.")
    parser.add_argument(
        "--deploy",
        action="store_true",
        help="Optionally copy generated .fmx to FME_USER_TRANSFORMERS directory.",
    )
    args = parser.parse_args(argv)

    repo_root = Path(__file__).resolve().parent.parent
    transformers_dir = repo_root / "transformers"
    transformers_dir.mkdir(parents=True, exist_ok=True)

    fmx_file = transformers_dir / "MCPConnector.fmx"
    content = build_fmx_content()
    fmx_file.write_text(content, encoding="utf-8")
    print(f"Generated: {fmx_file} ({len(content)} bytes)")

    if args.deploy:
        deploy_dir_env = os.environ.get("FME_USER_TRANSFORMERS", "").strip()
        if not deploy_dir_env:
            print("Skipping deploy: FME_USER_TRANSFORMERS environment variable is not set.")
            return
        target_dir = Path(deploy_dir_env)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / "MCPConnector.fmx"
        target.write_text(content, encoding="utf-8")
        print(f"Deployed: {target}")


if __name__ == "__main__":
    main()
