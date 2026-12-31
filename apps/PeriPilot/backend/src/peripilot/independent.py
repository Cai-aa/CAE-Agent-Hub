"""A second opinion on a number, from a method that shares nothing with the peridynamic run.

    force of a held and moved elastic body      static linear finite elements, one brick per point of the same body
    shortening of a bar thrown at a wall        rigid-plastic estimate exp(-rho v^2 / 2Y); order of magnitude only
    width of a stretched bar                    stretch ** -nu; order of magnitude only

`exact` opinions can withhold acceptance; estimates are shown and withhold it only when the answer is far off. None of them can
make an answer accepted that failed another check."""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from scipy.sparse import coo_matrix, diags
from scipy.sparse.linalg import cg

from . import deck as dk, intake, lattice, questions

EXACT, ROUGH = 0.15, 0.50           # the nonlocal model has a finite horizon: a few per cent from the local one are expected
MAX_CELLS = 60_000


def brick(E: float, nu: float, h: float) -> np.ndarray:
    """24 x 24 stiffness of a cube with incompatible bending modes (Wilson-Taylor), which full integration alone would lock."""
    c = np.array([[-1, -1, -1], [1, -1, -1], [1, 1, -1], [-1, 1, -1], [-1, -1, 1], [1, -1, 1], [1, 1, 1], [-1, 1, 1]], float)
    la, mu = E * nu / ((1 + nu) * (1 - 2 * nu)), E / (2 * (1 + nu))
    D = np.diag([2 * mu] * 3 + [mu] * 3).astype(float)
    D[:3, :3] += la

    def B(g):                                                   # rows xx yy zz xy yz zx; g: gradients of the shape functions
        b = np.zeros((6, 3 * len(g)))
        for i, (x, y, z) in enumerate(g):
            b[:, 3 * i:3 * i + 3] = [[x, 0, 0], [0, y, 0], [0, 0, z], [y, x, 0], [0, z, y], [z, 0, x]]
        return b
    p = 1 / math.sqrt(3)
    A = np.zeros((33, 33))
    for q in c * p:
        g = np.stack([c[:, k] * np.prod([1 + c[:, j] * q[j] for j in range(3) if j != k], axis=0) for k in range(3)], 1) / 8 * 2 / h
        b = np.hstack([B(g), B(np.diag(-2 * q) * 2 / h)])
        A += b.T @ D @ b * (h / 2) ** 3
    return A[:24, :24] - A[:24, 24:] @ np.linalg.solve(A[24:, 24:], A[24:, :24])


def static_force(X: np.ndarray, h: float, E: float, nu: float, fixed: list[tuple[np.ndarray, int, float]], ids: np.ndarray, ax: int) -> float:
    """Force along `ax` on the points `ids`, after the displacements in `fixed` (points, direction, value)."""
    corner = np.array([[0, 0, 0], [1, 0, 0], [1, 1, 0], [0, 1, 0], [0, 0, 1], [1, 0, 1], [1, 1, 1], [0, 1, 1]])
    cell = np.round((X - X.min(0)) / h).astype(int)
    _, con = np.unique((cell[:, None] + corner).reshape(-1, 3), axis=0, return_inverse=True)
    con = con.reshape(len(X), 8)
    n = 3 * (con.max() + 1)
    dof = (3 * con[:, :, None] + np.arange(3)).reshape(len(X), 24)
    k = brick(E, nu, h)
    K = coo_matrix((np.tile(k.ravel(), len(X)), (np.repeat(dof, 24, 1).ravel(), np.tile(dof, 24).ravel())), (n, n)).tocsr()
    u, known = np.zeros(n), np.zeros(n, bool)
    for q, d, v in fixed:
        g = 3 * np.unique(con[q]) + d
        u[g], known[g] = v, True
    f = np.nonzero(~known)[0]
    A = K[f]
    b = -(A @ u)
    A = A[:, f]
    x, info = cg(A, b, M=diags(1 / A.diagonal()), maxiter=20000, **{_TOL: 1e-8})
    if info:
        raise ValueError("the finite element equations were not solved")
    u[f] = x
    return float((K @ u)[3 * np.unique(con[ids]) + ax].sum())


