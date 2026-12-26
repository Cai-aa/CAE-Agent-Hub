"""M1 CaseSpec: field values with source and status, draft/frozen revisions. Pure functions on dicts."""
from __future__ import annotations

import copy
import hashlib
import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import jsonschema

from . import profile
from .errors import PeriError

SOURCES = ("user", "derived", "recommended_confirmed", "profile_default")
STATUSES = ("confirmed", "assumed", "unknown")
GEOMETRY_KEYS = {"box": ("Lx", "Ly", "Lz"), "two_point": ("L",), "impact": ("Lx", "Ly", "Lz", "tilt")}


G0_NOT_APPLICABLE = "not required: no damage model (G0 only enters s0, R-CAL-01)"


def unknown() -> dict:
    return {"value": None, "source": None, "status": "unknown"}


def new(spec_id: str, profile_name: str = profile.NAME) -> dict:
    spec = {
        "spec_id": spec_id, "revision": 1, "parent_revision": None, "status": "draft",
        "profile": profile_name, "frozen_hash": None,
        "protected": {
            "geometry": {"type": unknown()},
            "precrack": unknown(),
            "material": {k: unknown() for k in ("rho", "E", "nu", "G0")},
            "model": {k: unknown() for k in ("constitutive", "influence", "damage", "horizon", "s0")},
            "loading": [], "constraints": [],
            "qoi": unknown(), "acceptance": unknown(),
        },
        "numerics": {k: unknown() for k in ("h", "dt_safety", "dt_fixed", "t_final", "output_every")},
        "env": {k: unknown() for k in ("peridigm_build", "mpi_ranks")},
    }
    if profile_name == profile.IMPACT_NAME:
        spec["protected"]["model"]["calibration"] = unknown()
        spec["protected"]["material"]["ft"] = unknown()
        spec["protected"]["striker"] = {k: unknown() for k in ("shape", "size", "rho", "E", "nu")}
        spec["protected"]["contact"] = {k: unknown() for k in ("radius", "spring_constant", "friction")}
    validate(spec)
    return spec


@lru_cache(maxsize=1)
def _schema() -> dict:
    return json.loads((Path(__file__).with_name("schema") / "casespec.schema.json").read_text())


def validate(spec: dict) -> None:
    try:
        jsonschema.validate(spec, _schema())
    except jsonschema.ValidationError as e:
        raise PeriError("SPEC_SCHEMA", f"{'/'.join(map(str, e.absolute_path))}: {e.message}") from None


_PATH = re.compile(r"^(protected|numerics|env)(\.[A-Za-z0-9_]+|\[(\d+|\+)\])+$")


def _split(path: str) -> list[str | int]:
    if not _PATH.match(path):
        raise PeriError("SPEC_BAD_PATH", path)
    parts: list[str | int] = []
    for name, idx in re.findall(r"\.?([A-Za-z0-9_]+)|\[(\d+|\+)\]", path):
        parts.append(name if name else ("+" if idx == "+" else int(idx)))
    return parts


def get(spec: dict, path: str) -> dict:
    node: Any = spec
    for p in _split(path):
        try:
            node = node[p]
        except (KeyError, IndexError, TypeError):
            raise PeriError("SPEC_BAD_PATH", path) from None
    return node


def set_field(spec: dict, path: str, value: Any, source: str, status: str = "confirmed",
              rule: str | None = None, unit: str | None = None, note: str | None = None,
              quote: str | None = None) -> dict:
    """Return a new draft with the leaf at `path` replaced. `[+]` appends to loading/constraints."""
    if spec["status"] != "draft":
        raise PeriError("SPEC_NOT_DRAFT", f"{spec['spec_id']} rev {spec['revision']} is frozen; revise first")
    if source not in SOURCES:
        raise PeriError("SPEC_SCHEMA", f"source must be one of {SOURCES}")
    if status not in STATUSES or status == "unknown":
        raise PeriError("SPEC_SCHEMA", "set_field status must be confirmed or assumed")
    if source == "derived" and not rule:
        raise PeriError("SPEC_SCHEMA", "derived values must name their rule")
    leaf = {"value": value, "source": source, "status": status}
    for k, v in (("rule", rule), ("unit", unit), ("note", note), ("quote", quote)):
        if v is not None:
            leaf[k] = v
    out = copy.deepcopy(spec)
    parts = _split(path)
    parent: Any = out
    for p in parts[:-1]:
        try:
            parent = parent[p]
        except (KeyError, IndexError, TypeError):
            raise PeriError("SPEC_BAD_PATH", path) from None
    last = parts[-1]
    if last == "+":
        if not isinstance(parent, list):
            raise PeriError("SPEC_BAD_PATH", path)
        parent.append(leaf)
    elif isinstance(parent, list):
        if not isinstance(last, int) or last >= len(parent):
            raise PeriError("SPEC_BAD_PATH", path)
        parent[last] = leaf
    else:
        allow_new = parts[:2] == ["protected", "geometry"]
        if not isinstance(parent, dict) or (last not in parent and not allow_new):
            raise PeriError("SPEC_BAD_PATH", path)
        parent[last] = leaf
    validate(out)
    return out


