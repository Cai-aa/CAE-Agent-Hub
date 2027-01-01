"""The main line finds the faults that the CaseSpec route is tested with, before the run and in the result."""
import copy
import json
import sys

import numpy as np
import pytest

from peripilot import deck as dk, intake, selfcheck
from tamper import copy_exodus
from test_intake import H, REAL, good, save


def cracked(tmp_path, length=6.1, plane=5.5, rim=4):
    """A plate of 12 x 12 x 3 points, held and pulled in y, with a crack from the left edge."""
    X = np.stack(np.meshgrid(*[H * np.arange(k) for k in (12, 12, 3)], indexing="ij"), -1).reshape(-1, 3)
    (tmp_path / "p.txt").write_text("".join(f"{x!r} {y!r} {z!r} 1 {H ** 3!r}\n" for x, y, z in X.tolist()))
    np.savetxt(tmp_path / "low.txt", np.nonzero(X[:, 1] < (rim - .5) * H)[0] + 1, fmt="%d")
    np.savetxt(tmp_path / "top.txt", np.nonzero(X[:, 1] > (11.5 - rim) * H)[0] + 1, fmt="%d")
    from peripilot.profile import critical_stretch_params
    f = {"Type": "Rectangular_Plane", "Normal_X": 0., "Normal_Y": 1., "Normal_Z": 0., "Lower_Left_Corner_X": -1.5 * H, "Lower_Left_Corner_Y": plane * H,
         "Lower_Left_Corner_Z": -1.5 * H, "Bottom_Unit_Vector_X": 1., "Bottom_Unit_Vector_Y": 0., "Bottom_Unit_Vector_Z": 0., "Bottom_Length": (length + 1) * H, "Side_Length": 5 * H}
    pull = lambda s, v: {"Type": "Prescribed Displacement", "Node Set": s, "Coordinate": "y", "Value": v}
    return {"Discretization": {"Type": "Text File", "Input Mesh File": "p.txt", "Bond Filters": {"Crack": f}},
            "Materials": {"Glass": {"Material Model": "Elastic", "Density": 2440., "Bulk Modulus": 42.9e9, "Shear Modulus": 29.5e9}},
            "Damage Models": {"Break": {"Damage Model": "Critical Stretch", **critical_stretch_params(6e-4)}},
            "Blocks": {"Plate": {"Block Names": "block_1", "Material": "Glass", "Damage Model": "Break", "Horizon": 3.015 * H}},
            "Boundary Conditions": {"Low Node Set": "low.txt", "Top Node Set": "top.txt", "Hold": pull("Low Node Set", "0.0"), "Pull": pull("Top Node Set", "4.0*t")},
            "Solver": {"Initial Time": 0.0, "Final Time": 1e-5, "Verlet": {"Fixed dt": 1e-7}},
            "Output": {"Output File Type": "ExodusII", "Output Filename": "o", "Output Frequency": 5,
                       "Output Variables": {"Displacement": True, "Velocity": True, "Damage": True, "Number_Of_Neighbors": True}}}


def codes(rep, level):
    return {f["code"] for f in rep["findings"] if f["level"] == level}


def test_a_sound_crack_passes(tmp_path):
    rep = intake.audit(save(tmp_path, cracked(tmp_path)))
    assert rep["ok"] and not codes(rep, "warning") & {"crack", "layer", "horizon"}, rep["findings"]


@pytest.mark.parametrize("kw, text", [({"plane": 5.0}, "穿过"), ({"length": 6.0}, "中线"), ({"plane": 30.0}, "没有切断")])
def test_a_crack_that_depends_on_round_off_is_an_error_and_its_fix_needs_consent(tmp_path, kw, text):
    p = save(tmp_path, cracked(tmp_path, **kw))
    rep = intake.audit(p)
    hit = [f for f in rep["findings"] if f["code"] == "crack" and f["level"] == "error"]
    assert not rep["ok"] and len(hit) == 1 and text in hit[0]["text"]
    if "fix" in hit[0]:
        assert not intake.repair(p, tmp_path / "a")["audit"]["ok"]
        assert intake.repair(p, tmp_path / "b", accept=(hit[0]["fix"]["id"],))["audit"]["ok"]


def test_a_thin_layer_and_a_neighbour_on_the_horizon_are_named(tmp_path):
    assert "layer" in codes(intake.audit(save(tmp_path, cracked(tmp_path, rim=2))), "warning")
    d = cracked(tmp_path)
    d["Blocks"]["Plate"]["Horizon"] = float(np.sqrt(10)) * H            # not a whole number of spacings
    assert "horizon" in codes(intake.audit(save(tmp_path, d)), "warning")


# ---------------------------------------------------------------- finished runs

