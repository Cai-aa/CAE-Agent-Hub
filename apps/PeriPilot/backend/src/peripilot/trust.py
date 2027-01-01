"""Goal-oriented verification of one claim (paper, section 4): which calculation to add next, and when to stop.

A claim is one quantity of one finished run: a number ("peak stress") or a class ("breaks into pieces"). Evidence comes
from the run itself and from diagnostic runs that change ONE thing:

    longer       the same case, computed further in time
    calibration  the other fracture calibration (bodies without an initial crack)
    time_step    half the time step
    slower       the same loading in twice the time, when nobody but PeriPilot chose the speed
    spacing      finer points at the SAME horizon (a changed horizon is another model, not a refinement)
    spacing2     finer once more, starting from the grid of `spacing`; needed when the answer is a number. The three grids are
                 then judged as one series (`settled`), and the answer is the one of the finest grid
    nudge        a change that must not matter physically: the thrown body or the ground moved by a fraction of a
                 spacing. Done NUDGES times (nudge, nudge2, ...), because one agreement
                 says little about an answer that turns over now and then

The controller picks the open requirement with the largest chance of a contradiction per cost, runs it through `probe`, compares,
and stops at the first of: a contradiction, nothing open (accepted), no affordable action (unresolved). What a contradiction
means depends on what was changed. A finer or longer calculation that gives another answer shows that THIS result is
wrong: rejected. An equally defensible calibration that gives another answer shows that a modelling choice is open: unresolved. The
bond law has one fracture parameter and cannot meet strength and fracture energy together, least of all at a horizon that is large
compared with E G0 / ft^2; measured data alone do not settle it. A shift that cannot matter and still gives another answer shows that the answer is sensitive to
nothing in particular: unresolved, and the shares of the outcomes are the honest reply. `cause` names which of these it is.
Agreement is not proof: a few levels can agree by accident. `accepted` means the declared checks were met, no more.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable

FRACTION = 0.25                     # shares of a body scatter more than a force does; 5 % and 7 % are not the same
TOLERANCE = 0.10                    # relative change of a number that still counts as the same
COST = {"calibration": 1.0, "nudge": 1.0, "time_step": 2.0, "longer": 2.0, "slower": 2.0, "spacing": 5.0}        # in units of the base run, if the caller knows no better
# (contradictions, agreements) as the prior of each kind of check. Provisional counts in the spirit of the development runs;
# the study of how often each check overturns a passing result replaces them.
PRIOR = {"longer": (2, 2), "slower": (1, 4), "calibration": (1, 2), "nudge": (1, 5), "time_step": (1, 8), "spacing": (2, 3)}
CAUSE = {"calibration": "open_condition", "nudge": "sensitive"}      # what a contradiction says; anything else: "wrong_run"
SHIFTS = ((0.25, 0.15), (-0.2, 0.35), (0.4, -0.3))      # of a nudge, sideways, in spacings
NUDGES = len(SHIFTS)                # provisional: how many are needed is to be set on the development cases
MOVING = 0.2                        # an impact is unfinished while the moving body keeps more than this share of its speed


@dataclass
class Claim:
    quantity: str
    value: Any                      # number, or class name
    checks_ok: bool                 # verdict of the run checks (energy, overlap, prescribed motion, NaN ...)
    failed_checks: list[str] = field(default_factory=list)
    finished: bool = True           # the event the claim is about is over at the last output
    uncracked: bool = False         # breakage starts from an intact body: calibration and contact details matter
    need: tuple | None = None       # the checks this claim needs, when the caller knows them
    done: tuple = ()                # of these, the ones an earlier grid of the same series has passed already


def kind(action: str) -> str:
    """nudge2 -> nudge"""
    return action.rstrip("0123456789")


def repeats(action: str) -> list[str]:
    return [action] + [f"{action}{i}" for i in range(2, NUDGES + 1)] if action == "nudge" else [action]


def chance(action: str, finished: bool = True, agreed: int = 0) -> float:
    """Estimated probability that this check overturns the answer: the record of its kind, lowered by every agreement of the
    same kind on this answer. An event that is not over needs more time for certain."""
    if kind(action) == "longer" and not finished:
        return 1.0
    a, b = PRIOR[kind(action)]
    return a / (a + b + agreed)


def rank(open_: list, cost: dict, finished: bool = True, agreed: dict | None = None) -> list:
    """Open checks, the best chance per cost first."""
    n = agreed or {}
    price = lambda k: cost.get(k) or cost.get(kind(k), COST[kind(k)])
    return sorted(open_, key=lambda k: (-chance(k, finished, n.get(kind(k), 0)) / price(k), k))


def shift(action: str) -> tuple[float, float]:
    return SHIFTS[int(action[len("nudge"):] or 1) - 1]


def shares_text(shares: dict, names: dict) -> str:
    """How often each outcome came up among runs that are equally good."""
    if "runs" in shares:
        return f"{shares['runs']} 次计算在 {shares['min']:.3g} 到 {shares['max']:.3g} 之间"
    return "、".join(f"“{names.get(k, k)}”占 {100 * x:.0f}%" for k, x in shares.items())


def finished_impact(speed_in: float, speed_out: float, passed_through: bool) -> bool:
    """`speed_out` is signed: negative while the moving body still goes towards the other one."""
    return passed_through or speed_out > -MOVING * speed_in


RATIOS = ("length", "middle_width", "widest")       # sizes over original sizes: what counts is the change from 1


def same(a: Any, b: Any) -> tuple[bool, float]:
    """(agrees, discrepancy in [0, 1]). Dicts agree when every entry does; `*_fraction` entries may differ by a
    quarter of the larger one or by 0.02."""
    if isinstance(a, dict) and any(k in RATIOS for k in a):
        r = [(abs(a[k] - b[k]) <= max(.02, TOLERANCE * abs(1 - a[k])), min(1.0, abs(a[k] - b[k]) / max(abs(1 - a[k]), .02))) if k in RATIOS else same({k: a[k]}, {k: b[k]}) for k in a]
        return all(x for x, _ in r), max(d for _, d in r)
    if a is None or b is None:
        return a is b, float(a is not b)
    if isinstance(a, dict):
        r = [(abs(a[k] - b[k]) <= max(.02, FRACTION * max(a[k], b[k])), min(1.0, abs(a[k] - b[k]))) if k.endswith("_fraction") else same(a[k], b[k]) for k in a]
        return all(x for x, _ in r), max(d for _, d in r)
    if isinstance(a, str) or isinstance(b, str):
        return a == b, float(a != b)
    d = abs(a - b) / max(abs(b), 1e-300)
    return d <= TOLERANCE, min(1.0, d)


def _tol(k: str, x: float) -> float:
    return max(.02, TOLERANCE * abs(1 - x)) if k in RATIOS else max(.02, FRACTION * abs(x)) if k.endswith("_fraction") else TOLERANCE * abs(x)


def settled(k: str, a: Any, b: Any, c: Any) -> tuple[bool, float | None]:
    """(three grids, coarse to fine, have settled; what may still be missing at the finest). The two finest have to agree. The
    coarsest may be off, but then the changes have to shrink, and what is left of them, continued as a geometric series, has to
    stay within the tolerance too. Changes that grow in one direction are no convergence, however small the last one looks."""
    if any(isinstance(x, str) or x is None for x in (a, b, c)):
        return a == b == c, None
    d1, d2, t = b - a, c - b, _tol(k, c)
    left = abs(d2) if d1 * d2 <= 0 else d2 * d2 / (abs(d1) - abs(d2)) if abs(d2) < abs(d1) else math.inf
    if abs(d2) > t:
        return False, None if left == math.inf else left
    if abs(c - a) <= t:
        return True, min(max(abs(d1), abs(d2)), left)
    return abs(d2) < abs(d1) and left <= t, None if left == math.inf else left


def assess(claim: Claim, probe: Callable[[str], Any], budget: int = 3, available: set[str] | None = None,
           cost: dict | None = None, order: Callable[[list], str] | None = None) -> dict:
    """`probe(action)` returns the claim's quantity from that diagnostic run, or None if it could not be had.

    A dict value holds several conclusions of one run ("it cracks but holds together", "9 % is broken"). They are judged
    one by one with the same runs, because one can be stable while another is not. The first entry is the answer to the
    user's question: it gives the overall verdict, and the search ends when it is contradicted.

    `cost`: measured or predicted cost of each kind for this case, in units of its run. `order(open checks)` replaces the
    ranking, for comparison with a fixed or a random order."""
    log: list[dict] = []
    agreed: dict[str, int] = {}
    whole = isinstance(claim.value, dict)
    value = claim.value if whole else {claim.quantity: claim.value}
    main, parts = next(iter(value)), {}
    series = claim.need is not None and "spacing2" in claim.need       # a number: the grids are judged together at the end
    extra: dict = {}

    def result(verdict: str, reason: str, missing=()) -> dict:
        for k in value:
            parts.setdefault(k, {"verdict": verdict, "reason": reason})
        m = parts[main]
        out = {"verdict": m["verdict"], "reason": m["reason"], "missing": list(missing), "actions": log} | extra
        if "by" in m:
            out["cause"] = CAUSE.get(kind(m["by"]), "wrong_run")
            if m["verdict"] == "unresolved":
                out["unstable"] = kind(m["by"])
        elif verdict != "accepted":
            out["cause"] = "failed_checks" if not claim.checks_ok else "not_checked"
        if out.get("cause") == "sensitive":                         # the first run and every shift are equally good answers
            seen = [value[main]] + [e["value"][main] if whole else e["value"] for e in log if kind(e["action"]) == "nudge" and e["value"] is not None]
            out["shares"] = {str(x): seen.count(x) / len(seen) for x in dict.fromkeys(seen)} if isinstance(seen[0], str) else {"min": min(seen), "max": max(seen), "runs": len(seen)}
        return out | ({"parts": parts} if whole else {})

    if not claim.checks_ok:
        return result("rejected", f"run checks failed: {', '.join(claim.failed_checks) or 'unknown'}")
    need = {"time_step": 1.0, "spacing": 1.0}
    if claim.uncracked:
        need["calibration"] = 1.0
        need |= dict.fromkeys(repeats("nudge"), 1.0)
    if not claim.finished:
        need["longer"] = 1.0
    if claim.need is not None:
        need = dict.fromkeys((r for a in claim.need for r in repeats(a) if r not in claim.done), 1.0)
    if available is not None:
        available = {r for a in available for r in repeats(a)}
    while need:
        can = [a for a in need if (available is None or a in available) and not (a == "spacing2" and "spacing" in need)]      # it starts from that grid
        if len(log) >= budget or not can:
            hard = "the event is not over at the last output; " if "longer" in need else ""
            return result("unresolved", hard + f"not checked: {', '.join(sorted(need))}", sorted(need))
        a = order(can) if order else rank(can, cost or {}, claim.finished, agreed)[0]
        got = probe(a)
        if got is None:
            log.append({"action": a, "value": None})
            available = (available if available is not None else {r for k in COST for r in repeats(k)}) - {a}
            continue
        g = got if whole else {main: got}
        cmp = {k: same({k: value[k]}, {k: g[k]}) for k in value}
        if a == "spacing2":
            last = next(e["value"] for e in log if e["action"] == "spacing" and e["value"] is not None)
            last = last if whole else {main: last}
            left = {}
            for k in value:
                ok, left[k] = settled(k, value[k], last[k], g[k])
                cmp[k] = (ok, max(cmp[k][1], same({k: last[k]}, {k: g[k]})[1]))
            extra |= {"left": {k: x for k, x in left.items() if x is not None}}
        if series and kind(a) == "spacing":
            extra["finest"] = {"action": a, "value": got}
        log.append({"action": a, "value": got, "agrees": all(ok for ok, _ in cmp.values()), "discrepancy": round(max(d for _, d in cmp.values()), 4),
                    **({"changed": [k for k, (ok, _) in cmp.items() if not ok]} if whole else {})})
        for k, (ok, _) in cmp.items():
            if not ok and k not in parts and not (series and a == "spacing"):       # one refinement says nothing about a series
                stable = kind(a) not in CAUSE
                parts[k] = {"verdict": "rejected" if stable else "unresolved", "by": a,
                            "reason": ("" if stable else "no stable answer: ") + f"{k} changes from {value[k]} to {g[k]} with: {a}"}
        if main in parts:
            if kind(a) == "nudge":                                  # how often does it turn over?
                for b in [r for r in repeats("nudge") if r in need and r != a and (available is None or r in available)]:
                    if len(log) < budget:
                        x = probe(b)
                        if x is None:
                            log.append({"action": b, "value": None})
                            continue
                        diff = [k for k in value if not same({k: value[k]}, {k: x[k] if whole else x})[0]]
                        log.append({"action": b, "value": x, "agrees": not diff} | ({"changed": diff} if whole else {}))
            return result(parts[main]["verdict"], parts[main]["reason"])
        agreed[kind(a)] = agreed.get(kind(a), 0) + log[-1]["agrees"]
        del need[a]
    return result("accepted", "every declared check agrees within the tolerance")
