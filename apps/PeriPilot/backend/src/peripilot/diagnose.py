"""Diagnostic runs for trust.assess: from one frozen case, derive the case that differs in ONE thing, run it, read the claim.

Each derived case is frozen and archived like any other and goes through the same compile / check / run / verify gates.
`only_allowed` compares every protected field with the parent: a diagnostic that changes the physics is an error."""
from __future__ import annotations

import contextlib
import copy
import math
import os
from typing import Callable

import numpy as np

from . import bonds, casespec as cs, checker, geometry, impact, profile, trust
from .errors import PeriError

SPACING_RATIO = 1.25            # at least this much finer
M_MAX = 7.0                     # horizon / spacing allowed in a fixed-horizon refinement
NUDGE = (0.25, 0.15)            # shift of the other body's lattice along x and y, in spacings
RULE = "R-VV-01"
ALLOWED = {"time_step": set(), "longer": set(), "nudge": {"protected.striker.offset"},
           "calibration": {"protected.model.calibration", "protected.model.s0"}, "spacing": {"protected.contact.radius"}}


def _values(s: dict) -> dict:
    return {p: x["value"] for p, x in cs._leaves(s) if p.startswith("protected")}


def only_allowed(parent: dict, child: dict, action: str) -> None:
    a, b = _values(parent), _values(child)
    bad = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p) and p not in ALLOWED[action])
    if bad:
        raise PeriError("REPAIR_PROTECTED_DIFF", f"diagnostic {action} would change {bad}", fields=bad)


def _finer(s: dict) -> float:
    """Next spacing that divides every side, keeps the crack plane between two rows and the crack end off a tie."""
    g, h0, d = s["protected"]["geometry"], cs.value(s, "numerics.h"), cs.value(s, "protected.model.horizon")
    L = [g[k]["value"] for k in ("Lx", "Ly", "Lz")]
    pc = cs.value(s, "protected.precrack")
    for n in range(math.ceil(L[2] / h0 * SPACING_RATIO - 1e-9), 200):
        h = L[2] / n
        if d / h > M_MAX:
            break
        N = [x / h for x in L]
        if any(abs(x - round(x)) > 1e-6 for x in N) or (pc and round(N[1]) % 2):
            continue
        if float(np.abs(geometry.lattice_shells(d, h) - d).min()) < profile.SHELL_CLEARANCE * h:
            continue
        if pc:
            f = pc["length"] / h
            if abs(f - round(f)) < 2 * profile.PC_END_TIE_TOL:
                continue
        return h
    raise PeriError("USAGE", "no finer lattice fits these dimensions at a fixed horizon")


def _impact_dt(s: dict) -> float:
    from .card_impact import DT_SAFETY
    X, blk, _ = impact.points(s)
    h, d, pr = cs.value(s, "numerics.h"), cs.value(s, "protected.model.horizon"), s["protected"]
    P = bonds.pairs_within(X, d)
    P = P[blk[P[:, 0]] == blk[P[:, 1]]]
    m = {}
    for name, grp in (("material", pr["material"]), ("material_other", pr["striker"])):
        K, mu = profile.moduli(grp["E"]["value"], grp["nu"]["value"])
        m[name] = {"rho": grp["rho"]["value"], "K": K, "mu": mu}
    if pr["striker"]["shape"]["value"] == "sphere":
        m["material_other"]["rho"] *= math.pi / 6 * pr["striker"]["size"]["value"] ** 3 / ((blk == 2).sum() * h ** 3)
    m |= {"contact": {"spring_constant": cs.value(s, "protected.contact.spring_constant")}, "horizon": d}
    return float(f"{DT_SAFETY * min(impact.critical_dt(X, blk, np.full(len(X), h ** 3), m, P).values()):.3g}")


