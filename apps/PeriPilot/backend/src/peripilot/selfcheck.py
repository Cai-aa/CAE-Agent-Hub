"""Checks of a finished run of any deck, against the input it was given and against independent bond computations.

Each check gives one entry {"id", "status", "text"}: PASS, FAIL, N/A when there is nothing to check (one body only), or
UNKNOWN with the reason why it could not decide. An UNKNOWN is reported as not checked, never as passed. The rule numbers are those of verifier.py, which does the same for the
CaseSpec route; here nothing but the deck, the log record and the output is needed.

    R-RUN-01  the run reached its end                      R-PHY-04  two bodies did not pass through each other
    R-PHY-01  damage between 0 and 1                       R-DMG-02  neighbour counts equal an independent count
    R-PHY-02  no damage at the start                       R-DMG-01  bonds that must be broken are broken
    R-PHY-03  held and driven points moved as prescribed"""
from __future__ import annotations

import numpy as np
from scipy.spatial import cKDTree

from . import bonds, profile
from .impact import MIN_APPROACH          # smallest distance between points of two bodies, in spacings

MAX_BONDS = 3e7                 # above this the bond checks would need too much memory
AX = {"x": 0, "y": 1, "z": 2}
NAMES = {"R-RUN-01": "计算走到了最后", "R-PHY-01": "损伤值在 0 到 1 之间", "R-PHY-02": "开始时没有损伤", "R-PHY-03": "固定和加载的点按要求运动",
         "R-PHY-04": "两个物体没有互相穿过去", "R-DMG-02": "每个点的邻居数和独立计算的一致", "R-DMG-01": "该断的连接都断了"}


def _r(id: str, status, text: str = "", **detail) -> dict:
    status = status if isinstance(status, str) else "PASS" if status else "FAIL"
    return {"id": id, "status": status, "text": text or NAMES[id], **({"detail": detail} if detail else {})}


def reached_end(rec: dict, solver: dict, every, t: np.ndarray) -> dict:
    """Peridigm runs floor(t_final/dt) steps and writes every `every` steps, so the last output may trail by both."""
    dt, n, T = rec["solver"].get("dt"), rec["solver"].get("n_steps"), float(solver["Final Time"])
    if not dt or n is None:
        return _r("R-RUN-01", "UNKNOWN", "日志里找不到时间步或步数")
    T0, every = float(solver.get("Initial Time", 0.0)), int(every or 1)
    ok = rec.get("returncode") == 0 and n * dt >= T - T0 - 1.01 * dt and t[-1] >= T - (every + 1.01) * dt
    return _r("R-RUN-01", bool(ok), "" if ok else f"计算没有走到最后：要算到 {T:.3g} 秒，结果只到 {t[-1]:.3g} 秒")


def motion(a, sets: dict, U: np.ndarray, t: np.ndarray, at_time) -> dict:
    worst, n, open_ = 0.0, 0, 0
    for name, bc in a.sec("Boundary Conditions").items():
        if not isinstance(bc, dict) or bc.get("Type") != "Prescribed Displacement" or bc.get("Coordinate") not in AX:
            continue
        ids = sets.get(bc.get("Node Set"))
        want = [at_time(bc.get("Value"), float(x)) for x in t]
        if ids is None or any(w is None for w in want):
            open_ += 1
            continue
        n += 1
        want = np.array(want)
        err = np.abs(U[:, np.asarray(ids) - 1, AX[bc["Coordinate"]]] - want[:, None]).max(1)
        k = int(err.argmax())
        worst = max(worst, float(err[k]))
        if err[k] > 1e-6 * np.abs(want).max() + 1e-12:
            return _r("R-PHY-03", False, f"边界条件 {name} 没有按要求运动：{t[k]:.3g} 秒时应为 {want[k]:.4g} 米，最多差 {err[k]:.3g} 米")
    if open_:
        return _r("R-PHY-03", "UNKNOWN", f"有 {open_} 个边界条件随位置变化或点集不清楚，没有核对运动")
    return _r("R-PHY-03", True, max_abs_error=worst) if n else _r("R-PHY-03", "N/A", "没有规定位移的边界")


def approach(X: np.ndarray, U: np.ndarray, blk: np.ndarray, h: float, joined: set) -> dict:
    ids = sorted(set(blk.tolist()))
    pairs = [(i, j) for k, i in enumerate(ids) for j in ids[k + 1:] if (i, j) not in joined]
    if not pairs:
        return _r("R-PHY-04", "N/A", "没有两个可以互相碰撞的物体")
    near = min(float(cKDTree(X[blk == i] + u[blk == i]).query(X[blk == j] + u[blk == j])[0].min()) for u in U for i, j in pairs)
    return _r("R-PHY-04", near >= MIN_APPROACH * h, "" if near >= MIN_APPROACH * h else f"两个物体的点最近只差 {near / h:.2f} 个点距：很可能互相穿过去了", closest_over_h=near / h)


def bond_table(a, X: np.ndarray, blk: np.ndarray):
    """(directed bonds i, j) of the reference configuration, or the reason why they cannot be computed."""
    dl = {b: a.num(k, "Horizon") for b, k in a.blocks().items()}
    if len(set(dl.values())) != 1 or None in dl.values():
        return None, "各物体的作用范围不同"
    other = [f for f in a.sec("Discretization").get("Bond Filters", {}).values() if not isinstance(f, dict) or f.get("Type") != "Rectangular_Plane"]
    if other:
        return None, "输入文件里有不认识的键过滤器"
    d = next(iter(dl.values()))
    if len(X) * 4.19 * (d / a.h) ** 3 / 2 > MAX_BONDS:
        return None, "点太多"
    P = bonds.pairs_within(X, d)
    for f in a.sec("Discretization").get("Bond Filters", {}).values():
        P = P[~bonds.cut_by_rectangular_plane(X, P, f)]
    return P, ""


