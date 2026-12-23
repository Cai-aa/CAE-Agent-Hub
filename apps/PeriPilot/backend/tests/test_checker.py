import pytest

import injections
from peripilot import checker


@pytest.mark.parametrize("sid,rule,desc,build", injections.PRE_RUN, ids=[x[0] for x in injections.PRE_RUN])
def test_injected_error_is_caught(sid, rule, desc, build, tmp_path):
    spec, snap = build(tmp_path)
    r = checker.check(spec, snap)
    got = {x["id"]: x["status"] for x in r["results"]}
    assert got[rule] == "FAIL", (sid, got)
    assert not r["all_required_pass"]


@pytest.mark.parametrize("sid,desc,build", injections.HARMLESS, ids=[x[0] for x in injections.HARMLESS])
def test_harmless_change_passes(sid, desc, build, tmp_path):
    spec, snap = build(tmp_path)
    r = checker.check(spec, snap)
    assert r["all_required_pass"], [(x["id"], x["status"], x["detail"]) for x in r["results"] if x["status"] not in ("PASS", "N/A")]


def test_every_rule_has_an_injection():
    assert {r.id for r in checker.RULES} == {x[1] for x in injections.PRE_RUN}


def test_no_snapshot_means_unknown_not_pass():
    import cases
    r = checker.check(cases.t2(), None)
    assert "R-PC-01" in r["unknown"] and not r["all_required_pass"]


@pytest.mark.parametrize("limit, h, status", [(None, 0.5e-3, "FAIL"), ("7", 0.5e-3, "PASS"), ("7", 0.25e-3, "FAIL"), ("7", 1e-3, "PASS")])
def test_fixed_horizon_study_extends_m(limit, h, status, monkeypatch):
    import cases
    monkeypatch.delenv("PERIPILOT_VERIFICATION_M_MAX", raising=False)
    if limit:
        monkeypatch.setenv("PERIPILOT_VERIFICATION_M_MAX", limit)
    out = checker.r_m(checker.Ctx(cases.t2(**{"numerics.h": h}), None))
    assert out[0] == status
    assert ("extended" in out[1]["range_status"]) == bool(limit)