def derive(parent: dict, action: str) -> dict:
    """Frozen child case for one diagnostic action."""
    cs.require_frozen(parent)
    two = impact.is_impact(parent)
    s = copy.deepcopy(parent)
    s.update(spec_id=f"{parent['spec_id']}-{action}", status="draft", frozen_hash=None, revision=1, parent_revision=None)

    def put(path, value):
        nonlocal s
        s = cs.set_field(s, path, value, "derived", "assumed", rule=RULE, note=f"diagnostic {action} of {parent['spec_id']}")

    every = cs.value(s, "numerics.output_every")
    if action == "time_step":
        key = "numerics.dt_fixed" if two else "numerics.dt_safety"
        put(key, cs.value(s, key) / 2)
        put("numerics.output_every", 2 * every)
    elif action == "longer":
        put("numerics.t_final", 2 * cs.value(s, "numerics.t_final"))
        put("numerics.output_every", 2 * every)
    elif action == "nudge" and two:
        h = cs.value(s, "numerics.h")
        s["protected"]["striker"]["offset"] = cs.unknown()
        put("protected.striker.offset", [NUDGE[0] * h, NUDGE[1] * h])
    elif action == "calibration" and two:
        put("protected.model.calibration", "energy" if cs.value(s, "protected.model.calibration") == "strength" else "strength")
    elif action == "spacing":
        put("numerics.h", _finer(parent))
        if two:
            put("protected.contact.radius", cs.value(s, "numerics.h"))
            dt0 = cs.value(s, "numerics.dt_fixed")
            put("numerics.dt_fixed", _impact_dt(s))
            put("numerics.output_every", max(1, round(every * dt0 / cs.value(s, "numerics.dt_fixed"))))
    else:
        raise PeriError("USAGE", f"action {action!r} does not apply to this case")
    child = cs.freeze(s)
    only_allowed(parent, child, action)
    return child


@contextlib.contextmanager
def fixed_horizon(action: str):
    """R-NL-01 accepts a larger horizon / spacing ratio for the spacing diagnostic only, and records it."""
    old = os.environ.get("PERIPILOT_VERIFICATION_M_MAX")
    if action == "spacing":
        os.environ["PERIPILOT_VERIFICATION_M_MAX"] = str(M_MAX)
    try:
        yield
    finally:
        if action == "spacing":
            os.environ.pop("PERIPILOT_VERIFICATION_M_MAX")
            if old is not None:
                os.environ["PERIPILOT_VERIFICATION_M_MAX"] = old


def quantity(f: dict) -> dict:
    """The conclusions a newcomer reads: what happened, and the number that goes with it."""
    if "scene" in f:
        from .explain import grade
        return {"outcome": grade(f), "cracked_fraction": f["cracked_fraction"]}
    what = "splits" if f["crossed_s"] is not None else "grows" if f["growth_start_s"] is not None else "holds"
    return {"outcome": what, "peak_stress": f["peak_stress_pa"]}


def claim(f: dict) -> trust.Claim:
    two = "scene" in f
    done = trust.finished_impact(f["speed_in_m_s"], f["speed_out_m_s"], f["passed_through"]) if two else True
    return trust.Claim("result", quantity(f), f["verdict"] == "accepted", f["failed"], finished=done, uncracked=two)


REFINE = ("longer", "time_step")        # a contradiction by these is mended by adopting the better run, physics unchanged
ROUNDS = 2


def verify(parent: dict, facts: dict, run: Callable[[dict], dict], budget: int = 5, tell: Callable[[str], None] = lambda s: None) -> dict:
    """`run(frozen spec)` -> facts of the finished run (verdict included).

    Bounded repair: if a longer or finer-in-time run contradicts the result, that run becomes the result and is checked in
    turn, at most ROUNDS times and within the same budget. Only numerics change (`only_allowed`)."""
    past, spent = [], 0
    while True:
        done: dict[str, tuple] = {}

        def probe(action: str):
            try:
                child = derive(parent, action)
                tell(f"diagnostic: {action} ({child['spec_id']})")
                with fixed_horizon(action):
                    f = run(child)
            except PeriError as e:
                tell(f"diagnostic {action} not available: {e}")
                return None
            done[action] = (child, f)
            return quantity(f) if f["verdict"] == "accepted" else None

        r = trust.assess(claim(facts), probe, budget - spent) | {"value": quantity(facts), "case": parent["spec_id"]}
        spent += len(r["actions"])
        by = r.get("parts", {}).get("outcome", {}).get("by")
        if r["verdict"] != "rejected" or by not in REFINE or len(past) >= ROUNDS or spent >= budget:
            return r | {"earlier": past}
        past.append({k: r[k] for k in ("case", "value", "actions", "reason")} | {"replaced_with": by})
        parent, facts = done[by]
        tell(f"the result changes with {by}: it is replaced by {parent['spec_id']} and checked again")


