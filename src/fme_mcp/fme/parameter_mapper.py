"""Maps FME published parameters to strict JSON Schema specifications."""

from __future__ import annotations

from typing import Any

_INTEGER_TYPES = frozenset(
    {"INTEGER", "INT", "SMALLINT", "BIGINT", "INTEGER_OR_ATTR", "RANGE_SLIDER"}
)
_NUMBER_TYPES = frozenset({"FLOAT", "REAL", "DOUBLE", "NUMBER", "FLOAT_OR_ATTR"})
_BOOLEAN_TYPES = frozenset({"BOOLEAN", "BOOL", "CHECKBOX"})
_URI_TYPES = frozenset(
    {
        "FILENAME",
        "FILENAME_EXISTING",
        "FILENAME_MUSTEXIST",
        "FILENAME_MUSTNOTEXIST",
        "DIRNAME",
        "DIRNAME_MUSTEXIST",
        "DIRNAME_SRC",
        "FILE",
        "MULTIFILE",
    }
)
_CHOICE_TYPES = frozenset(
    {
        "CHOICE",
        "LOOKUP",
        "LOOKUP_CHOICE",
        "ENUM",
        "CHOICE_OR_ALIAS",
        "LISTBOX",
        "ACTIVECHOICE",
        "TEXT_EDIT_OR_CHOICE",
    }
)
_STRING_TYPES = frozenset({"TEXT", "TEXT_EDIT", "TEXT_OR_ATTR", "COORDSYS", "COLOR", "STRING"})


def _coerce_default(value: Any, json_type: str) -> Any:
    """Coerce raw FME string default values to match the target JSON Schema type."""
    if value is None or value == "":
        return None
    if json_type == "integer":
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, int):
            return value
        try:
            return int(value)
        except (TypeError, ValueError):
            try:
                return int(float(str(value)))
            except (TypeError, ValueError):
                return value
    if json_type == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    if json_type == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            return bool(value)
        lowered = str(value).strip().lower()
        if lowered in ("true", "yes", "1", "on"):
            return True
        if lowered in ("false", "no", "0", "off"):
            return False
        return value
    return value


def map_fme_param_to_json_schema(
    param_name: str,
    param_type: str,
    default_value: Any = None,
    label: str = "",
    optional: bool = False,
    choices: list[Any] | None = None,
) -> dict[str, Any]:
    """Convert an FME published parameter into an OpenAPI/JSON Schema property."""
    fme_type = (param_type or "").strip().upper()
    if fme_type.startswith("OPTIONAL "):
        optional = True
        fme_type = fme_type.removeprefix("OPTIONAL ").strip()

    schema: dict[str, Any] = {
        "title": label or param_name,
        "description": f"FME Published Parameter ({fme_type or 'STRING'})"
        + (f": {label}" if label else ""),
        "x-fme-optional": optional,
    }

    if fme_type in _INTEGER_TYPES:
        schema["type"] = "integer"
    elif fme_type in _NUMBER_TYPES:
        schema["type"] = "number"
    elif fme_type in _BOOLEAN_TYPES:
        schema["type"] = "boolean"
    elif fme_type in _URI_TYPES:
        schema["type"] = "string"
        schema["format"] = "uri-reference"
    elif fme_type == "PASSWORD":
        schema["type"] = "string"
        schema["format"] = "password"
    elif fme_type == "DATE":
        schema["type"] = "string"
        schema["format"] = "date"
    elif fme_type in ("DATETIME", "DATE_TIME"):
        schema["type"] = "string"
        schema["format"] = "date-time"
    elif fme_type in _CHOICE_TYPES:
        schema["type"] = "string"
        if choices:
            schema["enum"] = list(choices)
    elif fme_type in _STRING_TYPES or not fme_type:
        schema["type"] = "string"
    else:
        schema["type"] = "string"

    coerced_default = _coerce_default(default_value, schema["type"])
    if coerced_default is not None:
        schema["default"] = coerced_default

    return schema
