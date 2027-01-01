"""Diagnostics on input files: a copy of a deck in which exactly one thing is changed.

diagnose.py does this for cards, on the CaseSpec. Here it is done on the deck, so that a described scene and a user's own
YAML get the same treatment. Every child is read back (contract.read) and compared with its parent; a child that differs
in more than its action allows is an error, not a warning.

    time_step    half the time step
    longer       twice the duration, only if the loads stay as they are after the end
    slower       the same final displacement in twice the time, only if the loading speed was chosen by PeriPilot
    nudge        the thrown body moved sideways by a fraction of a spacing
    calibration  the other fracture calibration of an uncracked body, only if its material has both constants
    spacing      a finer grid at the same horizon"""
from __future__ import annotations

import copy
import math
import re
import shutil
from pathlib import Path

import numpy as np

from . import bonds, contract, deck as dk, geometry, impact, intake, profile, questions, trust
from .errors import PeriError

TRIES = 12
FINER = (1.2, 1.6)                  # the finer spacing is the old one divided by a factor in this range
MOVES = {"time_step": {"dt", "output_every"}, "longer": {"t_final", "output_every"}, "slower": {"t_final", "output_every"}, "nudge": set(),
         "calibration": set(), "spacing": {"h", "points", "dt", "output_every", "contact_radius", "contact_spring"}}      # numerics each action may change
ALLOWED = {"time_step": (), "longer": ("t_final",), "slower": (), "nudge": (), "calibration": ("breaks_at",), "spacing": ()}


def _out(d: dict) -> dict:
    return next(v for k, v in d.items() if k.startswith("Output") and isinstance(v, dict))


def _conditions(d: dict):
    return [(k, v) for k, v in d.get("Boundary Conditions", {}).items() if isinstance(v, dict)]


def constant_after_end(d: dict) -> bool:
    T = float(d["Solver"]["Final Time"])
    for _, bc in _conditions(d):
        if str(bc.get("Type", "")).startswith("Initial"):
            continue
        a, b, c = (intake.at_time(bc.get("Value"), t) for t in (T, 1.5 * T, 2 * T))
        if a is None or b is None or c is None or max(abs(b - a), abs(c - a)) > 1e-9 * max(abs(a), 1e-30):
            return False
    return True


def available(folder: Path, c: dict) -> dict[str, str | None]:
    """{action: None if it applies, else the reason why it does not}. Actions that make no sense are left out."""
    d = dk.load(folder / "input.yaml")
    out: dict[str, str | None] = {"time_step": None, "spacing": None}
    m = questions.moving(c)
    if m is not None:
        out["nudge"] = None
    if constant_after_end(d):
        out["longer"] = None
    elif c.get("rate") == "chosen":
        out["slower"] = None
    if c.get("other_calibration"):
        out["calibration"] = None
    if c["entry"] == "deck":
        try:
            _lattices(folder, d)
        except PeriError as e:
            out["spacing"] = e.message
    return out


# ---------------------------------------------------------------- finer points

def _lattices(folder: Path, d: dict) -> list[dict]:
    """Each block as cells of one cubic lattice along the axes."""
    raw = np.loadtxt(dk.beside(folder, d["Discretization"]["Input Mesh File"]), ndmin=2)
    out = []
    for b in sorted(set(raw[:, 3].astype(int).tolist())):
        ix = np.nonzero(raw[:, 3].astype(int) == b)[0]
        P = raw[ix, :3]
        h = float(np.median(intake.cKD(P))) if len(P) > 1 else 0.0
        lo = P.min(0)
        g = (P - lo) / h if h else np.zeros_like(P)
        if not h or np.abs(g - np.round(g)).max() > .02:
            raise PeriError("USAGE", f"block_{b} 的点不在规则网格上（或物体是倾斜的），还不能自动加密")
        out.append({"block": b, "ids": ix, "h": h, "lo": lo - h / 2, "cell": np.round(g).astype(int), "V": raw[ix, 4]})
    return out


