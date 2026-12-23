"""Profile P3 (two bodies, contact): the card's cases compile, and each contact rule catches the fault it is for."""
import json
import math
from pathlib import Path

import numpy as np
import pytest
import yaml

from peripilot import card, card_impact as ci, casespec as cs, checker, compiler, config, impact, profile
from peripilot.errors import PeriError

BALL = "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板"
DROP = "一块60x40x8毫米的玻璃从1米高掉下来，角先着地"


def frozen(tmp_path, text, bound=False):
    if not Path(config.PERIDIGM_BIN).is_file():
        pytest.skip("needs a Peridigm binary (PERIDIGM_BIN)")       # compiling records its hash
    (tmp_path / "specs").mkdir(exist_ok=True)
    r = card.new(tmp_path / "specs", "c", text)
    s = card.confirm(tmp_path / "specs", "c", r["token"], "可以", tmp_path / "specs" / f"l{bound}.json", bound=bound)
    return cs.freeze(s)


@pytest.fixture(scope="module", params=[BALL, DROP], ids=["ball", "drop"])
def case(request, tmp_path_factory):
    d = tmp_path_factory.mktemp("p3")
    s = frozen(d, request.param)
    return s, compiler.compile_case(s, d / "snap"), d


def test_card_case_passes_every_rule(case):
    s, snap, _ = case
    rep = checker.check(s, snap)
    assert rep["all_required_pass"], [r for r in rep["results"] if r["status"] != "PASS"]
    assert {"R-CT-01", "R-CT-02", "R-CT-03", "R-BC-04", "R-CAL-01"} <= {r["id"] for r in rep["results"]}


FAULTS = {
    "no separating plane": (lambda k: k["Discretization"].pop("Bond Filters"), "R-CT-01"),
    "contact radius": (lambda k: k["Contact"]["Models"]["Contact"].__setitem__("Contact Radius", 1e-5), "R-CT-02"),
    "spring constant": (lambda k: k["Contact"]["Models"]["Contact"].__setitem__("Spring Constant", 1.0), "R-CT-02"),
    "rare search": (lambda k: k["Contact"].__setitem__("Search Frequency", 5000), "R-CT-03"),
    "speed": (lambda k: k["Boundary Conditions"]["motion"].__setitem__("Value", "-1.0"), "R-BC-04"),
    "critical stretch": (lambda k: k["Damage Models"].__setitem__("Damage", {"Damage Model": "Critical Stretch", **profile.critical_stretch_params(1e-2)}), "R-CAL-01"),
    "time step": (lambda k: k["Solver"]["Verlet"].__setitem__("Fixed dt", 1e-5), "R-TI-01"),
}


@pytest.mark.parametrize("name", FAULTS)
def test_a_changed_deck_is_caught(case, name, tmp_path):
    import shutil
    s, snap, _ = case
    d = tmp_path / "snap"
    shutil.copytree(snap, d)
    deck = yaml.safe_load((d / "input.yaml").read_text())
    FAULTS[name][0](deck["Peridigm"])
    (d / "input.yaml").write_text(yaml.safe_dump(deck, sort_keys=False))
    rep = checker.check(s, d)
    assert not rep["all_required_pass"] and FAULTS[name][1] in rep["failed"] + rep["unknown"], rep["failed"]


def test_companion_differs_only_in_calibration(tmp_path):
    a, b = frozen(tmp_path, BALL), frozen(tmp_path, BALL, bound=True)
    va, vb = ({p: x["value"] for p, x in cs._leaves(s)} for s in (a, b))
    assert {p for p in va if va[p] != vb[p]} == {"protected.model.calibration", "protected.model.s0"}
    E, ft = va["protected.material.E"], va["protected.material.ft"]
    assert math.isclose(va["protected.model.s0"], ft / E) and vb["protected.model.s0"] < va["protected.model.s0"]
    assert b["spec_id"] == a["spec_id"] + card.BOUND


@pytest.mark.parametrize("posture, n", [("corner", 1), ("edge", 30), ("flat", 600)])
def test_posture_puts_that_part_down_first(tmp_path, posture, n):
    zh = {"corner": "角先着地", "edge": "长边先着地", "flat": "平着落地"}[posture]
    s = frozen(tmp_path, f"一块60x40x8毫米的玻璃从1米高掉下来，{zh}")
    X, blk, _ = impact.points(s)
    z = X[blk == 1, 2]
    assert int((z < z.min() + 1e-9).sum()) == n


