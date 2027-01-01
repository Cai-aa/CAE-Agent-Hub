"""Peridigm input deck as a plain nested dict (a Teuchos ParameterList).

A Deck maps a parameter name to a scalar or to a nested Deck. The Python type
of a scalar is its Teuchos type: bool -> bool, int -> int, float -> double,
str -> string. That makes XML, YAML, and JSON forms lossless with no wrapper type.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Union

import yaml

from .errors import PeriError

Scalar = Union[bool, int, float, str]
Deck = dict  # dict[str, Scalar | Deck], insertion-ordered

_FROM_XML = {
    "bool": lambda s: s.strip().lower() == "true",
    "int": int,
    "double": float,
    "string": str,
}


def teuchos_type(v: Scalar) -> str:
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int):
        return "int"
    if isinstance(v, float):
        return "double"
    if isinstance(v, str):
        return "string"
    raise TypeError(f"unsupported parameter value {v!r} ({type(v).__name__})")


def _xml_to_deck(el: ET.Element) -> Deck:
    out: Deck = {}
    for child in el:
        name = child.get("name")
        if child.tag == "ParameterList":
            out[name] = _xml_to_deck(child)
        elif child.tag == "Parameter":
            t = child.get("type")
            if t not in _FROM_XML:
                raise ValueError(f"parameter {name!r}: unsupported type {t!r}")
            out[name] = _FROM_XML[t](child.get("value", ""))
        else:
            raise ValueError(f"unexpected XML element <{child.tag}>")
    return out


def loads_xml(text: str) -> Deck:
    root = ET.fromstring(text)
    if root.tag != "ParameterList":
        raise ValueError("root element must be <ParameterList>")
    return _xml_to_deck(root)


def _fmt(v: Scalar) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    return repr(v) if isinstance(v, float) else str(v)


def dumps_xml(deck: Deck) -> str:
    def emit(d: Deck, indent: int, lines: list[str]) -> None:
        pad = "  " * indent
        for k, v in d.items():
            if isinstance(v, dict):
                lines.append(f'{pad}<ParameterList name="{_esc(k)}">')
                emit(v, indent + 1, lines)
                lines.append(f"{pad}</ParameterList>")
            else:
                lines.append(
                    f'{pad}<Parameter name="{_esc(k)}" type="{teuchos_type(v)}" value="{_esc(_fmt(v))}"/>'
                )

    lines = ["<ParameterList>"]
    emit(deck, 1, lines)
    lines.append("</ParameterList>")
    return "\n".join(lines) + "\n"


def _esc(s: str) -> str:
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;").replace(">", "&gt;")


class _Loader(yaml.SafeLoader):
    """YAML 1.1 reads `130.0e9` as a string; Teuchos reads it as a double."""


_Loader.add_implicit_resolver(
    "tag:yaml.org,2002:float",
    re.compile(r"^[-+]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][-+]?\d+)?$|^[-+]?\d+[eE][-+]?\d+$"),
    list("-+0123456789."),
)
# The float resolver above also matches plain integers; put int back first.
_Loader.yaml_implicit_resolvers = {
    k: sorted(v, key=lambda r: r[0] != "tag:yaml.org,2002:int") for k, v in _Loader.yaml_implicit_resolvers.items()
}


# Teuchos accepts escapes such as `\{` inside double quotes; YAML does not.
_LENIENT_ESCAPE = re.compile(r"\\([^0abtnvfre \"/\\N_LPxuU])")


def loads_yaml(text: str) -> Deck:
    data = yaml.load(_LENIENT_ESCAPE.sub(r"\1", text), Loader=_Loader)
    if not (isinstance(data, dict) and list(data) == ["Peridigm"]):
        raise ValueError("Peridigm YAML must have a single top-level key 'Peridigm'")
    return _check(data["Peridigm"], ())


def _check(d: dict, path: tuple) -> Deck:
    for k, v in d.items():
        if isinstance(v, dict):
            _check(v, path + (k,))
        else:
            teuchos_type(v)
    return d


class _Dumper(yaml.SafeDumper):
    pass


_Dumper.add_representer(str, lambda dm, s: dm.represent_scalar("tag:yaml.org,2002:str", s, style='"'))


def dumps_yaml(deck: Deck) -> str:
    return yaml.dump({"Peridigm": deck}, Dumper=_Dumper, sort_keys=False, default_flow_style=False, width=float("inf"))


def beside(folder: str | Path, name) -> Path:
    """The file `name` of a deck in `folder`. A deck may name only files below its own folder: absolute paths, `..` and
    links that lead outside are refused, so that a deck can neither read nor overwrite anything else."""
    folder, name = Path(folder), str(name)
    p = folder / name
    if Path(name).is_absolute() or ".." in Path(name).parts or not p.resolve().is_relative_to(folder.resolve()):
        raise PeriError("USAGE", f"the deck names a file outside its own folder: {name!r}; put the file next to the deck and use its plain name")
    return p


def load(path: str | Path) -> Deck:
    p = Path(path)
    text = p.read_text()
    return loads_yaml(text) if p.suffix in (".yaml", ".yml") else loads_xml(text)


def save(deck: Deck, path: str | Path) -> Path:
    p = Path(path)
    p.write_text(dumps_yaml(deck) if p.suffix in (".yaml", ".yml") else dumps_xml(deck))
    return p


def walk(deck: Deck, path: tuple = ()):
    """Yield (path, value) for every scalar parameter."""
    for k, v in deck.items():
        if isinstance(v, dict):
            yield from walk(v, path + (k,))
        else:
            yield path + (k,), v
