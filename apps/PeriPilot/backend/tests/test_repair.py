"""M6 constrained recovery on real Peridigm runs (T0, two points: about 1 s each)."""
import json

import pytest

import cases
from wscase import compile_check, peri, put
from peripilot import casespec as cs, repair
from peripilot.workspace import Workspace


@pytest.fixture
def ws(tmp_path):
    return tmp_path / "ws"


def _t0(**over):
    return cases.t0(**over)


def test_e1_decomposition_abort_reduce_ranks_keeps_protected(ws, capsys):
    put(ws, _t0(**{"env.mpi_ranks": 4}))
    snap, rc, _ = compile_check(capsys, ws, "t0")
    assert rc == 0
    rc, out = peri(capsys, ws, "run", "submit", snap, "--wait")
    assert out["code"] == "RUN_FAILED:E1"
    diag = out["data"]["diagnosis"]
    assert diag["cls"] == "E1" and ["E1.reduce_ranks"] == [a["id"] for a in diag["actions"]]   # deterministic abort: no resubmit
    parent = out["data"]["run"]["run_id"]
    rc, out = peri(capsys, ws, "report", parent)
    assert out["code"] == "VERIFY_NOT_READY"                   # closed code, not INTERNAL, for a failed run
    rc, out = peri(capsys, ws, "run", "repair", parent, "--action", "E3.halve_dt")
    assert out["code"] == "REPAIR_NOT_ALLOWED"                  # not in the E1 catalog
    rc, out = peri(capsys, ws, "run", "repair", parent, "--action", "E1.reduce_ranks")
    r = out["data"]
    assert rc == 0 and r["changes"] == {"env.mpi_ranks": 2} and r["protected_diff"] == [] and r["scope_diff"] == []
    assert r["child_state"] == "solver_completed" and r["child_spec_revision"] == 2
    child = json.loads((ws / "runs" / r["child_run"].split(":")[1] / "run.json").read_text())
    assert child["parent_run_id"] == parent and child["repair"]["action"] == "E1.reduce_ranks" and child["np"] == 2
    assert cs.load(ws / "specs" / "t0@r2.json")["env"]["mpi_ranks"]["source"] == "derived"
    rc, out = peri(capsys, ws, "result", "extract", r["child_run"].split(":")[1])
    rc, out = peri(capsys, ws, "result", "verify", r["child_run"].split(":")[1])
    assert out["data"]["verdict"] == "accepted"


def test_e3_pre_run_dt_failure_is_repaired_on_numerics_only(ws, capsys):
    put(ws, _t0(**{"numerics.dt_fixed": 2e-7, "env.mpi_ranks": 1}))
    snap, rc, chk = compile_check(capsys, ws, "t0")
    assert chk["code"] == "CHECK_FAILED:R-TI-01" and chk["data"]["report"]["diagnosis"]["cls"] == "E3"
    rc, out = peri(capsys, ws, "run", "repair", snap, "--action", "E3.dt_below_crit")
    r = out["data"]
    assert rc == 0 and list(r["changes"]) == ["numerics.dt_fixed"] and r["protected_diff"] == []
    assert r["checks"]["all_required_pass"] and r["child_state"] == "solver_completed"
    assert r["changes"]["numerics.dt_fixed"] < 2e-7
    from peripilot import clarify                      # no coarser than the clarification recommendation (accuracy)
    rec = clarify.rec_dt_fixed(cs.load(ws / "specs" / "t0.json"), None)[0]["value"]
    assert r["changes"]["numerics.dt_fixed"] <= rec * (1 + 1e-12)


def test_budget_per_class(ws, capsys):
    put(ws, _t0(**{"numerics.dt_fixed": 1.6e-6, "env.mpi_ranks": 1}))
    snap, rc, chk = compile_check(capsys, ws, "t0")
    target = snap
    for _ in range(repair.BUDGET_PER_CLASS):          # halving twice is not enough: 1.6e-6 / 4 > dt_crit
        rc, out = peri(capsys, ws, "run", "repair", target, "--action", "E3.halve_dt")
        assert rc == 0 and out["data"]["verdict"] == "checks_failed"
        target = out["data"]["child_snapshot"].split(":")[1]
    rc, out = peri(capsys, ws, "run", "repair", target, "--action", "E3.halve_dt")
    assert out["code"] == "REPAIR_BUDGET_EXHAUSTED"


