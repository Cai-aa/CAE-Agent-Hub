"""Parallel tool calls (pi issues several peri calls in one message, each a separate `peri` process) must not
corrupt the recommendation ledger or lose spec updates. 07 b1 t0-x r2: three parallel `spec recommend` calls left
two JSON documents in *.recs.json and every later recommend failed with INTERNAL."""
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

MATERIAL = {"rho": 2440, "E": 72e9, "nu": 0.22, "G0": 3.8}


def peri(ws, *argv):
    p = subprocess.run([sys.executable, "-m", "peripilot.cli", "--ws", str(ws), *map(str, argv)],
                       capture_output=True, text=True, timeout=120)
    return json.loads(p.stdout)


def test_parallel_recommend_and_set_keep_ledger_and_spec_whole(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    assert peri(ws, "spec", "new", "s")["ok"]
    paths = ["protected.model.constitutive", "protected.model.influence", "protected.acceptance"] * 3
    with ThreadPoolExecutor(len(paths)) as ex:
        outs = list(ex.map(lambda p: peri(ws, "spec", "recommend", "s", p), paths))
    assert all(o["ok"] for o in outs), [o for o in outs if not o["ok"]]
    book = json.loads((ws / "specs" / "s.recs.json").read_text())
    assert len(book) == sum(len(o["data"]["candidates"]) for o in outs)
    with ThreadPoolExecutor(len(MATERIAL)) as ex:
        outs = list(ex.map(lambda kv: peri(ws, "spec", "set", "s", f"protected.material.{kv[0]}", json.dumps(kv[1]),
                                           "--source", "user", "--quote", f"{kv[0]} = {kv[1]}"), MATERIAL.items()))
    assert all(o["ok"] for o in outs), [o for o in outs if not o["ok"]]
    spec = json.loads((ws / "specs" / "s.json").read_text())
    assert {k: spec["protected"]["material"][k]["value"] for k in MATERIAL} == MATERIAL
