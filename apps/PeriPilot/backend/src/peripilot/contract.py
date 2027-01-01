"""One contract for every entry: what will be computed, read back from the input files themselves.

A card, a described scene and a user's YAML keep their own forms, but all of them end as a Peridigm deck. `read` parses
that deck into the same physical statement, so the thing that is confirmed, frozen and compared is what the solver gets
and not what somebody meant to write.

    question   what the user wants to know (questions.py), with its source
    physics    bodies (size, shape, mass, material), what is glued, cracks, loads, horizon and critical stretch
    numerics   spacing, time step, duration, output, contact constants
    sources    where each stated or chosen value came from

`compare` lists physical differences between two contracts within the resolution of their grids. `frozen` / `verify_frozen`
tie a contract to the files. A changed horizon is a changed model, so it is physics here."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np
from scipy.spatial import cKDTree

from . import bonds, intake, profile
from .errors import PeriError

VERSION = 1
FILE = "contract.json"
FRACTIONS = (0.0, .25, .5, .75, 1.0)            # a load is recorded by its values at these fractions of the duration
FORMS = (" Bond Associated Correspondence", " Hypoelastic Correspondence", " Correspondence")


def _sig(x, n: int = 7):
    if isinstance(x, dict):
        return {k: _sig(v, n) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [_sig(v, n) for v in x]
    if isinstance(x, (float, np.floating)):
        return 0.0 if abs(x) < 1e-15 or not math.isfinite(x) else float(f"{float(x):.{n}g}")
    return int(x) if isinstance(x, np.integer) else x


def _between(X: np.ndarray, where: np.ndarray, reach: float) -> np.ndarray:
    """Pairs (i, j) of points of two different bodies within `reach`."""
    out, ids = [np.zeros((0, 2), int)], sorted(set(where.tolist()))
    for k, i in enumerate(ids):
        for j in ids[k + 1:]:
            a, b = np.nonzero(where == i)[0], np.nonzero(where == j)[0]
            if len(a) and len(b):
                near = cKDTree(X[a]).query(X[b], distance_upper_bound=reach * (1 + 1e-9))[0]
                b = b[np.isfinite(near)]
                m = cKDTree(X[a]).sparse_distance_matrix(cKDTree(X[b]), reach, output_type="coo_matrix") if len(b) else None
                if m is not None and m.nnz:
                    out.append(np.c_[a[m.row], b[m.col]])
    return np.vstack(out)


def _law(name: str) -> tuple[str, str]:
    for f in FORMS:
        if name.endswith(f):
            return name[:-len(f)], f.strip()
    return name, "standard"


def read(deck: str | Path) -> dict:
    """{"physics", "numerics", "names"} of a deck with a point cloud. Bodies are ordered by mass, heaviest first."""
    a = intake.Audit(Path(deck))
    if a.d is not None:
        a.points()
        a.materials()
        ver = a.sec("Solver").get("Verlet")
        if isinstance(ver, dict) and not a.num(ver, "Fixed dt"):
            a.time()                                                # the step follows from a safety factor
    if a.d is None or a.X is None or not hasattr(a, "h"):
        raise PeriError("CONTRACT_UNREADABLE", "the physical content can be read back only from a deck with a point cloud (Text File)")
    X, h, blocks = a.X, a.h, a.blocks()
    sets, tf = a._sets(), a.num(a.sec("Solver"), "Final Time") or 0.0
    bodies = []
    for b in sorted(set(a.blk.tolist())):
        bk, q = blocks[b], np.nonzero(a.blk == b)[0]
        m = a.sec("Materials").get(bk.get("Material"), {})
        KG, rho = a.moduli(m) or (float("nan"),) * 2, a.num(m, "Density") or float("nan")
        K, G = KG
        law, form = _law(str(m.get("Material Model", "")))
        dm = a.sec("Damage Models").get(bk.get("Damage Model"))
        P = X[q]
        c = P.mean(0)
        bodies.append({"block": b, "ids": q, "name": re.sub(r"^B ", "", bk["_name"]), "centre": c, "mass": rho * a.V[q].sum(), "volume": a.V[q].sum(),
                       "size": np.ptp(P, axis=0) + h, "radii": np.sqrt(np.maximum(np.linalg.eigvalsh(np.cov(P.T, bias=True)) if len(P) > 1 else np.zeros(3), 0)),
                       "material": {"law": law, "form": form, "E": 9 * K * G / (3 * K + G), "nu": (3 * K - 2 * G) / (2 * (3 * K + G)),
                                    **({"yield": a.num(m, "Yield Stress")} if a.num(m, "Yield Stress") else {})},
                       "horizon": a.num(bk, "Horizon"), "breaks_at": profile.read_critical_stretch(dm) if dm else None,
                       "damage_law": dm.get("Damage Model") if dm else None})
    bodies.sort(key=lambda x: (-round(math.log(x["mass"] or 1e-300), 3), x["centre"].tolist()))
    origin = bodies[0]["centre"].copy()
    planes = [f for f in a.sec("Discretization").get("Bond Filters", {}).values() if isinstance(f, dict) and f.get("Type") == "Rectangular_Plane"]
    other = [f for f in a.sec("Discretization").get("Bond Filters", {}).values() if isinstance(f, dict) and f.get("Type") != "Rectangular_Plane"]

    out = []
    where = np.full(len(X), -1)
    for i, b in enumerate(bodies):
        where[b["ids"]] = i
    cracks = []
    if planes:
        for i, b in enumerate(bodies):
            for f in planes:
                Q = X[b["ids"]]
                Q = Q[np.abs((Q - [f[f"Lower_Left_Corner_{k}"] for k in "XYZ"]) @ np.array([f[f"Normal_{k}"] for k in "XYZ"], float)) <= b["horizon"]]
                if len(Q) < 2:                                  # only points within reach of the plane can have a bond across it
                    continue
                P = bonds.pairs_within(Q, b["horizon"])
                cut = bonds.cut_by_rectangular_plane(Q, P, f)
                if cut.any():
                    mid = (Q[P[cut, 0]] + Q[P[cut, 1]]) / 2
                    n = np.array([f[f"Normal_{k}"] for k in "XYZ"], float)
                    cracks.append({"body": i, "normal": np.abs(n), "centre": (mid.min(0) + mid.max(0)) / 2 - origin, "size": np.ptp(mid, axis=0) * (n == 0)})
    glued = []
    if len(bodies) > 1:
        P = _between(X, where, max(b["horizon"] or 0 for b in bodies))
        keep = np.ones(len(P), bool)
        for f in planes:
            keep &= ~bonds.cut_by_rectangular_plane(X, P, f)
        glued = sorted({tuple(sorted(x)) for x in where[P[keep]].tolist()})
    loads = []
    for n, bc in a.sec("Boundary Conditions").items():
        if not isinstance(bc, dict):
            continue
        ids = sets.get(bc.get("Node Set"))
        ids = np.arange(len(X)) if ids is None else np.asarray(ids) - 1
        v = [intake.at_time(bc.get("Value"), t * tf) for t in FRACTIONS]
        for i in sorted(set(where[ids].tolist())):
            q = ids[where[ids] == i]
            kind = str(bc.get("Type"))
            val = str(bc.get("Value")) if any(x is None for x in v) else [x * (a.V[q].sum() if kind == "Body Force" else 1) for x in v]
            loads.append({"body": i, "kind": kind, "dir": bc.get("Coordinate"), "value": val[:1] if kind.startswith("Initial") and isinstance(val, list) else val,
                          "whole": bool(len(q) == len(bodies[i]["ids"])), "centre": X[q].mean(0) - origin, "size": np.ptp(X[q], axis=0) + h})
    loads.sort(key=lambda x: (x["body"], x["kind"], str(x["dir"]), [round(c / h) for c in x["centre"]]))
    for b in bodies:
        out.append({k: b[k] for k in ("size", "radii", "mass", "volume", "material", "horizon", "breaks_at", "damage_law")} | {"centre": b["centre"] - origin})
    con = a.sec("Contact")
    cm = next(iter(con.get("Models", {}).values()), {}) if con else {}
    ver = a.sec("Solver").get("Verlet") if isinstance(a.sec("Solver").get("Verlet"), dict) else {}
    o = next((v for k, v in a.d.items() if k.startswith("Output") and isinstance(v, dict)), {})
    physics = {"bodies": out, "touching": bool(con), "glued": [list(g) for g in glued], "cracks": cracks, "loads": loads,
               "contact_friction": a.num(cm, "Friction Coefficient") or 0.0, "unread": len(other)}
    numerics = {"h": h, "points": len(X), "dt": a.num(ver, "Fixed dt") or getattr(a, "dt_est", None), "t_final": tf, "output_every": o.get("Output Frequency"),
                "contact_radius": a.num(cm, "Contact Radius"), "contact_spring": a.num(cm, "Spring Constant")}
    clean = lambda x: json.loads(json.dumps(_sig(x), default=lambda v: _sig(v.tolist())))
    return {"physics": clean(physics), "numerics": clean(numerics), "names": [b["name"] for b in bodies], "blocks": [b["block"] for b in bodies]}


# ---------------------------------------------------------------- comparison

def compare(a: dict, b: dict, allowed: tuple = ()) -> list[str]:
    """Physical differences. Lengths may differ by the coarser grid's spacing (a body is a whole number of points),
    everything else by 1 %. `allowed` names entries that may differ, e.g. ("breaks_at",) for the other calibration."""
    A, B, h, out = a["physics"], b["physics"], max(a["numerics"]["h"], b["numerics"]["h"]), []

    def num(what, x, y, rel=.01, tol=0.0):
        if (x is None) != (y is None) or (x is not None and abs(x - y) > max(rel * max(abs(x), abs(y)), tol) + 1e-300):
            out.append(f"{what}: {x} / {y}")

    def vec(what, x, y, tol):
        if any(abs(p - q) > tol for p, q in zip(x, y)):
            out.append(f"{what}: {x} / {y}")

    if len(A["bodies"]) != len(B["bodies"]):
        return [f"number of bodies: {len(A['bodies'])} / {len(B['bodies'])}"]
    for i, (x, y) in enumerate(zip(A["bodies"], B["bodies"])):
        w = f"body {i + 1}"
        vec(f"{w} size", x["size"], y["size"], 1.01 * h)
        vec(f"{w} shape", x["radii"], y["radii"], .5 * h)
        vec(f"{w} position", x["centre"], y["centre"], 1.6 * h)
        num(f"{w} mass", x["mass"], y["mass"], .02)
        for k in ("law", "form"):
            if x["material"][k] != y["material"][k] and k not in allowed:
                out.append(f"{w} {k}: {x['material'][k]} / {y['material'][k]}")
        for k in ("E", "nu", "yield"):
            num(f"{w} {k}", x["material"].get(k), y["material"].get(k))
        for k in ("horizon", "breaks_at"):
            if k not in allowed:
                num(f"{w} {k}", x[k], y[k])
        if x["damage_law"] != y["damage_law"]:
            out.append(f"{w} damage law: {x['damage_law']} / {y['damage_law']}")
    for k in ("touching", "glued", "unread"):
        if A[k] != B[k]:
            out.append(f"{k}: {A[k]} / {B[k]}")
    num("contact friction", A["contact_friction"], B["contact_friction"])
    for k, key in (("cracks", lambda c: (c["body"], c["normal"])), ("loads", lambda l: (l["body"], l["kind"], l["dir"]))):
        if [key(x) for x in A[k]] != [key(x) for x in B[k]]:
            out.append(f"{k}: {[key(x) for x in A[k]]} / {[key(x) for x in B[k]]}")
            continue
        for x, y in zip(A[k], B[k]):
            w = f"{k[:-1]} {key(x)}"
            vec(f"{w} position", x["centre"], y["centre"], 1.6 * h)
            vec(f"{w} size", x["size"], y["size"], 2.01 * h)
            if k == "loads":
                if x["whole"] != y["whole"]:
                    out.append(f"{w}: whole body in one only")
                p, q = x["value"], y["value"]
                if isinstance(p, str) or isinstance(q, str):
                    if p != q:
                        out.append(f"{w} value: {p} / {q}")
                elif "t_final" not in allowed or x["kind"].startswith("Initial"):
                    top = max(map(abs, p + q), default=0)
                    if any(abs(s - t) > .01 * top + 1e-300 for s, t in zip(p, q)):
                        out.append(f"{w} value: {p} / {q}")
    return out


# ---------------------------------------------------------------- the file

def _hash(x) -> str:
    return hashlib.sha256(json.dumps(x, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def files_hash(deck: Path) -> str:
    """Over the deck and every file it names, so that a changed point or node set is a changed contract."""
    from . import deck as dk
    deck = Path(deck)
    s = hashlib.sha256(deck.read_bytes())
    for n in sorted(intake._files(deck, dk.load(deck))):
        s.update(n.encode() + dk.beside(deck.parent, n).read_bytes())
    return s.hexdigest()


def make(deck: str | Path, entry: str, question: dict, sources: list[dict], text: str = "") -> dict:
    """question: {"id", "body" (index), "source", "quote"?}; sources: [{"what", "source", "quote"?}]"""
    from . import questions
    deck, r = Path(deck), read(deck)
    questions.check(question, r)
    c = {"version": VERSION, "entry": entry, "text": text, "question": question, **r, "sources": sources, "files": files_hash(deck), "status": "draft"}
    return c | {"hash": _hash({k: c[k] for k in ("question", "physics", "numerics", "files")})}


def save(c: dict, folder: str | Path) -> Path:
    p = Path(folder) / FILE
    p.write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n")
    return p


def load(folder: str | Path) -> dict:
    p = Path(folder) / FILE
    if not p.is_file():
        raise PeriError("CONTRACT_MISSING", f"no contract in {Path(folder).name}")
    return json.loads(p.read_text())


def freeze(c: dict, quote: str) -> dict:
    if not (quote or "").strip():
        raise PeriError("SPEC_PROVENANCE", "freezing needs the user's own words of acceptance")
    return c | {"status": "frozen", "accepted_with": quote}


def verify_frozen(folder: str | Path, deck: str | Path) -> dict:
    """The frozen contract, after checking that neither it nor any input file changed since the user accepted it."""
    c = load(folder)
    if c["status"] != "frozen":
        raise PeriError("SPEC_NOT_FROZEN", "the user has not confirmed this set-up")
    if c["hash"] != _hash({k: c[k] for k in ("question", "physics", "numerics", "files")}):
        raise PeriError("CONTRACT_CHANGED", "the contract was edited after it was confirmed")
    if c["files"] != files_hash(Path(deck)):
        now = read(deck)
        raise PeriError("CONTRACT_CHANGED", "the input files changed after they were confirmed", physics=compare(c, now), numerics={k: [v, now["numerics"].get(k)] for k, v in c["numerics"].items() if v != now["numerics"].get(k)})
    return c
