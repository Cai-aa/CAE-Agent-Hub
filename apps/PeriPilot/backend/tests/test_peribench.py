"""PeriBench scoring: references, buckets and spec matching offline; one real oracle case when Peridigm is present."""
import copy
import math
import sys
from pathlib import Path

import numpy as np
import pytest

from peripilot import config

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bench"))
import peribench as pb  # noqa: E402

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")


def test_bucket():
    assert pb.bucket(0.05, 0.1) == 1.0 and pb.bucket(0.25, 0.1) == 0.5 and pb.bucket(0.31, 0.1) == 0.0
    assert pb.bucket(None, 0.1) == 0.0 and pb.bucket(float("nan"), 0.1) == 0.0
    assert pb.bucket(0.0, 0.0) == 1.0 and pb.bucket(0.2, None) is None


def test_references():
    # nu = 0.25: c_R / c_s = 0.9194 exactly; Viktorov's approximation is within 0.2 %
    E, nu, rho = 200e9, 0.25, 7800.0
    cs_ = math.sqrt(E / (2 * (1 + nu)) / rho)
    assert pb.rayleigh_speed(E, nu, rho) / cs_ == pytest.approx(0.9194, rel=2e-3)
    assert pb.sent_geometry_factor(0.0) == pytest.approx(1.12)
    assert pb.sent_geometry_factor(0.5) == pytest.approx(2.83, rel=0.01)       # handbook value at a/W = 0.5


def test_growth_on_a_synthetic_tip_history():
    h, tip0 = 1e-3, 0.01
    t = np.linspace(0, 20e-6, 201)
    tips = np.where(t < 5e-6, tip0, tip0 + 2000.0 * (t - 5e-6))
    tips = np.floor(tips / h) * h + h / 2                 # lattice steps, as the damage field gives them
    tips[t < 5e-6] = tip0
    t0, v, peak = pb._growth(t, tips, tip0, h, 0.045)
    assert t0 == pytest.approx(5e-6 + 2e-3 / 2000, abs=2e-7)        # 2 h of advance at 2000 m/s
    assert v == pytest.approx(2000, rel=0.03) and peak == pytest.approx(2000, rel=0.06)


def test_score_spec_counts_protected_differences():
    gold = pb.gold_sent_glass()
    assert pb.score_spec(gold, gold)["M_spec"] == 1.0
    agent = copy.deepcopy(gold)
    agent["protected"]["material"]["E"]["value"] = 70e9                                  # wrong modulus
    agent["protected"]["loading"][0]["value"]["value"] = 1.0                             # 10x the pull speed
    agent["protected"]["loading"][0]["value"]["name"] = "upper"                          # a rename is not an error
    agent["protected"]["model"]["s0"]["value"] = 1.0                                     # derived: not scored
    r = pb.score_spec(agent, gold)
    assert r["M_spec"] == pytest.approx((r["n"] - 2) / r["n"])
    assert any("material.E" in m for m in r["mismatches"]) and any("loading" in m for m in r["mismatches"])
    agent["protected"]["constraints"].append(dict(agent["protected"]["constraints"][0]))   # an extra constraint
    assert len(pb.score_spec(agent, gold)["mismatches"]) == 3


def test_every_case_has_gold_specs_and_prompts():
    ids = [c["id"] for c in pb.CASES]
    assert len(ids) == len(set(ids)) == 10
    seen = set()
    for c in pb.CASES:
        for sid, s in pb.golds(c).items():
            assert s["status"] == "frozen" and s["spec_id"] == sid and sid not in seen
            seen.add(sid)
        assert c["prompt_en"] and c["prompt_zh"]


def test_astm_bend_factor():
    assert pb.astm_tpb_f(0.5) == pytest.approx(2.66, rel=0.01)      # ASTM E399 table, S/W = 4


@REAL
def test_oracle_oscillator_case(tmp_path):
    case = next(c for c in pb.CASES if c["id"] == "PB-01")
    r = pb.run_case(case, tmp_path)
    assert r["M_exec"] == 1 and r["M_fid"] == 1.0, r
