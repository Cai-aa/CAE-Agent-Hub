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

SPACING_RATIO = 1.2             # at least this much finer; the work grows with about the seventh power at a fixed horizon
ROUND_SIDES = 0.01              # a refinement may round the free sides of a struck body by this much to fit whole rows
M_MAX = 7.0                     # horizon / spacing allowed in a fixed-horizon refinement
RULE = "R-VV-01"
ALLOWED = {"time_step": set(), "longer": set(), "nudge": {"protected.striker.offset"},
           "calibration": {"protected.model.calibration", "protected.model.s0"},
           "spacing": {"protected.contact.radius", "protected.contact.spring_constant", "protected.geometry.Lx", "protected.geometry.Ly"}}


def _values(s: dict) -> dict:
    return {p: x["value"] for p, x in cs._leaves(s) if p.startswith("protected")}


def only_allowed(parent: dict, child: dict, action: str) -> None:
    a, b = _values(parent), _values(child)
    bad = sorted(p for p in set(a) | set(b) if a.get(p) != b.get(p) and (
        p not in ALLOWED[trust.kind(action)] or p.startswith("protected.geometry.") and abs(b[p] - a[p]) > ROUND_SIDES * a[p]))
    if bad:
        raise PeriError("REPAIR_PROTECTED_DIFF", f"diagnostic {action} would change {bad}", fields=bad)


def _finer(s: dict) -> tuple[float, list[float]]:
    """(next spacing, sides). The spacing divides every side, keeps the crack plane between two rows and the crack end off a
    tie. The free sides of a struck body may move by ROUND_SIDES: without that the next spacing that fits is often half
    the old one, which costs about thirty times as much."""
    g, h0, d = s["protected"]["geometry"], cs.value(s, "numerics.h"), cs.value(s, "protected.model.horizon")
    L = [g[k]["value"] for k in ("Lx", "Ly", "Lz")]
    pc = cs.value(s, "protected.precrack")
    slack = ROUND_SIDES if impact.is_impact(s) else 0.0
    for n in range(math.ceil(L[2] / h0 * SPACING_RATIO - 1e-9), 200):
        h = L[2] / n
        if d / h > M_MAX:
            break
        N = [x / h for x in L]
        if any(abs(x - round(x)) > max(1e-6, slack * x) for x in N) or (pc and round(N[1]) % 2):
            continue
        if float(np.abs(geometry.lattice_shells(d, h) - d).min()) < profile.SHELL_CLEARANCE * h:
            continue
        if pc:
            f = pc["length"] / h
            if abs(f - round(f)) < 2 * profile.PC_END_TIE_TOL:
                continue
        return h, [x if abs(k - round(k)) <= 1e-6 else round(k) * h for x, k in zip(L, N)]
    raise PeriError("USAGE", "作用范围不变时，这个尺寸已经没有更细的可用网格")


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
    elif trust.kind(action) == "nudge" and two:
        h = cs.value(s, "numerics.h")
        s["protected"]["striker"]["offset"] = cs.unknown()
        put("protected.striker.offset", [x * h for x in trust.shift(action)])
    elif action == "calibration" and two:
        put("protected.model.calibration", "energy" if cs.value(s, "protected.model.calibration") == "strength" else "strength")
    elif action == "spacing":
        h, sides = _finer(parent)
        put("numerics.h", h)
        for k, x in zip(("Lx", "Ly"), sides):
            if x != cs.value(s, f"protected.geometry.{k}"):
                put(f"protected.geometry.{k}", x)
        if two:
            put("protected.contact.radius", cs.value(s, "numerics.h"))
            put("protected.contact.spring_constant", impact.finer_spring(cs.value(s, "protected.contact.spring_constant"), cs.value(parent, "numerics.h"), h))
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


def work(s: dict) -> float:
    """Work of a case in arbitrary units: points x neighbours x steps. Impact cases carry their step; otherwise it goes
    with the spacing."""
    g, n = s["protected"]["geometry"], s["numerics"]
    h, d = n["h"]["value"], cs.value(s, "protected.model.horizon")
    size = math.prod(g[k]["value"] for k in ("Lx", "Ly", "Lz"))
    dt = n.get("dt_fixed", {}).get("value") or h * n["dt_safety"]["value"]
    return size / h ** 3 * (d / h) ** 3 * n["t_final"]["value"] / dt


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


