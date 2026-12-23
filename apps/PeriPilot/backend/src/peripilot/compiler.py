"""M4: frozen CaseSpec -> Peridigm YAML, point set, node sets; then read the files back into a manifest.

The read-back parses only what was written to disk; M3 compares that manifest with the spec.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from pathlib import Path

import numpy as np
import yaml

from . import casespec as cs, geometry, impact, profile
from .deck import load as load_deck
from .errors import PeriError

INPUT = "input.yaml"
POINTS = "points.txt"
OUTPUT_BASE = "out"
AXES = {"x": 0, "y": 1, "z": 2}


def sha256_file(p: str | Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def input_hash(files: dict[str, str]) -> str:
    return hashlib.sha256(json.dumps(sorted(files.items())).encode()).hexdigest()


def _v(spec, path):
    return cs.value(spec, path)


def points_of(spec: dict) -> tuple[np.ndarray, float]:
    g = spec["protected"]["geometry"]
    h = _v(spec, "numerics.h")
    if g["type"]["value"] == "box":
        P = geometry.box_lattice(g["Lx"]["value"], g["Ly"]["value"], g["Lz"]["value"], h)
    elif g["type"]["value"] == "two_point":
        L = g["L"]["value"]
        P = np.array([[-L / 2, 0.0, 0.0], [L / 2, 0.0, 0.0]])
    else:
        raise PeriError("PROFILE_UNSUPPORTED", f"geometry type {g['type']['value']!r}")
    return P, h ** 3


def _name(s: str) -> str:
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", s):
        raise PeriError("COMPILE_FAILED", f"region name {s!r} must match [A-Za-z][A-Za-z0-9_]*")
    return s


def precrack_filter(spec: dict, P: np.ndarray, h: float) -> dict | None:
    c = _v(spec, "protected.precrack")
    if c is None:
        return None
    if c.get("normal", "y") != "y":
        raise PeriError("PROFILE_UNSUPPORTED", "P1 precracks are planes with normal y")
    lo, hi = P.min(0) - h / 2, P.max(0) + h / 2           # body bounding box
    xs, xe = c["x0"], c["x0"] + c["length"]
    xs = xs - h if xs <= lo[0] + 1e-12 else xs           # an edge crack starts outside the body
    xe = xe + h if xe >= hi[0] - 1e-12 else xe
    return {"Type": "Rectangular_Plane", "Normal_X": 0.0, "Normal_Y": 1.0, "Normal_Z": 0.0,
            "Lower_Left_Corner_X": float(xs), "Lower_Left_Corner_Y": float(c["y0"]), "Lower_Left_Corner_Z": float(lo[2] - h),
            "Bottom_Unit_Vector_X": 1.0, "Bottom_Unit_Vector_Y": 0.0, "Bottom_Unit_Vector_Z": 0.0,
            "Bottom_Length": float(xe - xs), "Side_Length": float(hi[2] - lo[2] + 2 * h)}


def _bc(entry: dict, ns: str, thickness: float) -> dict:
    t, d, val = entry["type"], entry["dir"], entry.get("value")
    if t == "fixed":
        return {"Type": "Prescribed Displacement", "Node Set": ns, "Coordinate": d, "Value": "0.0"}
    if t == "velocity":
        return {"Type": "Prescribed Displacement", "Node Set": ns, "Coordinate": d, "Value": f"{float(val)!r}*t"}
    if t == "displacement":
        return {"Type": "Prescribed Displacement", "Node Set": ns, "Coordinate": d, "Value": f"{float(val)!r}"}
    if t == "traction":   # surface traction sigma spread over the boundary layer as a body force density
        q, tr = float(val) / thickness, entry.get("ramp")
        if tr is None:
            return {"Type": "Body Force", "Node Set": ns, "Coordinate": d, "Value": f"{q!r}"}
        if isinstance(tr, bool) or not isinstance(tr, (int, float)) or not tr > 0:
            raise PeriError("PROFILE_UNSUPPORTED", f"traction ramp must be a positive time in s, got {tr!r}")
        tr = float(tr)   # linear ramp 0 -> sigma over [0, tr], then constant. Branch-free RTC expression ((a<b) is 1.0/0.0):
        # Peridigm's YAML reader rejects plain '{' and '>' (E2, runs bfea2620 and the next one); PyYAML wraps long
        # scalars at spaces, so the expression has none.
        return {"Type": "Body Force", "Node Set": ns, "Coordinate": d,
                "Value": f"{q!r}*(t*(t<{tr!r})/{tr!r}+1-(t<{tr!r}))"}
    if t == "initial_displacement":
        return {"Type": "Initial Displacement", "Node Set": ns, "Coordinate": d, "Value": f"{float(val)!r}"}
    if t == "initial_velocity":
        return {"Type": "Initial Velocity", "Node Set": ns, "Coordinate": d, "Value": f"{float(val)!r}"}
    raise PeriError("PROFILE_UNSUPPORTED", f"load type {t!r}")


def output_variables(spec: dict) -> list[str]:
    v = {"Displacement", "Velocity", "Force_Density", "Volume", "Number_Of_Neighbors"}
    for q in _v(spec, "protected.qoi"):
        v |= profile.QOI_VARIABLES.get(q, set())
    if _v(spec, "protected.model.damage") != "none":
        v |= {"Damage"}
    return sorted(v)


def _write(spec: dict, d: Path) -> None:
    if impact.is_impact(spec):
        return impact.write(spec, d)
    P, V = points_of(spec)
    h = _v(spec, "numerics.h")
    with open(d / POINTS, "w") as f:
        f.write("# x y z block_id volume\n")
        for x, y, z in P.tolist():
            f.write(f"{x!r} {y!r} {z!r} 1 {V!r}\n")
    bcs: dict = {}
    entries = [e["value"] for e in spec["protected"]["loading"] + spec["protected"]["constraints"]]
    for e in entries:
        name = _name(e["name"])
        mask = geometry.eval_region(e["region"], P)
        ids = np.nonzero(mask)[0] + 1
        (d / f"ns_{name}.txt").write_text("".join(f"{i}\n" for i in ids))
        ns = f"{name} Node Set"
        bcs[ns] = f"ns_{name}.txt"
        thick = geometry.layer_axis(P[mask], P, h)[1] if mask.any() else float("nan")
        bcs[name] = _bc(e, ns, thick)
    m = spec["protected"]["model"]
    mat = spec["protected"]["material"]
    K, mu = profile.moduli(mat["E"]["value"], mat["nu"]["value"])
    if m["constitutive"]["value"] not in profile.CONSTITUTIVE:
        raise PeriError("PROFILE_UNSUPPORTED", f"constitutive {m['constitutive']['value']!r}")
    disc: dict = {"Type": "Text File", "Input Mesh File": POINTS}
    filt = precrack_filter(spec, P, h)
    if filt:
        disc["Bond Filters"] = {"Precrack": filt}
    block = {"Block Names": "block_1", "Material": "Material", "Horizon": float(m["horizon"]["value"])}
    deck: dict = {"Discretization": disc,
                  "Materials": {"Material": {"Material Model": profile.CONSTITUTIVE[m["constitutive"]["value"]],
                                             "Density": float(mat["rho"]["value"]), "Bulk Modulus": float(K),
                                             "Shear Modulus": float(mu)}}}
    dmg = m["damage"]["value"]
    if dmg not in profile.DAMAGE:
        raise PeriError("PROFILE_UNSUPPORTED", f"damage {dmg!r}")
    if profile.DAMAGE[dmg]:
        deck["Damage Models"] = {"Damage": {"Damage Model": profile.DAMAGE[dmg], **profile.critical_stretch_params(m["s0"]["value"])}}
        block["Damage Model"] = "Damage"
    deck["Blocks"] = {"Block": block}
    if bcs:
        deck["Boundary Conditions"] = bcs
    n = spec["numerics"]
    verlet = {"Fixed dt": float(n["dt_fixed"]["value"])} if n["dt_fixed"]["value"] is not None \
        else {"Safety Factor": float(n["dt_safety"]["value"])}
    deck["Solver"] = {"Initial Time": 0.0, "Final Time": float(n["t_final"]["value"]), "Verlet": verlet}
    deck["Output"] = {"Output File Type": "ExodusII", "Output Filename": OUTPUT_BASE,
                      "Output Frequency": int(n["output_every"]["value"]),
                      "Output Variables": {v: True for v in output_variables(spec)}}
    (d / INPUT).write_text(yaml.safe_dump({"Peridigm": deck}, sort_keys=False, default_flow_style=False))


def compile_case(spec: dict, root: str | Path) -> Path:
    """Write the snapshot root/<input_hash[:16]>/ (idempotent) and its manifest.json."""
    cs.require_frozen(spec)
    missing = [g["path"] for g in cs.gaps(spec) if g["group"] == "numerics" and g["path"] != "numerics.dt_fixed"
               and not (g["path"] == "numerics.dt_safety" and spec["numerics"]["dt_fixed"]["value"] is not None)]
    if missing:
        raise PeriError("COMPILE_FAILED", f"numerics unknown: {missing}")
    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(dir=root, prefix=".compile-"))
    try:
        _write(spec, tmp)
        files = {p.name: sha256_file(p) for p in sorted(tmp.iterdir())}
        ih = input_hash(files)
        dest = root / ih[:16]
        if not dest.exists():
            cs.save(spec, tmp / "spec.json")
            man = readback(tmp)
            (tmp / "manifest.json").write_text(json.dumps(man, indent=1) + "\n")
            tmp.rename(dest)
        return dest
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def snapshot_files(d: Path) -> dict[str, str]:
    return {p.name: sha256_file(p) for p in sorted(Path(d).iterdir())
            if p.name not in ("spec.json", "manifest.json", "checks.json") and p.is_file()}


def readback(d: str | Path) -> dict:
    """Semantic manifest rebuilt from the written files only."""
    d = Path(d)
    files = snapshot_files(d)
    deck = load_deck(d / INPUT)
    if "Contact" in deck:
        return impact.readback(d, files, input_hash(files))
    disc = deck["Discretization"]
    raw = np.loadtxt(d / disc["Input Mesh File"], ndmin=2)
    P, V = raw[:, :3], raw[:, 4]
    regions, loads = {}, []
    bcs = deck.get("Boundary Conditions", {})
    nsfiles = {k: v for k, v in bcs.items() if not isinstance(v, dict)}
    # body lattice spacing from the point set (two_point: the spacing between the points)
    h = float(np.cbrt(V[0]))
    for name, bc in bcs.items():
        if not isinstance(bc, dict):
            continue
        f = nsfiles.get(bc["Node Set"])
        ids = np.loadtxt(d / f, dtype=int, ndmin=1) if f and (d / f).stat().st_size else np.array([], int)
        pts = P[ids - 1] if len(ids) else np.zeros((0, 3))
        axis, thick = geometry.layer_axis(pts, P, h) if len(ids) else (None, float("nan"))
        regions[name] = {"count": int(len(ids)), "nodeset_file": f,
                         "bbox": [pts.min(0).tolist(), pts.max(0).tolist()] if len(ids) else None,
                         "layer_axis": axis, "thickness": thick,
                         "ids_sha256": hashlib.sha256(np.asarray(ids, np.int64).tobytes()).hexdigest()}
        loads.append({"name": name, "peridigm_type": bc["Type"], "node_set": bc["Node Set"],
                      "coordinate": bc["Coordinate"], "function": str(bc["Value"])})
    blocks = list(deck["Blocks"].values())
    mat = deck["Materials"][blocks[0]["Material"]]
    dmg = None
    if "Damage Model" in blocks[0]:
        dm = deck["Damage Models"][blocks[0]["Damage Model"]]
        dmg = {"model": dm["Damage Model"], "s0": profile.read_critical_stretch(dm)}
    solver = deck["Solver"]
    out = deck["Output"]
    return {
        "input_hash": input_hash(files), "files": files,
        "n_points": int(len(P)), "h": h, "points_bbox": [P.min(0).tolist(), P.max(0).tolist()],
        "block_ids": sorted({int(b) for b in raw[:, 3]}),
        "volume_sum": float(V.sum()), "volume_unique": sorted({float(v) for v in V}),
        "horizon": float(blocks[0]["Horizon"]),
        "material": {"model": mat["Material Model"], "rho": float(mat["Density"]), "K": float(mat["Bulk Modulus"]),
                     "mu": float(mat["Shear Modulus"]), "influence": disc.get("Influence Function", "One")},
        "damage": dmg, "regions": regions, "loads": loads,
        "precrack": disc.get("Bond Filters", {}).get("Precrack"),
        "solver": {"t_final": float(solver["Final Time"]), "t_initial": float(solver.get("Initial Time", 0.0)),
                   "dt_fixed": float(solver["Verlet"]["Fixed dt"]) if "Fixed dt" in solver["Verlet"] else None,
                   "safety_factor": float(solver["Verlet"].get("Safety Factor", 1.0))},
        "output": {"base": out["Output Filename"], "every": int(out["Output Frequency"]),
                   "variables": sorted(k for k, v in out["Output Variables"].items() if v)},
    }
