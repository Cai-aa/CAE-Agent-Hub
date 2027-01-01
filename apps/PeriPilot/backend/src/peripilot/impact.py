"""Profile P3: a brittle box hit by an elastic ball, or a brittle box dropped on rigid ground.

Same path as P1 (CaseSpec -> freeze -> compile -> read back -> check -> run -> verify). This module holds what differs:
two bodies, contact, and the checks that contact needs. compiler, checker, verifier and qoi call it for this profile.

Bodies share one spacing h and one horizon (Peridigm takes the contact horizon from the block, so unequal horizons
would make the two contact forces unequal).
  block_1  main body: box Lx x Ly x Lz centred on the origin, turned by geometry.tilt [about x, about y] in degrees;
           material, critical-stretch damage.
  block_2  other body: `striker.shape` = "sphere" (elastic ball above the box) or "ground" (fixed slab under it).
The bodies start one contact radius apart. A bond filter plane between them removes the bonds that Peridigm would
otherwise create across the gap (the horizon is wider than the gap).
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

import numpy as np
import yaml
from scipy.spatial import cKDTree

from . import bonds, casespec as cs, geometry, profile
from .errors import PeriError

NAME = profile.IMPACT_NAME
SHAPES = {"sphere", "ground"}
GAP = 1.02                    # initial gap / contact radius
GROUND_LAYERS = 3             # ground slab thickness in rows (its points are fixed)
SEARCH_RADIUS = 3.0           # contact search radius / contact radius
CONTACT_NEIGHBOURS = 4        # points in contact with one point, for the contact stiffness bound
MAX_SPEED = 300.0             # m/s; above this shock and crushing, absent from the model, govern
MASS_TOL = 0.25               # voxel ball volume vs sphere volume (its density is scaled to give the exact mass)
DEBRIS_SPEED = 200.0          # m/s; loose points of broken material reach this, far above the impact speed. A contact
                              # search too rare for them finds a point already deep in the other body and throws it out
MIN_APPROACH = 0.25           # R-PHY-04: closest approach of the two bodies / h
ENERGY_TOL = 0.02             # R-PHY-05: kinetic energy may not exceed the initial value by more than this
VARIABLES = ["Damage", "Displacement", "Number_Of_Neighbors", "Velocity", "Volume"]
AX = {"x": 0, "y": 1, "z": 2}


def is_impact(spec: dict) -> bool:
    return spec.get("profile") == NAME


def _v(spec, path):
    return cs.value(spec, path)


# ---------------------------------------------------------------- geometry

def rotation(tilt) -> np.ndarray:
    a, b = (math.radians(float(t)) for t in tilt)
    Rx = np.array([[1, 0, 0], [0, math.cos(a), -math.sin(a)], [0, math.sin(a), math.cos(a)]])
    Ry = np.array([[math.cos(b), 0, math.sin(b)], [0, 1, 0], [-math.sin(b), 0, math.cos(b)]])
    return Ry @ Rx


def body_frame(spec: dict) -> np.ndarray:
    """Main-body points in the body's own axes (before the tilt)."""
    g = spec["protected"]["geometry"]
    L = np.array([g[k]["value"] for k in ("Lx", "Ly", "Lz")])
    return geometry.box_lattice(*L, _v(spec, "numerics.h")) - L / 2


