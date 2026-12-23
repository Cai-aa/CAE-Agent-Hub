"""M3 profile checker: R-* rules over the spec and the read-back manifest. PASS / FAIL / UNKNOWN / N/A."""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from functools import cached_property
from pathlib import Path
from typing import Callable

import numpy as np

from . import bonds, casespec as cs, config, geometry, impact, profile
from .compiler import snapshot_files, input_hash

PRESCRIBED = {"velocity", "displacement", "fixed", "traction"}
E5_RULES = {"R-BC-01", "R-PC-01", "R-PC-03", "R-NL-02"}       # failures that mean the spec conflicts with its discretisation


@dataclass
class Ctx:
    spec: dict
    snapshot: Path | None
    exe: Path = field(default_factory=lambda: config.PERIDIGM_BIN)

    @cached_property
    def manifest(self) -> dict | None:
        return json.loads((self.snapshot / "manifest.json").read_text()) if self.snapshot else None

    @cached_property
    def points(self) -> np.ndarray:
        return np.loadtxt(self.snapshot / "points.txt", ndmin=2)

    @cached_property
    def X(self) -> np.ndarray:
        return self.points[:, :3]

    @cached_property
    def pairs(self) -> np.ndarray:
        return bonds.pairs_within(self.X, self.manifest["horizon"])

    @cached_property
    def filter_cut(self) -> np.ndarray:
        f = self.manifest["precrack"]
        return bonds.cut_by_rectangular_plane(self.X, self.pairs, f) if f else np.zeros(len(self.pairs), bool)

    def v(self, path):
        return cs.value(self.spec, path)

    @property
    def geom(self) -> str:
        return self.v("protected.geometry.type")

    def entries(self) -> list[dict]:
        return [e["value"] for e in self.spec["protected"]["loading"] + self.spec["protected"]["constraints"]]


Result = dict


@dataclass(frozen=True)
class Rule:
    id: str
    category: str
    needs_snapshot: bool
    applies: Callable[[Ctx], bool]
    run: Callable[[Ctx], tuple[str, dict]]
    required: bool = True


RULES: list[Rule] = []


def rule(id, category, needs_snapshot=True, applies=lambda c: True):
    def deco(fn):
        RULES.append(Rule(id, category, needs_snapshot, applies, fn))
        return fn
    return deco


def _pf(ok: bool, **detail) -> tuple[str, dict]:
    return ("PASS" if ok else "FAIL"), detail


# ---------------------------------------------------------------- spec-level rules

@rule("R-UNIT-01", "units", needs_snapshot=False)
def r_unit(c: Ctx):
    R, bad = profile.SI_RANGES, {}
    for k in ("rho", "E", "nu", "G0"):
        v = c.v(f"protected.material.{k}")
        if k == "G0" and v is None and c.v("protected.model.damage") == "none":
            continue                                   # not applicable without damage (casespec.derive)
        if not (R[k][0] <= v <= R[k][1]):
            bad[k] = v
    g = c.spec["protected"]["geometry"]
    lengths = {k: g[k]["value"] for k in ("Lx", "Ly", "Lz", "L") if k in g}
    lengths["horizon"] = c.v("protected.model.horizon")
    for k, v in lengths.items():
        if not (R["length"][0] <= v <= R["length"][1]):
            bad[k] = v
    if not (R["h"][0] <= c.v("numerics.h") <= R["h"][1]):
        bad["h"] = c.v("numerics.h")
    if not (R["t_final"][0] <= c.v("numerics.t_final") <= R["t_final"][1]):
        bad["t_final"] = c.v("numerics.t_final")
    return _pf(not bad, out_of_range=bad, ranges=R)


@rule("R-PROF-01", "profile", needs_snapshot=False)
def r_prof(c: Ctx):
    bad = []
    checks = [("protected.model.constitutive", profile.CONSTITUTIVE), ("protected.model.influence", profile.INFLUENCE),
              ("protected.model.damage", profile.DAMAGE), ("protected.geometry.type", profile.GEOMETRY)]
    for path, allowed in checks:
        if c.v(path) not in allowed:
            bad.append(f"{path}={c.v(path)!r}")
    for e in c.spec["protected"]["loading"]:
        if e["value"]["type"] not in profile.LOAD_TYPES:
            bad.append(f"loading {e['value']['name']}: type {e['value']['type']!r}")
    for e in c.spec["protected"]["constraints"]:
        if e["value"]["type"] not in profile.CONSTRAINT_TYPES:
            bad.append(f"constraint {e['value']['name']}: type {e['value']['type']!r}")
    for e in c.entries():
        if e["dir"] not in profile.DIRS:
            bad.append(f"{e['name']}: dir {e['dir']!r}")
    bad += [f"qoi {q!r}" for q in c.v("protected.qoi") if q not in profile.QOI]
    pc = c.v("protected.precrack")
    if pc is not None and pc.get("normal", "y") != "y":
        bad.append(f"precrack normal {pc['normal']!r}")
    return _pf(not bad, unsupported=bad, profile=profile.NAME)