REFINE = ("longer", "time_step", "spacing")     # a contradiction by these is mended by adopting the better run, physics unchanged
ROUNDS = 2                              # per kind of mending
HALVINGS = 2                            # of the time step, for a run that diverged


def solve(spec: dict, run: Callable[[dict], dict], tell: Callable[[str], None] = lambda s: None) -> tuple[dict, dict]:
    """(case that ran, facts). A run that diverged is repeated with half the time step, which is numerics only."""
    for i in range(HALVINGS + 1):
        try:
            return spec, run(spec)
        except PeriError as e:
            if e.code != "RUN_FAILED:E3" or i == HALVINGS:
                raise
            spec = derive(spec, "time_step")
            tell(f"the run diverged: repeated with half the time step ({spec['spec_id']})")


def verify(parent: dict, facts: dict, run: Callable[[dict], dict], budget: int = 18, tell: Callable[[str], None] = lambda s: None,
           minutes: Callable[[dict, dict], float | None] = lambda child, parent: None, max_minutes: float = math.inf) -> dict:
    """`run(frozen spec)` -> facts of the finished run (verdict included). `minutes(child, parent)` -> expected time, None
    if the child is finished already.

    Bounded repair: if a longer run, a finer grid or a finer step contradicts the result, that run becomes the result and is
    checked in turn, at most ROUNDS times per kind and within the same budget. Only numerics change (`only_allowed`)."""
    past, spent, refined = [], 0, False
    while True:
        done: dict[str, tuple] = {}
        skipped: dict[str, str] = {}

        def probe(action: str):
            try:
                child = derive(parent, action)
                m = minutes(child, parent)
                tell(f"diagnostic: {action} ({child['spec_id']})" + (f", about {m:.0f} min" if m else ""))
                if m and m > max_minutes:
                    skipped[action] = f"预计要 {m:.0f} 分钟，超过上限 {max_minutes:.0f} 分钟"
                    return None
                with fixed_horizon("spacing" if refined else action):
                    child, f = solve(child, run, tell)
            except PeriError as e:
                tell(f"diagnostic {action} not available: {e}")
                skipped[action] = e.message or e.code
                return None
            if f["verdict"] != "accepted":
                skipped[action] = "这次计算没有通过自检：" + "、".join(f["failed"])
                return None
            done[action] = (child, f)
            return quantity(f)

        r = trust.assess(claim(facts), probe, budget - spent) | {"value": quantity(facts), "case": parent["spec_id"]}
        spent += len(r["actions"])
        by = r.get("parts", {}).get("outcome", {}).get("by")
        if r["verdict"] != "rejected" or by not in REFINE or sum(e["replaced_with"] == by for e in past) >= ROUNDS or spent >= budget:
            for m in r["missing"]:                              # say what the open checks would take
                if m not in skipped:
                    try:
                        t = minutes(derive(parent, m), parent)
                        skipped[m] = "检查次数用完了" + (f"，这一项约要 {t:.0f} 分钟" if t else "")
                    except PeriError as e:
                        skipped[m] = e.message or e.code
            return r | {"earlier": past, "skipped": {k: v for k, v in skipped.items() if k in r["missing"]}}
        past.append({k: r[k] for k in ("case", "value", "actions", "reason")} | {"replaced_with": by})
        parent, facts = done[by]
        refined = refined or by == "spacing"
        tell(f"the result changes with {by}: it is replaced by {parent['spec_id']} and checked again")


NAME = {"calibration": "换一种断裂标定", "nudge": "把另一物体的网格错开一点点", "time_step": "时间步减半", "longer": "时间延长一倍", "spacing": "网格加密"}
OUTCOME = {"none": "不裂", "slight": "只有轻微损伤", "cracked": "开裂，但整体不断开", "crushed": "大片碎掉", "broken": "断成几大块",
           "splits": "裂成两半", "grows": "裂纹长了一段但没裂穿", "holds": "裂纹基本没动"}


WHY = {"nudge": "只把网格挪动不到一个点距，结论就变了。这个挪动在物理上没有意义，说明结果对微小变化敏感，不能只给一个答案。",
       "calibration": "两种都说得通的断裂标定，给出了不同的结局。原因是这个模型只有一个断裂参数：按强度定就保证不了断裂能，按断裂能定就保证不了强度；作用范围比材料的特征长度大得多时，两者差得最远。只补测材料数据不能消除这个分歧。请说明这个问题更看重强度还是断裂能。"}