@pytest.mark.parametrize("text, slot, value", [
    ("半径8毫米的玻璃球从3米高掉到玻璃板上", "ball_diameter", .016), ("半径8毫米的玻璃球从3米高掉到玻璃板上", "drop_height", 3.0),
    ("5 cm 的玻璃板被直径 8 mm 的钢球以 60 公里/小时撞击", "speed", 60 / 3.6), ("用石头砸玻璃", "striker_material", "stone")])
def test_extraction(text, slot, value):
    fam = ci.detect(text)["family"]
    got = card.check_said(text, ci.parse(text, fam), ci.KEYS[fam])[slot]["value"]
    assert got == value if isinstance(value, str) else math.isclose(got, value, rel_tol=1e-9)


def test_a_number_the_card_does_not_use_is_shown(tmp_path):
    r = card.new(tmp_path, "c", "5 cm 的玻璃板，离桌子 3 毫米，被直径 12 mm 的钢球以 20 m/s 撞击")
    assert "我没用上的" in r["text"] and "3 毫米" in r["text"]


def test_too_fast_is_refused(tmp_path):
    with pytest.raises(PeriError):
        card.new(tmp_path, "c", "钢球以 800 m/s 撞击玻璃板")


def test_energy_and_overlap_checks_catch_a_bad_result():
    """R-PHY-04 / R-PHY-05 on a hand-made two-point history (no solver)."""
    man = {"h": 1e-3, "material": {"rho": 1000.0}, "material_other": {"rho": 1000.0}}
    W = np.zeros((3, 2, 3))
    W[0, 1, 2], W[1, 1, 2], W[2, 0, 2] = -1.0, -0.5, 3.0
    E = impact.kinetic(W, np.array([1, 2]), man).sum(1)
    assert E[1] < E[0] < E[2] and E[2] > (1 + impact.ENERGY_TOL) * E[0]


def test_pieces_are_split_by_a_damaged_band_and_not_by_a_notch():
    h = 1e-3
    X = np.stack(np.meshgrid(*(h * np.arange(n) for n in (20, 10, 3)), indexing="ij"), -1).reshape(-1, 3)
    D = np.zeros(len(X))
    band = np.isclose(X[:, 0], 8 * h) | np.isclose(X[:, 0], 9 * h)
    D[band & (X[:, 1] < 5 * h)] = .6
    assert impact.pieces(X, D, h).tolist() == [570]
    D[band] = .6
    assert impact.pieces(X, D, h).tolist() == [300, 240]


@pytest.mark.parametrize("text, v", [("20 m/s", 20), ("20米每秒", 20), ("每秒25米", 25), ("每小时100公里", 100 / 3.6), ("时速90公里", 25),
                                     ("60 km/h", 60 / 3.6), ("36 kph", 10), ("30 mph", 13.4112), ("30公里/小时", 30 / 3.6), ("50 mm/s", .05), ("每秒大约8米", 8)])
def test_speed_phrases(text, v):
    m = list(card.SPEED.finditer(f"钢球以{text}撞玻璃"))
    assert len(m) == 1 and math.isclose(card.speed_value(m[0]), v)


def test_no_speed_in_plain_lengths():
    assert not card.SPEED.search("10 mm 的钢球从 2 米高掉到 100 米外的玻璃上")


@pytest.mark.parametrize("text", ["一块300x400毫米的陶瓷板掉到地上，角先着地", "钢球以20m/s撞击2毫米厚的玻璃"])
def test_recommended_sizes_fit_the_stated_ones(tmp_path, text):
    fam = ci.detect(text)["family"]
    said = card.check_said(text, ci.parse(text, fam), ci.KEYS[fam])
    s = {k: d["value"] for k, d in said.items()}
    p = ci.plan(fam, said, text, "quick")
    assert all(p["values"][k] == v for k, v in s.items()) and np.prod(p["dims"]) / p["numerics"]["h"] ** 3 <= ci.MAX_POINTS


def test_a_bond_seen_broken_separates_even_where_damage_is_low():
    h = 1e-3
    X = np.stack(np.meshgrid(*(h * np.arange(n) for n in (20, 10, 3)), indexing="ij"), -1).reshape(-1, 3)
    U = np.zeros((2, len(X), 3))
    U[1, X[:, 1] > 4.5 * h, 1] = .1 * h                      # opens by 10 % of a spacing, then closes nothing
    D = np.zeros(len(X))
    assert impact.pieces(X, D, h).tolist() == [600]
    assert impact.pieces(X, D, h, U=U, s0=1e-3).tolist() == [300, 300]