@pytest.fixture(scope="module")
def ran(tmp_path_factory):
    d = tmp_path_factory.mktemp("sc")
    out = {}
    for n, deck in (("plate", cracked), ("hit", good)):
        (d / n).mkdir()
        x = deck(d / n)
        x["Output"]["Output Variables"]["Number_Of_Neighbors"] = True
        rec = intake.solve(save(d / n, x), d / n / "run")
        assert rec["state"] == "solver_completed", rec["error"]
        out[n] = d / n / "run"
    return out


def status(run):
    return {c["id"]: c["status"] for c in intake.examine(run)["checks"]}


@REAL
def test_sound_runs_pass_every_check(ran):
    assert set(status(ran["plate"]).values()) == {"PASS", "N/A"} and status(ran["plate"])["R-PHY-04"] == "N/A"
    assert set(status(ran["hit"]).values()) == {"PASS"}


def _edit(var, pick, fn):
    return lambda kind, name, k, a: fn(a.copy()) if name == var and pick(k) else a


def put(ix, v):
    def f(a):
        a[ix] = v
        return a
    return f


LAST, FIRST, ANY = lambda k: k == 20, lambda k: k == 0, lambda k: True
FAULTS = {"stops early": ("R-RUN-01", dict(keep_steps=12)),
          "damage above one": ("R-PHY-01", dict(edit=_edit("Damage", LAST, put(5, 1.5)))),
          "damage at the start": ("R-PHY-02", dict(edit=_edit("Damage", FIRST, put(5, .2)))),
          "a held point moved": ("R-PHY-03", dict(edit=_edit("DisplacementY", lambda k: k == 10, put(0, 1e-7)))),
          "another neighbour count": ("R-DMG-02", dict(edit=_edit("Number_Of_Neighbors", ANY, put(7, 3.0)))),
          "stretched bonds not broken": ("R-DMG-01", dict(edit=_edit("Damage", ANY, put(slice(None), 0.0))))}


@REAL
@pytest.mark.parametrize("name", FAULTS)
def test_a_falsified_result_is_caught(ran, tmp_path, name):
    rule, how = FAULTS[name]
    run = tmp_path / "run"
    run.mkdir()
    for f in ran["plate"].iterdir():
        if f.is_file() and f.name != "out.e":
            (run / f.name).write_bytes(f.read_bytes())
    copy_exodus(ran["plate"] / "out.e", run / "out.e", **how)
    f = intake.examine(run)
    assert {c["id"]: c["status"] for c in f["checks"]}[rule] == "FAIL" and f["problems"] and "先不要用" in f["text"]


@REAL
def test_bodies_that_passed_through_each_other(ran, tmp_path):
    a = intake.Audit(ran["hit"] / "input.yaml").run()
    U = np.zeros((2, len(a.X), 3))
    U[1, a.blk == 2, 2] = -2 * H
    r = selfcheck.approach(a.X, U, a.blk, a.h, set())
    assert r["status"] == "FAIL"


@REAL
def test_damage_belongs_to_the_body_that_breaks_whatever_its_number(ran, tmp_path):
    """Peridigm leaves Damage out of the block that cannot break; here that is block 1."""
    d = good(tmp_path)
    raw = np.loadtxt(tmp_path / "p.txt")
    raw[:, 3] = 3 - raw[:, 3]
    np.savetxt(tmp_path / "p.txt", raw, fmt=["%.17g"] * 3 + ["%d", "%.17g"])
    d["Blocks"]["Plate"]["Block Names"], d["Blocks"]["Ball"]["Block Names"] = "block_2", "block_1"
    d["Boundary Conditions"]["Throw"]["Value"] = "-200.0"
    d["Output"]["Output Variables"]["Number_Of_Neighbors"] = True
    assert intake.solve(save(tmp_path, d), tmp_path / "run")["state"] == "solver_completed"
    from netCDF4 import Dataset
    from peripilot.exodus import element_by_point
    with Dataset(str(tmp_path / "run/out.e")) as ds:
        D = element_by_point(ds, "Damage", len(raw))
    assert D[-1].max() > 0 and not D[:, raw[:, 3] == 1].any()
    assert status(tmp_path / "run")["R-DMG-01"] == "PASS"


def test_a_refined_grid_suits_the_users_crack(tmp_path):
    """The crack stays; the points are chosen so that its plane runs between two rows and its end is off a tie."""
    from peripilot import contract as C, decks, probe
    save(tmp_path, cracked(tmp_path))
    c = decks.ask(tmp_path, question="breaks", quote="会不会断")
    C.save(C.freeze(c, "可以"), tmp_path)
    k = probe.derive(tmp_path, tmp_path / "f", "spacing")
    rep = intake.audit(tmp_path / "f/input.yaml")
    assert k["numerics"]["h"] < c["numerics"]["h"] and not codes(rep, "error") & {"crack"} and not codes(rep, "warning") & {"horizon"}
    f = lambda p: dk.load(p / "input.yaml")["Discretization"]["Bond Filters"]
    assert f(tmp_path) == f(tmp_path / "f")
