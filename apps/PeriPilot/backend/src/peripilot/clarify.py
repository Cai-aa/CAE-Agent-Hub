"""M2 deterministic half: spec gaps (missing / conflict / out of profile, ranked by impact), rule-based
recommendations with a ledger, provenance gates for `spec set`, and the freeze summary/confirmation token.

The LLM decides what to ask and explains; this module decides what is missing and what a recommendation may be.
"""
from __future__ import annotations

import copy
import hashlib
import json
import math
from pathlib import Path

import numpy as np

from . import bonds, casespec as cs, checker, compiler, config, geometry, profile
from .errors import PeriError

KB = config.REPO / "kb"
IMPACT = {"physics": 0, "model": 1, "qoi": 2, "numerics": 3, "env": 4}
ASK_PER_ROUND = 3

# Recommendation constants (initial; freeze on the development set together with the profile ranges)
M_TARGET = 3.015            # delta / h of the reviewed cases: inside R-NL-01's range and off the lattice shells (R-NL-03)
POINTS_ACROSS = 50          # points across the smallest in-plane dimension (reviewed T2)
NICE_MANTISSAS = (1.0, 2.0, 2.5, 5.0)
T_FINAL_TRANSITS = 6        # box: dilatational transit times over Ly (reviewed T2 used about 6.5)
T_FINAL_PERIODS = 4         # two_point: oscillation periods (reviewed T0)
DT_PER_PERIOD = 1000        # two_point: fixed dt = period / DT_PER_PERIOD (reviewed T0 accuracy)
DT_SAFETY_DEFAULT = 0.8     # box: Peridigm estimate x safety (reviewed T2, T3; R-TI-01 still checks it)
TARGET_OUTPUTS = 200        # when no damage reconstruction is required
RANKS_SMALL_N = 1000        # fewer points than this run on 1 rank
PC_END_SHIFT = 0.1          # R-PC-03 tie: move the interior crack end outward by this fraction of h (reviewed t2mo)
RANKS_DEFAULT = 2           # T3 scaling: np 4 was slower (OpenBLAS threads per rank, 04/np4-diagnosis)

PHYSICS = ("geometry", "precrack", "loading", "constraints", "material")


def impact_of(path: str) -> str:
    group, _, rest = path.partition(".")
    if group in ("numerics", "env"):
        return group
    head = rest.split(".")[0].split("[")[0]
    if head in PHYSICS:
        return "physics"
    return "model" if head == "model" else "qoi"


# ---------------------------------------------------------------- gaps

def _known(spec, path) -> bool:
    try:
        return cs.get(spec, path)["status"] != "unknown"
    except PeriError:
        return False


def _derived(spec: dict) -> dict:
    try:
        return cs.derive(spec)
    except PeriError:
        return spec


def gaps(spec: dict) -> dict:
    s = _derived(spec)
    items = []
    for g in cs.gaps(s):
        p = g["path"]
        if p == "protected.model.s0":
            continue
        items.append({"path": p, "kind": "missing", "impact": impact_of(p), "recommendable": p in RECOMMENDERS
                      or p.startswith("protected.material."), "detail": "unknown"})
    items += _conflicts(s)
    rank = {"out_of_profile": 0, "conflict": 1, "missing": 2}
    items.sort(key=lambda g: (rank[g["kind"]], IMPACT[g["impact"]]))
    ask = [g["path"] for g in items if g["kind"] != "missing" or g["impact"] in ("physics", "model", "qoi")]
    ask = list(dict.fromkeys(ask))[:ASK_PER_ROUND]
    auto = [g["path"] for g in items if g["kind"] == "missing" and g["impact"] in ("numerics", "env") and g["recommendable"]]
    blocking = [g for g in items if g["kind"] != "missing" or g["impact"] not in ("numerics", "env")]
    return {"items": items, "ask_next": ask, "auto": auto, "ready_to_freeze": not blocking,
            "counts": {k: sum(g["kind"] == k for g in items) for k in rank}}


