"""One way through for a sentence, a description and an input file: same set-up, same gates, same result file."""
import json
import shutil
from pathlib import Path

import pytest

from peripilot import ask, config, contract as C, decks, deck as dk, scene
from peripilot.errors import PeriError
from test_contract import Fake, coarse  # noqa: F401  (fixture)

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")
SENTENCES = {"plate": "一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？", "ball": "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板，会碎吗",
             "drop": "一块60x40x8毫米的玻璃从1米高掉下来，角先着地，会不会碎"}


@pytest.fixture
def ws(tmp_path):
    for n in ("decks", "cards"):
        (tmp_path / n).mkdir()
    return tmp_path


def new(ws, name="a", text=SENTENCES["ball"]):
    return ask.sentence(ws / "decks", ws / "cards", name, text)


@pytest.mark.parametrize("name", SENTENCES)
def test_the_three_entries_agree_without_being_given_a_grid(ws, name):
    r = new(ws, "a", SENTENCES[name])
    a = C.load(ws / "decks/a")
    assert a["question"]["id"] == "breaks" and "断开" in r["text"] and f"{a['numerics']['points']} 个点" in r["text"]
    s = json.loads((ws / "decks/a/scene.json").read_text())["scene"]            # the same problem, described
    b = {"bodies": [{k: x[k] for k in ("name", "shape", "size", "material", "center", "tilt", "breaks", "crack")} for x in s["bodies"]],
         "actions": s["actions"], "duration": s["duration"], "question": s.get("question") or {"id": "breaks", "body": "main"}}
    scene.new(ws / "decks", "b", "the same", b)
    ask.own_file(ws / "decks", "c", ws / "decks/a/input.yaml", question="breaks", body="main")          # and as a file
    for other in ("b", "c"):
        k = C.load(ws / "decks" / other)
        assert C.compare(a, k) == [] and k["numerics"]["h"] == a["numerics"]["h"] and k["numerics"]["points"] == a["numerics"]["points"]


def test_nothing_runs_before_the_user_accepts_and_nothing_changes_after(ws):
    r = new(ws)
    with pytest.raises(PeriError) as e:
        ask.run(ws / "decks", "a")
    assert e.value.code == "SPEC_NOT_FROZEN" and ask.result(ws / "decks", "a")["status"] == "waiting_for_confirmation"
    with pytest.raises(PeriError):
        ask.confirm(ws / "decks", "a", "0" * 12, "可以")
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    with pytest.raises(PeriError):
        new(ws)                                                                 # a confirmed request is not overwritten
    d = dk.load(ws / "decks/a/input.yaml")
    d["Materials"]["M main"]["Density"] *= 1.1
    dk.save(d, ws / "decks/a/input.yaml")
    with pytest.raises(PeriError) as e:
        ask.run(ws / "decks", "a")
    assert e.value.code == "CONTRACT_CHANGED"


def test_only_what_the_user_names_changes(ws):
    new(ws)
    a = C.load(ws / "decks/a")
    r = ask.change(ws / "decks", ws / "cards", "a", "只把速度改成 30 m/s")
    b = C.load(ws / "decks/a")
    assert set(r["changed"]) == {"speed"} and all("Initial Velocity" in x for x in C.compare(a, b)) and C.compare(a, b)
    assert a["numerics"]["h"] == b["numerics"]["h"]


def test_outside_the_families_points_to_a_scene(ws):
    r = new(ws, "a", "把一根橡胶条拉长一倍，会变多细")
    assert r["status"] == "unsupported" and "scene" in r["next"] and not (ws / "decks/a").exists()


def test_the_result_file_carries_answer_reason_cost_and_evidence(ws, monkeypatch):
    r = new(ws)
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    d = ws / "decks/a"
    real = decks._solve
    f = Fake(monkeypatch, d, lambda n: {"outcome": "crushed" if n == "calibration" else "cracked", "cracked_fraction": .1})
    out = ask.run(ws / "decks", "a")
    assert out["verdict"] == "unresolved" and out["cause"] == "open_condition" and out["answer"]["outcome"] == "cracked" and "一个断裂参数" in out["text"]
    assert out == ask.result(ws / "decks", "a") and out["format"] == ask.FORMAT and out["question"]["id"] == "breaks" and out["physics_changed"] == []
    assert {"solver_runs", "wall_s", "core_hours"} <= set(out["cost"]) and out["evidence"]["contract"] == C.load(d)["hash"] and "calibration" in f.seen
    assert real is decks._solve