_EXE_SHA: dict = {}


@rule("R-ENV-01", "env", needs_snapshot=False)
def r_env(c: Ctx):
    if not c.exe.exists():
        return "UNKNOWN", {"reason": f"executable {c.exe} not found"}
    if c.exe not in _EXE_SHA:
        _EXE_SHA[c.exe] = hashlib.sha256(c.exe.read_bytes()).hexdigest()
    want = c.v("env.peridigm_build")
    return _pf(want == _EXE_SHA[c.exe], spec=want, actual=_EXE_SHA[c.exe], exe=str(c.exe))


@rule("R-NL-01", "nonlocal", needs_snapshot=False)
def r_m(c: Ctx):
    m = c.v("protected.model.horizon") / c.v("numerics.h")
    lo, hi = profile.M_RANGE
    status, ext = "initial; freeze on dev set", config.verification_m_max()
    if ext is not None and ext > hi:
        hi, status = ext, f"extended for a fixed-horizon study (profile limit {profile.M_RANGE[1]})"
    return _pf(lo <= m <= hi, m=m, range=[lo, hi], range_status=status)


@rule("R-NL-02", "nonlocal", needs_snapshot=False, applies=lambda c: c.geom == "box")
def r_feature(c: Ctx):
    g = c.spec["protected"]["geometry"]
    d = c.v("protected.model.horizon")
    dims = sorted([g["Lx"]["value"], g["Ly"]["value"], g["Lz"]["value"]])
    feats = {"in_plane_min": dims[1]}          # the smallest dimension is the plate thickness (exempt)
    pc = c.v("protected.precrack")
    if pc:
        feats["crack_length"] = pc["length"]
        feats["ligament"] = g["Lx"]["value"] - pc["x0"] - pc["length"]
        feats["crack_to_edge_y"] = min(pc["y0"], g["Ly"]["value"] - pc["y0"])
    bad = {k: v for k, v in feats.items() if not d < v}
    return _pf(not bad, horizon=d, features=feats, violations=bad, note="thickness exempt (plate)")


@rule("R-NL-03", "nonlocal", needs_snapshot=False)
def r_shell(c: Ctx):
    d, h = c.v("protected.model.horizon"), c.v("numerics.h")
    if c.geom == "two_point":
        shells = np.array([c.v("protected.geometry.L")])
    else:
        shells = geometry.lattice_shells(d, h)
    gap = float(np.abs(shells - d).min())
    return _pf(gap >= profile.SHELL_CLEARANCE * h, min_gap_over_h=gap / h, clearance=profile.SHELL_CLEARANCE,
               nearest_shell=float(shells[np.abs(shells - d).argmin()]))


# ---------------------------------------------------------------- snapshot rules (read-back manifest)

@rule("R-CAL-01", "calibration", applies=lambda c: c.v("protected.model.damage") == "critical_stretch")
def r_cal(c: Ctx):
    m = c.manifest
    if not m["damage"]:
        return "FAIL", {"reason": "spec asks for critical_stretch but no damage model was compiled"}
    mat = c.spec["protected"]["material"]
    want = profile.s0_from_G0(mat["G0"]["value"], mat["E"]["value"], mat["nu"]["value"], c.v("protected.model.horizon"))
    got = m["damage"]["s0"]
    ok = math.isclose(got, want, rel_tol=1e-9) and math.isclose(m["horizon"], c.v("protected.model.horizon"), rel_tol=1e-12)
    return _pf(ok, compiled_s0=got, formula_s0=want, formula=profile.S0_FORMULA["expression"],
               formula_status=profile.S0_FORMULA["status"], spec_s0_source=c.spec["protected"]["model"]["s0"]["source"])


@rule("R-GEO-01", "geometry", applies=lambda c: c.geom == "box")
def r_vol(c: Ctx):
    g = c.spec["protected"]["geometry"]
    gv = g["Lx"]["value"] * g["Ly"]["value"] * g["Lz"]["value"]
    r = c.manifest["volume_sum"] / gv
    return _pf(abs(r - 1) <= 1e-9, ratio=r, volume_sum=c.manifest["volume_sum"], geometric_volume=gv)


@rule("R-BC-01", "boundary")
def r_nonempty(c: Ctx):
    reg = c.manifest["regions"]
    names = [e["name"] for e in c.entries()]
    counts = {n: reg.get(n, {}).get("count", 0) for n in names}
    return _pf(all(v > 0 for v in counts.values()) and set(names) == set(reg), counts=counts)