# spec-level M3 rules and the fields each needs; a rule runs in `gaps` only once its inputs are known
_GEOM = ("protected.geometry.type",)
RULE_INPUTS = {
    "R-ENV-01": ("env.peridigm_build",),
    "R-NL-01": ("protected.model.horizon", "numerics.h"),
    "R-NL-02": _GEOM + ("protected.model.horizon", "protected.precrack"),
    "R-NL-03": _GEOM + ("protected.model.horizon", "numerics.h"),
    "R-UNIT-01": _GEOM + tuple(f"protected.material.{k}" for k in ("rho", "E", "nu", "G0"))
                 + ("protected.model.horizon", "numerics.h", "numerics.t_final"),
}


def _out_of_profile(s: dict) -> list[dict]:
    """R-PROF-01 on the fields known so far (same sets as the rule, from profile.py)."""
    bad = []
    for path, allowed in (("protected.model.constitutive", profile.CONSTITUTIVE), ("protected.model.influence", profile.INFLUENCE),
                          ("protected.model.damage", profile.DAMAGE), ("protected.geometry.type", profile.GEOMETRY)):
        if _known(s, path) and cs.value(s, path) not in allowed:
            bad.append((path, cs.value(s, path), sorted(allowed)))
    for grp, allowed in (("loading", profile.LOAD_TYPES), ("constraints", profile.CONSTRAINT_TYPES)):
        for i, e in enumerate(s["protected"][grp]):
            v = e["value"] if isinstance(e["value"], dict) else {}
            if v.get("type") not in allowed:
                bad.append((f"protected.{grp}[{i}].type", v.get("type"), sorted(allowed)))
            if v.get("dir") not in profile.DIRS:
                bad.append((f"protected.{grp}[{i}].dir", v.get("dir"), sorted(profile.DIRS)))
    if _known(s, "protected.qoi"):
        bad += [("protected.qoi", q, sorted(profile.QOI)) for q in cs.value(s, "protected.qoi") or [] if q not in profile.QOI]
    if _known(s, "protected.precrack") and (cs.value(s, "protected.precrack") or {}).get("normal", "y") != "y":
        bad.append(("protected.precrack.normal", cs.value(s, "protected.precrack")["normal"], ["y"]))
    return [{"path": p.split("[")[0] if p.startswith("protected.qoi") else p, "kind": "out_of_profile", "impact": "physics",
             "rule": "R-PROF-01", "detail": {"value": v, "allowed": a}, "recommendable": False} for p, v, a in bad]


def _conflicts(s: dict) -> list[dict]:
    out = _out_of_profile(s)
    ready = {r for r, ins in RULE_INPUTS.items() if all(_known(s, p) for p in ins)}
    if ready:
        for r in checker.check(s, None, only=ready)["results"]:
            if r["status"] == "FAIL":
                out.append({"path": r["id"], "kind": "conflict", "impact": "env" if r["id"] == "R-ENV-01" else "model",
                            "rule": r["id"], "detail": r["detail"], "recommendable": False})
    pr = s["protected"]
    if pr["geometry"]["type"]["value"] == "box" and _known(s, "protected.precrack") and pr["precrack"]["value"]:
        try:
            c, g = pr["precrack"]["value"], {k: pr["geometry"][k]["value"] for k in ("Lx", "Ly", "Lz")}
            if not (0 <= c["x0"] <= g["Lx"] and 0 < c["y0"] < g["Ly"] and c["x0"] + c["length"] <= g["Lx"]
                    and c["length"] > 0):
                out.append({"path": "protected.precrack", "kind": "conflict", "impact": "physics", "rule": None,
                            "detail": {"reason": "precrack outside the body", "precrack": c, "geometry": g},
                            "recommendable": False})
        except (KeyError, TypeError):
            pass
    out += _empty_regions(s)
    out += _precrack_ties(s)
    return out


def _tie_ends(spec: dict, h: float) -> list[dict]:
    """R-PC-03 on the lattice the compiler will build, before compilation (same rule function as the checker)."""
    rule = checker.r_pc_end                            # the R-PC-03 rule function itself
    g = spec["protected"]["geometry"]
    if g["type"]["value"] != "box" or not spec["protected"]["precrack"]["value"]:
        return []
    from types import SimpleNamespace
    try:
        P = geometry.box_lattice(g["Lx"]["value"], g["Ly"]["value"], g["Lz"]["value"], h)
    except PeriError:
        return []
    _, detail = rule(SimpleNamespace(v=lambda p: cs.value(spec, p), manifest={"h": h}, X=P))
    return detail["tie_ends"]