def joined_blocks(P: np.ndarray | None, blk: np.ndarray) -> set:
    if P is None:
        return set()
    q = blk[P]
    q = np.sort(q[q[:, 0] != q[:, 1]], axis=1)
    return {tuple(x) for x in np.unique(q, axis=0).tolist()} if len(q) else set()


def damage(a, X, U, D, P, blk, every: int) -> dict:
    """A bond stretched beyond its limit at an output must have been counted as broken by then. With an output at every
    step nothing can be missed in between, and the damage must agree exactly."""
    lim = np.full(len(X), np.inf)
    for b, bk in a.blocks().items():
        dm = a.sec("Damage Models").get(bk.get("Damage Model"))
        if dm:
            if dm.get("Damage Model") != "Critical Stretch":
                return _r("R-DMG-01", "UNKNOWN", f"还不能独立重算 {dm.get('Damage Model')} 这种损伤模型")
            lim[blk == b] = profile.read_critical_stretch(dm)
    if not np.isfinite(lim).any():
        return _r("R-DMG-01", "N/A", "这个模型不会断裂")
    i, j = P[:, 0], P[:, 1]
    L0 = np.linalg.norm(X[j] - X[i], axis=1)
    n = np.maximum(bonds.neighbour_counts(len(X), P), 1)
    bi, bj = np.zeros(len(P), bool), np.zeros(len(P), bool)
    worst = 1.0
    for u, dk in zip(U, D):
        s = np.linalg.norm(X[j] + u[j] - X[i] - u[i], axis=1) / L0 - 1
        bi |= s > lim[i] * (1 + 1e-6)
        bj |= s > lim[j] * (1 + 1e-6)
        r = (np.bincount(i[bi], minlength=len(X)) + np.bincount(j[bj], minlength=len(X))) / n
        bad = r - dk > 1e-9 if every != 1 else np.abs(r - dk) > 1e-9
        worst = min(worst, 1 - float(bad[np.isfinite(lim)].mean()))
    ok = worst >= profile.DAMAGE_AGREEMENT_MIN
    return _r("R-DMG-01", ok, "" if ok else f"损伤和独立重算的不一致：最差的一次只有 {100 * worst:.1f}% 的点相符",
              agreement=worst, compared="every step" if every == 1 else "lower bound at the outputs")


def run(a, rec: dict, t, X, U, D, neighbours, at_time) -> list[dict]:
    """`a` is the audited input; the arrays are the output: U (step, point, 3), D (step, point) or None."""
    out = next((v for k, v in a.d.items() if k.startswith("Output") and isinstance(v, dict)), {})
    every = int(out.get("Output Frequency") or 1)
    R = [reached_end(rec, a.sec("Solver"), every, t)]
    if D is not None:
        R.append(_r("R-PHY-01", bool(((D >= 0) & (D <= 1)).all()), "" if ((D >= 0) & (D <= 1)).all() else f"损伤值超出 0 到 1：{D.min():.3g} 到 {D.max():.3g}"))
        R.append(_r("R-PHY-02", float(np.abs(D[0]).max()) == 0.0, "" if not np.abs(D[0]).max() else "计算一开始就有损伤"))
    elif a.sec("Damage Models"):
        R += [_r(k, "UNKNOWN", "没有输出 Damage") for k in ("R-PHY-01", "R-PHY-02")]
    if a.X is None or not hasattr(a, "h"):
        return R + [_r(k, "UNKNOWN", "不是点云输入") for k in ("R-PHY-03", "R-PHY-04", "R-DMG-02", "R-DMG-01")]
    if U is None or len(a.X) != len(X) or np.abs(a.X - X).max() > 1e-9 * max(1.0, float(np.abs(X).max())):
        return R + [_r(k, "UNKNOWN", "没有输出位移，或者结果里点的顺序和输入不同") for k in ("R-PHY-03", "R-PHY-04", "R-DMG-02", "R-DMG-01")]
    R.append(motion(a, a._sets(), U, t, at_time))
    P, why = bond_table(a, a.X, a.blk)
    if P is None and len(set(a.blk.tolist())) > 1:
        R.append(_r("R-PHY-04", "UNKNOWN", f"不知道哪些物体粘在一起：{why}"))
    else:
        R.append(approach(a.X, U, a.blk, a.h, joined_blocks(P, a.blk)))
    if P is None or neighbours is None:
        R.append(_r("R-DMG-02", "UNKNOWN", why or "没有输出 Number_Of_Neighbors"))
    else:
        k = int((bonds.neighbour_counts(len(X), P) != neighbours.astype(int)).sum())
        R.append(_r("R-DMG-02", k == 0, "" if not k else f"有 {k} 个点的邻居数和独立计算的不同：作用范围或裂纹端点正好压在网格上", mismatched_points=k))
    if a.sec("Damage Models"):
        R.append(_r("R-DMG-01", "UNKNOWN", why) if P is None else _r("R-DMG-01", "UNKNOWN", "没有输出 Damage") if D is None else damage(a, a.X, U, D, P, a.blk, every))
    return R
