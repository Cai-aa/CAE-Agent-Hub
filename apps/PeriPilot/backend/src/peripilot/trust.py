"""Goal-oriented verification of one claim (paper, section 4): which calculation to add next, and when to stop.

A claim is one quantity of one finished run: a number ("peak stress") or a class ("breaks into pieces"). Evidence comes
from the run itself and from diagnostic runs that change ONE thing:

    longer       the same case, computed further in time
    calibration  the other fracture calibration (bodies without an initial crack)
    time_step    half the time step
    spacing      finer points at the SAME horizon (a changed horizon is another model, not a refinement)
    nudge        a change that must not matter physically, such as the ground lattice moved by a fraction of a spacing.
                 A phone drop broke in two or stayed whole depending on exactly that (2026-12-23)

The controller picks the open requirement with the largest unresolved score per cost, runs it through `probe`, compares,
and stops at the first of: a contradiction, nothing open (accepted), no affordable action (unresolved). What a contradiction
means depends on what was changed. A finer or longer calculation that gives another answer shows that THIS result is
wrong: rejected. A shift that cannot matter, or an equally defensible calibration, that gives another answer shows that
the model has no stable answer to the question: unresolved, and more computing would not help.
Agreement is not proof: two levels can agree by accident. `accepted` means the declared checks were met, no more.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

TOLERANCE = 0.10                    # relative change of a number that still counts as the same
COST = {"calibration": 1.0, "nudge": 1.0, "time_step": 2.0, "longer": 2.0, "spacing": 8.0}        # in units of the base run
WEIGHT = {"longer": 4.0, "calibration": 2.0, "nudge": 1.5, "time_step": 1.0, "spacing": 8.0}      # how often it decides (pilot runs)
UNDECIDABLE = {"nudge", "calibration"}    # a contradiction here says the question has no stable answer, not that the run is poor
MOVING = 0.2                        # an impact is unfinished while the moving body keeps more than this share of its speed


@dataclass
class Claim:
    quantity: str
    value: Any                      # number, or class name
    checks_ok: bool                 # verdict of the run checks (energy, overlap, prescribed motion, NaN ...)
    failed_checks: list[str] = field(default_factory=list)
    finished: bool = True           # the event the claim is about is over at the last output
    uncracked: bool = False         # breakage starts from an intact body: calibration and contact details matter


def finished_impact(speed_in: float, speed_out: float, passed_through: bool) -> bool:
    """`speed_out` is signed: negative while the moving body still goes towards the other one."""
    return passed_through or speed_out > -MOVING * speed_in


def same(a: Any, b: Any) -> tuple[bool, float]:
    """(agrees, discrepancy in [0, 1]). Dicts agree when every entry does; `*_fraction` entries compare absolutely."""
    if isinstance(a, dict):
        r = [(abs(a[k] - b[k]) <= TOLERANCE, min(1.0, abs(a[k] - b[k]))) if k.endswith("_fraction") else same(a[k], b[k]) for k in a]
        return all(x for x, _ in r), max(d for _, d in r)
    if isinstance(a, str) or isinstance(b, str):
        return a == b, float(a != b)
    d = abs(a - b) / max(abs(b), 1e-300)
    return d <= TOLERANCE, min(1.0, d)


def assess(claim: Claim, probe: Callable[[str], Any], budget: int = 3, available: set[str] | None = None) -> dict:
    """`probe(action)` returns the claim's quantity from that diagnostic run, or None if it could not be had.

    A dict value holds several conclusions of one run ("it cracks but holds together", "9 % is broken"). They are judged
    one by one with the same runs, because one can be stable while another is not. The first entry is the answer to the
    user's question: it gives the overall verdict, and the search ends when it is contradicted."""
    log: list[dict] = []
    whole = isinstance(claim.value, dict)
    value = claim.value if whole else {claim.quantity: claim.value}
    main, parts = next(iter(value)), {}

    def result(verdict: str, reason: str, missing=()) -> dict:
        for k in value:
            parts.setdefault(k, {"verdict": verdict, "reason": reason})
        m = parts[main]
        out = {"verdict": m["verdict"], "reason": m["reason"], "missing": list(missing), "actions": log}
        if "by" in m and m["verdict"] == "unresolved":
            out["unstable"] = m["by"]
        return out | ({"parts": parts} if whole else {})

    if not claim.checks_ok:
        return result("rejected", f"run checks failed: {', '.join(claim.failed_checks) or 'unknown'}")
    need = {"time_step": 1.0, "spacing": 1.0}
    if claim.uncracked:
        need["calibration"] = need["nudge"] = 1.0
    if not claim.finished:
        need["longer"] = 1.0
    while need:
        can = [a for a in need if available is None or a in available]
        if len(log) >= budget or not can:
            hard = "the event is not over at the last output; " if "longer" in need else ""
            return result("unresolved", hard + f"not checked: {', '.join(sorted(need))}", sorted(need))
        a = max(can, key=lambda k: (WEIGHT[k] * need[k] / COST[k], k))
        got = probe(a)
        if got is None:
            log.append({"action": a, "value": None})
            available = (available if available is not None else set(COST)) - {a}
            continue
        g = got if whole else {main: got}
        cmp = {k: same({k: value[k]}, {k: g[k]}) for k in value}
        log.append({"action": a, "value": got, "agrees": all(ok for ok, _ in cmp.values()), "discrepancy": round(max(d for _, d in cmp.values()), 4),
                    **({"changed": [k for k, (ok, _) in cmp.items() if not ok]} if whole else {})})
        for k, (ok, _) in cmp.items():
            if not ok and k not in parts:
                stable = a not in UNDECIDABLE
                parts[k] = {"verdict": "rejected" if stable else "unresolved", "by": a,
                            "reason": ("" if stable else "no stable answer: ") + f"{k} changes from {value[k]} to {g[k]} with: {a}"}
        if main in parts:
            return result(parts[main]["verdict"], parts[main]["reason"])
        del need[a]
    return result("accepted", "every declared check agrees within the tolerance")