def _ids(c: Ctx, name: str) -> set[int]:
    f = c.manifest["regions"][name]["nodeset_file"]
    p = c.snapshot / f
    return set(np.loadtxt(p, dtype=int, ndmin=1).tolist()) if p.stat().st_size else set()


@rule("R-BC-02", "boundary")
def r_disjoint(c: Ctx):
    names = sorted(c.manifest["regions"])
    sets = {n: _ids(c, n) for n in names}
    over = {f"{a}&{b}": len(sets[a] & sets[b]) for k, a in enumerate(names) for b in names[k + 1:] if sets[a] & sets[b]}
    return _pf(not over, overlaps=over)


@rule("R-BC-03", "boundary", applies=lambda c: c.geom == "box" and any(e["type"] in PRESCRIBED for e in c.entries()))
def r_layer(c: Ctx):
    d, reg = c.manifest["horizon"], c.manifest["regions"]
    th = {e["name"]: reg[e["name"]]["thickness"] for e in c.entries() if e["type"] in PRESCRIBED and e["name"] in reg}
    bad = {k: v for k, v in th.items() if not (v >= d)}
    return _pf(not bad, thickness=th, horizon=d, violations=bad)


@rule("R-PC-01", "precrack", applies=lambda c: c.v("protected.precrack") is not None)
def r_pc_bonds(c: Ctx):
    pc = c.v("protected.precrack")
    if not c.manifest["precrack"]:
        return "FAIL", {"reason": "spec has a precrack but no bond filter was compiled"}
    lo, hi = np.array(c.manifest["points_bbox"][0]) - c.manifest["h"] / 2, np.array(c.manifest["points_bbox"][1]) + c.manifest["h"] / 2
    want = bonds.cut_by_crack_segment(c.X, c.pairs, pc, lo, hi)
    got = c.filter_cut
    on_plane = int(np.sum(np.abs(c.X[:, 1] - pc["y0"]) < 1e-9 * c.manifest["h"]))
    ok = bool(want.any()) and np.array_equal(want, got) and on_plane == 0
    return _pf(ok, spec_cut=int(want.sum()), filter_cut=int(got.sum()), mismatch=int((want ^ got).sum()),
               points_on_plane=on_plane)


@rule("R-PC-02", "precrack", applies=lambda c: c.v("protected.precrack") is not None)
def r_pc_len(c: Ctx):
    pc, f = c.v("protected.precrack"), c.manifest["precrack"]
    if not f:
        return "FAIL", {"reason": "no bond filter compiled"}
    h = c.manifest["h"]
    lo, hi = c.manifest["points_bbox"][0][0] - h / 2, c.manifest["points_bbox"][1][0] + h / 2
    x_s = max(f["Lower_Left_Corner_X"], lo)
    x_e = min(f["Lower_Left_Corner_X"] + f["Bottom_Length"], hi)
    want = min(pc["x0"] + pc["length"], hi) - max(pc["x0"], lo)
    zlo, zhi = c.manifest["points_bbox"][0][2] - h / 2, c.manifest["points_bbox"][1][2] + h / 2
    through = f["Lower_Left_Corner_Z"] <= zlo and f["Lower_Left_Corner_Z"] + f["Side_Length"] >= zhi
    normal_ok = (f["Normal_X"], f["Normal_Y"], f["Normal_Z"]) == (0.0, 1.0, 0.0) and f["Bottom_Unit_Vector_X"] == 1.0
    ok = abs((x_e - x_s) - want) <= h / 2 and abs(f["Lower_Left_Corner_Y"] - pc["y0"]) <= 1e-12 and through and normal_ok
    return _pf(ok, compiled_length=x_e - x_s, spec_length=want, y0=[f["Lower_Left_Corner_Y"], pc["y0"]],
               through_thickness=through, normal_ok=normal_ok)


@rule("R-PC-03", "precrack", applies=lambda c: c.v("protected.precrack") is not None)
def r_pc_end(c: Ctx):
    """An interior crack end on the midline between two point columns makes the bonds that cross the plane exactly at the
    end line a floating-point tie: Peridigm's Rectangular_Plane filter and an independent reconstruction can disagree
    (real case: experiments/04-calibration-cases/cases/t2mo/rejected-endpoint-tie)."""
    pc, h = c.v("protected.precrack"), c.manifest["h"]
    xs = np.unique(np.round(c.X[:, 0], 12))
    lo, hi = xs[0] - h / 2, xs[-1] + h / 2
    tol = profile.PC_END_TIE_TOL * h
    ends = []
    for x in (pc["x0"], pc["x0"] + pc["length"]):
        if x <= lo + tol or x >= hi - tol:
            continue                                     # edge end: the compiler extends the filter past the body
        f = (x - xs[0]) / h - 0.5                        # 0, 1, 2, ... on the midlines between columns
        ends.append({"x": x, "distance_to_midline_over_h": float(abs(f - round(f)))})
    bad = [e for e in ends if e["distance_to_midline_over_h"] * h < tol]
    return _pf(not bad, interior_ends=ends, tie_ends=bad, tol_over_h=profile.PC_END_TIE_TOL)


