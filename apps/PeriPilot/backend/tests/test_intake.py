"""The YAML entry: a good deck passes, each common mistake is named, form fixes keep the physics, and physical changes
wait for the user."""
import copy
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from peripilot import config, deck as dk, intake
from wscase import peri

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")

H = 1e-3


def good(tmp_path, contact=True):
    """A ball-like block above a plate, both on one lattice, one spacing apart, separated by a filter plane."""
    g = lambda n, z: np.stack(np.meshgrid(*[H * np.arange(k) for k in n], indexing="ij"), -1).reshape(-1, 3) + [0, 0, z]
    A, B = g((12, 12, 3), 0.0), g((4, 4, 4), 4 * H) + [4 * H, 4 * H, 0]
    X, b = np.vstack([A, B]), np.r_[np.ones(len(A), int), np.full(len(B), 2)]
    (tmp_path / "p.txt").write_text("".join(f"{x!r} {y!r} {z!r} {k} {H ** 3!r}\n" for (x, y, z), k in zip(X.tolist(), b.tolist())))
    np.savetxt(tmp_path / "ball.txt", np.nonzero(b == 2)[0] + 1, fmt="%d")
    np.savetxt(tmp_path / "rim.txt", np.nonzero((b == 1) & (X[:, 0] < 1.5 * H))[0] + 1, fmt="%d")
    el = lambda rho, K, G: {"Material Model": "Elastic", "Density": rho, "Bulk Modulus": K, "Shear Modulus": G}
    from peripilot.profile import critical_stretch_params
    d = {"Discretization": {"Type": "Text File", "Input Mesh File": "p.txt"},
         "Materials": {"Glass": el(2440., 42.9e9, 29.5e9), "Steel": el(7800., 166.7e9, 76.9e9)},
         "Damage Models": {"Break": {"Damage Model": "Critical Stretch", **critical_stretch_params(6e-4)}},
         "Blocks": {"Plate": {"Block Names": "block_1", "Material": "Glass", "Damage Model": "Break", "Horizon": 3.015 * H},
                    "Ball": {"Block Names": "block_2", "Material": "Steel", "Horizon": 3.015 * H}},
         "Contact": {"Search Radius": 3 * H, "Search Frequency": 10, "Models": {"C": {"Contact Model": "Short Range Force", "Contact Radius": .9 * H, "Spring Constant": 1e12}},
                     "Interactions": {"I": {"First Block": "block_1", "Second Block": "block_2", "Contact Model": "C"}}},
         "Boundary Conditions": {"Ball Node Set": "ball.txt", "Rim Node Set": "rim.txt",
                                 "Throw": {"Type": "Initial Velocity", "Node Set": "Ball Node Set", "Coordinate": "z", "Value": "-10.0"},
                                 "Hold": {"Type": "Prescribed Displacement", "Node Set": "Rim Node Set", "Coordinate": "z", "Value": "0.0"}},
         "Solver": {"Initial Time": 0.0, "Final Time": 2e-5, "Verlet": {"Safety Factor": .7}},
         "Output": {"Output File Type": "ExodusII", "Output Filename": "o", "Output Frequency": 5,
                    "Output Variables": {"Displacement": True, "Velocity": True, "Damage": True}}}
    sep = intake.Audit.__new__(intake.Audit)._separate(A, B)
    d["Discretization"]["Bond Filters"] = {"Separation": sep["value"]}
    return d


def save(tmp_path, d):
    return dk.save(d, tmp_path / "input.yaml")


def errors(rep):
    return {f["code"] for f in rep["findings"] if f["level"] == "error"}


def test_good_deck_has_no_errors(tmp_path):
    rep = intake.audit(save(tmp_path, good(tmp_path)))
    assert rep["ok"], [f for f in rep["findings"] if f["level"] == "error"]


def ren(d, a, b):
    d["Boundary Conditions"] = {b if k == a else k: v for k, v in d["Boundary Conditions"].items()}


FAULTS = {
    "whole number": (lambda d: d["Materials"]["Glass"].update(Density=2440), "number", True),
    "bare value": (lambda d: d["Boundary Conditions"]["Hold"].update(Value=0.0), "number", True),
    "glued bodies": (lambda d: d["Discretization"].pop("Bond Filters"), "glued", True),
    "unstable step": (lambda d: d["Solver"].update(Verlet={"Fixed dt": 1e-6}), "time", True),
    "set without Node Set": (lambda d: (ren(d, "Rim Node Set", "Rim"), d["Boundary Conditions"]["Hold"].update({"Node Set": "Rim"})), "name", True),
    "condition silently skipped": (lambda d: ren(d, "Hold", "Hold Rim Node Set"), "name", True),
    "stretch parameter name": (lambda d: d["Damage Models"].update(Break={"Damage Model": "Critical Stretch", "Critical Stretch_x": 1., "Critical Stretch_tension": 6e-4}), "damage", True),
    "no contact": (lambda d: (d.pop("Contact"), d["Boundary Conditions"]["Throw"].update(Value="-10.0")), "contact", False),
    "unknown material": (lambda d: d["Blocks"]["Ball"].update(Material="Stell"), "reference", False),
    "damage never used": (lambda d: d["Blocks"]["Plate"].pop("Damage Model"), "reference", False),
    "small horizon": (lambda d: d["Blocks"]["Plate"].update(Horizon=1.2 * H), "horizon", False),
    "missing file": (lambda d: d["Boundary Conditions"].update({"Rim Node Set": "nowhere.txt"}), "file", False),
    "prescribed velocity": (lambda d: d["Boundary Conditions"]["Hold"].update(Type="Prescribed Velocity"), "boundary", False),
    "impossible moduli": (lambda d: d["Materials"]["Steel"].update({"Shear Modulus": -1.0}), "material", False),
    "no output": (lambda d: d.pop("Output"), "section", False),
}