def _precrack_ties(s: dict) -> list[dict]:
    if not all(_known(s, p) for p in _GEOM + ("protected.precrack", "numerics.h")):
        return []
    ties = _tie_ends(s, cs.value(s, "numerics.h"))
    if not ties:
        return []
    return [{"path": "protected.precrack", "kind": "conflict", "impact": "physics", "rule": "R-PC-03",
             "detail": {"reason": "an interior crack end lies on a lattice midline (floating-point tie); "
                                  "spec recommend protected.precrack gives the nearest end off the tie",
                        "tie_ends": ties}, "recommendable": True}]


def _empty_regions(s: dict) -> list[dict]:
    """R-BC-01 ahead of compilation when the lattice is already defined."""
    try:
        P, _ = compiler.points_of(s)
    except Exception:
        return []
    out = []
    for grp in ("loading", "constraints"):
        for i, e in enumerate(s["protected"][grp]):
            try:
                n = int(geometry.eval_region(e["value"]["region"], P).sum())
            except PeriError as err:
                out.append({"path": f"protected.{grp}[{i}]", "kind": "conflict", "impact": "physics", "rule": "R-BC-01",
                            "detail": {"reason": err.message}, "recommendable": False})
                continue
            if n == 0:
                out.append({"path": f"protected.{grp}[{i}]", "kind": "conflict", "impact": "physics", "rule": "R-BC-01",
                            "detail": {"reason": "region selects no point", "region": e["value"]["region"]},
                            "recommendable": False})
    return out


# ---------------------------------------------------------------- recommendations

class Need(Exception):
    """A recommendation needs other fields first."""


def _v(spec, path):
    leaf = cs.get(spec, path)
    if leaf["status"] == "unknown":
        raise Need(path)
    return leaf["value"]


def _rec(path, value, set_source, basis, impact, rule=None, confirm=None, **extra):
    protected = path.startswith("protected.")
    return {"path": path, "value": value, "set_source": set_source, "rule": rule, "status": "assumed",
            "basis": basis, "impact": impact,
            "needs_user_confirmation": protected if confirm is None else confirm, **extra}


def _nice_h(dims: list[float], h0: float) -> float | None:
    e = math.floor(math.log10(h0))
    cands = sorted({m * 10.0 ** k for k in range(e - 3, e + 1) for m in NICE_MANTISSAS if m * 10.0 ** k <= h0 * (1 + 1e-12)},
                   reverse=True)
    for h in cands:
        if all(abs(round(L / h) * h - L) <= 1e-9 * L for L in dims):
            return h
    return None


def _features(spec) -> dict:
    g = spec["protected"]["geometry"]
    dims = sorted([g[k]["value"] for k in ("Lx", "Ly", "Lz")])
    f = {"in_plane_min": dims[1]}
    pc = _v(spec, "protected.precrack")
    if pc:
        f["crack_length"] = pc["length"]
        f["ligament"] = g["Lx"]["value"] - pc["x0"] - pc["length"]
        f["crack_to_edge_y"] = min(pc["y0"], g["Ly"]["value"] - pc["y0"])
    return f