@rule("R-TI-01", "time")
def r_dt(c: Ctx):
    if "_dt" in c.__dict__:
        return c.__dict__["_dt"]
    m = c.manifest
    V = c.points[:, 4]
    mat = m["material"]
    live = c.pairs[~c.filter_cut]
    crit = bonds.critical_dt(c.X, live, V, mat["rho"], mat["K"], mat["mu"])
    if m["solver"]["dt_fixed"] is not None:
        dt, how = m["solver"]["dt_fixed"], "fixed"
    else:
        dt = m["solver"]["safety_factor"] * bonds.peridigm_style_dt(c.X, c.pairs, V, mat["rho"], mat["K"], m["horizon"])
        how = "peridigm_estimate_x_safety"
    n_steps = int(m["solver"]["t_final"] / dt)
    ok = dt <= crit["dt_crit"] and m["solver"]["safety_factor"] <= 1.0
    c.__dict__["_dt"] = out = _pf(ok, dt=dt, dt_source=how, dt_crit=crit["dt_crit"], ratio=dt / crit["dt_crit"], n_steps=n_steps,
               note="stability only; accuracy is not implied")
    return out


@rule("R-OUT-01", "output")
def r_out_vars(c: Ctx):
    have = set(c.manifest["output"]["variables"])
    need = set().union(*(profile.QOI_VARIABLES[q] for q in c.v("protected.qoi") if q in profile.QOI_VARIABLES))
    if (c.v("protected.acceptance") or {}).get("damage_reconstruction"):
        need |= profile.RECONSTRUCTION_VARIABLES
    return _pf(need <= have, missing=sorted(need - have), written=sorted(have))


@rule("R-OUT-02", "output")
def r_out_every(c: Ctx):
    every = c.manifest["output"]["every"]
    recon = bool((c.v("protected.acceptance") or {}).get("damage_reconstruction"))
    dt = r_dt(c)[1]["dt"]
    n_out = int(c.manifest["solver"]["t_final"] / dt) // every
    ok = (every == 1 if recon else True) and n_out >= profile.MIN_OUTPUTS
    return _pf(ok, every=every, damage_reconstruction=recon, n_outputs=n_out, min_outputs=profile.MIN_OUTPUTS)


# ---------------------------------------------------------------- driver

def check(spec: dict, snapshot: str | Path | None, exe: Path | None = None, only: set[str] | None = None) -> dict:
    snap = Path(snapshot) if snapshot else None
    ctx = Ctx(spec, snap, exe or config.PERIDIGM_BIN)
    snap_hash = None
    if snap:
        snap_hash = input_hash(snapshot_files(snap))
        if snap_hash != ctx.manifest["input_hash"]:
            # files changed after the manifest was written: re-read so the rules see the files, not the record
            from .compiler import readback
            ctx.__dict__["manifest"] = readback(snap)
    results = []
    rules = RULES
    if impact.is_impact(spec):
        rules = [r for r in RULES if r.id in impact.SHARED] + [Rule(i, cat, snap_, lambda c: True, fn) for i, cat, snap_, fn in impact.RULES]
    for r in rules:
        if only and r.id not in only:
            continue
        if r.needs_snapshot and snap is None:
            results.append({"id": r.id, "category": r.category, "required": r.required, "status": "UNKNOWN",
                            "detail": {"reason": "no compiled snapshot"}})
            continue
        try:
            if not r.applies(ctx):
                results.append({"id": r.id, "category": r.category, "required": r.required, "status": "N/A", "detail": {}})
                continue
            status, detail = r.run(ctx)
        except Exception as e:  # a rule that cannot decide is UNKNOWN, never PASS
            status, detail = "UNKNOWN", {"error": f"{type(e).__name__}: {e}"}
        res = {"id": r.id, "category": r.category, "required": r.required, "status": status, "detail": detail}
        if status == "FAIL" and r.id in E5_RULES:
            res["error_class"] = "E5"
        results.append(res)
    req = [x for x in results if x["required"] and x["status"] != "N/A"]
    return {"snapshot_hash": snap_hash, "spec_hash": cs.spec_hash(spec), "results": results,
            "all_required_pass": all(x["status"] == "PASS" for x in req),
            "failed": [x["id"] for x in req if x["status"] == "FAIL"],
            "unknown": [x["id"] for x in req if x["status"] == "UNKNOWN"]}
