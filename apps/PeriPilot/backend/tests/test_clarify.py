import json

import pytest

import cases
from wscase import peri, put
from peripilot import casespec as cs, clarify


def draft_t2(**drop):
    """T2 values as a draft, with some leaves reset to unknown."""
    s = cases.t2()
    s = dict(s, status="draft", frozen_hash=None)
    for path in drop:
        leaf = cs.get(s, path)
        leaf.clear()
        leaf.update(cs.unknown())
    return s


def test_gaps_rank_physics_before_model_before_numerics():
    s = draft_t2(**dict.fromkeys(["numerics.h", "protected.model.horizon", "protected.material.G0"]))
    s["protected"]["loading"] = []
    g = clarify.gaps(s)
    paths = [i["path"] for i in g["items"]]
    assert paths.index("protected.loading") < paths.index("protected.model.horizon") < paths.index("numerics.h")
    assert paths.index("protected.material.G0") < paths.index("protected.model.horizon")
    assert g["ask_next"] == ["protected.material.G0", "protected.loading", "protected.model.horizon"]
    assert "numerics.h" in g["auto"] and not g["ready_to_freeze"]
    assert "protected.model.s0" not in paths          # derived by R-CAL-01, never asked


def test_gaps_out_of_profile_and_conflicts_before_missing():
    s = draft_t2(**{"numerics.h": None})
    s = cs.set_field(s, "protected.model.influence", "gaussian", "user")
    s = cs.set_field(s, "protected.precrack", {"x0": 0.0, "y0": 0.025, "length": 0.08, "normal": "y"}, "user")
    g = clarify.gaps(s)
    kinds = [i["kind"] for i in g["items"]]
    assert kinds[0] == "out_of_profile" and g["items"][0]["path"] == "protected.model.influence"
    assert any(i["kind"] == "conflict" and i["path"] == "protected.precrack" for i in g["items"])
    assert g["ask_next"][0] == "protected.model.influence"


def test_gaps_empty_region_before_compilation():
    s = draft_t2()
    s = cs.set_field(s, "protected.loading[0]", {"name": "top", "region": "y >= 0.06", "type": "velocity", "dir": "y", "value": 0.1}, "user")
    g = clarify.gaps(s)
    assert any(i["rule"] == "R-BC-01" and i["path"] == "protected.loading[0]" for i in g["items"] if i["kind"] == "conflict")


def test_recommendations_reproduce_reviewed_t2_choices(tmp_path):
    s = draft_t2(**dict.fromkeys(["protected.model.horizon", "numerics.h"]))
    led = tmp_path / "recs.json"
    hz = clarify.recommend(s, "protected.model.horizon", None, led)["candidates"][0]
    assert hz["value"] == pytest.approx(3.015e-3) and hz["h"] == pytest.approx(1e-3) and hz["needs_user_confirmation"]
    s = cs.set_field(s, "protected.model.horizon", hz["value"], "user")
    h = clarify.recommend(s, "numerics.h", None, led)["candidates"][0]
    assert h["value"] == pytest.approx(1e-3) and h["set_source"] == "derived" and not h["needs_user_confirmation"]
    glass = clarify.recommend(s, "protected.material.G0", "玻璃", led)["candidates"]
    assert [c["value"] for c in glass] == [3.8] and glass[0]["set_source"] == "recommended_confirmed"
    assert clarify.recommend(s, "protected.loading", None, led)["candidates"] == []
    assert len(json.loads(led.read_text())) == 3


def test_two_point_dt_recommendation_is_below_the_independent_limit(tmp_path):
    s = dict(cases.t0(), status="draft", frozen_hash=None)
    c = clarify.recommend(s, "numerics.dt_fixed", None, tmp_path / "r.json")["candidates"][0]
    assert c["value"] < c["dt_crit"] and c["value"] == pytest.approx(2.49869e-10, rel=1e-4)


