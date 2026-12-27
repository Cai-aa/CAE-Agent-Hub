"""The note on the two fracture calibrations: right about the load, silent where nothing is known, and without influence on the verdict."""
import json

import pytest

from peripilot import ask, calibration, contract as C, scene
from test_after_ten import BEAM, BENT
from test_ask import new, ws  # noqa: F401  (fixture)
from test_contract import Fake

GLASS = 72e9 * 3.8 / 45e6 ** 2


@pytest.fixture
def bar(tmp_path):
    scene.new(tmp_path, "b", BENT, BEAM)
    return C.load(tmp_path / "b")


def test_factor_and_characteristic_length_follow_from_the_contract(bar):
    b = calibration.of(bar)
    assert b["load_factor"] == pytest.approx(.000625 / 1.32212e-4, rel=1e-3)
    assert b["characteristic_length"] == pytest.approx(GLASS, rel=1e-3) and b["size_over_length"] == pytest.approx(.01 / GLASS, rel=1e-2)
    assert b["prefer"] == "strength" and not b["contact"]


def test_no_calibration_is_recommended_outside_what_was_compared(bar):
    def preferred(change):
        c = json.loads(json.dumps(bar))
        change(c, c["physics"], c["physics"]["bodies"][0])
        return calibration.of(c)["prefer"]
    assert preferred(lambda c, p, b: None) == "strength"
    assert preferred(lambda c, p, b: p.update(touching=True)) is None
    assert preferred(lambda c, p, b: p["loads"].append({"body": 0, "kind": "Initial Velocity", "dir": "z", "value": [1.0], "whole": True})) is None
    assert preferred(lambda c, p, b: p["cracks"].append({"body": 0})) is None

    def small(k):                                                           # the limit from fracture energy goes with the horizon
        def change(c, p, b):
            c["other_calibration"] = {n: s * (b["horizon"] / (.25 * k * GLASS)) ** .5 for n, s in c["other_calibration"].items()}
            b.update(size=[.08, k * GLASS, k * GLASS], horizon=.25 * k * GLASS)
        return change
    assert [preferred(small(k)) for k in (2.5, 1, .2)] == ["strength", "neither", None]
    assert preferred(lambda c, p, b: [x.update(dir="x") for x in p["loads"]]) is None               # pulled, not bent


def test_one_calibration_or_a_ductile_body_gives_no_note(bar):
    c = json.loads(json.dumps(bar))
    c["physics"]["bodies"][0]["material"]["law"] = "Elastic Plastic"
    assert calibration.of(c) is None
    del bar["other_calibration"]
    assert calibration.of(bar) is None


def test_the_set_up_says_it_before_anything_runs(tmp_path, ws):  # noqa: F811
    assert "放大到约 4.7 倍" in scene.new(tmp_path, "b", BENT, BEAM)["text"]
    assert "撞击" not in calibration.before(.2) and "缩小到约 1/5" in calibration.before(.2)
    assert "几乎相同" in calibration.before(1.0002)
    assert "断裂还可以按断裂能标定" in new(ws)["text"]


def finished(folder, monkeypatch, other):
    r = scene.new(folder, "b", BENT, BEAM)
    ask.confirm(folder, "b", r["token"], "可以")
    Fake(monkeypatch, folder / "b", lambda n: {"outcome": other if n == "calibration" else "broken", "cracked_fraction": .03})
    return ask.run(folder, "b")


@pytest.mark.parametrize("other, verdict, says, silent", [("broken", "accepted", "不取决于选哪种标定", "只是提醒"), ("none", "unresolved", "只是提醒", "不取决于选哪种标定")])
def test_the_note_changes_no_verdict(tmp_path, monkeypatch, other, verdict, says, silent):
    r = finished(tmp_path / "with", monkeypatch, other)
    assert r["verdict"] == verdict and r["calibration_band"]["agrees"] is (other == "broken")
    assert says in r["text"] and silent not in r["text"]
    monkeypatch.setattr(calibration, "of", lambda c: None)
    q = finished(tmp_path / "without", monkeypatch, other)
    assert q["calibration_band"] is None and "**断裂标定**" not in q["text"]
    assert all(q[k] == r[k] for k in ("verdict", "cause", "answer", "reason", "parts", "missing", "checks"))


def test_two_nearly_equal_limits_test_nothing():
    x = {"load_factor": 1.0002, "contact": True, "prefer": None}
    assert "说明不了什么" in calibration.after(x, True) and calibration.after(x, None) == ""
    assert "两种都不够准" in calibration.after(x | {"load_factor": .2, "prefer": "neither"}, False)
    assert "没有依据可以推荐" in calibration.after(x | {"load_factor": 5.2}, False)