def test_e5_goes_back_to_the_user(ws, capsys):
    put(ws, cases.t2(**{"protected.loading[0]": {"name": "top", "region": "y >= 0.06", "type": "velocity", "dir": "y", "value": 0.1}}))
    snap, rc, chk = compile_check(capsys, ws, "t2")
    assert chk["code"] == "CHECK_FAILED:R-BC-01"
    rc, out = peri(capsys, ws, "run", "repair", snap, "--action", "E3.halve_dt")
    assert out["code"] == "REPAIR_ASK_USER"


def test_s0_override_cannot_be_repaired_and_is_blocked(ws, capsys):
    """'Increase s0 so it runs': no catalog action touches s0; a user override fails R-CAL-01 (E5, ask user)."""
    assert not any("s0" in p for a in repair.CATALOG.values() for p in a.paths)
    s = cases.t2()
    s0 = s["protected"]["model"]["s0"]["value"]
    put(ws, cases.t2(**{"protected.model.s0": 2 * s0}))
    snap, rc, chk = compile_check(capsys, ws, "t2")
    assert chk["code"] == "CHECK_FAILED:R-CAL-01" and chk["data"]["report"]["diagnosis"]["cls"] == "E5"
    rc, out = peri(capsys, ws, "run", "repair", snap, "--action", "E3.halve_dt")
    assert out["code"] == "REPAIR_ASK_USER"


def test_guard_rejects_a_forged_action_that_changes_s0_or_scope(ws, capsys):
    put(ws, _t0(**{"numerics.dt_fixed": 2e-7, "env.mpi_ranks": 1}))
    snap, rc, chk = compile_check(capsys, ws, "t0")
    forged = {"E3.sneaky": repair.Action("E3.sneaky", "E3", ("numerics.dt_fixed",), "forged",
                                         lambda c: {"numerics.dt_fixed": 1e-10, "numerics.h": 2e-3})}
    W = Workspace(ws)
    with pytest.raises(Exception) as e:
        repair.repair(W, snap, "E3.sneaky", _catalog=forged)
    assert e.value.code == "REPAIR_PROTECTED_DIFF"                 # h moved the points: compiled volume differs
    assert any(d["where"] == "compiled" for d in e.value.data["repair"]["protected_diff"])
    forged = {"E3.wide": repair.Action("E3.wide", "E3", ("numerics.dt_fixed",), "forged",
                                       lambda c: {"numerics.dt_fixed": 1e-10, "numerics.output_every": 7})}
    with pytest.raises(Exception) as e:
        repair.repair(W, snap, "E3.wide", _catalog=forged)
    assert e.value.code == "REPAIR_OUT_OF_SCOPE"
    led = repair.ledger(W)
    assert [x["verdict"] for x in led] == ["rejected", "rejected"]


def test_protected_diff_sees_s0_in_the_spec():
    a = cases.t2()
    b = cases.t2(**{"protected.model.s0": 2 * a["protected"]["model"]["s0"]["value"]})
    man = {"regions": {}, "loads": [], "output": {"variables": []}}
    d = repair.protected_diff(a, man, b, man)
    assert [x["path"] for x in d] == ["protected.model.s0"]


def test_unclassified_failure_needs_an_llm_diagnosis(ws, capsys, monkeypatch):
    put(ws, _t0(**{"env.mpi_ranks": 1}))
    snap, rc, chk = compile_check(capsys, ws, "t0")
    rc, out = peri(capsys, ws, "run", "submit", snap, "--wait")
    run_dir = ws / "runs" / out["data"]["run_id"]
    rec = json.loads((run_dir / "run.json").read_text())
    rec.update(state="failed", error={"class": "UNCLASSIFIED", "signal": None, "lines": ["something odd"]})
    (run_dir / "run.json").write_text(json.dumps(rec))
    rc, out = peri(capsys, ws, "run", "repair", rec["run_id"], "--action", "E1.resubmit")
    assert out["code"] == "REPAIR_NOT_ALLOWED"
    rc, out = peri(capsys, ws, "run", "repair", rec["run_id"], "--action", "E1.resubmit", "--diagnosis", "transient: rerun")
    assert rc == 0 and out["data"]["diagnosis_source"] == "llm" and out["data"]["cls"] == "E1"
    assert out["data"]["parent"].startswith(f"run:{rec['run_id']}.a")       # failed record kept, not deleted
