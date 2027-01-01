"""The controller of trust.py on made-up claims: order, stopping, and never accepting what was not checked."""
import pytest

from peripilot.trust import NUDGES, Claim, assess, finished_impact, kind


def claim(**k):
    return Claim(**{"quantity": "peak stress", "value": 10.0, "checks_ok": True, **k})


def table(**v):
    seen = []

    def probe(a):
        seen.append(a)
        return v.get(a, v.get(kind(a)))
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
    r = assess(claim(value="broken", finished=False, uncracked=True), p, budget=7)
    assert r["verdict"] == "accepted" and len(seen) == 4 + NUDGES and {kind(a) for a in seen} == {"longer", "calibration", "time_step", "spacing", "nudge"}
    assert assess(claim(value="cracked", finished=False, uncracked=True), p, budget=4)["verdict"] == "rejected"


@pytest.mark.parametrize("a, verdict", [("nudge", "unresolved"), ("calibration", "unresolved"), ("time_step", "rejected"), ("spacing", "rejected"), ("longer", "rejected")])
def test_what_a_contradiction_means_depends_on_the_change(a, verdict):
    p, _ = table(**{k: "whole" if k == a else "broken" for k in ("nudge", "calibration", "time_step", "spacing", "longer")})
    r = assess(claim(value="broken", finished=False, uncracked=True), p, budget=9)
    assert r["verdict"] == verdict and r.get("unstable") == (a if verdict == "unresolved" else None)


@pytest.mark.parametrize("out, through, done", [(4.5, False, True), (-5.3, False, False), (-7.5, True, True), (-.5, False, True)])
def test_when_an_impact_is_over(out, through, done):
    assert finished_impact(20 if through or out > 0 else 5.4, out, through) is done


ALL = dict(calibration="broken", time_step="broken", spacing="broken")
INTACT = dict(value="broken", uncracked=True)


def test_three_reasons_for_no_reliable_answer_are_kept_apart():
    cause = lambda **v: assess(claim(**INTACT), table(**{**ALL, "nudge": "broken", **v})[0], budget=9).get("cause")
    assert (cause(), cause(spacing="whole"), cause(calibration="whole"), cause(nudge="whole")) == (None, "wrong_run", "open_condition", "sensitive")
    assert assess(claim(**INTACT), table(**ALL)[0], budget=9)["cause"] == "not_checked"


def test_one_shift_that_agrees_is_not_enough():
    """The answer turns over in the last shift only; the shares count the first run and every shift."""
    p, seen = table(**ALL, nudge="broken", nudge3="whole")
    r = assess(claim(**INTACT), p, budget=9)
    assert r["verdict"] == "unresolved" and r["cause"] == "sensitive" and r["shares"] == {"broken": .75, "whole": .25}
    p, seen = table(**ALL, nudge="whole", nudge2="broken")
    r = assess(claim(**INTACT), p, budget=9)                    # after the first contradiction the other shifts still run
    assert {"nudge", "nudge2", "nudge3"} <= set(seen) and r["shares"] == {"broken": .5, "whole": .5}


def test_a_number_that_scatters_gets_a_range():
    r = assess(claim(value=10.0, need=("nudge",)), table(nudge=10.1, nudge2=14.0, nudge3=9.0)[0], budget=5)
    assert r["cause"] == "sensitive" and r["shares"] == {"min": 9.0, "max": 14.0, "runs": 4}


def test_the_order_follows_chance_per_cost_and_the_case():
    from peripilot.trust import rank
    k = ["spacing", "calibration", "nudge", "nudge2", "longer", "time_step"]
    assert rank(k, {}, finished=False)[0] == "longer"                                   # not over: more time first
    cheap, dear = rank(k, {"spacing": 1.1}), rank(k, {"spacing": 30.0})
    assert cheap[0] == "spacing" and dear[-1] == "spacing"                              # the same check, another case
    assert rank(k, {"spacing": 9.0, "longer": 9.0}, agreed={"calibration": 9})[0].startswith("nudge")


def test_another_order_can_be_given_and_changes_only_the_cost():
    v = {**ALL, "nudge": "broken", "spacing": "whole"}
    p1, s1 = table(**v)
    p2, s2 = table(**v)
    a = assess(claim(**INTACT), p1, budget=9, order=lambda c: "spacing" if "spacing" in c else c[0])
    b = assess(claim(**INTACT), p2, budget=9, order=lambda c: sorted(c)[0])
    assert a["verdict"] == b["verdict"] == "rejected" and len(s1) == 1 < len(s2)


NUMBER = ("time_step", "spacing", "spacing2")


@pytest.mark.parametrize("second, verdict", [(10.4, "accepted"), (11.8, "rejected"), (9.2, "rejected"), (None, "unresolved")])
def test_a_number_needs_two_refinements_and_the_last_two_have_to_agree(second, verdict):
    p, seen = table(time_step=10.0, spacing=10.3, spacing2=second)      # 9.2 is close to the first run but not to the grid before it
    r = assess(claim(need=NUMBER), p, budget=9)
    assert r["verdict"] == verdict and seen.index("spacing") < seen.index("spacing2")
    if verdict == "rejected":
        assert r["cause"] == "wrong_run" and r["parts"]["peak stress"]["by"] == "spacing2" if "parts" in r else r["cause"] == "wrong_run"


def test_the_second_refinement_waits_for_the_first():
    p, seen = table(time_step=10.0, spacing=None, spacing2=10.0)
    r = assess(claim(need=NUMBER), p, budget=9)
    assert r["verdict"] == "unresolved" and set(r["missing"]) == {"spacing", "spacing2"} and "spacing2" not in seen