def points(spec: dict) -> tuple[np.ndarray, np.ndarray, float]:
    """(coordinates, block ids, z of the separating plane)."""
    h, r = _v(spec, "numerics.h"), _v(spec, "protected.contact.radius")
    A = body_frame(spec) @ rotation(_v(spec, "protected.geometry.tilt")).T
    shape = _v(spec, "protected.striker.shape")
    if shape == "sphere":
        R = _v(spec, "protected.striker.size") / 2
        n = math.ceil(R / h) + 1
        ax = h * (np.arange(-n, n) + .5)
        B = np.stack(np.meshgrid(ax, ax, ax, indexing="ij"), -1).reshape(-1, 3)
        B = B[(B ** 2).sum(1) <= R * R]
        if not len(B):
            raise PeriError("COMPILE_FAILED", f"no point inside a ball of radius {R} at h={h}")
        up = 1
    elif shape == "ground":
        w = _v(spec, "protected.striker.size")               # [[xmin, xmax], [ymin, ymax]]
        n = [max(1, round((b - a) / h)) for a, b in w]
        c = [(a + b) / 2 for a, b in w]
        axes = [c[i] + h * (np.arange(n[i]) - (n[i] - 1) / 2) for i in (0, 1)]
        B = np.stack(np.meshgrid(*axes, h * np.arange(GROUND_LAYERS), indexing="ij"), -1).reshape(-1, 3)
        up = -1
    else:
        raise PeriError("PROFILE_UNSUPPORTED", f"other body {shape!r}")
    # flat faces towards each other: the extreme points are one gap apart along z
    za, zb = (A[:, 2].max(), B[:, 2].min()) if up > 0 else (A[:, 2].min(), B[:, 2].max())
    off = spec["protected"]["striker"].get("offset")       # only set by the nudge diagnostic
    B = B + [*(off["value"] if off else (0.0, 0.0)), za - zb + up * GAP * r]
    return np.vstack([A, B]), np.r_[np.ones(len(A), int), np.full(len(B), 2)], float(za + up * GAP * r / 2)


def region(expr: str, X: np.ndarray, block: np.ndarray) -> np.ndarray:
    """"main" | "other" | "main: <expression in x, y, z>"."""
    who, _, rest = expr.partition(":")
    if who not in ("main", "other"):
        raise PeriError("COMPILE_FAILED", f"region {expr!r} must start with main or other")
    m = block == (1 if who == "main" else 2)
    return m & geometry.eval_region(rest.strip(), X) if rest.strip() else m


def ground_size(spec: dict, travel: float) -> list:
    """Footprint of the ground: under every point that can come down to it, plus a margin."""
    h = _v(spec, "numerics.h")
    A = body_frame(spec) @ rotation(_v(spec, "protected.geometry.tilt")).T
    low = A[A[:, 2] <= A[:, 2].min() + travel + 6 * h]
    return [[float(low[:, i].min() - 4 * h), float(low[:, i].max() + 4 * h)] for i in (0, 1)]


# ---------------------------------------------------------------- contact parameters and time step

def spring(K1: float, K2: float) -> float:
    """Short-range-force constant: ten times the harmonic mean of the bulk moduli (a numerical stiffness, not a
    material property)."""
    return 10 * 2 * K1 * K2 / (K1 + K2)


def finer_spring(ks: float, coarser: float, finer: float) -> float:
    """The spring constant that keeps the largest contact pressure when only the spacing changes. Peridigm divides by the
    horizon, not the spacing: force per area at full overlap ~ ks (h / delta)^5, so a finer grid at a fixed horizon would
    otherwise let bodies pass through each other."""
    return ks * (coarser / finer) ** 5


def contact_omega2(ks: float, delta: float, V: float, rho: float) -> float:
    """Largest squared frequency the contact springs can add. Peridigm applies 9 ks / (pi delta^4) (r - d) / delta to
    both points of a pair from each side; a mode of two opposed points doubles it."""
    return 2 * CONTACT_NEIGHBOURS * 18 * ks * V / (math.pi * delta ** 5) / rho


# ---------------------------------------------------------------- compile and read back