NAME = {"calibration": "换一种断裂标定", "nudge": "把另一物体的网格错开一点点", "time_step": "时间步减半", "longer": "时间延长一倍", "spacing": "网格加密"}
OUTCOME = {"none": "不裂", "slight": "只有轻微损伤", "cracked": "开裂，但整体不断开", "crushed": "大片碎掉", "broken": "断成几大块",
           "splits": "裂成两半", "grows": "裂纹长了一段但没裂穿", "holds": "裂纹基本没动"}


WHY = {"nudge": "只把网格挪动不到一个点距，结论就变了。这个挪动在物理上没有意义，说明结果碰运气，再算细一点也不能说明哪个对。",
       "calibration": "两种都说得通的断裂标定，给出了不同的结局。要先用实验定下材料的断裂参数，才能回答。"}


def _say(q: dict) -> str:
    k = next(x for x in q if x != "outcome")
    num = f"裂开或碎掉 {100 * q[k]:.0f}%" if k == "cracked_fraction" else f"最大应力 {q[k] / 1e6:.2f} 兆帕"
    return f"{OUTCOME[q['outcome']]}，{num}"


MENDED = {"longer": "原来算得不够久，事情还没结束", "time_step": "原来的时间步太粗"}


def _part(k: str, value: dict, r: dict) -> str:
    """One line for the number that goes with the outcome."""
    p, name = r["parts"][k], "裂开的比例" if k == "cracked_fraction" else "最大应力"
    say = (lambda x: f"{100 * x:.0f}%") if k == "cracked_fraction" else (lambda x: f"{x / 1e6:.2f} 兆帕")
    if p["verdict"] == "accepted":
        return f"- **{name}：约 {say(value[k])}**，检查后变化不大。"
    seen = [value[k]] + [a["value"][k] for a in r["actions"] if a["value"] is not None]
    if "by" in p:
        return f"- **{name}：不能给出一个数。** 各次计算在 {say(min(seen))} 到 {say(max(seen))} 之间，{NAME[p['by']]}后就变了。"
    return f"- **{name}：{say(value[k])}，还没查完。**"


def text(value: dict, r: dict) -> str:
    """The controller's finding in plain Chinese."""
    value = r.get("value", value)
    now = OUTCOME[value["outcome"]]
    head = {"accepted": f"**{now}：该查的都查过，这个结论没有变。** 它和真实试验是否一致，仍要靠实验。",
            "rejected": "**这个结论不可靠。**", "unresolved": f"**还说不准。** 目前的结果是“{now}”，但还没查完。"}[r["verdict"]]
    if r.get("unstable"):
        head = "**会怎样，无法确定。** " + WHY[r["unstable"]]
    L = [head]
    if r["verdict"] == "accepted":
        L += [""] + [_part(k, value, r) for k in value if k != "outcome"]
    if r["verdict"] == "rejected" and not r["actions"]:
        L += ["", f"计算自检没有通过（{r['reason']}）。"]
    L += ["", "**查了什么**"]
    for e in r.get("earlier", []):
        L.append(f"- 第一次的结果：{_say(e['value'])}")
        for a in e["actions"]:
            L.append(f"- {NAME[a['action']]}：" + _verdict(a))
        L.append(f"- {MENDED[e['replaced_with']]}，所以改用新的计算，重新检查：")
    L.append(f"- {'新的结果' if r.get('earlier') else '第一次的结果'}：{_say(value)}")
    for a in r["actions"]:
        L.append(f"- {NAME[a['action']]}：" + _verdict(a))
    if r["missing"]:
        L.append(f"- 还没查：{'、'.join(NAME[m] for m in r['missing'])}")
    return "\n".join(L)


def _verdict(a: dict) -> str:
    if a["value"] is None:
        return "没能算成"
    c = a.get("changed", [])
    return f"{_say(a['value'])}（{'一致' if not c else '**结论变了**' if 'outcome' in c else '结论一致，数值变了'}）"