@pytest.mark.parametrize("name", FAULTS)
def test_mistake_is_named_and_only_form_is_repaired(tmp_path, name):
    d = good(tmp_path)
    ref = copy.deepcopy(d)
    change, code, fixable = FAULTS[name]
    change(d)
    if name == "no contact":            # further apart than the horizon: nothing glues them, nothing stops them
        raw = np.loadtxt(tmp_path / "p.txt")
        raw[raw[:, 3] == 2, 2] += 5 * H
        np.savetxt(tmp_path / "p.txt", raw)
    p = save(tmp_path, d)
    before = p.read_text()
    assert code in errors(intake.audit(p)), name
    r = intake.repair(p, tmp_path / "out")
    assert p.read_text() == before and r["audit"]["ok"] is fixable, r["audit"]["findings"]
    if fixable:
        new = dk.load(r["deck"])
        for k in ("Materials", "Blocks", "Contact"):
            assert new[k] == ref[k]


def test_physical_fix_needs_the_users_consent(tmp_path):
    d = good(tmp_path)
    d["Blocks"]["Plate"]["Horizon"] = 1.2 * H
    p = save(tmp_path, d)
    assert dk.load(intake.repair(p, tmp_path / "a")["deck"])["Blocks"]["Plate"]["Horizon"] == 1.2 * H
    ok = intake.repair(p, tmp_path / "b", accept=("horizon_1",))
    assert abs(dk.load(ok["deck"])["Blocks"]["Plate"]["Horizon"] / H - 3.015) < 1e-9


@REAL
def test_from_broken_yaml_to_result(tmp_path, capsys):
    """Real solver: glued bodies, a whole-number density and a misnamed node set, repaired and run."""
    d = good(tmp_path)
    d["Discretization"].pop("Bond Filters")
    d["Materials"]["Glass"]["Density"] = 2440
    ren(d, "Rim Node Set", "Rim")
    d["Boundary Conditions"]["Hold"]["Node Set"] = "Rim"
    ws = tmp_path / "ws"
    (ws / "mine").mkdir(parents=True)
    p = save(ws / "mine", d)
    for f in tmp_path.glob("*.txt"):
        shutil.copy2(f, ws / "mine")
    rc, out = peri(capsys, ws, "deck", "audit", p)
    assert rc == 0 and not out["data"]["ok"] and out["data"]["counts"]["error"] == 3
    rc, out = peri(capsys, ws, "deck", "repair", p, "d1")
    assert rc == 0 and out["data"]["ok"]
    rc, out = peri(capsys, ws, "deck", "run", "d1", "--np", 1)
    assert rc == 0, json.dumps(out)[:1500]
    assert not out["data"]["problems"] and (ws / out["data"]["picture"]).exists()


def test_volume_change_is_exact_for_uniform_deformation():
    X = np.stack(np.meshgrid(*[H * np.arange(6.)] * 3, indexing="ij"), -1).reshape(-1, 3)
    F = np.array([[2.0, .1, 0], [0, .5, 0], [0, 0, .3]])
    assert np.allclose(intake.volume_change(X, X @ F.T - X, np.ones(len(X), bool), 1.8 * H), .3)


def test_a_law_too_weak_for_the_deformation_is_named_and_can_be_replaced(tmp_path):
    from peripilot import scene
    from test_scene import PULL
    scene.build(scene.check(PULL), tmp_path / "s")
    d = dk.load(tmp_path / "s/input.yaml")
    m = next(iter(d["Materials"].values()))
    m["Material Model"] = "Elastic"
    dk.save(d, tmp_path / "s/input.yaml")
    f = [x for x in intake.audit(tmp_path / "s/input.yaml")["findings"] if x["code"] == "large"]
    assert len(f) == 1 and f[0]["fix"]["kind"] == "physics"
    kept = dk.load(intake.repair(tmp_path / "s/input.yaml", tmp_path / "r1")["deck"])
    assert next(iter(kept["Materials"].values()))["Material Model"] == "Elastic"          # never changed unasked
    r = intake.repair(tmp_path / "s/input.yaml", tmp_path / "r2", (f[0]["fix"]["id"],))
    assert next(iter(dk.load(r["deck"])["Materials"].values()))["Material Model"] == "Elastic Bond Associated Correspondence"
    assert r["audit"]["ok"] and not [x for x in r["audit"]["findings"] if x["code"] == "large"]


def test_mixed_model_families_and_a_missing_hourglass_constant_are_errors(tmp_path):
    from peripilot import scene
    from test_scene import ROD
    scene.build(scene.check(ROD), tmp_path)
    p = tmp_path / "input.yaml"
    d = dk.load(p)
    d["Materials"]["M wall"]["Material Model"] = "Elastic"
    dk.save(d, p)
    assert any("Bond Associated" in x["text"] for x in intake.audit(p)["findings"] if x["level"] == "error")
    d["Materials"]["M rod"]["Material Model"] = "Elastic Plastic Correspondence"
    dk.save(d, p)
    assert any("Hourglass" in x["text"] for x in intake.audit(p)["findings"] if x["level"] == "error")
    assert intake.repair(p, tmp_path / "fixed")["audit"]["ok"]


@pytest.mark.parametrize("value, want", [("0.1*(t/2)*(t/2)", .1), ("value = 3e-2*t", .06), ("x*t", None), ("__import__('os')", None), ("9**9**999", None)])
def test_a_boundary_value_is_read_only_if_it_depends_on_time_alone(value, want):
    assert intake.at_time(value, 2.) == want