POWER = 7                           # at a fixed horizon the work grows with this power of the refinement


def finer_spacings(sizes: np.ndarray, h: float, horizon: float | None = None, most: float | None = None, even: bool = False) -> list[float]:
    """Spacings in the FINER range at which no neighbour sits exactly on the horizon, best first: every side close to a whole
    number of points, and the cheaper of equal ones. `most`: only those that cost at most so many times the present run;
    if there are none, the cheapest. `even`: rows are counted as scene.lattice does, in pairs on long sides."""
    out = []
    for f in np.linspace(*FINER, 81):
        if horizon and float(np.abs(geometry.lattice_shells(horizon, h / f) - horizon).min()) < 5 * profile.SHELL_CLEARANCE * h / f:
            continue
        x = np.asarray(sizes) / (h / f)
        n = np.where(even & (x > 7) & (np.abs(x - np.round(x)) > 1e-6 * x), 2 * np.round(x / 2), np.round(x))
        err = float((np.abs(x - n) / x).max()) + .01 * (f - FINER[0])         # prefer the cheaper of equal ones
        out.append((round(err, 12), float(-h / f), tuple(n.astype(int).tolist())))
    if not out:
        raise PeriError("USAGE", "找不到合适的更细网格")
    if most is not None:
        out = [x for x in out if (h / -x[1]) ** POWER <= most] or [min(out, key=lambda x: x[1])]
    first, rest, seen = [], [], set()                           # other row counts first: a crack may need an even number of rows
    for _, x, n in sorted(out):
        (rest if n in seen else first).append(-x)
        seen.add(n)
    return first + rest


def _refine_points(folder: Path, out: Path, d: dict, horizon: float, k_th: int = 0, most: float | None = None) -> tuple[dict, float, float]:
    """Resample every block on a finer lattice: a new point belongs to the body, and to a node set, if the old cell it
    lies in does. Mass is kept through the point volume."""
    L = _lattices(folder, d)
    h = float(np.median([x["h"] for x in L]))
    if max(abs(x["h"] - h) for x in L) > .01 * h:
        raise PeriError("USAGE", "各物体的点距不同，还不能自动加密")
    sets = {k: np.atleast_1d(np.loadtxt(dk.beside(folder, v), dtype=int)) - 1 for k, v in d["Boundary Conditions"].items()
            if not isinstance(v, dict) and dk.beside(folder, v).is_file()}
    if any(not isinstance(v, dict) and k not in sets for k, v in d["Boundary Conditions"].items() if "node set" in k.lower().replace("_", " ")):
        raise PeriError("USAGE", "点集直接写在 YAML 里，还不能自动加密")
    new_h = finer_spacings(np.concatenate([(x["cell"].max(0) + 1) * h for x in L]), h, horizon, most)[k_th]
    rows, member, start = [], {k: [] for k in sets}, 0
    n_old = sum(len(x["ids"]) for x in L)
    for x in L:
        shape = x["cell"].max(0) + 1
        size = shape * h
        n = np.maximum(1, np.round(size / new_h).astype(int))
        table = np.full(shape, -1)
        table[tuple(x["cell"].T)] = x["ids"]
        G = np.stack(np.meshgrid(*[np.arange(k) for k in n], indexing="ij"), -1).reshape(-1, 3)
        rel = (G + .5) * new_h + (size - n * new_h) / 2
        cell = np.clip(np.floor(rel / h).astype(int), 0, shape - 1)
        old = table[tuple(cell.T)]
        keep = old >= 0
        P, old = x["lo"] + rel[keep], old[keep]
        V = x["V"].sum() / len(P)
        rows.append(np.c_[P, np.full(len(P), x["block"]), np.full(len(P), V)])
        for k, ids in sets.items():
            flag = np.zeros(n_old, bool)
            flag[ids] = True
            member[k].append(np.nonzero(flag[old])[0] + start)
        start += len(P)
    raw = np.vstack(rows)
    np.savetxt(dk.beside(out, d["Discretization"]["Input Mesh File"]), raw, fmt=["%.17g"] * 3 + ["%d", "%.17g"])
    for k, parts in member.items():
        np.savetxt(dk.beside(out, d["Boundary Conditions"][k]), np.concatenate(parts) + 1, fmt="%d")
    return d, h, new_h


