"""The description entry: scenes become decks that pass the audit; what the user did not say is shown as chosen."""
import json
from pathlib import Path

import numpy as np
import pytest

from peripilot import config, deck as dk, intake, scene
from peripilot.errors import PeriError
from wscase import peri

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")

TEXT = "一根 60 毫米长、20 毫米宽、10 毫米厚的玻璃条，左端固定，右端以 0.5 m/s 往右拉。"
BAR = {"bodies": [{"name": "条", "shape": "box", "size": [.06, .02, .01], "material": "玻璃"}],
       "actions": [{"body": "条", "where": "left", "do": "hold"}, {"body": "条", "where": "right", "do": "pull", "dir": "x", "speed": .5}],
       "stated": {"bodies.0.size": "60 毫米长、20 毫米宽、10 毫米厚", "bodies.0.material": "玻璃", "actions.1.speed": "0.5 m/s", "actions.0.do": "左端固定"}}


def with_(**k):
    s = json.loads(json.dumps(BAR))
    s.update(k)
    return s


HIT = {"bodies": [{"name": "target", "shape": "box", "size": [.04, .04, .006], "material": "glass"},
                  {"name": "ball", "shape": "sphere", "size": [.01], "material": "steel", "center": [0, 0, .05]}],
       "actions": [{"body": "target", "where": "rim", "do": "hold"}, {"body": "ball", "do": "throw", "dir": "z", "speed": -20.}]}
SCENES = {
    "bar": BAR, "hit": HIT,
    "press": {"bodies": [{"name": "rod", "shape": "cylinder", "size": [.02, .06], "axis": "x", "material": "steel"}],
              "actions": [{"body": "rod", "where": "left", "do": "hold"}, {"body": "rod", "where": "right", "do": "press", "dir": "x", "pressure": -1e8}]},
    "crack z": {"bodies": [{"name": "p", "shape": "box", "size": [.06, .02, .04], "material": "glass", "crack": {"from": "right", "length": .02, "normal": "z"}}],
                "actions": [{"body": "p", "where": "bottom", "do": "hold"}, {"body": "p", "where": "top", "do": "move", "dir": "z", "distance": 1e-5}]},
    "glued": {"bodies": [{"name": "a", "shape": "box", "size": [.03, .01, .01], "material": "steel", "center": [0, 0, 0]},
                         {"name": "b", "shape": "box", "size": [.03, .01, .01], "material": "rubber", "center": [.03, 0, 0]}],
              "actions": [{"body": "a", "where": "left", "do": "hold"}, {"body": "b", "where": "right", "do": "move", "dir": "x", "distance": 1e-3}], "glued": [["a", "b"]]},
}


@pytest.mark.parametrize("name", SCENES)
def test_scene_builds_a_deck_without_errors(tmp_path, name):
    scene.build(scene.check(SCENES[name]), tmp_path)
    rep = intake.audit(tmp_path / "input.yaml")
    assert rep["ok"], [f for f in rep["findings"] if f["level"] == "error"]
    d = dk.load(tmp_path / "input.yaml")
    assert ("Contact" in d) is (name == "hit")
    raw = np.loadtxt(tmp_path / "points.txt")
    m = d["Materials"]
    want = {"bar": 2440 * .06 * .02 * .01, "press": 7800 * np.pi / 4 * .02 ** 2 * .06}.get(name)
    if want:
        assert abs(list(m.values())[0]["Density"] * raw[:, 4].sum() / want - 1) < 1e-9


def test_a_crack_removes_the_bonds_across_it(tmp_path):
    from peripilot import bonds
    scene.build(scene.check(SCENES["crack z"]), tmp_path)
    X = np.loadtxt(tmp_path / "points.txt")[:, :3]
    d = dk.load(tmp_path / "input.yaml")
    f = d["Discretization"]["Bond Filters"]["Crack p"]
    P = bonds.pairs_within(X, d["Blocks"]["B p"]["Horizon"])
    cut = bonds.cut_by_rectangular_plane(X, P, f)
    mid = (X[P[:, 0]] + X[P[:, 1]]) / 2
    cross = (X[P[:, 0], 2] * X[P[:, 1], 2]) < 0
    assert cut[cross & (mid[:, 0] > .016)].all() and not cut[cross & (mid[:, 0] < .004)].any() and not cut[~cross].any()


@pytest.mark.parametrize("path, quote", [("actions.1.speed", "以 0.7 m/s"), ("bodies.0.size", "60 毫米长"), ("bodies.0.material", "钢"), ("bodies.3.size", "60 毫米长")])
def test_words_the_user_did_not_say_are_refused(path, quote):
    with pytest.raises(PeriError):
        scene.check_stated(TEXT, scene.check(with_(stated={path: quote})))


@pytest.mark.parametrize("change", [
    {"bodies": [{"name": "x", "shape": "teapot", "size": [1], "material": "glass"}]}, {"actions": [{"body": "条", "where": "left", "do": "hold"}]},
    {"actions": [{"body": "nobody", "do": "throw", "dir": "x", "speed": 1}]}, {"bodies": [{**BAR["bodies"][0], "material": "unobtainium"}]},
    {"bodies": [{**BAR["bodies"][0], "crack": {"from": "left", "length": .2}}]}, {"spacing": 1e-3}])
def test_scenes_that_cannot_be_built_say_so(change):
    with pytest.raises(PeriError):
        scene.check(with_(**change))