def write(spec: dict, d: Path) -> None:
    X, blk, zsep = points(spec)
    h, pr = _v(spec, "numerics.h"), spec["protected"]
    V = h ** 3
    with open(d / "points.txt", "w") as f:
        f.write("# x y z block_id volume\n")
        for (x, y, z), b in zip(X.tolist(), blk.tolist()):
            f.write(f"{x!r} {y!r} {z!r} {b} {V!r}\n")
    bcs: dict = {}
    from .compiler import _name
    for e in (x["value"] for x in pr["loading"] + pr["constraints"]):
        name = _name(e["name"])
        ids = np.nonzero(region(e["region"], X, blk))[0] + 1
        (d / f"ns_{name}.txt").write_text("".join(f"{i}\n" for i in ids))
        ns = f"{name} Node Set"
        bcs[ns] = f"ns_{name}.txt"
        kind = {"fixed": "Prescribed Displacement", "initial_velocity": "Initial Velocity"}.get(e["type"])
        if kind is None:
            raise PeriError("PROFILE_UNSUPPORTED", f"load type {e['type']!r}")
        bcs[name] = {"Type": kind, "Node Set": ns, "Coordinate": e["dir"], "Value": repr(float(e.get("value") or 0.0))}
    m, st, ct = pr["model"], pr["striker"], pr["contact"]
    delta = float(m["horizon"]["value"])
    K1, G1 = profile.moduli(pr["material"]["E"]["value"], pr["material"]["nu"]["value"])
    K2, G2 = profile.moduli(st["E"]["value"], st["nu"]["value"])
    rho2 = float(st["rho"]["value"])
    if st["shape"]["value"] == "sphere":                  # exact mass on the voxel ball
        rho2 *= math.pi / 6 * st["size"]["value"] ** 3 / (int((blk == 2).sum()) * V)
    lo, hi = X.min(0) - 10 * delta, X.max(0) + 10 * delta
    elastic = lambda rho, K, G: {"Material Model": "Elastic", "Density": float(rho), "Bulk Modulus": float(K), "Shear Modulus": float(G)}
    r = float(ct["radius"]["value"])
    speed = max(abs(e["value"].get("value") or 0.0) for e in pr["loading"])
    deck = {
        "Discretization": {"Type": "Text File", "Input Mesh File": "points.txt", "Bond Filters": {"Separation": {
            "Type": "Rectangular_Plane", "Normal_X": 0.0, "Normal_Y": 0.0, "Normal_Z": 1.0,
            "Lower_Left_Corner_X": float(lo[0]), "Lower_Left_Corner_Y": float(lo[1]), "Lower_Left_Corner_Z": zsep,
            "Bottom_Unit_Vector_X": 0.0, "Bottom_Unit_Vector_Y": 1.0, "Bottom_Unit_Vector_Z": 0.0,
            "Bottom_Length": float(hi[1] - lo[1]), "Side_Length": float(hi[0] - lo[0])}}},
        "Materials": {"Main": elastic(pr["material"]["rho"]["value"], K1, G1), "Other": elastic(rho2, K2, G2)},
        "Damage Models": {"Damage": {"Damage Model": "Critical Stretch", **profile.critical_stretch_params(m["s0"]["value"])}},
        "Blocks": {"Main": {"Block Names": "block_1", "Material": "Main", "Damage Model": "Damage", "Horizon": delta},
                   "Other": {"Block Names": "block_2", "Material": "Other", "Horizon": delta}},
        "Contact": {"Search Radius": SEARCH_RADIUS * r, "Search Frequency": search_frequency(spec, speed),
                    "Models": {"Contact": {"Contact Model": "Short Range Force", "Contact Radius": r,
                                           "Spring Constant": float(ct["spring_constant"]["value"])}},
                    "Interactions": {"Main with Other": {"First Block": "block_1", "Second Block": "block_2", "Contact Model": "Contact"}}},
        "Boundary Conditions": bcs,
        "Solver": {"Initial Time": 0.0, "Final Time": float(_v(spec, "numerics.t_final")),
                   "Verlet": {"Fixed dt": float(_v(spec, "numerics.dt_fixed"))}},
        "Output": {"Output File Type": "ExodusII", "Output Filename": "out",
                   "Output Frequency": int(_v(spec, "numerics.output_every")), "Output Variables": {v: True for v in VARIABLES}}}
    (d / "input.yaml").write_text(yaml.safe_dump({"Peridigm": deck}, sort_keys=False, default_flow_style=False))


def search_frequency(spec: dict, speed: float) -> int:
    """Steps between contact searches: the bodies may close at most a quarter of the search margin in between."""
    r, dt = _v(spec, "protected.contact.radius"), _v(spec, "numerics.dt_fixed")
    return int(min(100, max(1, (SEARCH_RADIUS - 1) * r / 4 / (max(2 * speed, DEBRIS_SPEED) * dt))))