def test_provenance_gates_in_workspace(tmp_path, capsys):
    ws = tmp_path / "ws"
    assert peri(capsys, ws, "spec", "new", "x")[0] == 0
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.E", "72e9", "--source", "user")
    assert rc == 2 and out["code"] == "SPEC_PROVENANCE"
    assert peri(capsys, ws, "spec", "set", "x", "protected.material.E", "72e9", "--source", "user", "--quote", "E = 72 GPa")[0] == 0
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.G0", "3.8", "--source", "recommended_confirmed", "--quote", "ok")
    assert out["code"] == "SPEC_PROVENANCE"
    rc, out = peri(capsys, ws, "spec", "recommend", "x", "protected.material.G0", "--hint", "glass")
    rid = out["data"]["candidates"][0]["rec_id"]
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.G0", "5.0", "--source", "recommended_confirmed", "--rec", rid, "--quote", "ok")
    assert out["code"] == "SPEC_PROVENANCE"                       # value differs from the recommendation
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.G0", "--source", "profile_default", "--rec", rid)
    assert out["code"] == "SPEC_PROVENANCE"                       # protected recommendation needs the user
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.G0", "--source", "recommended_confirmed", "--rec", rid, "--quote", "用推荐值")
    assert rc == 0 and out["data"]["leaf"]["value"] == 3.8 and out["data"]["leaf"]["quote"] == "用推荐值"
    rc, out = peri(capsys, ws, "spec", "set", "x", "protected.material.rho", "--source", "recommended_confirmed", "--rec", "rec-nothere", "--quote", "ok")
    assert out["code"] == "REC_NOT_FOUND"
    rc, out = peri(capsys, ws, "spec", "show", "../../etc/passwd")
    assert out["code"] == "USAGE"


def test_freeze_is_two_step_and_token_bound(tmp_path, capsys):
    ws = tmp_path / "ws"
    s = dict(cases.t2(), status="draft", frozen_hash=None)
    put(ws, s)
    rc, out = peri(capsys, ws, "spec", "freeze", "t2")
    assert rc == 0 and out["data"]["frozen"] is False
    tok = out["data"]["summary"]["confirm_token"]
    assert cs.load(ws / "specs" / "t2.json")["status"] == "draft"
    peri(capsys, ws, "spec", "set", "t2", "protected.material.E", "70e9", "--source", "user", "--quote", "改成 70 GPa")
    rc, out = peri(capsys, ws, "spec", "freeze", "t2", "--confirm", tok)
    assert out["code"] == "SPEC_CONFIRM_MISMATCH"
    tok = peri(capsys, ws, "spec", "freeze", "t2")[1]["data"]["summary"]["confirm_token"]
    rc, out = peri(capsys, ws, "spec", "freeze", "t2", "--confirm", tok)
    assert rc == 0 and out["data"]["frozen"] and (ws / "specs" / "t2@r1.json").exists()


def test_precrack_end_on_lattice_tie_is_a_conflict_with_a_confirmable_shift():
    s = draft_t2()
    s = cs.set_field(s, "protected.precrack", {"x0": 0.0, "y0": 0.025, "length": 0.01, "normal": "y"}, "user")
    g = clarify.gaps(s)
    tie = [i for i in g["items"] if i.get("rule") == "R-PC-03"]
    assert tie and tie[0]["path"] == "protected.precrack" and not g["ready_to_freeze"]
    rec = clarify.recommend(s, "protected.precrack", None, None)["candidates"][0]
    h = cs.value(s, "numerics.h")
    assert rec["needs_user_confirmation"] and rec["value"]["x0"] == 0.0
    assert rec["value"]["length"] == pytest.approx(0.01 + clarify.PC_END_SHIFT * h)
    s2 = cs.set_field(s, "protected.precrack", rec["value"], "user")
    assert not [i for i in clarify.gaps(s2)["items"] if i.get("rule") == "R-PC-03"]