def rec_horizon(spec, hint):
    gtype = _v(spec, "protected.geometry.type")
    if gtype == "two_point":
        L = _v(spec, "protected.geometry.L")
        return [_rec("protected.model.horizon", M_TARGET * L, "recommended_confirmed",
                     ["R-NL-01", "R-NL-03", "kb/reviewed-cases/t0"],
                     "delta must exceed the point distance for the single bond to exist; it sets the bond stiffness "
                     "and hence the oscillation period", rule=None, h=L)]
    g = spec["protected"]["geometry"]
    dims = [_v(spec, f"protected.geometry.{k}") for k in ("Lx", "Ly", "Lz")]
    feats = _features(spec)
    h = _nice_h(dims, sorted(dims)[1] / POINTS_ACROSS)
    if h is None:
        return []
    while M_TARGET * h >= min(feats.values()):
        h2 = _nice_h(dims, h * 0.99)
        if h2 is None:
            return []
        h = h2
    n = int(np.prod([round(L / h) for L in dims]))
    ties = _tie_ends(spec, h)
    extra = {"precrack_ties": ties, "note": "R-PC-03: a crack end lies on a lattice tie at this h; after the "
             "horizon is set, spec recommend protected.precrack gives the shifted end for the user to confirm"} if ties else {}
    return [_rec("protected.model.horizon", M_TARGET * h, "recommended_confirmed",
                 ["R-NL-01", "R-NL-02", "R-NL-03", "kb/reviewed-cases/t2", "kb/reviewed-cases/t2mo", "kb/reviewed-cases/t3"],
                 "delta is a model length scale: it changes s0 through R-CAL-01, the stiffness near boundaries and the "
                 "crack path; v0.1 does no horizon sensitivity study", h=h, n_points=n, features=feats, **extra)]


def rec_precrack(spec, hint):
    """Only for R-PC-03: move each tied interior end outward by PC_END_SHIFT x h. Changes the physical crack length,
    so it is a recommendation the user must confirm."""
    h = _v(spec, "numerics.h")
    pc = _v(spec, "protected.precrack")
    ties = {round(t["x"], 12) for t in _tie_ends(spec, h)}
    if not pc or not ties:
        return []
    x0, x1 = pc["x0"], pc["x0"] + pc["length"]
    d = PC_END_SHIFT * h
    if round(x1, 12) in ties:
        x1 += d
    if round(x0, 12) in ties:
        x0 -= d
    new = {**pc, "x0": x0, "length": x1 - x0}
    return [_rec("protected.precrack", new, "recommended_confirmed", ["R-PC-03", "kb/reviewed-cases/t2mo"],
                 f"the crack end moves by {d:.3g} m to leave the lattice tie; the crack length changes from "
                 f"{pc['length']:.6g} to {new['length']:.6g} m", rule="R-PC-03")]


def rec_h(spec, hint):
    d = _v(spec, "protected.model.horizon")
    if _v(spec, "protected.geometry.type") == "two_point":
        h = _v(spec, "protected.geometry.L")
        return [_rec("numerics.h", h, "derived", ["R-NL-01"], "two_point: h is the point distance", rule="R-NL-01", confirm=False)]
    h = d / M_TARGET
    return [_rec("numerics.h", h, "derived", ["R-NL-01", "R-NL-03", "R-GEO-01"],
                 "sets the point count and cost; the lattice must divide every dimension (R-GEO-01)", rule="R-NL-01",
                 confirm=False)]


def _period(spec) -> float:
    s = copy.deepcopy(spec)
    if cs.get(s, "numerics.h")["status"] == "unknown":
        s["numerics"]["h"] = {"value": _v(spec, "protected.geometry.L"), "source": "derived", "status": "assumed", "rule": "R-NL-01"}
    P, V = compiler.points_of(s)
    K, mu = profile.moduli(_v(spec, "protected.material.E"), _v(spec, "protected.material.nu"))
    pairs = bonds.pairs_within(P, _v(spec, "protected.model.horizon"))
    crit = bonds.critical_dt(P, pairs, np.full(len(P), V), _v(spec, "protected.material.rho"), K, mu)
    return math.pi * crit["dt_crit"], crit["dt_crit"]


def rec_dt_fixed(spec, hint):
    if _v(spec, "protected.geometry.type") == "two_point":
        T, crit = _period(spec)
        return [_rec("numerics.dt_fixed", T / DT_PER_PERIOD, "derived", ["R-TI-01", "kb/reviewed-cases/t0"],
                     "Peridigm's own stable-step estimate is unsafe for the two-point bond (T0 finding); a fixed step "
                     "well below the independent limit is used", rule="R-TI-01", confirm=False, dt_crit=crit, period=T)]
    return [_rec("numerics.dt_fixed", None, "derived", ["R-TI-01", "kb/reviewed-cases/t2"],
                 "null = Peridigm estimate x dt_safety; R-TI-01 compares it with the independent limit",
                 rule="R-TI-01", confirm=False)]


