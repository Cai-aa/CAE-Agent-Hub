"""R-PC-03 tolerance edges, traction ramp compilation, crack_path side exclusion."""
import numpy as np
import yaml

import cases
from peripilot import checker, compiler, profile, qoi


def _status(spec, tmp, rule):
    snap = compiler.compile_case(spec, tmp / "snaps")
    return {x["id"]: x for x in checker.check(spec, snap)["results"]}[rule]


def test_pc03_flags_midline_and_respects_tolerance(tmp_path):
    h = 1e-3
    on = cases.t2(**{"protected.precrack": {"x0": 0.0, "y0": 0.025, "length": 0.010, "normal": "y"}})
    assert _status(on, tmp_path / "a", "R-PC-03")["status"] == "FAIL"
    just_out = 0.010 + 1.5 * profile.PC_END_TIE_TOL * h
    off = cases.t2(**{"protected.precrack": {"x0": 0.0, "y0": 0.025, "length": just_out, "normal": "y"}})
    assert _status(off, tmp_path / "b", "R-PC-03")["status"] == "PASS"
    just_in = 0.010 + 0.5 * profile.PC_END_TIE_TOL * h
    near = cases.t2(**{"protected.precrack": {"x0": 0.0, "y0": 0.025, "length": just_in, "normal": "y"}})
    assert _status(near, tmp_path / "c", "R-PC-03")["status"] == "FAIL"


def test_pc03_ignores_edge_ends(tmp_path):
    r = _status(cases.t2(), tmp_path, "R-PC-03")          # x0 = 0 is the body edge (filter extended past it)
    assert r["status"] == "PASS" and len(r["detail"]["interior_ends"]) == 1


def test_traction_ramp_compiles_to_piecewise_body_force(tmp_path):
    s = cases.t2(**{"protected.loading[0]": {"name": "top", "region": "y >= 0.0460", "type": "traction", "dir": "y",
                                            "value": 1e6, "ramp": 1e-5}})
    snap = compiler.compile_case(s, tmp_path / "snaps")
    bc = yaml.safe_load((snap / "input.yaml").read_text())["Peridigm"]["Boundary Conditions"]["top"]
    q = 1e6 / 0.004
    assert bc["Type"] == "Body Force" and bc["Value"] == f"{q!r}*(t*(t<1e-05)/1e-05+1-(t<1e-05))" and ">" not in bc["Value"] and "{" not in bc["Value"]
    ramp = lambda t: q * (t * (t < 1e-5) / 1e-5 + 1 - (t < 1e-5))                # the same expression, evaluated here
    assert ramp(0.0) == 0.0 and abs(ramp(5e-6) - q / 2) < 1e-6 * q and ramp(1e-5) == q and ramp(3e-5) == q


def test_crack_path_ignores_side_face_spots():
    h, delta = 0.5e-3, 1.5075e-3
    xs = (np.arange(100) + 0.5) * h
    X = np.array([(x, y, 0.75e-3) for x in xs for y in (np.arange(108) + 0.5) * h])
    d = np.zeros(len(X))
    d[np.abs(X[:, 1] - 0.027) < h] = 1.0                                   # straight crack
    d[(X[:, 0] > 0.0495 - 2 * h) & (np.abs(np.abs(X[:, 1] - 0.027) - 0.005) < h)] = 1.0   # spots at the right side face
    pc = {"x0": 0.01995, "y0": 0.027, "length": 0.0101}
    r = qoi.crack_path(X, d, pc, delta, h, 0.35)
    assert r["branch_x"] is None and r["n_excluded_side"] > 0