def step_limit(folder: Path) -> float:
    """Stable step of a deck, with the contact springs."""
    a = intake.Audit(folder / "input.yaml")
    a.points()
    a.materials()
    con = a.sec("Contact")
    ks = a.num(next(iter(con.get("Models", {}).values()), {}), "Spring Constant") if con else None
    w = 0.0
    for b, bk in a.blocks().items():
        q, m = a.blk == b, a.sec("Materials")[bk["Material"]]
        if q.sum() < 2:
            continue
        rho, dl = a.num(m, "Density"), a.num(bk, "Horizon")
        P = bonds.pairs_within(a.X[q], dl)
        x = (2 / bonds.critical_dt(a.X[q], P, a.V[q], rho, *a.moduli(m))["dt_crit"]) ** 2
        w = max(w, x + (impact.contact_omega2(ks, dl, float(np.median(a.V[q])), rho) if ks else 0))
    return 2 / math.sqrt(w)


# ---------------------------------------------------------------- children

def derive(folder: str | Path, out: str | Path, action: str, rebuild=None, most: float | None = None) -> dict:
    """Write the child deck of one action into `out` and return its contract (question and origin taken over).

    `rebuild(out, spacing)` makes the finer deck of a described scene from its true shapes; without it the points are
    resampled. `most` limits the cost of a finer grid, in units of this run."""
    folder, out = Path(folder), Path(out)
    c = contract.load(folder)
    why = available(folder, c)
    kind = trust.kind(action)
    if kind not in why or why[kind]:
        raise PeriError("USAGE", why.get(kind) or f"{action} does not apply to this set-up")
    d = dk.load(folder / "input.yaml")
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    for n in intake._files(folder / "input.yaml", d):
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(folder / n, out / n)
    ver, o = d["Solver"].get("Verlet", {}), _out(d)
    every = int(o.get("Output Frequency", 1))

    def scale_step(f: float) -> None:
        k = "Fixed dt" if "Fixed dt" in ver else "Safety Factor"
        ver[k] = float(f"{float(ver.get(k, 1.0)) * f:.6g}")
        o["Output Frequency"] = max(1, round(every / f))

    if action == "time_step":
        scale_step(.5)
    elif action == "longer":
        d["Solver"]["Final Time"] = 2 * float(d["Solver"]["Final Time"])
        o["Output Frequency"] = 2 * every
    elif action == "slower":
        d["Solver"]["Final Time"] = 2 * float(d["Solver"]["Final Time"])
        o["Output Frequency"] = 2 * every
        for _, bc in _conditions(d):
            if not str(bc["Type"]).startswith("Initial"):
                bc["Value"] = re.sub(r"\bt\b", "(t*0.5)", str(bc["Value"]))
    elif action == "calibration":
        for name, s0 in c["other_calibration"].items():
            dm = d["Damage Models"][name]
            key = next(k for k in dm if k in ("Critical Stretch", "Critical Stretch_tension"))
            dm[key] = float(s0)
    elif kind == "nudge":
        m = questions.moving(c)
        ax = "xyz".index(next(l["dir"] for l in c["physics"]["loads"] if l["body"] == m and l["kind"] == "Initial Velocity"))
        f = dk.beside(out, d["Discretization"]["Input Mesh File"])
        raw = np.loadtxt(f, ndmin=2)
        q = raw[:, 3].astype(int) == c["blocks"][m]
        for k, s in zip([k for k in range(3) if k != ax], trust.shift(action)):
            raw[q, k] += s * c["numerics"]["h"]
        np.savetxt(f, raw, fmt=["%.17g"] * 3 + ["%d", "%.17g"])
    elif rebuild is not None:
        sizes = np.array([b["size"] for b in c["physics"]["bodies"]]).ravel()
        for new_h in finer_spacings(sizes, c["numerics"]["h"], c["physics"]["bodies"][0]["horizon"], most, True)[:TRIES]:
            rebuild(out, new_h)
            if not contract.compare(c, contract.read(out / "input.yaml"), ALLOWED[kind]):       # otherwise the sizes are rounded too far apart: another grid
                break
        d = None
    else:
        old = step_limit(folder)
        for k in range(TRIES):                                      # the user's crack stays where it is: the points must suit it
            try:
                d, h0, h1 = _refine_points(folder, out, d, c["physics"]["bodies"][0]["horizon"], k, most)
            except IndexError:                                      # the limit left fewer grids than tries
                raise PeriError("USAGE", "在允许的计算量内，没有适合初始裂纹的更细网格")
            dk.save(d, out / "input.yaml")
            a = intake.Audit(out / "input.yaml")
            a.points()
            a.cracks()
            if not any(f["code"] == "crack" and f["level"] == "error" for f in a.findings):
                break
        else:
            raise PeriError("USAGE", "更细的网格上，初始裂纹总是压在点上，还不能自动加密")
        if d.get("Contact"):
            for m in d["Contact"]["Models"].values():
                if "Contact Radius" in m:
                    m["Contact Radius"] = float(m["Contact Radius"]) * h1 / h0
                if "Spring Constant" in m:
                    m["Spring Constant"] = impact.finer_spring(float(m["Spring Constant"]), h0, h1)
        dk.save(d, out / "input.yaml")
        if "Fixed dt" in ver:
            scale_step(float(f"{step_limit(out) / old:.3g}"))
    if d is not None:
        dk.save(d, out / "input.yaml")
    child = contract.make(out / "input.yaml", c["entry"], c["question"], c["sources"], c["text"])
    child |= {k: c[k] for k in ("rate", "other_calibration", "band") if k in c} | ({"band": c["numerics"]["h"]} if action == "spacing" and "band" not in c else {}) | {"parent": c["hash"], "changed": action}
    diff = contract.compare(c, child, ALLOWED[kind])
    n, m = c["numerics"], child["numerics"]
    diff += [f"{k}: {n[k]} / {m[k]}" for k in n if k not in MOVES[kind] and n[k] != m[k] and not (isinstance(n[k], float) and abs(n[k] - m[k]) <= 1e-4 * abs(n[k]))]
    if diff:
        raise PeriError("REPAIR_PROTECTED_DIFF", f"diagnostic {action} would change more than it may: {'; '.join(diff)}", differences=diff)
    contract.save(contract.freeze(child, f"diagnostic {action}, physics unchanged"), out)
    return contract.load(out)


def costs(c: dict) -> dict[str, float]:
    """Expected cost of each kind of check for this case, in units of its own run. At a fixed horizon the points, their
    neighbours and the steps grow with the third, third and first power of the refinement."""
    out = {"calibration": 1.0, "nudge": 1.0, "time_step": 2.0, "longer": 2.0, "slower": 2.0}
    try:
        n = c["numerics"]
        sizes = np.array([b["size"] for b in c["physics"]["bodies"]]).ravel()
        out["spacing"] = (n["h"] / finer_spacings(sizes, n["h"], c["physics"]["bodies"][0]["horizon"], even=c["entry"] != "deck")[0]) ** POWER
        out["spacing2"] = out["spacing"] ** 2
    except PeriError:
        pass
    return out


def cost(c: dict) -> float:
    """Work of a run in arbitrary units: points x neighbours x steps."""
    n, d = c["numerics"], max(b["horizon"] or 0 for b in c["physics"]["bodies"])
    return n["points"] * (d / n["h"]) ** 3 * n["t_final"] / n["dt"]