def rec_dt_safety(spec, hint):
    return [_rec("numerics.dt_safety", DT_SAFETY_DEFAULT, "profile_default", ["R-TI-01", "kb/reviewed-cases/t2"],
                 "stability margin; R-TI-01 fails if the resulting step exceeds the independent limit", confirm=False)]


def rec_t_final(spec, hint):
    if _v(spec, "protected.geometry.type") == "two_point":
        T, _ = _period(spec)
        return [_rec("numerics.t_final", T_FINAL_PERIODS * T, "recommended_confirmed", ["kb/reviewed-cases/t0"],
                     "observation window; too short misses the behaviour the user asked about", confirm=True, period=T)]
    c = math.sqrt(_v(spec, "protected.material.E") / _v(spec, "protected.material.rho"))
    Ly = _v(spec, "protected.geometry.Ly")
    return [_rec("numerics.t_final", T_FINAL_TRANSITS * Ly / c, "recommended_confirmed", ["kb/reviewed-cases/t2"],
                 "observation window; crack initiation and growth must happen inside it", confirm=True,
                 wave_speed=c, transit=Ly / c)]


def rec_output_every(spec, hint):
    acc = _v(spec, "protected.acceptance") or {}
    if acc.get("damage_reconstruction"):
        return [_rec("numerics.output_every", 1, "derived", ["R-OUT-02", "R-DMG-01"],
                     "damage reconstruction needs every step (irreversible bonds)", rule="R-OUT-02", confirm=False)]
    dt = _v(spec, "numerics.dt_fixed")
    if dt is None:
        return [_rec("numerics.output_every", 1, "derived", ["R-OUT-02"], "step size not known before compilation",
                     rule="R-OUT-02", confirm=False)]
    n = round(_v(spec, "numerics.t_final") / dt)
    return [_rec("numerics.output_every", max(1, n // TARGET_OUTPUTS), "derived", ["R-OUT-02"],
                 "output volume vs time resolution", rule="R-OUT-02", confirm=False, n_steps=n)]


def rec_ranks(spec, hint):
    try:
        P, _ = compiler.points_of(spec)
        n = len(P)
    except Exception:
        raise Need("numerics.h")
    r = 1 if n < RANKS_SMALL_N else min(RANKS_DEFAULT, config.MAX_NP)
    return [_rec("env.mpi_ranks", r, "profile_default", ["experiments/03-peripilot-g1/cases/t3/np4-record"],
                 "wall time only; the solution must not depend on it", confirm=False, n_points=n)]


def rec_build(spec, hint):
    from .executor import exe_sha256
    return [_rec("env.peridigm_build", exe_sha256(), "profile_default", ["R-ENV-01", "experiments/03-peripilot-g1/wp0.1-build"],
                 "pins the frozen build", confirm=False)]


def rec_single(path, allowed):
    def f(spec, hint):
        (only,) = sorted(allowed)
        return [_rec(path, only, "profile_default", ["R-PROF-01"], "the only option inside P1", confirm=False)]
    return f


def rec_damage(spec, hint):
    return [_rec("protected.model.damage", "critical_stretch", "recommended_confirmed", ["R-PROF-01", "R-CAL-01"],
                 "the only damage law in P1; 'none' turns fracture off (elastic benchmark)")]


def rec_acceptance(spec, hint):
    dmg = _v(spec, "protected.model.damage")
    return [_rec("protected.acceptance", {"damage_reconstruction": dmg == "critical_stretch"}, "recommended_confirmed",
                 ["R-DMG-01", "R-OUT-02"], "decides which independent checks gate the verdict")]


def rec_material(path):
    key = path.rsplit(".", 1)[1]

    def f(spec, hint):
        table = json.loads((KB / "materials.json").read_text())
        h = (hint or "").strip().lower()
        out = []
        for name, m in table.items():
            if name.startswith("_") or (h and h != name and h not in m.get("aliases", [])):
                continue
            e = m[key]
            out.append(_rec(path, e["value"], "recommended_confirmed", [e["basis"], "kb/materials.json"],
                            "material constants enter s0 (R-CAL-01) and the wave speeds", material=name, unit=e["unit"]))
        return out
    return f


RECOMMENDERS = {
    "protected.model.horizon": rec_horizon,
    "protected.model.constitutive": rec_single("protected.model.constitutive", set(profile.CONSTITUTIVE)),
    "protected.model.influence": rec_single("protected.model.influence", profile.INFLUENCE),
    "protected.model.damage": rec_damage,
    "protected.acceptance": rec_acceptance,
    "numerics.h": rec_h,
    "protected.precrack": rec_precrack,
    "numerics.dt_fixed": rec_dt_fixed,
    "numerics.dt_safety": rec_dt_safety,
    "numerics.t_final": rec_t_final,
    "numerics.output_every": rec_output_every,
    "env.mpi_ranks": rec_ranks,
    "env.peridigm_build": rec_build,
}
for _k in ("rho", "E", "nu", "G0"):
    RECOMMENDERS[f"protected.material.{_k}"] = rec_material(f"protected.material.{_k}")

ASK_ONLY = "physical intent of the request (geometry, precrack, loads, constraints, QoI): ask the user"
# protected.precrack has a recommender only for the R-PC-03 tie fix; otherwise it returns no candidate


def recommend(spec: dict, path: str, hint: str | None, ledger: Path | None) -> dict:
    cs.get(spec, path) if not path.endswith("]") else None
    fn = RECOMMENDERS.get(path)
    if path == "protected.material.G0" and cs.value(spec, "protected.model.damage") == "none":
        return {"path": path, "candidates": [], "reason": cs.G0_NOT_APPLICABLE}
    if fn is None:
        return {"path": path, "candidates": [], "reason": ASK_ONLY}
    try:
        cands = fn(spec, hint)
    except Need as n:
        return {"path": path, "candidates": [], "reason": f"needs {n.args[0]} first"}
    book = _load(ledger)
    for c in cands:
        c["rec_id"] = "rec-" + hashlib.sha256(json.dumps([c["path"], c["value"], len(book)], default=str).encode()).hexdigest()[:8]
        book.append(c)
    if ledger:
        ledger.write_text(json.dumps(book, indent=1, default=str) + "\n")
    return {"path": path, "candidates": cands,
            "reason": None if cands else f"no reviewed recommendation for hint {hint!r}"}


def _load(ledger: Path | None) -> list:
    return json.loads(ledger.read_text()) if ledger and ledger.exists() else []


# ---------------------------------------------------------------- value shapes (before the leaf is written)

_NUM = (int, float)


def _shape(path: str):
    base = path.split("[")[0]
    if base in ("protected.loading", "protected.constraints"):
        return "entry"
    return {"protected.geometry.tilt": list, "protected.model.calibration": str, "protected.striker.shape": str, "protected.striker.size": "size",
            "protected.geometry.type": str, "protected.precrack": "precrack", "protected.qoi": "qoi",
            "protected.acceptance": dict, "protected.model.constitutive": str, "protected.model.influence": str,
            "protected.model.damage": str, "env.peridigm_build": str, "env.mpi_ranks": int,
            "numerics.dt_fixed": "num_or_null", "protected.model.s0": "num_or_null"}.get(path, "num")


def check_shape(path: str, value) -> None:
    want = _shape(path)
    bad = None
    if want == "entry":
        keys = {"name", "region", "type", "dir"}
        if not isinstance(value, dict) or not keys <= set(value):
            bad = f"a JSON object with keys {sorted(keys)} (+ value unless fixed)"
    elif want == "precrack":
        if value is not None and (not isinstance(value, dict) or not {"x0", "y0", "length"} <= set(value)):
            bad = 'null or a JSON object {"x0", "y0", "length", "normal": "y"}'
    elif want == "qoi":
        if not isinstance(value, list) or not all(isinstance(q, str) for q in value):
            bad = "a JSON list of QoI names"
    elif want == "size":
        if isinstance(value, bool) or not isinstance(value, (*_NUM, list)):
            bad = "a diameter, or [[xmin, xmax], [ymin, ymax]]"
    elif want == "num_or_null":
        if value is not None and (isinstance(value, bool) or not isinstance(value, _NUM)):
            bad = "a number or null"
    elif want == "num":
        if isinstance(value, bool) or not isinstance(value, _NUM):
            bad = "a number in SI units"
    elif want is int:
        if isinstance(value, bool) or not isinstance(value, int):
            bad = "an integer"
    elif not isinstance(value, want):
        bad = f"a JSON {want.__name__}"
    if bad:
        raise PeriError("SPEC_SCHEMA", f"{path} must be {bad}; got {json.dumps(value, default=str)[:200]}")


# ---------------------------------------------------------------- provenance gate for `spec set`

SINGLE_OPTION = {"protected.model.constitutive", "protected.model.influence"}


def gate_set(path: str, value, source: str, quote: str | None, rec_id: str | None, ledger: Path | None) -> dict:
    """Return the leaf arguments allowed for this set, or raise SPEC_PROVENANCE / REC_NOT_FOUND."""
    protected = path.startswith("protected.")
    rec = None
    if rec_id:
        rec = next((r for r in _load(ledger) if r["rec_id"] == rec_id), None)
        if rec is None or rec["path"] != path:
            raise PeriError("REC_NOT_FOUND", f"{rec_id} is not a recommendation for {path}")
        if value is not _MISSING and value != rec["value"]:
            raise PeriError("SPEC_PROVENANCE", f"value differs from recommendation {rec_id}", recommended=rec["value"])
        value = rec["value"]
    if value is _MISSING:
        raise PeriError("USAGE", "a value or --rec is required")
    out = {"value": value, "status": "confirmed", "rule": None, "quote": quote}
    if source == "user":
        if protected and not quote:
            raise PeriError("SPEC_PROVENANCE", "protected fields from the user need --quote with the user's words")
        if rec:
            raise PeriError("SPEC_PROVENANCE", "a recommended value is source recommended_confirmed, not user")
        return out
    if source == "recommended_confirmed":
        if not rec or not quote:
            raise PeriError("SPEC_PROVENANCE", "recommended_confirmed needs --rec and --quote with the user's confirmation")
        return out | {"note_extra": f"{rec_id}: {'; '.join(map(str, rec['basis']))}"}
    if source in ("profile_default", "derived"):
        if not rec or rec["set_source"] != source:
            raise PeriError("SPEC_PROVENANCE", f"{source} needs --rec of a recommendation with set_source {source}")
        if protected and path not in SINGLE_OPTION:
            raise PeriError("SPEC_PROVENANCE", f"protected field {path} cannot be {source}; ask the user")
        return out | {"status": "assumed" if source == "derived" else "confirmed", "rule": rec.get("rule"),
                      "note_extra": f"{rec_id}: {'; '.join(map(str, rec['basis']))}"}
    raise PeriError("SPEC_SCHEMA", f"unknown source {source!r}")


_MISSING = object()


# ---------------------------------------------------------------- freeze summary and token

def summary(spec: dict, parent: dict | None) -> dict:
    s = cs.derive(spec)
    rows = [{"path": p, "value": leaf["value"], "source": leaf["source"], "status": leaf["status"],
             **({"quote": leaf["quote"]} if "quote" in leaf else {})} for p, leaf in cs._leaves(s)]
    changed = []
    if parent:
        old = {p: leaf["value"] for p, leaf in cs._leaves(parent) if p.startswith("protected")}
        new = {p: leaf["value"] for p, leaf in cs._leaves(s) if p.startswith("protected")}
        changed = [{"path": p, "before": old.get(p), "after": new.get(p)} for p in sorted(set(old) | set(new))
                   if old.get(p) != new.get(p)]
    return {"spec_id": s["spec_id"], "revision": s["revision"], "fields": rows, "assumed": cs.assumed(s),
            "protected_changes_vs_parent": changed, "confirm_token": cs.spec_hash(s)[:12],
            "missing_protected": [g["path"] for g in cs.gaps(s) if g["group"] == "protected"]}
