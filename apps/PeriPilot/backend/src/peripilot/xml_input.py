"""Lossless typed serialization of the compiler's YAML deck for Trilinos without YAML."""
from pathlib import Path
import re
import xml.etree.ElementTree as ET

import yaml

# YAML 1.1 safe_load parses scientific notation without a sign (e.g. "1.0e12", "14.90e9")
# as str; coerce those to double except for Boundary Conditions RTC "Value" expressions.
_SCI_NUM_RE = re.compile(r"^[+-]?(?:\d+(?:\.\d*)?|\.\d+)[eE][+-]?\d+$")
_STRING_KEYS = frozenset({
    "Value", "Type", "Input Mesh File", "Output File Type", "Output Format",
    "Output Filename", "Material Model", "Damage Model", "Contact Model",
    "Block Names", "Material", "First Block", "Second Block", "Node Set", "Coordinate",
})


def convert(source: Path, target: Path) -> None:
    data = yaml.safe_load(source.read_text())
    if not isinstance(data, dict) or list(data) != ["Peridigm"]:
        raise ValueError("expected a single Peridigm parameter list")

    def add(parent, values):
        for key, value in values.items():
            if isinstance(value, dict):
                add(ET.SubElement(parent, "ParameterList", name=key), value)
            else:
                if isinstance(value, str) and key not in _STRING_KEYS and _SCI_NUM_RE.match(value.strip()):
                    value = float(value.strip())
                kind = {bool: "bool", int: "int", float: "double", str: "string"}.get(type(value))
                if kind is None:
                    raise ValueError(f"unsupported parameter type: {key}: {type(value)}")
                text = str(value).lower() if isinstance(value, bool) else str(value)
                ET.SubElement(parent, "Parameter", name=key, type=kind, value=text)

    root = ET.Element("ParameterList", name="Peridigm")
    add(root, data["Peridigm"])
    ET.indent(root)
    ET.ElementTree(root).write(target, encoding="utf-8", xml_declaration=True)
