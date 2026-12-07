import json

import pytest

import cases
import postrun_injections
from peripilot import checker, compiler, executor, verifier


@pytest.fixture(scope="module")
def t2_run(tmp_path_factory):
    root = tmp_path_factory.mktemp("t2")
    s = cases.t2()
    d = compiler.compile_case(s, root / "snaps")
    rec = executor.submit(d, checker.check(s, d), root / "runs", np=4, wait=True)
    run = root / "runs" / rec["run_id"]
    verifier.extract(run)
    return run, verifier.verify(run)


def test_t2_is_accepted_with_exact_damage_reconstruction(t2_run):
    run, rep = t2_run
    assert rep["verdict"] == "accepted", rep["failed"] + rep["unknown"]
    dmg = next(r for r in rep["results"] if r["id"] == "R-DMG-01")
    assert dmg["detail"]["min_agreement_over_steps"] == 1.0
    assert executor.read(run)["state"] == "verified"


@pytest.mark.parametrize("sid,rule,desc,build", postrun_injections.POST_RUN, ids=[x[0] for x in postrun_injections.POST_RUN])
def test_postrun_injection_is_caught(t2_run, sid, rule, desc, build, tmp_path):
    run, _ = t2_run
    bad = build(run, tmp_path / "out.e")
    rep = verifier.verify(run, output_override=bad)
    got = {r["id"]: r["status"] for r in rep["results"]}
    assert got.get(rule) == "FAIL", (sid, got)
    assert rep["verdict"] == "rejected"


def test_unknown_is_never_accepted(t2_run):
    run, _ = t2_run
    p = run / "run.json"
    orig = p.read_text()
    rec = json.loads(orig)
    rec["solver"] = {}                  # log could not be parsed: R-RUN-01 cannot decide
    p.write_text(json.dumps(rec))
    try:
        rep = verifier.verify(run, output_override=run / "out.e")
        assert rep["verdict"] == "unresolved" and rep["unknown"] == ["R-RUN-01"] and not rep["failed"]
    finally:
        p.write_text(orig)
