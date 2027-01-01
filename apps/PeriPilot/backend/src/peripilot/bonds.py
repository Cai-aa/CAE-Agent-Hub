"""Independent bond-level computations (not Peridigm code): neighbour lists, precrack cuts, LPS operator.

Used by M3 (precrack and time-step rules) and M8 (damage reconstruction).
"""
from __future__ import annotations

import hashlib

import numpy as np
from scipy.sparse import csr_matrix
from scipy.sparse.linalg import LinearOperator, eigsh
from scipy.spatial import cKDTree


_LIMITS: dict[bytes, dict] = {}


def pairs_within(X: np.ndarray, delta: float) -> np.ndarray:
    """All i<j with |X_i - X_j| <= delta (cKDTree; P1 forbids distances near delta, R-NL-03)."""
    return cKDTree(X).query_pairs(delta, output_type="ndarray").astype(np.int64)


def cut_by_rectangular_plane(X: np.ndarray, pairs: np.ndarray, f: dict) -> np.ndarray:
    """Bonds whose segment meets the rectangle (normal n, corner r0, bottom ub x B, side ua = ub x n x A)."""
    n = np.array([f["Normal_X"], f["Normal_Y"], f["Normal_Z"]], float)
    r0 = np.array([f["Lower_Left_Corner_X"], f["Lower_Left_Corner_Y"], f["Lower_Left_Corner_Z"]], float)
    ub = np.array([f["Bottom_Unit_Vector_X"], f["Bottom_Unit_Vector_Y"], f["Bottom_Unit_Vector_Z"]], float)
    ua = np.cross(ub, n)
    x1, x2 = X[pairs[:, 0]], X[pairs[:, 1]]
    den = (x2 - x1) @ n
    ok = np.abs(den) > 0
    t = np.where(ok, ((r0 - x1) @ n) / np.where(ok, den, 1.0), -1.0)
    p = x1 + t[:, None] * (x2 - x1)
    a, b = (p - r0) @ ua, (p - r0) @ ub
    return ok & (t >= 0) & (t <= 1) & (a >= 0) & (a <= f["Side_Length"]) & (b >= 0) & (b <= f["Bottom_Length"])


def cut_by_crack_segment(X: np.ndarray, pairs: np.ndarray, crack: dict, body_lo: np.ndarray, body_hi: np.ndarray) -> np.ndarray:
    """Bonds crossing the spec crack: plane y = y0, x in [x0, x0+length] clipped to the body, full thickness."""
    y0 = crack["y0"]
    xs, xe = max(crack["x0"], body_lo[0]), min(crack["x0"] + crack["length"], body_hi[0])
    p0, p1 = X[pairs[:, 0]], X[pairs[:, 1]]
    dy = p1[:, 1] - p0[:, 1]
    cross = (p0[:, 1] - y0) * (p1[:, 1] - y0) < 0
    t = np.where(cross, (y0 - p0[:, 1]) / np.where(cross, dy, 1.0), 0.0)
    xi = p0[:, 0] + t * (p1[:, 0] - p0[:, 0])
    return cross & (xi >= xs) & (xi <= xe)


def neighbour_counts(n: int, pairs: np.ndarray) -> np.ndarray:
    return np.bincount(pairs.ravel(), minlength=n)


def peridigm_style_dt(X: np.ndarray, pairs: np.ndarray, V: np.ndarray, rho: float, K: float, delta: float) -> float:
    """The bond-based estimate Peridigm prints as "Stable time step" (micromodulus 18K/(pi delta^4))."""
    c = 18.0 * K / (np.pi * delta ** 4)
    L = np.linalg.norm(X[pairs[:, 1]] - X[pairs[:, 0]], axis=1)
    s = np.bincount(pairs[:, 0], weights=V[pairs[:, 1]] * c / L, minlength=len(X)) \
        + np.bincount(pairs[:, 1], weights=V[pairs[:, 0]] * c / L, minlength=len(X))
    s = s[s > 0]
    return float(np.sqrt(2 * rho / s).min())


def lps_operator(X: np.ndarray, pairs: np.ndarray, V: np.ndarray, rho: float, K: float, mu: float) -> LinearOperator:
    """u -> -f(u)/rho for the linearised Peridigm "Elastic" LPS model (omega = 1, discrete m)."""
    n = len(X)
    i, j = pairs[:, 0], pairs[:, 1]
    xi = X[j] - X[i]
    L = np.linalg.norm(xi, axis=1)
    e_hat = xi / L[:, None]
    m = np.bincount(i, weights=L ** 2 * V[j], minlength=n) + np.bincount(j, weights=L ** 2 * V[i], minlength=n)
    m = np.where(m > 0, m, 1.0)

    # The bond sums as sparse matrices: extension of a bond, sums over a point's bonds, force on a point.
    k, q = np.arange(len(pairs)), np.repeat(np.arange(len(pairs)), 3)
    di, dj = (3 * i[:, None] + np.arange(3)).ravel(), (3 * j[:, None] + np.arange(3)).ravel()
    ev = e_hat.ravel()
    ext = csr_matrix((np.r_[ev, -ev], (np.r_[q, q], np.r_[dj, di])), (len(pairs), 3 * n))
    dil = csr_matrix((np.r_[L * V[j], L * V[i]], (np.r_[i, j], np.r_[k, k])), (n, len(pairs)))
    force = csr_matrix((np.r_[ev * np.repeat(V[j], 3), -ev * np.repeat(V[i], 3)], (np.r_[di, dj], np.r_[q, q])), (3 * n, len(pairs)))
    a, b, c = (3 * K - 5 * mu) * L / m[i], (3 * K - 5 * mu) * L / m[j], 15 * mu * (1 / m[i] + 1 / m[j])

    def apply(u):
        e = ext @ np.asarray(u, float).ravel()
        theta = 3.0 / m * (dil @ e)
        return -(force @ (a * theta[i] + b * theta[j] + c * e)) / rho

    return LinearOperator((3 * n, 3 * n), matvec=apply, dtype=float)


def critical_dt(X: np.ndarray, pairs: np.ndarray, V: np.ndarray, rho: float, K: float, mu: float) -> dict:
    """Central-difference limit 2/sqrt(lambda_max) of the linearised LPS operator (Lanczos). The checks of one model ask for
    it several times, so results are remembered by content."""
    key = hashlib.blake2b(b"".join(np.ascontiguousarray(x).tobytes() for x in (X, pairs, V, np.array([rho, K, mu], float)))).digest()
    if key in _LIMITS:
        return dict(_LIMITS[key])
    A = lps_operator(X, pairs, V, rho, K, mu)
    if A.shape[0] <= 6:
        M = np.column_stack([A.matvec(e) for e in np.eye(A.shape[0])])
        lam = float(np.linalg.eigvalsh((M + M.T) / 2).max())
    else:
        lam = float(eigsh(A, k=1, which="LA", tol=1e-6, return_eigenvectors=False, maxiter=5000)[0])
    if len(_LIMITS) >= 64:
        _LIMITS.pop(next(iter(_LIMITS)))
    _LIMITS[key] = {"lambda_max": lam, "dt_crit": 2.0 / np.sqrt(lam)}
    return dict(_LIMITS[key])
