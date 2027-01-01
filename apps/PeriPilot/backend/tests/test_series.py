"""Numbers on three grids: when a series has settled, the known jump of the lattice stiffness, and the second method."""
import math

import numpy as np
import pytest

from peripilot import independent, lattice
from peripilot.trust import Claim, assess, settled


@pytest.mark.parametrize("grids, ok", [
    ((10.0, 10.3, 10.4), True),
    ((12.0, 10.5, 10.1), True),             # the coarsest is off, the changes shrink, little is left
    ((13.6, 12.0, 10.95), False),           # shrinking, but twice as much is still to come
    ((10.0, 10.9, 11.9), False),            # growing in one direction: no convergence, although the last two agree within 10 %
    ((10.0, 10.3, 11.8), False),
    ((10.0, 10.3, 9.2), False),
    ((7.8, 6.9, 7.4), True)])               # up and down, less and less
def test_when_a_series_has_settled(grids, ok):
    assert settled("peak_force", *grids)[0] is ok


def test_sizes_settle_by_their_change_from_one():
    assert settled("length", .867, .876, .877)[0] and not settled("length", .80, .85, .90)[0]
    assert settled("outcome", "a", "a", "a")[0] and not settled("outcome", "a", "a", "b")[0]


def run(value, grids, need=("time_step", "spacing", "spacing2"), **k):
    seen = []

    def probe(a):
        seen.append(a)
        v = {"spacing": grids[0], "spacing2": grids[1]}.get(a, value)
        return None if v is None else {"peak_force": v}
    return assess(Claim("answer", {"peak_force": value}, True, need=need, **k), probe, 9), seen


def test_the_answer_of_a_series_is_its_finest_grid():
    r, seen = run(12.0, (10.5, 10.1))
    assert r["verdict"] == "accepted" and r["finest"] == {"action": "spacing2", "value": {"peak_force": 10.1}} and 0 < r["left"]["peak_force"] < .2


def test_a_first_refinement_that_disagrees_is_not_the_end_but_is_never_enough():
    r, seen = run(12.0, (10.5, None))
    assert r["verdict"] == "unresolved" and r["missing"] == ["spacing2"] and "spacing2" in seen


def test_checks_that_an_earlier_grid_passed_are_not_repeated():
    r, seen = run(10.0, (10.1, 10.2), done=("time_step",))
    assert r["verdict"] == "accepted" and "time_step" not in seen


BODY = {"material": {"law": "Elastic", "form": "standard", "E": 2e11, "nu": .3}, "breaks_at": None, "horizon": 3.015}


def test_the_lattice_stiffness_jumps_and_tends_to_the_material():
    f = [lattice.factor(BODY, 3.015 / m) for m in (3.015, 4.5225, 10.05)]
    assert f == pytest.approx([.854, 1.033, .98], abs=.03) and abs(f[2] - 1) < abs(f[0] - 1)
    for other in ({"breaks_at": 1e-3}, {"material": BODY["material"] | {"yield": 3e8}}, {"material": BODY["material"] | {"form": "Correspondence"}}):
        assert lattice.factor(BODY | other, 1.0) == 1.0


def bar(n, L=6):
    g = [np.arange(k) + .5 for k in (L * n, n, n)]
    return np.stack(np.meshgrid(*g, indexing="ij"), -1).reshape(-1, 3) / n


def test_the_finite_elements_reproduce_a_bar_and_a_beam():
    X, h, E = bar(4), .25, 100.0
    left, right = np.nonzero(X[:, 0] < h)[0], np.nonzero(X[:, 0] > 6 - h)[0]
    pull = [(left, 0, 0.0), (right, 0, .01)] + [(left[:1], k, 0.0) for k in (1, 2)] + [(left[-1:], k, 0.0) for k in (1, 2)]
    assert independent.static_force(X, h, E, 0.0, pull, right, 0) == pytest.approx(E * .01 / 5.5, rel=1e-6)
    side = [(left, k, 0.0) for k in range(3)] + [(right, 2, .01), (right, 0, 0.0), (right, 1, 0.0)]
    I, G, l = 1 / 12, E / 2, 5.5                              # both ends kept straight, with shear
    assert independent.static_force(X, h, E, 0.0, side, right, 2) == pytest.approx(.01 / (l ** 3 / (12 * E * I) + l / (5 / 6 * G)), rel=.03)


def test_an_opinion_far_off_withholds_and_a_missing_one_says_nothing():
    c = {"question": {"id": "final_size", "body": 0}, "physics": {"cracks": [], "bodies": [{"mass": 2700.0, "volume": 1.0, "size": [1, 1, 3], "material": {"yield": 2.7e8, "nu": .3}, "breaks_at": None},
         {"material": {}, "breaks_at": None}], "loads": [{"body": 0, "kind": "Initial Velocity", "whole": True, "dir": "z", "value": [-180.0]}]}, "numerics": {"h": .1, "points": 1}}
    est = math.exp(-2700 * 180 ** 2 / 2 / 2.7e8)
    assert independent.opinion(None, c, {"length": .87})["agrees"] and independent.opinion(None, c, {"length": .87})["value"] == pytest.approx(est)
    assert not independent.opinion(None, c, {"length": .97})["agrees"]
    c["question"]["id"] = "breaks"
    assert independent.opinion(None, c, {"outcome": "none"}) is None


def test_a_finer_grid_respects_the_limit_on_its_cost():
    from peripilot.probe import POWER, finer_spacings
    sizes, h = np.array([.06, .01, .01]), 1 / 1200
    free, tight = finer_spacings(sizes, h, 3.015 * h), finer_spacings(sizes, h, 3.015 * h, 5.0)
    assert (h / tight[0]) ** POWER <= 5.0 < (h / min(free)) ** POWER
    assert len(finer_spacings(sizes, h, 3.015 * h, 0.0)) == 1               # nothing fits: the cheapest, for the caller to judge
