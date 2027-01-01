"""The questions a user can ask, each with one definition and one way to compute it from the solver output.

A question belongs to one body ("body", an index into the contract). Its answer is a class or a number, plus the numbers
that go with it. trust.py judges the answer; the definitions here must not depend on the grid or on the output interval
more than the physics does, so windows and thresholds are given in physical terms."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np

from . import lattice, profile
from .errors import PeriError

SLIGHT = 0.005                  # share of a body's points that must be cracked before it counts as cracked
LARGE_PIECE = 0.02              # a piece with this share of the body counts
SMOOTH = 0.03                   # force histories are averaged over this share of the duration

QUESTIONS = {
    "cracks": {"zh": "会不会裂", "kind": "class", "needs": ("Damage",), "answers": {"no": "不裂", "slight": "只有轻微损伤", "yes": "会裂"},
               "definition": "断键比例达到 35% 的点算裂开；裂开的点超过这个物体的 0.5% 算“会裂”，开始就有的裂纹不算"},
    "breaks": {"zh": "会不会断开或碎掉", "kind": "class", "needs": ("Damage", "Displacement"),
               "answers": {"none": "不裂", "slight": "只有轻微损伤", "cracked": "开裂，但整体不断开", "crushed": "大片碎掉", "broken": "断成几大块"},
               "definition": "去掉裂开的点和断开的连接后，剩下两块以上、每块不小于 2%，算“断成几大块”；裂开的点超过四分之一算“大片碎掉”"},
    "peak_force": {"zh": "最大的力", "kind": "number", "unit": "N", "needs": ("Force_Density", "Velocity"),
                   "definition": "移动一端所需要的力，对总时长的 3% 做平均之后的最大值；被扔出去的物体，取它受到的撞击力"},
    "first_damage": {"zh": "最早什么时候开始损伤", "kind": "number", "unit": "s", "needs": ("Damage",),
                     "definition": "第一次有连接断开的时间；开始就有的裂纹不算"},
    "perforates": {"zh": "有没有打穿", "kind": "class", "needs": ("Displacement", "Velocity"), "answers": {"no": "没有打穿", "yes": "打穿了", "open": "还没分出来"},
                   "definition": "飞来的物体整体穿过另一个物体的背面，算“打穿”；结束时已经停住或弹回，算“没有打穿”"},
    "final_size": {"zh": "变形后多大", "kind": "number", "unit": "倍", "needs": ("Displacement",),
                   "definition": "结束时三个方向的尺寸和原来的比值，以及物体中段的宽度和原来的比值"},
}
WORDS = [("perforates", r"打穿|穿透|射穿|击穿|perforat|penetrat|go through"), ("peak_force", r"多大的?力|最大.{0,4}力|承受多少|承载|多大拉力|peak (?:force|load)|how much force"),
         ("first_damage", r"什么时候(?:开始)?(?:裂|坏|断)|多久.{0,3}(?:裂|断)|when does it (?:crack|break)"),
         ("breaks", r"碎|断|裂成|几块|break|shatter|split"), ("cracks", r"裂|crack"),
         ("final_size", r"变形|压扁|拉长|变长|变短|多长|多宽|缩短|形状|deform|flatten|squash|stretch|shape")]


def moving(r: dict) -> int | None:
    """Index of the body that starts with a velocity while another one does not."""
    m = {l["body"] for l in r["physics"]["loads"] if l["kind"] == "Initial Velocity" and l["whole"]}
    return next(iter(m)) if len(m) == 1 and len(r["physics"]["bodies"]) > 1 else None


def _driven(r: dict, body: int) -> list[dict]:
    return [l for l in r["physics"]["loads"] if l["body"] == body and l["kind"] == "Prescribed Displacement" and (isinstance(l["value"], str) or any(l["value"]))]


def check(q: dict, r: dict) -> None:
    """The question makes sense for this set-up, or the reason why it does not."""
    if q.get("id") not in QUESTIONS:
        raise PeriError("QUESTION_UNKNOWN", f"question {q.get('id')!r} is not one of {sorted(QUESTIONS)}")
    i, bodies = q.get("body"), r["physics"]["bodies"]
    if not isinstance(i, int) or not 0 <= i < len(bodies):
        raise PeriError("QUESTION_UNKNOWN", f"the question names body {i!r}; there are {len(bodies)}")
    why = None
    if q["id"] in ("cracks", "breaks", "first_damage") and bodies[i]["breaks_at"] is None:
        why = f"{r['names'][i]} 在这个模型里不会断裂，所以回答不了“{QUESTIONS[q['id']]['zh']}”"
    if q["id"] == "final_size" and bodies[i]["breaks_at"] is not None:
        why = f"{r['names'][i]} 可能碎裂，碎屑会飞开，量整体尺寸没有意义"
    if q["id"] == "perforates" and (moving(r) is None or moving(r) == i):
        why = "“有没有打穿”需要一个飞来的物体，和一个被打的物体"
    if q["id"] == "peak_force" and not _driven(r, i) and moving(r) != i:
        why = f"{r['names'][i]} 没有被移动，也不是飞来的物体，算不出“最大的力”"
    if why:
        raise PeriError("QUESTION_NOT_APPLICABLE", why)


def recommend(r: dict, text: str = "") -> dict:
    """The question to propose: the first one the user's words point at that the set-up can answer, else the natural one."""
    bodies, m = r["physics"]["bodies"], moving(r)
    order = [i for i in range(len(bodies)) if i != m] + ([m] if m is not None else [])
    ids = [k for k, pat in WORDS if re.search(pat, text, re.I)]
    asked = len(ids)
    ids += ["breaks", "final_size"]
    for n, k in enumerate(ids):
        for i in ([*order[::-1]] if k in ("peak_force", "final_size") else order):
            if k == "final_size" and all(l["whole"] and l["kind"] == "Prescribed Displacement" for l in r["physics"]["loads"] if l["body"] == i) and any(l["body"] == i for l in r["physics"]["loads"]):
                continue                                             # a body that is held everywhere keeps its size
            q = {"id": k, "body": i}
            try:
                check(q, r)
            except PeriError:
                continue
            return q | {"source": "recommended", "from_words": n < asked}
    raise PeriError("QUESTION_UNKNOWN", "no question fits this set-up")