def readback(d: Path, files: dict, ih: str) -> dict:
    from .deck import load as load_deck
    deck = load_deck(d / "input.yaml")
    raw = np.loadtxt(d / "points.txt", ndmin=2)
    X, blk, V = raw[:, :3], raw[:, 3].astype(int), raw[:, 4]
    bcs = deck["Boundary Conditions"]
    files_ns = {k: v for k, v in bcs.items() if not isinstance(v, dict)}
    regions, loads = {}, []
    for name, bc in bcs.items():
        if not isinstance(bc, dict):
            continue
        f = files_ns[bc["Node Set"]]
        ids = np.loadtxt(d / f, dtype=int, ndmin=1) if (d / f).stat().st_size else np.array([], int)
        P = X[ids - 1]
        regions[name] = {"count": int(len(ids)), "nodeset_file": f, "bbox": [P.min(0).tolist(), P.max(0).tolist()] if len(ids) else None,
                         "ids_sha256": hashlib.sha256(np.asarray(ids, np.int64).tobytes()).hexdigest()}
        loads.append({"name": name, "peridigm_type": bc["Type"], "node_set": bc["Node Set"], "coordinate": bc["Coordinate"],
                      "function": str(bc["Value"])})
    by = {b["Block Names"]: b for b in deck["Blocks"].values()}
    mat = lambda b: (lambda m: {"model": m["Material Model"], "rho": float(m["Density"]), "K": float(m["Bulk Modulus"]),
                                "mu": float(m["Shear Modulus"]), "influence": deck["Discretization"].get("Influence Function", "One")}
                     )(deck["Materials"][by[b]["Material"]])
    dm = deck["Damage Models"][by["block_1"]["Damage Model"]]
    con, sol, out = deck["Contact"], deck["Solver"], deck["Output"]
    model = next(iter(con["Models"].values()))
    return {"profile": NAME, "input_hash": ih, "files": files, "n_points": len(X), "h": float(np.cbrt(V[0])),
            "points_bbox": [X.min(0).tolist(), X.max(0).tolist()], "block_ids": sorted({int(b) for b in blk}),
            "block_counts": {str(b): int((blk == b).sum()) for b in (1, 2)}, "volume_sum": float(V.sum()),
            "horizon": float(by["block_1"]["Horizon"]), "horizon_other": float(by["block_2"]["Horizon"]),
            "material": mat("block_1"), "material_other": mat("block_2"),
            "damage": {"model": dm["Damage Model"], "s0": profile.read_critical_stretch(dm)},
            "damage_other": by["block_2"].get("Damage Model"), "regions": regions, "loads": loads, "precrack": None,
            "filters": deck["Discretization"].get("Bond Filters", {}),
            "contact": {"search_radius": float(con["Search Radius"]), "search_frequency": int(con["Search Frequency"]),
                        "radius": float(model["Contact Radius"]), "spring_constant": float(model["Spring Constant"]),
                        "friction": float(model.get("Friction Coefficient", 0.0)),
                        "pairs": sorted([i["First Block"], i["Second Block"]] for i in con["Interactions"].values())},
            "solver": {"t_final": float(sol["Final Time"]), "t_initial": 0.0, "dt_fixed": float(sol["Verlet"]["Fixed dt"]),
                       "safety_factor": 1.0},
            "output": {"base": out["Output Filename"], "every": int(out["Output Frequency"]),
                       "variables": sorted(k for k, v in out["Output Variables"].items() if v)}}


# ---------------------------------------------------------------- pre-run rules (added to the shared ones)

class View:
    """Compiled case as the rules see it: read from the written files."""

    def __init__(self, c):
        self.c, self.m = c, c.manifest
        self.X, self.blk, self.V = c.points[:, :3], c.points[:, 3].astype(int), c.points[:, 4]

    def pairs(self):
        P = bonds.pairs_within(self.X, self.m["horizon"])
        cut = np.zeros(len(P), bool)
        for f in self.m["filters"].values():
            cut |= bonds.cut_by_rectangular_plane(self.X, P, f)
        return P[~cut]


def _pf(ok, **d):
    return ("PASS" if ok else "FAIL"), d


def r_unit(c):
    R, bad = profile.SI_RANGES, {}
    for grp, keys in (("material", ("rho", "E", "nu", "G0")), ("striker", ("rho", "E", "nu"))):
        bad |= {f"{grp}.{k}": c.v(f"protected.{grp}.{k}") for k in keys if not R[k][0] <= c.v(f"protected.{grp}.{k}") <= R[k][1]}
    for k in ("protected.geometry.Lx", "protected.geometry.Ly", "protected.geometry.Lz", "protected.model.horizon", "protected.contact.radius"):
        if not R["length"][0] <= c.v(k) <= R["length"][1]:
            bad[k] = c.v(k)
    for k in ("h", "t_final"):
        if not R[k][0] <= c.v(f"numerics.{k}") <= R[k][1]:
            bad[k] = c.v(f"numerics.{k}")
    return _pf(not bad, out_of_range=bad)


