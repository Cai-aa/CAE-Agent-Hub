"""G0 only enters s0 (R-CAL-01): a case with no damage model (T0) needs neither G0 nor s0; a critical_stretch case
(T2/T3) still needs G0. 07 b1 t0-m r3 stopped in draft because G0 was required for a pure elastic two-point case."""
import pytest

import cases
from wscase import compile_check, peri
from peripilot import casespec as cs
from peripilot.errors import PeriError


def _t0_draft_without_g0():
    s = cs.new("t0")
    s = cs.set_field(s, "protected.geometry.type", "two_point", "user")
    s = cs.set_field(s, "protected.geometry.L", 1e-3, "user")
    s = cs.set_field(s, "protected.precrack", None, "user")
    for k in ("rho", "E", "nu"):
        s = cs.set_field(s, f"protected.material.{k}", cases.GLASS[k], "user")
    for k, v in (("constitutive", "lps_elastic"), ("influence", "one"), ("damage", "none"), ("horizon", 3.015e-3)):
        s = cs.set_field(s, f"protected.model.{k}", v, "user")
    s = cs.set_field(s, "protected.qoi", ["displacement_history"], "user")
    s = cs.set_field(s, "protected.acceptance", {"damage_reconstruction": False}, "user")
    s = cs.set_field(s, "env.peridigm_build", cases.EXE_SHA, "profile_default")
    s = cs.set_field(s, "env.mpi_ranks", 1, "user")
    for side, x, u in (("A", "x < 0", -1e-7), ("B", "x > 0", 1e-7)):
        s = cs.set_field(s, "protected.loading[+]", {"name": side, "region": x, "type": "initial_displacement", "dir": "x", "value": u}, "user")
    for k, v in (("h", 1e-3), ("dt_safety", 1.0), ("dt_fixed", 2.49869e-10), ("t_final", 4000 * 2.49869e-10), ("output_every", 1)):
        s = cs.set_field(s, f"numerics.{k}", v, "user")
    return s


def test_elastic_t0_without_g0_freezes_runs_and_is_accepted(tmp_path, capsys):
    ws = tmp_path / "ws"
    (ws / "specs").mkdir(parents=True)
    cs.save(_t0_draft_without_g0(), ws / "specs" / "t0.json")
    rc, g = peri(capsys, ws, "spec", "gaps", "t0")
    assert rc == 0 and g["data"]["ready_to_freeze"], g
    assert "protected.material.G0" not in [i["path"] for i in g["data"]["items"]]
    rc, r = peri(capsys, ws, "spec", "recommend", "t0", "protected.material.G0")
    assert r["data"]["candidates"] == [] and r["data"]["reason"] == cs.G0_NOT_APPLICABLE
    rc, f = peri(capsys, ws, "spec", "freeze", "t0")
    rc, f = peri(capsys, ws, "spec", "freeze", "t0", "--confirm", f["data"]["summary"]["confirm_token"])
    assert rc == 0 and f["data"]["frozen"], f
    g0 = cs.load(ws / "specs" / "t0.json")["protected"]["material"]["G0"]
    assert g0["value"] is None and g0["source"] == "derived" and g0["rule"] == "R-CAL-01"
    snap, rc, chk = compile_check(capsys, ws, "t0")
    assert rc == 0, chk                                         # R-UNIT-01 passes with G0 not applicable
    rc, out = peri(capsys, ws, "run", "submit", snap, "--wait")  # real Peridigm run (two points, about 1 s)
    assert rc == 0, out
    run = out["data"]["run_id"]
    assert out["data"]["state"] == "solver_completed", out
    assert peri(capsys, ws, "result", "extract", run)[0] == 0
    rc, v = peri(capsys, ws, "result", "verify", run)
    assert v["data"]["verdict"] == "accepted", v


def test_critical_stretch_still_requires_g0():
    s = cases.t2().copy()
    s = cs.revise(s)
    s["protected"]["material"]["G0"] = cs.unknown()
    s["protected"]["model"]["s0"] = cs.unknown()
    assert "protected.material.G0" in [g["path"] for g in cs.gaps(cs.derive(s))]
    with pytest.raises(PeriError) as e:
        cs.freeze(s)
    assert e.value.code == "SPEC_UNKNOWN_PROTECTED" and "protected.material.G0" in e.value.data["fields"]
    from peripilot import clarify
    assert clarify.recommend(s, "protected.material.G0", "soda_lime_glass", None)["candidates"]


def test_switching_damage_on_resets_the_not_applicable_g0():
    s = cs.derive(_t0_draft_without_g0())
    assert s["protected"]["material"]["G0"]["source"] == "derived"
    s = cs.set_field(s, "protected.model.damage", "critical_stretch", "user")
    d = cs.derive(s)
    assert d["protected"]["material"]["G0"]["status"] == "unknown"
    assert "protected.material.G0" in [g["path"] for g in cs.gaps(d)]


def test_user_given_g0_is_kept_without_damage():
    s = cs.set_field(_t0_draft_without_g0(), "protected.material.G0", 3.8, "user")
    assert cs.freeze(s)["protected"]["material"]["G0"] == cs.get(s, "protected.material.G0")
