"""L2: the whole P1 pipeline driven through the real `peri` CLI in workspace (agent) mode, the same entry the MCP
tools use. T2 precracked glass plate, solved on 1 and on 4 MPI ranks with the real Peridigm, then reported and
replayed. Every protected field goes in with source=user and the user's words as the quote; the build hash goes in
through a profile_default recommendation; the freeze uses the two-step confirm token.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from peripilot import config

pytestmark = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")

PROTECTED = [
    ("protected.geometry.type", "box", "a box plate"),
    ("protected.geometry.Lx", 0.05, "50 mm wide"),
    ("protected.geometry.Ly", 0.05, "50 mm high"),
    ("protected.geometry.Lz", 0.003, "3 mm thick"),
    ("protected.precrack", {"x0": 0.0, "y0": 0.025, "length": 0.0101, "normal": "y"},
     "edge crack from the left edge at mid-height, 10.1 mm long"),
    ("protected.material.rho", 2440.0, "glass, density 2440 kg/m3"),
    ("protected.material.E", 72e9, "E = 72 GPa"),
    ("protected.material.nu", 0.22, "Poisson ratio 0.22"),
    ("protected.material.G0", 3.8, "fracture energy 3.8 J/m2"),
    ("protected.model.constitutive", "lps_elastic", "LPS elastic"),
    ("protected.model.influence", "one", "influence function one"),
    ("protected.model.damage", "critical_stretch", "critical stretch damage"),
    ("protected.model.horizon", 3.015e-3, "horizon 3.015 mm"),
    ("protected.loading[+]", {"name": "top", "region": "y >= 0.0460", "type": "velocity", "dir": "y", "value": 0.1},
     "pull the top 4 mm up at 0.1 m/s"),
    ("protected.constraints[+]", {"name": "bottom", "region": "y <= 0.0040", "type": "fixed", "dir": "y"},
     "bottom 4 mm fixed in y"),
    ("protected.qoi", ["reaction_force", "crack_initiation_time", "crack_tip_history", "damage_field"],
     "reaction force, crack initiation time, crack tip history and damage field"),
    ("protected.acceptance", {"damage_reconstruction": True}, "check the damage by reconstruction"),
]
NUMERICS = [("numerics.h", 1e-3), ("numerics.dt_safety", 0.8), ("numerics.dt_fixed", None),
            ("numerics.t_final", 60e-6), ("numerics.output_every", 1), ("env.mpi_ranks", 1)]


def peri(ws: Path, *argv, ok=True) -> dict:
    p = subprocess.run([sys.executable, "-m", "peripilot.cli", "--ws", str(ws), *map(str, argv)],
                       capture_output=True, text=True, env=os.environ.copy(), timeout=1800)
    out = json.loads(p.stdout)
    if ok:
        assert out["ok"], (argv, out)
    return out


def jarg(v) -> str:
    return json.dumps(v) if not isinstance(v, str) else v


@pytest.fixture(scope="module")
def pipeline(tmp_path_factory):
    ws = tmp_path_factory.mktemp("l2ws")
    peri(ws, "spec", "new", "t2")
    for path, v, quote in PROTECTED:
        peri(ws, "spec", "set", "t2", path, jarg(v), "--source", "user", "--quote", quote)
    for path, v in NUMERICS:
        peri(ws, "spec", "set", "t2", path, jarg(v), "--source", "user")
    rec = peri(ws, "spec", "recommend", "t2", "env.peridigm_build")["data"]["candidates"][0]
    peri(ws, "spec", "set", "t2", "env.peridigm_build", "--source", "profile_default", "--rec", rec["rec_id"])
    gaps = peri(ws, "spec", "gaps", "t2")["data"]
    summ = peri(ws, "spec", "freeze", "t2")["data"]
    assert summ["frozen"] is False                              # step 1 only shows the summary
    token = summ["summary"]["confirm_token"]
    frozen = peri(ws, "spec", "freeze", "t2", "--confirm", token)["data"]
    snap = peri(ws, "case", "compile", "t2")["data"]["snapshot"]
    check = peri(ws, "case", "check", "t2", snap)["data"]
    runs = {}
    for np_ in (1, 4):
        run = peri(ws, "run", "submit", snap, "--np", np_, "--wait")["data"]
        rid = run["run_id"]
        assert run["state"] == "solver_completed", run
        peri(ws, "result", "extract", rid)
        verify = peri(ws, "result", "verify", rid)["data"]
        runs[np_] = {"run": peri(ws, "run", "status", rid)["data"], "verify": verify, "run_dir": run["run_dir"],
                     "qoi": json.loads((ws / run["run_dir"] / "qoi.json").read_text())}
    report = peri(ws, "report", runs[1]["run"]["run_id"], "--no-figures")["data"]
    replay = peri(ws, "replay", ws / report["pack"], "--work", tmp_path_factory.mktemp("l2replay"), "--np", 1)["data"]
    spec = json.loads((ws / "specs" / "t2.json").read_text())
    return dict(ws=ws, gaps=gaps, frozen=frozen, check=check, runs=runs, report=report, replay=replay, spec=spec)


def test_freeze_needs_confirm_and_keeps_provenance(pipeline):
    s = pipeline["spec"]
    assert pipeline["frozen"]["frozen"] and s["status"] == "frozen"
    assert s["protected"]["model"]["s0"]["source"] == "derived" and s["protected"]["model"]["s0"]["rule"] == "R-CAL-01"
    for path, _, quote in PROTECTED:
        leaf = s["protected"]
        for k in path.split(".")[1:]:
            k = k.replace("[+]", "")
            leaf = leaf[k]
        leaf = leaf[-1] if isinstance(leaf, list) else leaf
        assert leaf["source"] == "user" and leaf["quote"] == quote, path


def test_all_required_checks_pass(pipeline):
    c = pipeline["check"]
    assert c.get("all_required_pass") is True, c


@pytest.mark.parametrize("np_", [1, 4])
def test_solve_is_accepted(pipeline, np_):
    r = pipeline["runs"][np_]
    assert r["run"]["state"] == "verified", r["run"]
    assert r["verify"]["verdict"] == "accepted", r["verify"]
    full = json.loads((pipeline["ws"] / r["run_dir"] / "verify.json").read_text())
    dmg = next(x for x in full["results"] if x["id"] == "R-DMG-01")
    assert dmg["detail"]["min_agreement_over_steps"] == 1.0


def test_one_and_four_ranks_agree(pipeline):
    q1, q4 = (pipeline["runs"][n]["qoi"]["qoi"] for n in (1, 4))
    assert q1["crack_initiation_time"]["value"] == pytest.approx(q4["crack_initiation_time"]["value"], rel=1e-9)
    assert q1["damage_field"]["final_mean"] == pytest.approx(q4["damage_field"]["final_mean"], rel=1e-3)
    assert max(q1["crack_tip_history"]["x_tip"]) == pytest.approx(max(q4["crack_tip_history"]["x_tip"]), abs=1.5e-3)


def test_report_and_replay_reproduce(pipeline):
    assert pipeline["report"]["verdict"] == "accepted"
    r = pipeline["replay"]
    assert r["verdict_equal"] and r["exe_sha256_equal"] and r["qoi_max_rel_diff"] <= 1e-12
    assert r["output_data_hash_equal"]       # same numbers; the file hash differs only by Exodus timestamps
