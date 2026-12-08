import json
from pathlib import Path

import pytest

import cases
from peripilot import checker, compiler, executor
from peripilot.errors import PeriError

LOGS = Path(__file__).with_name("data") / "logs"


@pytest.mark.parametrize("name,cls,rc", [("e1_missing_exe.log", "E1", 127), ("e1_mpi_slots.log", "E1", 1), ("e1_decomp_ranks.log", "E1", 134),
                                         ("e2_bad_param.log", "E2", 10), ("e2_bad_model.log", "E2", 10),
                                         ("e2_yaml_syntax.log", "E2", 10)])
def test_classify_real_logs(name, cls, rc):
    if not (LOGS / name).is_file():
        pytest.skip(f"real-log fixture tests/data/logs/{name} not in this checkout")
    assert executor.classify((LOGS / name).read_text(), rc)["class"] == cls


def test_classify_timeout_and_success():
    assert executor.classify("", None, timed_out=True)["class"] == "E4"
    assert executor.classify("Total number of time steps 10\n", 0) is None


@pytest.fixture(scope="module")
def t0_snap(tmp_path_factory):
    root = tmp_path_factory.mktemp("ex")
    s = cases.t0()
    d = compiler.compile_case(s, root / "snaps")
    return root, d, checker.check(s, d)


def test_submit_refuses_failed_checks(t0_snap):
    root, d, checks = t0_snap
    bad = dict(checks, all_required_pass=False, failed=["R-BC-02"])
    with pytest.raises(PeriError) as e:
        executor.submit(d, bad, root / "runs")
    assert e.value.code == "CHECK_FAILED:R-BC-02"


def test_submit_refuses_report_of_other_snapshot(t0_snap):
    root, d, checks = t0_snap
    with pytest.raises(PeriError) as e:
        executor.submit(d, dict(checks, snapshot_hash="0" * 64), root / "runs")
    assert e.value.code == "SNAPSHOT_MISMATCH"


def test_run_state_machine_and_idempotent_resubmit(t0_snap):
    root, d, checks = t0_snap
    rec = executor.submit(d, checks, root / "runs", np=1, wait=True)
    assert rec["state"] == "solver_completed" and rec["returncode"] == 0
    assert [h[0] for h in rec["history"]] == ["submitted", "running", "solver_completed"]
    assert rec["solver"]["n_steps"] == 4000 and "out.e" in rec["outputs"]
    again = executor.submit(d, checks, root / "runs", np=1, wait=True)
    assert again["run_id"] == rec["run_id"] and again["history"] == rec["history"]
    other = executor.submit(d, checks, root / "runs", np=2, wait=True)
    assert other["run_id"] != rec["run_id"]


def test_timeout_is_e4(tmp_path):
    s = cases.t2()
    d = compiler.compile_case(s, tmp_path / "snaps")
    rec = executor.submit(d, checker.check(s, d), tmp_path / "runs", np=1, wait=True, timeout_s=0.3)
    assert rec["state"] == "failed" and rec["error"]["class"] == "E4"


def test_failed_merge_keeps_partitions_and_fails_run(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from peripilot import merge_exodus

    (tmp_path / "input.yaml").write_text("Peridigm: {}\n")
    executor._write(tmp_path, {"np": 2, "exe": "/test/solver", "timeout_s": 10,
                               "state": "running", "history": []})
    def solver(*args):
        for rank in range(2):
            (tmp_path / f"out.e.2.{rank}").write_bytes(b"partition evidence")
        return 0
    def broken_merge(*args):
        raise ValueError("conflicting shared values")
    monkeypatch.setattr(executor, "_tool", solver)
    monkeypatch.setattr(executor.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))
    monkeypatch.setattr(merge_exodus, "merge", broken_merge)
    executor._worker(tmp_path)
    rec = executor.read(tmp_path)
    assert rec["state"] == "failed" and rec["returncode"] == 1 and rec["outputs"] == {}
    assert len(list(tmp_path.glob("out.e.2.*"))) == 2
    assert "conflicting shared values" in (tmp_path / "run.log").read_text()
