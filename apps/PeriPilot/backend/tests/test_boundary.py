"""The file boundary of a deck and of the workspace, and solver builds without a YAML reader."""
import json
import shutil
import time

import numpy as np
import pytest

from peripilot import bridge, config, contract, deck as dk, executor, intake
from peripilot.errors import PeriError
from test_intake import errors, good, save
from wscase import peri


def _escape(tmp_path, how, what):
    """A deck in tmp_path/in whose point file or node set lies in tmp_path/secret.txt."""
    folder = tmp_path / "in"
    folder.mkdir()
    d = good(folder)
    old = "p.txt" if what == "mesh" else "rim.txt"
    secret = tmp_path / "secret.txt"
    shutil.move(folder / old, secret)
    name = {"absolute": str(secret), "parent": "../secret.txt", "inside_then_out": "x/../../secret.txt", "link": "link.txt"}[how]
    if how == "link":
        (folder / "link.txt").symlink_to(secret)
    if how == "inside_then_out":
        (folder / "x").mkdir()
    if what == "mesh":
        d["Discretization"]["Input Mesh File"] = name
    else:
        d["Boundary Conditions"]["Rim Node Set"] = name
    return save(folder, d), secret


@pytest.mark.parametrize("what", ["mesh", "nodeset"])
@pytest.mark.parametrize("how", ["absolute", "parent", "inside_then_out", "link"])
def test_a_deck_cannot_name_files_outside_its_folder(tmp_path, how, what):
    p, secret = _escape(tmp_path, how, what)
    before, there = secret.read_bytes(), sorted(tmp_path.rglob("*"))
    assert "file" in errors(intake.audit(p))
    for act in (lambda: intake.repair(p, tmp_path / "out", ("volume",)), lambda: contract.files_hash(p)):
        with pytest.raises(PeriError, match="outside its own folder"):
            act()
    with pytest.raises(PeriError):
        intake.solve(p, tmp_path / "run")
    assert secret.read_bytes() == before and sorted(tmp_path.rglob("*")) == there


def test_files_in_a_subfolder_still_work(tmp_path):
    d = good(tmp_path)
    (tmp_path / "sets").mkdir()
    shutil.move(tmp_path / "rim.txt", tmp_path / "sets/rim.txt")
    d["Boundary Conditions"]["Rim Node Set"] = "sets/rim.txt"
    r = intake.repair(save(tmp_path, d), tmp_path / "out")
    assert r["audit"]["ok"] and (tmp_path / "out/sets/rim.txt").is_file()


def test_workspace_mode_refuses_paths_outside(tmp_path, capsys):
    folder, ws = tmp_path / "in", tmp_path / "ws"
    folder.mkdir()
    p = save(folder, good(folder))
    (tmp_path / "scene.json").write_text("{}")
    for argv in (["deck", "audit", p], ["deck", "repair", p, "d"], ["ask", "new", "d", "--deck", p], ["deck", "audit", ws / "../in/input.yaml"],
                 ["ask", "new", "d", "--text", "x", "--scene", tmp_path / "scene.json"], ["scene", "new", "d", "x", tmp_path / "scene.json"]):
        rc, out = peri(capsys, ws, *argv)
        assert rc != 0 and out["code"] == "USAGE" and "outside the workspace" in json.dumps(out), (argv, out)
    assert not (ws / "decks/d").exists()
    shutil.copytree(folder, ws / "mine")
    for path in (ws / "mine/input.yaml", "mine/input.yaml"):
        rc, out = peri(capsys, ws, "deck", "audit", path)
        assert rc == 0 and out["data"]["ok"]
    rc, out = peri(capsys, ws, "deck", "repair", "mine/input.yaml", "d")
    assert rc == 0 and out["data"]["ok"]
    rc, out = peri(capsys, ws, "ask", "new", "d", "--deck", "decks/d/input.yaml")                   # its own working copy: must not be deleted
    assert rc != 0 and (ws / "decks/d/input.yaml").is_file()


@pytest.fixture
def no_yaml_build(tmp_path, monkeypatch):
    """A solver that has no YAML reader and needs longer than the grace time for the XML input."""
    env, exe = tmp_path / "env.sh", tmp_path / "solver.sh"
    env.write_text('#!/bin/sh\nexec "$@"\n')
    exe.write_text('#!/bin/sh\ncase "$1" in\n*.yaml) echo "Throw test that evaluated to true: true"; echo "Error, YAML reader not available."; exit 1;;\n'
                   '*.xml) test -s "$1" || exit 2; sleep 7; echo "Total number of time steps 10"; echo x > out.e;;\nesac\n')
    for f in (env, exe):
        f.chmod(0o755)
    monkeypatch.setattr(config, "SOURCE_ENV", env)
    monkeypatch.setattr(config, "PERIDIGM_BIN", exe)
    monkeypatch.setattr(executor, "DEAD_GRACE_S", .5)                # shorter than the poll of 5 s: an old error would kill at the second poll
    return exe


def test_deck_entry_uses_the_xml_adapter_and_is_not_killed(tmp_path, no_yaml_build):
    (tmp_path / "in").mkdir()
    rec = intake.solve(save(tmp_path / "in", good(tmp_path / "in")), tmp_path / "run", 1, 60)
    assert rec["state"] == "solver_completed" and rec["returncode"] == 0 and rec["error"] is None, rec
    assert rec["execution_input"]["file"] == "input.xml" and (tmp_path / "run/input.xml").is_file()


def test_an_old_error_in_the_log_does_not_stop_the_next_run(tmp_path, no_yaml_build):
    with open(tmp_path / "run.log", "w") as log:
        log.write("Throw test that evaluated to true: true\n")
        log.flush()
        t = time.monotonic()
        rc = executor._tool(["sh", "-c", "sleep 11; echo done"], tmp_path, log, 60)
    assert rc == 0 and time.monotonic() - t > 10


def test_desktop_prompt_names_only_tools_the_bridge_has():
    text = bridge._system_prompt("w")
    assert "peri_ask_" not in text and "Never fill a protected field yourself" in text and "No new work" not in text


@pytest.mark.parametrize("value,want", [("1e-3*t", 2e-3), ("value = -2.0*t^2;", -8.0), ("(t<1)*5 + (t>=1)*3", 3.0), ("4", 4.0), ("-10.0", -10.0),
                                        ("9**9**9", None), ("9**9**9**9", None), ("(-1)**.5", None), ("1/0", None), ("x*t", None),
                                        ("__import__('os')", None), ("t if t else 1", None), ("((((t))))", 2.0)])
def test_boundary_values_are_read_without_eval(value, want):
    got = intake.at_time(value, 2.0)
    assert got == want or (want is not None and np.isclose(got, want))
