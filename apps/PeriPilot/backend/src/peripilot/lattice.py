"""Stiffness of the point lattice itself, against the material's own.

A bond counts fully or not at all, so the number of neighbours, and with it the stiffness of the linear peridynamic solid, jumps
with horizon / spacing: 0.85 E at 3.015, 1.03 E at 4.5. Two grids at one horizon therefore differ by a known factor that says
nothing about convergence. The force of a body that only deforms elastically is proportional to that stiffness and is reported
for the material's own. The energy of a uniform strain is summed over the bonds of one interior point; no solver is involved.
What this does not repair: points near a surface have fewer neighbours, and the horizon itself is finite."""
from __future__ import annotations

from functools import lru_cache

import numpy as np
from scipy.optimize import minimize_scalar


@lru_cache(maxsize=256)
def stiffness(m: float, nu: float) -> float:
    """E of the lattice / E of the material, uniaxial stress along an axis, at horizon / spacing = m (influence function 1)."""
    K, G = 1 / (3 * (1 - 2 * nu)), 1 / (2 * (1 + nu))
    g = np.arange(-int(m) - 1, int(m) + 2)
    X = np.stack(np.meshgrid(g, g, g, indexing="ij"), -1).reshape(-1, 3).astype(float)
    r = np.linalg.norm(X, axis=1)
    X, r = X[(r > 0) & (r <= m)], r[(r > 0) & (r <= m)]
    q = (r ** 2).sum()

    def energy(side):
        e = X ** 2 @ np.array([1, side, side]) / r
        th = 3 / q * (r * e).sum()
        return .5 * K * th ** 2 + .5 * 15 * G / q * ((e - th * r / 3) ** 2).sum()

    return float(2 * minimize_scalar(energy, bounds=(-.499, 0), method="bounded", options={"xatol": 1e-10}).fun)


def applies(body: dict) -> bool:
    """Only the linear solid that neither breaks nor flows: there the force is proportional to the stiffness."""
    m = body["material"]
    return m.get("law") == "Elastic" and m.get("form") == "standard" and not m.get("yield") and body["breaks_at"] is None


def factor(body: dict, h: float) -> float:
    return stiffness(round(body["horizon"] / h, 4), round(body["material"]["nu"], 4)) if applies(body) else 1.0
