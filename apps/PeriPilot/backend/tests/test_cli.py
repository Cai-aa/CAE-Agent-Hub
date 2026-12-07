import json

import cases
from peripilot import casespec as cs, cli


def run(capsys, *argv):
    rc = cli.main(list(map(str, argv)))
    return rc, json.loads(capsys.readouterr().out)


def test_freeze_with_unknown_protected_gives_closed_code(tmp_path, capsys):
    p = tmp_path / "s.json"
    assert run(capsys, "spec", "new", p, "--id", "x")[0] == 0
    rc, out = run(capsys, "spec", "set", p, "protected.material.E", "72e9", "--source", "user")
    assert rc == 0 and out["data"]["leaf"]["value"] == 72e9
    rc, out = run(capsys, "spec", "freeze", p)
    assert rc == 2 and out["code"] == "SPEC_UNKNOWN_PROTECTED"


def test_set_without_valid_source_is_rejected(tmp_path, capsys):
    p = tmp_path / "s.json"
    run(capsys, "spec", "new", p, "--id", "x")
    rc, out = run(capsys, "spec", "set", p, "protected.material.E", "72e9", "--source", "agent")
    assert rc == 2 and out["code"] == "SPEC_SCHEMA"


def test_check_codes(tmp_path, capsys):
    p = tmp_path / "s.json"
    cs.save(cases.t2(**{"protected.model.influence": "gaussian"}), p)
    rc, out = run(capsys, "case", "check", p)
    assert rc == 2 and out["code"] == "PROFILE_UNSUPPORTED"
    cs.save(cases.t2(**{"protected.constraints[0]": {"name": "bottom", "region": "y <= 0.047", "type": "fixed", "dir": "y"}}), p)
    rc, out = run(capsys, "case", "compile", p, "--root", tmp_path / "snaps")
    rc, out = run(capsys, "case", "check", p, out["data"]["snapshot"], )
    assert rc == 2 and out["code"] == "CHECK_FAILED:R-BC-02"