def r_prof(c):
    pr, bad = c.spec["protected"], []
    for path, ok in (("protected.geometry.type", {"impact"}), ("protected.model.constitutive", profile.CONSTITUTIVE),
                     ("protected.model.influence", profile.INFLUENCE), ("protected.model.damage", {"critical_stretch"}),
                     ("protected.model.calibration", profile.CALIBRATIONS), ("protected.striker.shape", SHAPES)):
        if c.v(path) not in ok:
            bad.append(f"{path}={c.v(path)!r}")
    if c.v("protected.precrack") is not None:
        bad.append("precrack")
    bad += [f"loading type {e['value']['type']!r}" for e in pr["loading"] if e["value"]["type"] != "initial_velocity"]
    bad += [f"constraint type {e['value']['type']!r}" for e in pr["constraints"] if e["value"]["type"] != "fixed"]
    v = max((abs(e["value"]["value"]) for e in pr["loading"]), default=0)
    if not 0 < v <= MAX_SPEED:
        bad.append(f"impact speed {v} m/s outside (0, {MAX_SPEED}]")
    return _pf(not bad, unsupported=bad, profile=NAME)


def r_geo(c):
    w, g = View(c), c.spec["protected"]["geometry"]
    V1 = g["Lx"]["value"] * g["Ly"]["value"] * g["Lz"]["value"]
    out = {"main_ratio": float(w.V[w.blk == 1].sum() / V1)}
    ok = abs(out["main_ratio"] - 1) <= 1e-9
    if c.v("protected.striker.shape") == "sphere":
        Vs = math.pi / 6 * c.v("protected.striker.size") ** 3
        out["ball_volume_ratio"] = float(w.V[w.blk == 2].sum() / Vs)
        out["ball_mass_ratio"] = out["ball_volume_ratio"] * w.m["material_other"]["rho"] / c.v("protected.striker.rho")
        ok &= abs(out["ball_volume_ratio"] - 1) <= MASS_TOL and abs(out["ball_mass_ratio"] - 1) <= 1e-9
    return _pf(ok, **out)


def r_bc(c):
    """Every region is non-empty, and each point has at most one condition per direction."""
    reg = c.manifest["regions"]
    seen, clash = {}, []
    for l in c.manifest["loads"]:
        p = c.snapshot / reg[l["name"]]["nodeset_file"]
        ids = set(np.loadtxt(p, dtype=int, ndmin=1).tolist()) if p.stat().st_size else set()
        for other, (d, s) in seen.items():
            if d == l["coordinate"] and s & ids:
                clash.append([other, l["name"]])
        seen[l["name"]] = (l["coordinate"], ids)
    want = {e["name"] for e in c.entries()}
    return _pf(all(r["count"] for r in reg.values()) and set(reg) == want and not clash,
               counts={k: r["count"] for k, r in reg.items()}, overlaps=clash)


def r_motion(c):
    """The impact speed acts on the whole moving body and only on it; the ground is fixed in x, y and z."""
    w, reg = View(c), c.manifest["regions"]
    ids = {l["name"]: np.loadtxt(c.snapshot / reg[l["name"]]["nodeset_file"], dtype=int, ndmin=1) - 1 for l in c.manifest["loads"]}
    mv = [l for l in c.manifest["loads"] if l["peridigm_type"] == "Initial Velocity"]
    ground = c.v("protected.striker.shape") == "ground"
    body = np.nonzero(w.blk == (1 if ground else 2))[0]
    want = c.spec["protected"]["loading"][0]["value"]
    ok = len(mv) == 1 and np.array_equal(np.sort(ids[mv[0]["name"]]), body) and float(mv[0]["function"]) == want["value"] \
        and mv[0]["coordinate"] == "z" and want["value"] < 0
    held = {l["coordinate"] for l in c.manifest["loads"] if l["peridigm_type"] == "Prescribed Displacement" and float(l["function"]) == 0.0
            and np.array_equal(np.sort(ids[l["name"]]), np.nonzero(w.blk == 2)[0])}
    return _pf(ok and (held == {"x", "y", "z"} if ground else not held), moving=[l["name"] for l in mv], ground_fixed=sorted(held))


