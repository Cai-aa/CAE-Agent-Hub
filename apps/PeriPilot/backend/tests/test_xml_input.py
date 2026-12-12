import xml.etree.ElementTree as ET

import pytest
import yaml

from peripilot.xml_input import convert


def test_xml_keeps_types_expressions_and_nested_values(tmp_path):
    values = {"Bool": True, "Integer": 3, "Double": 3.0, "Expr": "20.0*t*(t<1e-5)",
              "Nested": {"Value": "0.0", "File": "a&b.txt"}}
    src, dst = tmp_path / "input.yaml", tmp_path / "input.xml"
    src.write_text(yaml.safe_dump({"Peridigm": values}))
    convert(src, dst)
    root = ET.parse(dst).getroot()
    assert root.attrib == {"name": "Peridigm"}
    params = {p.get("name"): (p.get("type"), p.get("value")) for p in root.iter("Parameter")}
    assert params == {"Bool": ("bool", "true"), "Integer": ("int", "3"), "Double": ("double", "3.0"),
                      "Expr": ("string", "20.0*t*(t<1e-5)"), "Value": ("string", "0.0"), "File": ("string", "a&b.txt")}


def test_xml_rejects_unsupported_values(tmp_path):
    src = tmp_path / "input.yaml"
    src.write_text("Peridigm:\n  Value: null\n")
    with pytest.raises(ValueError, match="unsupported parameter"):
        convert(src, tmp_path / "input.xml")