def derive(spec: dict) -> dict:
    """Fill derived leaves. s0 follows R-CAL-01 (status taken from the profile formula: assumed). G0 only enters s0, so
    with no damage model an unknown G0 is marked not applicable (and reset to unknown if damage is switched back on)."""
    out = copy.deepcopy(spec)
    m, mat = out["protected"]["model"], out["protected"]["material"]
    if m["damage"]["value"] == "none" and mat["G0"]["status"] == "unknown":
        mat["G0"] = {"value": None, "source": "derived", "status": "confirmed", "rule": "R-CAL-01",
                     "note": G0_NOT_APPLICABLE}
    elif m["damage"]["value"] != "none" and mat["G0"]["source"] == "derived":
        mat["G0"] = unknown()
    if m["s0"]["source"] in (None, "derived"):
        dmg = m["damage"]["value"]
        if dmg == "none":
            m["s0"] = {"value": None, "source": "derived", "status": "confirmed", "rule": "R-CAL-01",
                       "note": "no damage model"}
        elif dmg == "critical_stretch" and all(mat[k]["status"] != "unknown" for k in ("E", "nu", "G0")) \
                and m["horizon"]["status"] != "unknown":
            if m.get("calibration", {}).get("value") == "strength":
                s0, why = profile.s0_from_strength(mat["ft"]["value"], mat["E"]["value"]), profile.S0_STRENGTH
            else:
                s0, why = profile.s0_from_G0(mat["G0"]["value"], mat["E"]["value"], mat["nu"]["value"], m["horizon"]["value"]), \
                    profile.S0_FORMULA["expression"]
            m["s0"] = {"value": s0, "source": "derived", "status": profile.S0_FORMULA["status"],
                       "rule": "R-CAL-01", "unit": "1", "note": why}
    validate(out)
    return out


def _leaves(spec: dict):
    def walk(node, path):
        if isinstance(node, dict) and "status" in node and "value" in node:
            yield path, node
        elif isinstance(node, dict):
            for k, v in node.items():
                yield from walk(v, f"{path}.{k}")
        elif isinstance(node, list):
            for i, v in enumerate(node):
                yield from walk(v, f"{path}[{i}]")
    for group in ("protected", "numerics", "env"):
        yield from walk(spec[group], group)


def gaps(spec: dict) -> list[dict]:
    """Unknown or missing leaves, protected first (physics > model > QoI > numerics > env)."""
    out = [{"path": p, "group": p.split(".")[0]} for p, leaf in _leaves(spec) if leaf["status"] == "unknown"]
    pr = spec["protected"]
    gtype = pr["geometry"]["type"]["value"]
    for k in GEOMETRY_KEYS.get(gtype, ()):
        if k not in pr["geometry"]:
            out.append({"path": f"protected.geometry.{k}", "group": "protected"})
    if not pr["loading"]:
        out.append({"path": "protected.loading", "group": "protected"})
    order = {"protected": 0, "numerics": 1, "env": 2}
    return sorted(out, key=lambda g: order[g["group"]])


def assumed(spec: dict) -> list[str]:
    return [p for p, leaf in _leaves(spec) if leaf["status"] == "assumed"]


def spec_hash(spec: dict) -> str:
    body = {k: v for k, v in spec.items() if k not in ("frozen_hash", "status")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def freeze(spec: dict) -> dict:
    if spec["status"] != "draft":
        raise PeriError("SPEC_NOT_DRAFT", "already frozen")
    out = derive(spec)
    missing = [g["path"] for g in gaps(out) if g["group"] == "protected"]
    if missing:
        raise PeriError("SPEC_UNKNOWN_PROTECTED", ", ".join(missing), fields=missing)
    out["status"] = "frozen"
    out["frozen_hash"] = spec_hash(out)
    validate(out)
    return out


def revise(spec: dict) -> dict:
    if spec["status"] != "frozen":
        raise PeriError("SPEC_NOT_FROZEN", "only a frozen spec can be revised")
    out = copy.deepcopy(spec)
    out.update(status="draft", parent_revision=spec["revision"], revision=spec["revision"] + 1, frozen_hash=None)
    return out


def require_frozen(spec: dict) -> None:
    if spec["status"] != "frozen" or spec["frozen_hash"] != spec_hash(spec):
        raise PeriError("SPEC_NOT_FROZEN", "spec is not frozen or was edited after freezing")


def value(spec: dict, path: str) -> Any:
    return get(spec, path)["value"]


def load(path: str | Path) -> dict:
    spec = json.loads(Path(path).read_text())
    validate(spec)
    return spec


def save(spec: dict, path: str | Path) -> Path:
    validate(spec)
    p = Path(path)
    p.write_text(json.dumps(spec, indent=1, sort_keys=False) + "\n")
    return p
