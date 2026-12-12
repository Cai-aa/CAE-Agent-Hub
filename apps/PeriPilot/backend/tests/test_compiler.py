import json

import numpy as np
import pytest

import cases
from peripilot import compiler, geometry
from peripilot.errors import PeriError


def test_region_evaluator_is_restricted():
    X = np.array([[0.0, 0.0, 0.0], [1.0, 2.0, 0.0]])
    assert geometry.eval_region("y >= 1 and abs(x - 1) < 0.5", X).tolist() == [False, True]
    for bad in ("__import__('os')", "x.real > 0", "[1][0]", "y == 2"):
        with pytest.raises(PeriError):
            geometry.eval_region(bad, X)


def test_compile_is_idempotent_and_hash_named(tmp_path):
    a = compiler.compile_case(cases.t2(), tmp_path)
    b = compiler.compile_case(cases.t2(), tmp_path)
    assert a == b
    m = json.loads((a / "manifest.json").read_text())
    assert a.name == m["input_hash"][:16]


def test_readback_matches_spec(tmp_path):
    d = compiler.compile_case(cases.t2(), tmp_path)
    m = compiler.readback(d)
    assert m["n_points"] == 50 * 50 * 3
    assert m["regions"]["top"]["count"] == 600 and m["regions"]["top"]["thickness"] == pytest.approx(4e-3)
    assert [l["function"] for l in m["loads"]] == ["0.1*t", "0.0"]
    assert m["precrack"]["Lower_Left_Corner_Y"] == 0.025


def test_regions_follow_geometry_under_refinement(tmp_path):
    coarse = compiler.readback(compiler.compile_case(cases.t2(), tmp_path))
    fine = compiler.readback(compiler.compile_case(cases.t2(**{"numerics.h": 5e-4, "protected.model.horizon": 1.5075e-3}), tmp_path))
    for name in ("top", "bottom"):
        assert fine["regions"][name]["bbox"][0][1] >= (0.046 if name == "top" else 0.0)
        assert fine["regions"][name]["count"] == 4 * coarse["regions"][name]["count"] * 2


def test_unfrozen_spec_is_refused(tmp_path):
    s = cases.t2()
    s["status"] = "draft"
    with pytest.raises(PeriError) as e:
        compiler.compile_case(s, tmp_path)
    assert e.value.code == "SPEC_NOT_FROZEN"
