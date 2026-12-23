"""The controller of trust.py on made-up claims: order, stopping, and never accepting what was not checked."""
import pytest

from peripilot.trust import Claim, assess, finished_impact


def claim(**k):
    return Claim(**{"quantity": "peak stress", "value": 10.0, "checks_ok": True, **k})


def table(**v):
    seen = []

    def probe(a):
        seen.append(a)
        return v.get(a)
    return probe, seen


def test_accepts_only_after_every_required_check():
    p, seen = table(time_step=10.1, spacing=9.5)
    assert assess(claim(), p)["verdict"] == "accepted" and set(seen) == {"time_step", "spacing"}


def test_contradiction_stops_and_names_the_change():
    p, seen = table(time_step=10.0, spacing=5.8)
    r = assess(claim(), p)
    assert r["verdict"] == "rejected" and "spacing" in r["reason"] and seen == ["spacing"]


def test_failed_run_checks_cost_nothing():
    p, seen = table()
    r = assess(claim(checks_ok=False, failed_checks=["R-PHY-05"]), p)
    assert r["verdict"] == "rejected" and "R-PHY-05" in r["reason"] and not seen


@pytest.mark.parametrize("budget, avail", [(1, None), (3, {"time_step"}), (0, None)])
def test_missing_evidence_is_unresolved_never_accepted(budget, avail):
    p, _ = table(time_step=10.0, spacing=10.0)
    r = assess(claim(), p, budget=budget, available=avail)
    assert r["verdict"] == "unresolved" and r["missing"]


def test_a_probe_that_fails_leaves_the_requirement_open():
    p, _ = table(time_step=10.0)
    assert assess(claim(), p)["missing"] == ["spacing"]


def test_unfinished_event_and_uncracked_body_add_requirements():
    p, seen = table(longer="broken", calibration="broken", time_step="broken", spacing="broken", nudge="broken")
    r = assess(claim(value="broken", finished=False, uncracked=True), p, budget=5)
    assert r["verdict"] == "accepted" and set(seen) == {"longer", "calibration", "time_step", "spacing", "nudge"}
    assert assess(claim(value="cracked", finished=False, uncracked=True), p, budget=4)["verdict"] == "rejected"


@pytest.mark.parametrize("a, verdict", [("nudge", "unresolved"), ("calibration", "unresolved"), ("time_step", "rejected"), ("spacing", "rejected"), ("longer", "rejected")])
def test_what_a_contradiction_means_depends_on_the_change(a, verdict):
    p, _ = table(**{k: "whole" if k == a else "broken" for k in ("nudge", "calibration", "time_step", "spacing", "longer")})
    r = assess(claim(value="broken", finished=False, uncracked=True), p, budget=5)
    assert r["verdict"] == verdict and r.get("unstable") == (a if verdict == "unresolved" else None)


@pytest.mark.parametrize("out, through, done", [(4.5, False, True), (-5.3, False, False), (-7.5, True, True), (-.5, False, True)])
def test_when_an_impact_is_over(out, through, done):
    assert finished_impact(20 if through or out > 0 else 5.4, out, through) is done
