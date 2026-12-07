"""Workspace fixtures for P2 tests: put a frozen spec into a workspace and drive the CLI in agent mode."""
import json

from peripilot import casespec as cs, cli


def peri(capsys, ws, *argv):
    rc = cli.main(["--ws", str(ws), *map(str, argv)])
    return rc, json.loads(capsys.readouterr().out)


def put(ws, spec):
    (ws / "specs").mkdir(parents=True, exist_ok=True)
    cs.save(spec, ws / "specs" / f"{spec['spec_id']}.json")
    cs.save(spec, ws / "specs" / f"{spec['spec_id']}@r{spec['revision']}.json")


def compile_check(capsys, ws, spec_id):
    rc, out = peri(capsys, ws, "case", "compile", spec_id)
    assert rc == 0, out
    snap = out["data"]["snapshot"]
    rc, chk = peri(capsys, ws, "case", "check", spec_id, snap)
    return snap, rc, chk