def test_card_separates_stated_from_chosen_and_shows_unused_numbers(tmp_path):
    s = with_()
    del s["stated"]["bodies.0.material"]
    r = scene.new(tmp_path, "c", TEXT + "室温 25 度。", s)
    said, chosen = r["text"].split("**我替你定的**")
    assert "60 × 20 × 10" in said and "0.5 米/秒" in said and "玻璃" not in said and "玻璃" in chosen
    assert "我没用上的" in chosen and "25 度" in chosen


def test_a_position_chosen_by_the_agent_is_not_attributed_to_the_user(tmp_path):
    s = with_()
    s["actions"][0]["where"] = "x < -0.02"
    said = scene.new(tmp_path, "c", TEXT, s)["text"].split("**我替你定的**")[0]
    assert "-0.02" not in said


@REAL
def test_from_description_to_result(tmp_path, capsys):
    rc, out = peri(capsys, tmp_path, "scene", "new", "bar", TEXT, json.dumps(BAR))
    assert rc == 0, json.dumps(out)[:1500]
    rc, no = peri(capsys, tmp_path, "deck", "run", "bar")
    assert no["code"] == "SPEC_NOT_FROZEN"
    rc, bad = peri(capsys, tmp_path, "scene", "confirm", "bar", "0" * 12, "--quote", "可以")
    assert bad["code"] == "SPEC_CONFIRM_MISMATCH"
    assert peri(capsys, tmp_path, "scene", "confirm", "bar", out["data"]["token"], "--quote", "可以")[0] == 0
    rc, r = peri(capsys, tmp_path, "deck", "run", "bar", "--np", 2)
    assert rc == 0 and r["data"]["facts"]["damage_max"] > 0, json.dumps(r)[:1500]


PULL = {"bodies": [{"name": "strip", "shape": "box", "size": [.05, .01, .01], "material": "rubber"}],
        "actions": [{"body": "strip", "where": "left", "do": "hold"}, {"body": "strip", "where": "right", "do": "move", "dir": "x", "distance": .05}]}
ROD = {"bodies": [{"name": "rod", "shape": "cylinder", "size": [.01, .03], "material": "copper", "center": [0, 0, .03]},
                  {"name": "wall", "shape": "box", "size": [.02, .02, .004], "material": "steel"}],
       "actions": [{"body": "rod", "do": "throw", "dir": "z", "speed": -150.}, {"body": "wall", "do": "hold"}]}


def models(tmp_path, s):
    r = scene.build(scene.check(s), tmp_path)
    rep = intake.audit(tmp_path / "input.yaml")
    assert rep["ok"], rep["findings"]
    assert not [f for f in rep["findings"] if f["code"] == "large"]
    return {k[2:]: m for k, m in dk.load(tmp_path / "input.yaml")["Materials"].items()}, r


def test_bodies_that_deform_far_get_a_law_that_can_follow(tmp_path):
    m, r = models(tmp_path / "a", PULL)
    assert m["strip"]["Material Model"] == "Elastic Bond Associated Correspondence" and "large" in r["bodies"]["strip"]
    m, r = models(tmp_path / "b", ROD)                          # the form is shared by every body, also the rigid one
    assert m["rod"]["Material Model"] == "Elastic Plastic Bond Associated Correspondence"
    assert m["wall"]["Material Model"] == "Elastic Bond Associated Correspondence" and "large" not in r["bodies"]["wall"]


def test_with_a_breaking_body_the_form_that_survives_broken_bonds_is_used(tmp_path):
    s = json.loads(json.dumps(HIT))
    s["bodies"][1]["material"] = "rubber"
    m, _ = models(tmp_path, s)
    assert m["target"]["Material Model"] == "Elastic"
    assert m["ball"]["Material Model"] == "Elastic Correspondence" and m["ball"]["Hourglass Coefficient"] > 0


def test_small_deformation_scenes_keep_their_law(tmp_path):
    m, r = models(tmp_path, HIT)
    assert {x["Material Model"] for x in m.values()} == {"Elastic"} and not any("large" in b for b in r["bodies"].values())


@REAL
def test_stretched_rubber_keeps_its_volume(tmp_path, monkeypatch):
    """Uniform part of the strip against the exact solution of the law: lateral stretch l^-nu, volume l^(1-2nu)."""
    monkeypatch.setattr(scene, "FINE_POINTS", 0)                # the coarsest grid
    s = json.loads(json.dumps(PULL))
    s["actions"][1].update(distance=.02)
    scene.build(scene.check(s), tmp_path / "d")
    X = np.loadtxt(tmp_path / "d/points.txt")[:, :3]
    rec = intake.solve(tmp_path / "d/input.yaml", tmp_path / "run", 1)
    assert rec["state"] == "solver_completed", rec["error"]
    from netCDF4 import Dataset
    from peripilot.exodus import nodal_vector_all
    with Dataset(str(tmp_path / "run/out.e")) as ds:
        Y = X + nodal_vector_all(ds, "Displacement")[-1]
    q = np.abs(X[:, 0]) < .006
    F = np.linalg.lstsq(np.c_[np.ones(q.sum()), X[q]], Y[q], rcond=None)[0][1:]
    l = F[0, 0]
    assert l > 1.4 and abs(F[1, 1] / l ** -.45 - 1) < .02 and abs(np.linalg.det(F) / l ** .1 - 1) < .02