def r_cal(c):
    """Compiled s0 equals the formula of the confirmed calibration."""
    mat, dmg = c.spec["protected"]["material"], c.manifest["damage"]
    E, nu, G0, d = mat["E"]["value"], mat["nu"]["value"], mat["G0"]["value"], c.v("protected.model.horizon")
    strength = c.v("protected.model.calibration") == "strength"
    e = profile.s0_from_G0(G0, E, nu, d)
    want = profile.s0_from_strength(mat["ft"]["value"], E) if strength else e
    return _pf(math.isclose(dmg["s0"], want, rel_tol=1e-9) and math.isclose(c.manifest["horizon"], d, rel_tol=1e-12),
               compiled_s0=dmg["s0"], formula_s0=want, calibration=c.v("protected.model.calibration"),
               implied_strength=want * E, effective_G_over_G0=(want / e) ** 2)


def r_no_bridge(c):
    w = View(c)
    P = w.pairs()
    n = int((w.blk[P[:, 0]] != w.blk[P[:, 1]]).sum())
    a, b = w.X[w.blk == 1], w.X[w.blk == 2]
    n1 = len(bonds.pairs_within(a, w.m["horizon"])) + len(bonds.pairs_within(b, w.m["horizon"]))
    return _pf(n == 0 and len(P) == n1, bonds_between_bodies=n, bonds_lost_inside_bodies=n1 - (len(P) - n))


def r_contact(c):
    w, ct = View(c), c.manifest["contact"]
    d = float(cKDTree(w.X[w.blk == 1]).query(w.X[w.blk == 2])[0].min())
    same = all(math.isclose(ct[k], c.v(f"protected.contact.{k}"), rel_tol=1e-12) for k in ("radius", "spring_constant")) \
        and ct["friction"] == c.v("protected.contact.friction")
    ok = same and ct["pairs"] == [["block_1", "block_2"]] and d > ct["radius"] and w.m["horizon"] == w.m["horizon_other"] \
        and 0.8 <= ct["radius"] / w.m["h"] <= 1.1
    return _pf(ok, initial_gap=d, radius=ct["radius"], radius_over_h=ct["radius"] / w.m["h"], as_specified=same, pairs=ct["pairs"])


def r_search(c):
    m = c.manifest
    v = max(abs(float(l["function"])) for l in m["loads"] if l["peridigm_type"] == "Initial Velocity")
    move = max(2 * v, DEBRIS_SPEED) * m["contact"]["search_frequency"] * m["solver"]["dt_fixed"]
    margin = m["contact"]["search_radius"] - m["contact"]["radius"]
    return _pf(m["contact"]["search_frequency"] == 1 or move <= margin / 2, closing_between_searches=move, margin=margin)


def critical_dt(X, blk, V, m, pairs) -> dict:
    out = {}
    for b, mat in ((1, m["material"]), (2, m["material_other"])):
        ix = np.nonzero(blk == b)[0]
        new = np.full(len(X), -1)
        new[ix] = np.arange(len(ix))
        P = new[pairs[(blk[pairs[:, 0]] == b) & (blk[pairs[:, 1]] == b)]]
        w2 = (2 / bonds.critical_dt(X[ix], P, V[ix], mat["rho"], mat["K"], mat["mu"])["dt_crit"]) ** 2
        w2c = contact_omega2(m["contact"]["spring_constant"], m["horizon"], float(V[0]), mat["rho"])
        out[b] = 2 / math.sqrt(w2 + w2c)
    return out


def r_dt(c):
    if "_dt" not in c.__dict__:
        w = View(c)
        crit = critical_dt(w.X, w.blk, w.V, w.m, w.pairs())
        dt, lim = w.m["solver"]["dt_fixed"], min(crit.values())
        c.__dict__["_dt"] = _pf(dt <= lim, dt=dt, dt_crit=lim, ratio=dt / lim, n_steps=int(w.m["solver"]["t_final"] / dt),
                                note="bond and contact stiffness together; stability only")
    return c.__dict__["_dt"]