def outputs(q: dict, r: dict) -> tuple[str, ...]:
    """Output variables the answer needs. A thrown body's force follows from its velocity."""
    if q["id"] == "peak_force":
        return ("Velocity",) if moving(r) == q["body"] else ("Force_Density",)
    return QUESTIONS[q["id"]]["needs"]


# ---------------------------------------------------------------- answers

def _smooth(t: np.ndarray, f: np.ndarray, T: float) -> np.ndarray:
    """Mean over a centred window of SMOOTH * T, by the integral of the sampled history."""
    if len(t) < 3:
        return f
    I = np.concatenate([[0], np.cumsum(np.diff(t) * (f[1:] + f[:-1]) / 2)])
    a, b = np.clip(t - SMOOTH * T / 2, t[0], t[-1]), np.clip(t + SMOOTH * T / 2, t[0], t[-1])
    return (np.interp(b, t, I) - np.interp(a, t, I)) / np.maximum(b - a, 1e-300)


def answer(run: str | Path, c: dict) -> dict:
    """{"value": {main, further numbers ...}, "finished": bool, "history"?: ...} of one finished run. `c` is its contract."""
    from netCDF4 import Dataset
    from . import deck as dk, impact
    from .exodus import coords, element_by_point, nodal_vector_all, _names
    run, q, r = Path(run), c["question"], c["physics"]
    i, k, h = q["body"], q["id"], c["numerics"]["h"]
    blk = np.loadtxt(dk.beside(run, dk.load(run / "input.yaml")["Discretization"]["Input Mesh File"]), ndmin=2)
    with Dataset(str(run / "out.e")) as ds:
        X, t = coords(ds), np.asarray(ds.variables["time_whole"][:])
        nv = _names(ds, "name_nod_var")
        vec = lambda n: nodal_vector_all(ds, n) if f"{n}X" in nv else None
        U, W, F, D = vec("Displacement"), vec("Velocity"), vec("Force_Density"), element_by_point(ds, "Damage", len(X))
    if len(blk) != len(X) or np.abs(blk[:, :3] - X).max() > 1e-6 * max(1e-9, np.abs(X).max()):
        raise PeriError("RUN_OUTPUT", "the output does not have the points of the input")
    body = lambda j: blk[:, 3].astype(int) == c["blocks"][j]
    me, T, V = body(i), float(t[-1]), blk[:, 4]
    m, done = moving(c), True
    if m is not None and W is not None:
        l = next(x for x in r["loads"] if x["body"] == m and x["kind"] == "Initial Velocity")
        ax, v0 = "xyz".index(l["dir"]), l["value"][0]
        v = float(W[-1][body(m)][:, ax].mean()) / v0                    # 1: still at full speed, negative: thrown back
        done = v < .2
    need = {"Damage": D, "Displacement": U, "Velocity": W, "Force_Density": F}
    miss = [n for n in outputs(q, c) if need[n] is None]
    if miss:
        raise PeriError("QUESTION_OUTPUT", f"the run did not write {miss}, needed for {k!r}")
    if k in ("cracks", "breaks", "first_damage"):
        new = np.maximum(D[:, me] - D[0, me], 0)
        share = float(((D[-1, me] >= profile.DAMAGE_CRACK_THRESHOLD).sum() - (D[0, me] >= profile.DAMAGE_CRACK_THRESHOLD).sum()) / me.sum())
        hit = np.nonzero(new.max(1) > 0)[0]
    if k == "cracks":
        a = "no" if not len(hit) else "yes" if share > SLIGHT else "slight"
        return {"value": {"outcome": a, "cracked_fraction": share}, "finished": done}
    if k == "first_damage":
        return {"value": {"first_damage": float(t[hit[0]]) if len(hit) else None}, "finished": bool(len(hit)) or done}
    if k == "breaks":
        planes = tuple(f for f in dk.load(run / "input.yaml")["Discretization"].get("Bond Filters", {}).values() if f.get("Type") == "Rectangular_Plane")
        size = impact.pieces(X[me], D[-1, me], h, planes, U[:, me], r["bodies"][i]["breaks_at"]) / me.sum()
        big = int((size >= LARGE_PIECE).sum())
        a = "none" if not len(hit) else "broken" if big >= 2 else "crushed" if share >= .25 else "cracked" if share > SLIGHT else "slight"
        return {"value": {"outcome": a, "cracked_fraction": share}, "finished": done or a == "broken", "pieces": [round(float(x), 3) for x in size if x >= LARGE_PIECE]}
    if k == "perforates":
        s = np.sign(v0)
        far = (s * X[me][:, ax]).max()
        back = (s * (X + U[-1])[body(m)][:, ax]).min()
        a = "yes" if back > far else "no" if done else "open"
        return {"value": {"outcome": a, "speed_out": float(v * v0)}, "finished": a != "open"}
    if k == "peak_force":
        if m == i:
            mass = r["bodies"][i]["mass"]
            f = np.abs(np.gradient(W[:, me][:, :, ax].mean(1), t)) * mass
        else:
            l = _driven(c, i)[0]
            ax = "xyz".index(l["dir"])
            lo, hi = np.array(l["centre"]) - np.array(l["size"]) / 2, np.array(l["centre"]) + np.array(l["size"]) / 2
            P = X - X[body(0)].mean(0)
            g = me & ((P > lo - 1e-3 * h) & (P < hi + 1e-3 * h)).all(1)
            f = np.abs((F[:, g][:, :, ax] * V[g]).sum(1))
        f = _smooth(t, f, T)
        p = int(f.argmax())
        e = lattice.factor(r["bodies"][i], h) if m != i else 1.0                # see lattice.py: a known jump of the grid, not of the answer
        over = p < .95 * (len(f) - 1) or m is not None or r["bodies"][i]["breaks_at"] is None       # without fracture the largest load may well be the last one
        return {"value": {"peak_force": float(f[p]) / e}, "finished": done and over, "at": float(t[p])} | ({"read": float(f[p]), "lattice": round(e, 4)} if e != 1.0 else {})
    # final size
    P, Y = X[me], (X + U[-1])[me]
    ratio = (np.ptp(Y, axis=0) + h) / (np.ptp(P, axis=0) + h)
    L = int(np.argmax(np.ptp(P, axis=0)))
    mid = np.abs(P[:, L] - (P[:, L].max() + P[:, L].min()) / 2) < max(1.01 * h, .05 * np.ptp(P[:, L]))
    o = [j for j in range(3) if j != L]
    # Widths from the span of the points alone: adding an undeformed half cell at each side would pull them towards 1, the
    # more the coarser the grid (0.728 instead of 0.688 on eight points).
    span = lambda A, B: np.ptp(A) / np.ptp(B) if np.ptp(B) > 0 else 1.0
    wid = float(np.mean([span(Y[mid, j], P[mid, j]) for j in o]))
    v = {"length": float(ratio[L]), "middle_width": wid, "widest": float(max(span(Y[:, j], P[:, j]) for j in o))}
    if any(l["dir"] == "xyz"[L] for l in _driven(c, i)):            # the length is prescribed: it is no result, the width is
        v = {k: v[k] for k in ("middle_width", "widest", "length")}
    return {"value": v, "finished": done}
