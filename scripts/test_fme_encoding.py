"""Cross-platform test verifying FME Python SOURCE_CODE encoding in .fmx and .fmw artifacts."""

from __future__ import annotations

import html
import re
import xml.etree.ElementTree as ET
from pathlib import Path

TOKEN_REPLACEMENTS = [
    ("<space>", " "),
    ("<lf>", "\n"),
    ("<openparen>", "("),
    ("<closeparen>", ")"),
    ("<apos>", "'"),
    ("<comma>", ","),
    ("<openbracket>", "["),
    ("<closebracket>", "]"),
    ("<opencurly>", "{"),
    ("<closecurly>", "}"),
    ("<quote>", '"'),
    ("<backslash>", "\\"),
]


def decode_fme_tokens(encoded: str) -> str:
    """Decode FME mapping-file token encoding into Python source."""
    decoded = encoded
    for token, char in TOKEN_REPLACEMENTS:
        decoded = decoded.replace(token, char)
    return decoded


def extract_mapping_source_code(fme_text: str) -> str:
    """Extract SOURCE_CODE from a single-line or multiline PythonFactory block."""
    match = re.search(
        r"FACTORY_DEF\s+(?:\*|\{\*\})\s+PythonFactory[\s\S]*?\bSOURCE_CODE\s+(?:\{\s*(.*?)\s*\}|(.*?))\s*\\\s*\r?\n\s*OUTPUT\b",
        fme_text,
    )
    if not match:
        raise ValueError("Could not locate PythonFactory SOURCE_CODE block")
    return (match.group(1) if match.group(1) is not None else match.group(2)).strip()


def extract_xml_pythonsource(fme_text: str, root_tag: str) -> str:
    """Extract PYTHONSOURCE from the #! XML header block."""
    xml_lines: list[str] = []
    in_block = False
    for line in fme_text.splitlines():
        if line.startswith("#! <?xml"):
            in_block = True
        if in_block:
            if not line.startswith("#"):
                break
            if line.startswith("#! "):
                xml_lines.append(line[3:])
            elif line.startswith("#!"):
                xml_lines.append(line[2:])
    root = ET.fromstring("\n".join(xml_lines))
    for parm in root.findall(".//XFORM_PARM"):
        if parm.get("PARM_NAME") == "PYTHONSOURCE":
            return html.unescape(parm.get("PARM_VALUE", ""))
    raise ValueError(f"Could not locate PYTHONSOURCE in {root_tag} XML")


def test_encoding() -> bool:
    """Verify and compile encoded Python in MCPConnector.fmx and MCPConnector_Demo.fmw."""
    repo_root = Path(__file__).resolve().parent.parent
    targets = [
        (repo_root / "transformers" / "MCPConnector.fmx", "TRANSFORMER"),
        (repo_root / "examples" / "workbench" / "MCPConnector_Demo.fmw", "WORKSPACE"),
    ]

    for path, root_tag in targets:
        if not path.exists():
            raise FileNotFoundError(f"Expected FME artifact missing: {path}")
        content = path.read_text(encoding="utf-8")

        mapping_src = decode_fme_tokens(extract_mapping_source_code(content))
        xml_src = decode_fme_tokens(extract_xml_pythonsource(content, root_tag))

        compile(mapping_src, f"{path.name}:SOURCE_CODE", "exec")
        compile(xml_src, f"{path.name}:PYTHONSOURCE", "exec")

        if mapping_src != xml_src:
            raise AssertionError(
                f"Mapping SOURCE_CODE and XML PYTHONSOURCE diverged in {path.name}"
            )
        print(f"Verified & compiled {path.relative_to(repo_root)} ({len(mapping_src)} chars)")

    return True


if __name__ == "__main__":
    test_encoding()