def _say(q: dict) -> str:
    k = next(x for x in q if x != "outcome")
    num = f"裂开或碎掉 {100 * q[k]:.0f}%" if k == "cracked_fraction" else f"最大应力 {q[k] / 1e6:.2f} 兆帕"
    return f"{OUTCOME[q['outcome']]}，{num}"


MENDED = {"longer": "原来算得不够久，事情还没结束", "time_step": "原来的时间步太粗", "spacing": "原来的网格太粗"}


def _part(k: str, value: dict, r: dict) -> str:
    """One line for the number that goes with the outcome."""
    p, name = r["parts"][k], "裂开的比例" if k == "cracked_fraction" else "最大应力"
    say = (lambda x: f"{100 * x:.0f}%") if k == "cracked_fraction" else (lambda x: f"{x / 1e6:.2f} 兆帕")
    if p["verdict"] == "accepted":
        return f"- **{name}：约 {say(value[k])}**，检查后变化不大。"
    seen = [value[k]] + [a["value"][k] for a in r["actions"] if a["value"] is not None]
    if "by" in p:
        return f"- **{name}：不能给出一个数。** 各次计算在 {say(min(seen))} 到 {say(max(seen))} 之间，{NAME[trust.kind(p['by'])]}后就变了。"
    return f"- **{name}：{say(value[k])}，还没查完。**"


def text(value: dict, r: dict) -> str:
    """The controller's finding in plain Chinese."""
    value = r.get("value", value)
    now = OUTCOME[value["outcome"]]
    head = {"accepted": f"**{now}：该查的都查过，这个结论没有变。** 它和真实试验是否一致，仍要靠实验。",
            "rejected": "**这个结论不可靠。**", "unresolved": f"**还说不准。** 目前的结果是“{now}”，但还没查完。"}[r["verdict"]]
    if r.get("unstable"):
        head = "**会怎样，无法确定。** " + WHY[r["unstable"]] + (f"目前 {trust.shares_text(r['shares'], OUTCOME)}。" if "shares" in r else "")
    if r["verdict"] == "unresolved" and not r.get("unstable") and any(e["replaced_with"] == "spacing" for e in r.get("earlier", [])):
        was = r["earlier"][0]["value"]["outcome"]
        head = (f"**第一次的结论“{OUTCOME[was]}”不可靠。** 网格加密后结果是“{now}”，" if was != value["outcome"] else f"**还说不准。** 网格加密后结论变过，目前的结果是“{now}”，") + "但这个新结果还没查完。"
    if r["verdict"] == "rejected" and r["parts"]["outcome"].get("by") == "spacing" and r.get("earlier"):
        head += " 网格一再加密，结论还在变。"
    L = [head]
    if r["verdict"] == "accepted":
        L += [""] + [_part(k, value, r) for k in value if k != "outcome"]
    if r["verdict"] == "rejected" and not r["actions"]:
        L += ["", f"计算自检没有通过（{r['reason']}）。"]
    L += ["", "**查了什么**"]
    for i, e in enumerate(r.get("earlier", [])):
        L.append(f"- {'新的结果' if i else '第一次的结果'}：{_say(e['value'])}")
        for a in e["actions"]:
            L.append(f"- {NAME[trust.kind(a['action'])]}：" + _verdict(a))
        L.append(f"- {MENDED[e['replaced_with']]}，所以改用新的计算，重新检查：")
    L.append(f"- {'新的结果' if r.get('earlier') else '第一次的结果'}：{_say(value)}")
    for a in r["actions"]:
        if a["action"] not in r.get("skipped", {}):
            L.append(f"- {NAME[trust.kind(a['action'])]}：" + _verdict(a))
    if r["missing"]:
        L += ["", "**还没查的**"] + list(dict.fromkeys(f"- {NAME[trust.kind(m)]}" + (f"：{r['skipped'][m]}" if m in r.get("skipped", {}) else "") for m in r["missing"]))
    return "\n".join(L)


def _verdict(a: dict) -> str:
    if a["value"] is None:
        return "没能算成"
    c = a.get("changed", [])
    return f"{_say(a['value'])}（{'一致' if not c else '**结论变了**' if 'outcome' in c else '结论一致，数值变了'}）"