_TOL = "rtol" if "rtol" in cg.__code__.co_varnames else "tol"


def _force(folder: Path, c: dict) -> float | None:
    """Only one connected elastic body on a straight grid, moved and held by points, without pressure or initial speed."""
    p, n = c["physics"], c["numerics"]
    b = p["bodies"][0]
    if len(p["bodies"]) != 1 or p["cracks"] or not lattice.applies(b) or n["points"] > MAX_CELLS or any(l["kind"] != "Prescribed Displacement" for l in p["loads"]):
        return None
    d = dk.load(folder / "input.yaml")
    raw = np.loadtxt(dk.beside(folder, d["Discretization"]["Input Mesh File"]), ndmin=2)
    X, h, T = raw[:, :3], n["h"], float(d["Solver"]["Final Time"])
    g = (X - X.min(0)) / h
    if np.abs(g - np.round(g)).max() > .02:
        return None
    bc, fixed, driven = d["Boundary Conditions"], [], None
    for x in bc.values():
        if isinstance(x, dict):
            ids = np.loadtxt(dk.beside(folder, bc[x["Node Set"]]), dtype=int, ndmin=1) - 1
            v, k = intake.at_time(x.get("Value"), T), "xyz".index(x["Coordinate"])
            if v is None:
                return None
            fixed.append((ids, k, v))
            if v and driven is None:
                driven = (ids, k)
    if driven is None or len({k for _, k, _ in fixed}) < 3 or sum(1 for _, _, v in fixed if v) > 2:
        return None                                             # a body that can slide away has no static answer here
    return abs(static_force(X, h, b["material"]["E"], b["material"]["nu"], fixed, *driven))


def opinion(folder: Path, c: dict, value: dict) -> dict | None:
    """{"what", "value", "answer", "off", "limit", "agrees"} or None if no second method fits."""
    q, p = c["question"], c["physics"]
    main = next(iter(value))
    i, v = q["body"], value[main]
    b = p["bodies"][i]
    out = None
    if q["id"] == "peak_force" and v:
        try:
            f = _force(Path(folder), c)
        except (ValueError, KeyError, np.linalg.LinAlgError):
            f = None
        if f:
            out = {"what": "静力有限元", "value": f, "off": abs(v - f) / abs(f), "limit": EXACT}
    elif q["id"] == "final_size" and main == "length" and b["material"].get("yield") and questions.moving(c) == i:
        s = next(l["value"][0] for l in p["loads"] if l["body"] == i and l["kind"] == "Initial Velocity")
        f = math.exp(-b["mass"] / b["volume"] * s ** 2 / (2 * b["material"]["yield"]))
        if f != 1:                                                  # a body at rest: nothing to compare with
            out = {"what": "刚塑性估算（只看量级）", "value": f, "off": abs(v - f) / (1 - f), "limit": ROUGH}
    elif q["id"] == "final_size" and main == "middle_width" and not b["material"].get("yield"):
        L = questions._driven(c, i)
        a = int(np.argmax(b["size"]))
        ends = [l for l in p["loads"] if l["body"] == i and l["dir"] == "xyz"[a]]
        free = b["size"][a] - sum(l["size"][a] for l in ends)
        # outwards is positive: ends that approach each other shorten the body, and it gets wider
        move = sum(l["value"][-1] * np.sign(l["centre"][a] - b["centre"][a]) for l in L if l["dir"] == "xyz"[a] and isinstance(l["value"], list))
        if free > 0 and abs(move) > 1e-9 * free and move > -free and all(l["size"][a] < .5 * b["size"][a] for l in ends):
            f = (1 + move / free) ** -b["material"]["nu"]
            out = {"what": "均匀拉压公式（只看量级）", "value": f, "off": abs(v - f) / max(abs(1 - f), 1e-12), "limit": ROUGH}
    return out and out | {"value": float(out["value"]), "off": round(float(out["off"]), 4), "answer": v, "agrees": bool(out["off"] <= out["limit"])}