def r_out(c):
    o = c.manifest["output"]
    n = r_dt(c)[1]["n_steps"] // o["every"]
    return _pf(set(VARIABLES) <= set(o["variables"]) and n >= profile.MIN_OUTPUTS, n_outputs=n, variables=o["variables"])


# id, category, needs the compiled snapshot, function. R-ENV-01, R-NL-01 and R-NL-03 are the P1 rules.
RULES = [("R-UNIT-01", "units", False, r_unit), ("R-CAL-01", "calibration", True, r_cal), ("R-PROF-01", "profile", False, r_prof), ("R-GEO-01", "geometry", True, r_geo),
         ("R-BC-01", "boundary", True, r_bc), ("R-BC-04", "boundary", True, r_motion), ("R-CT-01", "contact", True, r_no_bridge),
         ("R-CT-02", "contact", True, r_contact), ("R-CT-03", "contact", True, r_search), ("R-TI-01", "time", True, r_dt),
         ("R-OUT-01", "output", True, r_out)]
SHARED = ("R-ENV-01", "R-NL-01", "R-NL-03")


# ---------------------------------------------------------------- results

def fields(run: Path, man: dict):
    """(t, X, block, U, W, D): times, reference points, blocks, displacement, velocity, damage (0 on block_2)."""
    from netCDF4 import Dataset
    from .exodus import coords, element_all, nodal_vector_all
    raw = np.loadtxt(run / "points.txt", ndmin=2)
    with Dataset(str(run / f"{man['output']['base']}.e")) as ds:
        t, X = ds.variables["time_whole"][:].data, coords(ds)
        U, W, D = nodal_vector_all(ds, "Displacement"), nodal_vector_all(ds, "Velocity"), element_all(ds, "Damage")
    if X.shape != raw[:, :3].shape or np.abs(X - raw[:, :3]).max() > 0:
        raise ValueError("output point order differs from points.txt")
    if D.shape[1] < len(X):
        D = np.pad(D, ((0, 0), (0, len(X) - D.shape[1])))
    return t, X, raw[:, 3].astype(int), U, W, D


def kinetic(W, blk, man) -> np.ndarray:
    """(time, body) kinetic energy in J."""
    V = man["h"] ** 3
    return np.stack([.5 * m["rho"] * V * (W[:, blk == b] ** 2).sum((1, 2))
                     for b, m in ((1, man["material"]), (2, man["material_other"]))], 1)


def verify(run: Path, spec: dict, man: dict, res, pf) -> list[dict]:
    """Physical checks of a two-body run (after the shared R-RUN rules)."""
    try:
        t, X, blk, U, W, D = fields(run, man)
    except ValueError as e:
        return [res("R-DMG-02", "UNKNOWN", reason=str(e))]
    out = [pf("R-PHY-01", bool(((D >= 0) & (D <= 1)).all()), min=float(D.min()), max=float(D.max())),
           pf("R-PHY-02", float(np.abs(D[0]).max()) == 0.0, initial_max=float(np.abs(D[0]).max()))]
    from .qoi import region_ids
    worst = {e["name"]: float(np.abs(U[:, region_ids(run, man, e["name"]), AX[e["dir"]]]).max())
             for e in (x["value"] for x in spec["protected"]["constraints"])}
    out.append(pf("R-PHY-03", all(x <= 1e-15 for x in worst.values()), max_abs_error=worst) if worst else
               res("R-PHY-03", "N/A", required=False, reason="no fixed region"))
    near = min(float(cKDTree(X[blk == 1] + U[k][blk == 1]).query(X[blk == 2] + U[k][blk == 2])[0].min()) for k in range(len(t)))
    out.append(pf("R-PHY-04", near >= MIN_APPROACH * man["h"], closest_approach_over_h=near / man["h"], limit=MIN_APPROACH,
                  definition="smallest distance between points of the two bodies at any output"))
    E = kinetic(W, blk, man).sum(1)
    out.append(pf("R-PHY-05", bool(E[1:].max() <= (1 + ENERGY_TOL) * E[0]), max_over_initial=float(E.max() / E[0]), limit=1 + ENERGY_TOL,
                  definition="total kinetic energy; no external work is done after t = 0"))
    from netCDF4 import Dataset
    from .exodus import element_var
    P = bonds.pairs_within(X, man["horizon"])
    P = P[blk[P[:, 0]] == blk[P[:, 1]]]
    with Dataset(str(run / f"{man['output']['base']}.e")) as ds:
        nn = element_var(ds, "Number_Of_Neighbors", 0)
    cnt = bonds.neighbour_counts(len(X), P)
    out.append(pf("R-DMG-02", nn is not None and np.array_equal(cnt, nn.astype(int)),
                  mismatched_points=None if nn is None else int((cnt != nn).sum())))
    return out