def test_a_run_that_cannot_be_mended_gives_a_result_and_not_an_answer(ws, monkeypatch):
    r = new(ws)
    ask.confirm(ws / "decks", "a", r["token"], "可以")

    def fail(folder, np_ranks, timeout_s):
        raise PeriError("RUN_FAILED:E2", "solver run failed")
    monkeypatch.setattr(decks, "_done", fail)
    out = ask.run(ws / "decks", "a")
    assert out["status"] == "failed" and out["answer"] is None and out["verdict"] == "rejected" and out["cause"] == "run_failed"


def test_mending_a_run_that_did_not_start_or_took_too_long(ws, monkeypatch):
    r = new(ws)
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    seen, codes = [], iter([("E1", "x"), ("E4", "timeout"), ("E3", "x"), None])

    def run(folder, np_ranks, timeout_s):
        seen.append((folder.name, np_ranks, timeout_s))
        if (c := next(codes)) is not None:
            raise PeriError(f"RUN_FAILED:{c[0]}", "failed", error={"class": c[0], "signal": c[1]})
        return folder, {}
    monkeypatch.setattr(decks, "_done", run)
    decks._solve(ws / "decks/a", 4, 100, lambda m: None)
    assert seen == [("a", 4, 100), ("a", 2, 100), ("a", 2, 200), ("half-step", 2, 200)]


def test_a_physical_fix_of_a_users_file_is_offered_and_not_made(ws):
    new(ws)
    src = ws / "mine"
    shutil.copytree(ws / "decks/a", src)
    d = dk.load(src / "input.yaml")
    d["Blocks"]["B main"]["Horizon"] = 1.2 * C.load(src)["numerics"]["h"]
    dk.save(d, src / "input.yaml")
    before = (src / "input.yaml").read_text()
    r = ask.own_file(ws / "decks", "m", src / "input.yaml")
    assert r["status"] == "needs_decision" and r["offers"] and (src / "input.yaml").read_text() == before
    r = ask.own_file(ws / "decks", "m", src / "input.yaml", (r["offers"][0]["id"],), question="breaks")
    assert r["status"] == "waiting_for_confirmation"


def test_ablations_change_the_procedure_only(ws, coarse, monkeypatch):  # noqa: F811
    r = new(ws)
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    d = ws / "decks/a"
    f = Fake(monkeypatch, d, lambda n: {"outcome": "slight" if n.startswith("spacing") else "cracked", "cracked_fraction": .0 if n.startswith("spacing") else .1})
    go = lambda **k: ask.run(ws / "decks", "a", **k)
    full, plain, fixed = go(), go(mend=False), go(order="fixed", mend=False)
    assert full["verdict"] == "accepted" and full["answer"]["outcome"] == "slight" and full["replaced"] == ["spacing"]
    assert plain["verdict"] == fixed["verdict"] == "rejected" and plain["cause"] == "wrong_run" and plain["answer"]["outcome"] == "cracked"
    assert [x["action"] for x in fixed["checks"]][0] == "time_step" and fixed["checks"][-1]["action"] == "spacing"
    assert go(order="random:1", mend=False)["verdict"] == "rejected"
    monkeypatch.setattr(ask.intake, "examine", lambda r: {"problems": []})
    naive = go(trust_check=False)
    assert naive["verdict"] == "accepted" and naive["answer"]["outcome"] == "cracked" and not naive["checks"]
    with pytest.raises(PeriError):
        go(order="luck")


def test_the_total_budget_is_kept(ws, coarse, monkeypatch):  # noqa: F811
    r = new(ws)
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    f = Fake(monkeypatch, ws / "decks/a", lambda n: {"outcome": "cracked", "cracked_fraction": .1}, wall=60.0)      # one minute per unit of work
    used = iter([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
    monkeypatch.setattr(decks, "spent_core_minutes", lambda d: next(used))
    out = ask.run(ws / "decks", "a", max_core_minutes=5.5)
    assert out["verdict"] == "unresolved" and out["cause"] == "not_checked" and "spacing" not in f.seen
    assert "总预算" in out["missing"]["spacing"] and "总预算" in out["text"]