def pieces(X: np.ndarray, damage: np.ndarray, h: float, planes: tuple = (),
           U: np.ndarray | None = None, s0: float | None = None) -> np.ndarray:
    """Sizes (points, descending) of the groups of nearest neighbours with damage below the crack threshold.

    Peridigm's own damage is used, not bonds re-checked at the outputs: a bond that breaks and closes between two
    outputs would be missed (7-10 % of them in the first impact runs), and a few such bonds tie two pieces together.
    `planes`: bond filter planes. Points beside an initial crack are undamaged but not joined across it.
    `U` (time, point, 3) and `s0`: bonds seen stretched beyond s0 at any output are cut as well. Next to the tip of an
    initial crack the damage stays below the threshold although every short bond is broken."""
    from scipy.sparse import coo_matrix
    from scipy.sparse.csgraph import connected_components
    ix = np.nonzero(damage < profile.DAMAGE_CRACK_THRESHOLD)[0]
    if not len(ix):
        return np.zeros(0, int)
    P = bonds.pairs_within(X[ix], 1.8 * h)
    for f in planes:
        P = P[~bonds.cut_by_rectangular_plane(X[ix], P, f)]
    if U is not None and s0:
        a, b = ix[P[:, 0]], ix[P[:, 1]]
        L, cut = np.linalg.norm(X[b] - X[a], axis=1), np.zeros(len(P), bool)
        for u in U:
            cut |= np.linalg.norm(X[b] + u[b] - X[a] - u[a], axis=1) > (1 + s0) * L
        P = P[~cut]
    lab = connected_components(coo_matrix((np.ones(len(P)), (P[:, 0], P[:, 1])), shape=(len(ix), len(ix))), directed=False)[1]
    return np.sort(np.bincount(lab))[::-1]


def extract(run: Path, spec: dict, man: dict) -> dict:
    """Quantities of an impact: damage history, pieces at the end, motion of the other body, energies."""
    t, X, blk, U, W, D = fields(run, man)
    a = np.nonzero(blk == 1)[0]
    size = pieces(X[a], D[-1, a], man["h"], U=U[:, a], s0=man["damage"]["s0"])
    Da = D[:, a]
    hit = np.nonzero(Da.max(1) > 0)[0]
    E = kinetic(W, blk, man)
    b = blk == 2
    zo = (X[b, 2] + U[:, b, 2]).mean(1)
    za = X[a, 2] + U[-1][a, 2]
    thr = profile.DAMAGE_CRACK_THRESHOLD
    return {"times": {"n": len(t), "first": float(t[0]), "last": float(t[-1])}, "qoi": {
        "damage_history": {"t": t.tolist(), "max": Da.max(1).tolist(), "fraction_above_threshold": (Da >= thr).mean(1).tolist(), "threshold": thr},
        "first_damage_time": {"value": float(t[hit[0]]) if len(hit) else None},
        "pieces": {"sizes_fraction": (size[size >= 8] / len(a)).tolist()[:50], "count": int((size >= 8).sum()),
                   "cracked_or_loose_fraction": float(1 - size[size >= 8].sum() / len(a)), "min_points": 8,
                   "definition": "groups of at least 8 neighbouring points with damage below the threshold at the last output"},
        "other_body": {"t": t.tolist(), "vz": W[:, b, 2].mean(1).tolist(), "z": zo.tolist(), "main_z_median_end": float(np.median(za)),
                       "passed_through": bool(zo[-1] < np.median(za) - spec["protected"]["geometry"]["Lz"]["value"])},
        "main_body_vz": {"t": t.tolist(), "vz": W[:, a, 2].mean(1).tolist()},
        "kinetic_energy": {"t": t.tolist(), "main": E[:, 0].tolist(), "other": E[:, 1].tolist()}}}
