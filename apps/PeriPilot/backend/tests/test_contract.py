"""One contract for every entry: read back from the files, compared physically, frozen with them."""
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from peripilot import card, casespec as cs, compiler, config, contract as C, deck as dk, decks, probe, questions as Q, scene
from peripilot.errors import PeriError
from test_scene import HIT, PULL, ROD

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")
SMALL = {"bodies": [{"name": "strip", "shape": "box", "size": [.05, .01, .01], "material": "rubber"}],
         "actions": [{"body": "strip", "where": "left", "do": "hold"}, {"body": "strip", "where": "right", "do": "move", "dir": "x", "distance": .01}]}


@pytest.fixture
def coarse(monkeypatch):
    monkeypatch.setattr(scene, "FINE_POINTS", 0)
    monkeypatch.setattr(scene, "TARGET_POINTS", 0)


def described(tmp_path, s, text="", name="d"):
    r = scene.new(tmp_path / "decks", name, text, json.loads(json.dumps(s)))
    scene.confirm(tmp_path / "decks", name, r["token"], "可以")
    return tmp_path / "decks" / name


@REAL
def test_three_ways_in_give_the_same_physics(tmp_path):
    """The same cracked plate as a sentence, as a scene on the same grid, and as somebody's YAML."""
    r = card.new(tmp_path, "c", "一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？")
    s = cs.freeze(card.confirm(tmp_path, "c", r["token"], "可以", tmp_path / "l.json"))
    a = C.read(compiler.compile_case(s, tmp_path / "snap") / "input.yaml")
    v = .0065
    sc = scene.check({"bodies": [{"name": "plate", "shape": "box", "size": [.1, .1, .005], "material": "glass", "crack": {"from": "left", "length": .02}}],
                      "actions": [{"body": "plate", "where": f"y > {.05 - .005}", "do": "pull", "dir": "y", "speed": v},
                                  {"body": "plate", "where": f"y < {-.05 + .005}", "do": "pull", "dir": "y", "speed": -v}]})
    h, d = a["numerics"]["h"], a["physics"]["bodies"][0]["horizon"]
    scene.build(sc, tmp_path / "s", {"h": h, "horizon": d, "band": h, "duration": a["numerics"]["t_final"]})
    b = C.read(tmp_path / "s/input.yaml")
    assert C.compare(a, b) == []
    shutil.copytree(tmp_path / "s", tmp_path / "y")
    dd = dk.load(tmp_path / "y/input.yaml")
    dd["Materials"]["steel?"] = dd["Materials"].pop(next(iter(dd["Materials"])))              # other names, same content
    next(iter(dd["Blocks"].values()))["Material"] = "steel?"
    dk.save(dd, tmp_path / "y/input.yaml")
    assert C.compare(a, C.read(tmp_path / "y/input.yaml")) == []


CHANGES = {
    "mass": lambda d: d["Materials"]["M ball"].__setitem__("Density", 5000.0),
    "E": lambda d: d["Materials"]["M ball"].__setitem__("Bulk Modulus", 9e10),
    "breaks_at": lambda d: d["Damage Models"]["D target"].__setitem__(next(k for k in d["Damage Models"]["D target"] if k in ("Critical Stretch", "Critical Stretch_tension")), 1e-3),
    "horizon": lambda d: d["Blocks"]["B target"].__setitem__("Horizon", 1.2 * d["Blocks"]["B target"]["Horizon"]),
    "value": lambda d: next(v for k, v in d["Boundary Conditions"].items() if "throw" in k).__setitem__("Value", "-10.0"),
    "touching": lambda d: d.pop("Contact"),
    "glued": lambda d: d["Discretization"].pop("Bond Filters"),
}


@pytest.mark.parametrize("what", CHANGES)
def test_every_physical_change_is_named(tmp_path, coarse, what):
    scene.build(scene.check(HIT), tmp_path)
    a = C.read(tmp_path / "input.yaml")
    d = dk.load(tmp_path / "input.yaml")
    CHANGES[what](d)
    dk.save(d, tmp_path / "input.yaml")
    diff = C.compare(a, C.read(tmp_path / "input.yaml"))
    assert diff and any(what in x for x in diff), diff


def test_a_frozen_contract_ties_the_files(tmp_path, coarse):
    d = described(tmp_path, SMALL)
    assert C.verify_frozen(d, d / "input.yaml")["question"]["id"] == "final_size"
    pts = d / "points.txt"
    old = pts.read_text()
    pts.write_text(old.replace(old.split()[0], "0.5", 1))
    with pytest.raises(PeriError) as e:
        decks.run(d)
    assert e.value.code == "CONTRACT_CHANGED"
    pts.write_text(old)
    c = C.load(d)
    c["question"]["id"] = "peak_force"
    C.save(c, d)
    with pytest.raises(PeriError):
        C.verify_frozen(d, d / "input.yaml")


def test_unconfirmed_scenes_do_not_run(tmp_path, coarse):
    scene.new(tmp_path / "decks", "d", "", json.loads(json.dumps(SMALL)))
    with pytest.raises(PeriError) as e:
        decks.run(tmp_path / "decks/d")
    assert e.value.code == "SPEC_NOT_FROZEN"


# ---- questions

@pytest.mark.parametrize("s, text, want", [
    (HIT, "", ("breaks", "target")), (HIT, "钢球会不会打穿玻璃？", ("perforates", "target")), (HIT, "玻璃什么时候开始裂", ("first_damage", "target")),
    (PULL, "", ("final_size", "strip")), (PULL, "要用多大的力", ("peak_force", "strip")), (PULL, "橡胶会断吗", ("final_size", "strip")), (ROD, "会缩短多少", ("final_size", "rod"))])
def test_the_recommended_question_fits_words_and_set_up(tmp_path, coarse, s, text, want):
    scene.build(scene.check(s), tmp_path)
    r = C.read(tmp_path / "input.yaml")
    q = Q.recommend(r, text)
    assert (q["id"], r["names"][q["body"]]) == want


def test_a_question_the_model_cannot_answer_is_refused(tmp_path, coarse):
    with pytest.raises(PeriError) as e:
        scene.new(tmp_path / "decks", "d", "", {**json.loads(json.dumps(SMALL)), "question": {"id": "breaks", "body": "strip"}})
    assert e.value.code == "QUESTION_NOT_APPLICABLE" and "不会断裂" in e.value.message


def test_a_stated_question_needs_the_users_words(tmp_path, coarse):
    s = {**json.loads(json.dumps(SMALL)), "question": {"id": "peak_force", "body": "strip"}, "stated": {"question.id": "要用多大力"}}
    r = scene.new(tmp_path / "decks", "d", "拉开它要用多大力？", s)
    assert "最大的力？**\n" in r["text"] and dk.load(tmp_path / "decks/d/input.yaml")["Output"]["Output Variables"]["Force_Density"]
    with pytest.raises(PeriError):
        scene.new(tmp_path / "decks", "e", "拉开它", s)


def test_a_sampled_history_is_averaged_over_time_not_over_outputs():
    t = np.linspace(0, 1, 401)
    f = 100 * t + 30 * np.sin(2 * np.pi * t / .01)
    a, b = Q._smooth(t, f, 1).max(), Q._smooth(t[::2], f[::2], 1).max()
    assert abs(a - 100) < 3 and abs(b - a) < 3


# ---- diagnostics on files

def test_children_change_one_thing(tmp_path, coarse):
    s = {**json.loads(json.dumps(HIT)), "question": {"id": "breaks", "body": "target"}}
    d = described(tmp_path, s)
    c = C.load(d)
    can = probe.available(d, c)
    assert set(can) == {"time_step", "spacing", "nudge", "longer", "calibration"} and not any(can.values())
    n = c["numerics"]
    for a in can:
        k = probe.derive(d, tmp_path / a, a, scene.rebuild(scene.check(s), c))
        m = k["numerics"]
        assert C.compare(c, k, probe.ALLOWED[a]) == []
        assert (m["h"] < n["h"]) is (a == "spacing") and (m["t_final"] == 2 * n["t_final"]) is (a == "longer")
        if a == "time_step":
            assert m["dt"] == pytest.approx(n["dt"] / 2, rel=1e-5) and m["output_every"] == 2 * n["output_every"]
        if a == "calibration":
            assert k["physics"]["bodies"][0]["breaks_at"] != c["physics"]["bodies"][0]["breaks_at"]
        assert decks.contract.verify_frozen(tmp_path / a, tmp_path / a / "input.yaml")["changed"] == a


def test_a_finer_grid_keeps_a_lengthened_duration(tmp_path, coarse):
    """A copper rod went wrong this way: the finer run fell back to the duration named in the scene."""
    s = scene.check({**json.loads(json.dumps(HIT)), "duration": 1e-5})
    d = described(tmp_path, {**json.loads(json.dumps(HIT)), "duration": 1e-5})
    probe.derive(d, tmp_path / "l", "longer")
    c = C.load(tmp_path / "l")
    k = probe.derive(tmp_path / "l", tmp_path / "ls", "spacing", scene.rebuild(s, c))
    assert k["numerics"]["t_final"] == 2e-5
    with pytest.raises(PeriError) as e:                         # and if a rebuild ever forgets it again, the child is refused
        probe.derive(tmp_path / "l", tmp_path / "bad", "spacing", lambda out, h: scene.build(s, out, {"h": h, "horizon": c["physics"]["bodies"][0]["horizon"], "band": c["numerics"]["h"], "duration": 1e-5}))
    assert "t_final" in str(e.value)


def test_the_loading_speed_is_varied_only_if_nobody_stated_it(tmp_path, coarse):
    d = described(tmp_path, SMALL)
    c = C.load(d)
    assert set(probe.available(d, c)) == {"time_step", "spacing", "slower"}
    k = probe.derive(d, tmp_path / "slow", "slower")
    assert k["numerics"]["t_final"] == 2 * c["numerics"]["t_final"] and C.compare(c, k) == []
    s = {**json.loads(json.dumps(SMALL)), "duration": .01, "stated": {"duration": "0.01 秒"}}
    e = described(tmp_path, s, "在 0.01 秒内拉开", "e")
    assert set(probe.available(e, C.load(e))) == {"time_step", "spacing"}


def test_a_users_own_points_are_refined_without_moving_the_body(tmp_path, coarse):
    scene.build(scene.check(HIT), tmp_path / "decks/y")
    d = tmp_path / "decks/y"
    c = decks.ask(d, "玻璃会不会碎")
    C.save(C.freeze(c, "可以"), d)
    k = probe.derive(d, tmp_path / "f", "spacing")
    assert k["numerics"]["points"] > 1.5 * c["numerics"]["points"] and C.compare(c, k) == []
    a, b = np.loadtxt(d / "points.txt"), np.loadtxt(tmp_path / "f/points.txt")
    for i in (1, 2):
        assert b[b[:, 3] == i, 4].sum() == pytest.approx(a[a[:, 3] == i, 4].sum(), rel=1e-9)


# ---- runs are kept, and the whole loop

@REAL
def test_runs_are_kept_and_not_repeated(tmp_path, coarse):
    d = described(tmp_path, SMALL)
    a, rec = decks.run(d, 1)
    assert rec["state"] == "solver_completed" and rec["evidence"]["contract"] == C.load(d)["hash"]
    b, again = decks.run(d, 1)
    assert a == b and again["reused"]
    x = dk.load(d / "input.yaml")
    x["Solver"]["Verlet"]["Fixed dt"] *= .5
    dk.save(x, d / "input.yaml")
    with pytest.raises(PeriError):
        decks.run(d, 1)                                     # changed after it was accepted
    (d / C.FILE).unlink()
    e, _ = decks.run(d, 1)
    assert e != a and (a / "out.e").is_file() and (d / "run").resolve() == e.resolve()


def test_an_older_run_folder_is_kept(tmp_path):
    (tmp_path / "run").mkdir()
    (tmp_path / "run/out.e").write_text("old")
    (tmp_path / "runs/x").mkdir(parents=True)
    decks._point(tmp_path, tmp_path / "runs/x")
    assert (tmp_path / "run").resolve().name == "x" and any(p.read_text() == "old" for p in tmp_path.glob("runs/before-*/out.e"))


def test_an_accepted_physical_fix_keeps_the_other_fixes_and_a_faulty_deck_cannot_be_confirmed(tmp_path, coarse):
    from peripilot import intake
    scene.build(scene.check(PULL), tmp_path / "s")
    d = dk.load(tmp_path / "s/input.yaml")
    m = next(iter(d["Materials"].values()))
    m["Material Model"], m["Density"] = "Elastic", 1100                    # two faults in one section
    dk.save(d, tmp_path / "s/input.yaml")
    with pytest.raises(PeriError) as e:
        decks.ask(tmp_path / "s")
    assert e.value.code == "CHECK_FAILED:deck"
    f = next(x["fix"]["id"] for x in intake.audit(tmp_path / "s/input.yaml")["findings"] if x["code"] == "large")
    r = intake.repair(tmp_path / "s/input.yaml", tmp_path / "r", (f,))
    m = next(iter(dk.load(r["deck"])["Materials"].values()))
    assert r["audit"]["ok"] and m["Material Model"] == "Elastic Bond Associated Correspondence" and isinstance(m["Density"], float)


def test_a_large_deformation_law_needs_a_smaller_step(tmp_path, coarse):
    from peripilot import intake
    scene.build(scene.check(PULL), tmp_path / "s")
    a = intake.audit(tmp_path / "s/input.yaml")["info"]
    d = dk.load(tmp_path / "s/input.yaml")
    m = next(iter(d["Materials"].values()))
    m["Material Model"] = "Elastic"
    d["Solver"]["Verlet"]["Fixed dt"] = .95 * a["dt_critical"] / intake.LARGE_STEP      # fine for the small-strain law
    dk.save(d, tmp_path / "s/input.yaml")
    rep = intake.audit(tmp_path / "s/input.yaml")
    assert rep["ok"] and a["dt"] < a["dt_critical"]
    fix = next(x["fix"]["id"] for x in rep["findings"] if x["code"] == "large")
    r = intake.repair(tmp_path / "s/input.yaml", tmp_path / "r", (fix,))
    assert r["audit"]["ok"] and r["audit"]["info"]["dt"] < .7 * d["Solver"]["Verlet"]["Fixed dt"]


def test_a_run_whose_ranks_wait_for_a_dead_one_is_stopped(tmp_path, monkeypatch):
    import time
    from peripilot import executor
    env = tmp_path / "env.sh"
    env.write_text('#!/bin/sh\nexec "$@"\n')
    env.chmod(0o755)
    monkeypatch.setattr(config, "SOURCE_ENV", env)
    monkeypatch.setattr(executor, "DEAD_GRACE_S", 1.0)
    t = time.monotonic()
    with open(tmp_path / "run.log", "w") as log:
        rc = executor._tool(["sh", "-c", "echo '**** Error: CorrespondenceMaterial::computeForce() failed to compute rotation tensor.'; sleep 60"], tmp_path, log, 50)
    assert time.monotonic() - t < 25 and rc not in (0, None)
    assert executor.classify((tmp_path / "run.log").read_text(), rc)["class"] == "E3"


class Fake:
    """decks.verify with made-up answers: {name of the child folder: value}."""

    def __init__(self, monkeypatch, base, answers, finished=lambda n: True, wall=60.0):
        self.seen = []

        def run(folder, np_ranks, timeout_s):
            n = "" if folder == base else folder.name
            self.seen.append(n)
            return folder, {"state": "solver_completed", "wall_s": wall}
        monkeypatch.setattr(decks, "_done", run)
        monkeypatch.setattr(decks.intake, "examine", lambda r: {"problems": []})
        monkeypatch.setattr(decks.questions, "answer", lambda r, c: {"value": answers("" if r == base else r.name), "finished": finished("" if r == base else r.name)})


def test_a_run_that_was_too_short_is_replaced_and_checked_again(tmp_path, coarse, monkeypatch):
    s = json.loads(json.dumps(HIT))
    d = described(tmp_path, s)
    size = lambda n: {"outcome": "cracked", "cracked_fraction": .1} if n.startswith("longer") else {"outcome": "slight", "cracked_fraction": .0}
    f = Fake(monkeypatch, d, size, finished=lambda n: n.startswith("longer"))
    r = decks.verify(d, 9, rebuild=lambda c: scene.rebuild(scene.check(s), c))
    assert r["verdict"] == "accepted" and len(r["earlier"]) == 1 and r["value"]["outcome"] == "cracked"
    assert {"longer", "longer-calibration", "longer-nudge", "longer-spacing", "longer-time_step"} <= set(f.seen)
    assert "不够久" in r["text"] and (d / "trust.json").is_file()


def test_a_check_that_would_take_too_long_is_not_run_and_is_named(tmp_path, coarse, monkeypatch):
    d = described(tmp_path, SMALL)
    f = Fake(monkeypatch, d, lambda n: {"length": 1.2, "middle_width": .9, "widest": 1.0}, wall=1000.0)
    r = decks.verify(d, 6, max_minutes=40, rebuild=lambda c: scene.rebuild(scene.check(SMALL), c))
    assert r["verdict"] == "unresolved" and r["missing"] == ["spacing", "spacing2"] and "分钟" in r["skipped"]["spacing"] and "spacing" not in f.seen
    assert "还没查的" in r["text"] and "超过上限" in r["text"]


def test_the_width_does_not_depend_on_the_grid(tmp_path):
    """Uniform stretch: the width is the lateral stretch, on four points across as on twelve."""
    from netCDF4 import Dataset
    F = np.diag([2.0, .7, .7])
    for n in (4, 12):
        d = tmp_path / str(n)
        d.mkdir()
        h = .01 / n
        g = [h * (np.arange(k) - (k - 1) / 2) for k in (4 * n, n, n)]
        X = np.stack(np.meshgrid(*g, indexing="ij"), -1).reshape(-1, 3)
        np.savetxt(d / "p.txt", np.c_[X, np.ones(len(X)), np.full(len(X), h ** 3)])
        dk.save({"Discretization": {"Type": "Text File", "Input Mesh File": "p.txt"}}, d / "input.yaml")
        with Dataset(str(d / "out.e"), "w", format="NETCDF3_64BIT_OFFSET") as ds:
            ds.createDimension("num_nodes", len(X)), ds.createDimension("time_step", None), ds.createDimension("num_nod_var", 3), ds.createDimension("len_string", 33)
            ds.createVariable("time_whole", "f8", ("time_step",))[:] = [0.0, 1.0]
            nm = ds.createVariable("name_nod_var", "S1", ("num_nod_var", "len_string"))
            for i, a in enumerate("XYZ"):
                ds.createVariable(f"coord{a.lower()}", "f8", ("num_nodes",))[:] = X[:, i]
                nm[i] = np.array(list(f"Displacement{a}".ljust(33, "\0")), "S1")
                v = ds.createVariable(f"vals_nod_var{i + 1}", "f8", ("time_step", "num_nodes"))
                v[0], v[1] = 0.0, (X @ F.T - X)[:, i]
        c = {"question": {"id": "final_size", "body": 0}, "physics": {"bodies": [{"breaks_at": None}], "loads": []}, "numerics": {"h": h}, "blocks": [1]}
        a = Q.answer(d, c)["value"]
        assert a["middle_width"] == pytest.approx(.7, abs=1e-6) and a["widest"] == pytest.approx(.7, abs=1e-6)


def test_sizes_are_compared_by_the_change_from_one():
    from peripilot.trust import same
    v = {"length": .85, "middle_width": 1.05, "widest": 1.3}
    assert same(v, {**v, "length": .86})[0] and not same(v, {**v, "length": .90})[0]
    assert same({"first_damage": None}, {"first_damage": None})[0] and not same({"first_damage": None}, {"first_damage": 1e-5})[0]


def test_a_finer_grid_that_disagrees_is_adopted_and_checked_again(tmp_path, coarse, monkeypatch):
    s = json.loads(json.dumps(HIT))
    d = described(tmp_path, s)
    f = Fake(monkeypatch, d, lambda n: {"outcome": "slight", "cracked_fraction": .0} if n.startswith("spacing") else {"outcome": "cracked", "cracked_fraction": .1})
    r = decks.verify(d, rebuild=lambda c: scene.rebuild(scene.check(s), c))
    assert r["verdict"] == "accepted" and r["value"]["outcome"] == "slight" and "spacing-spacing" in f.seen and "网格太粗" in r["text"]
    a, b, c = (C.load(x) for x in (d, d / "checks/spacing", d / "checks/spacing-spacing"))
    assert a["numerics"]["h"] > b["numerics"]["h"] > c["numerics"]["h"] and not C.compare(a, c, ())


SIZE = lambda x: {"length": x, "middle_width": .9, "widest": 1.0}


def test_a_size_is_accepted_only_after_two_refinements(tmp_path, coarse, monkeypatch):
    d = described(tmp_path, SMALL)
    f = Fake(monkeypatch, d, lambda n: SIZE(1.2), wall=1.0)
    r = decks.verify(d, max_minutes=1e9, rebuild=lambda c: scene.rebuild(scene.check(SMALL), c))
    assert r["verdict"] == "accepted" and {"spacing", "spacing-spacing"} <= set(f.seen) and "再加密一次" in r["text"]
    a, b, c = (C.load(x)["numerics"]["h"] for x in (d, d / "checks/spacing", d / "checks/spacing-spacing"))
    assert a > b > c


@pytest.mark.parametrize("first, second, third, verdict, replaced", [
    (1.2, 1.3, 1.3, "accepted", ["spacing"]),                   # two grids seen: one refinement more than the replaced run
    (1.2, 1.3, 1.4, "rejected", ["spacing", "spacing"])])        # it goes on changing
def test_a_size_that_changes_with_the_grid(tmp_path, coarse, monkeypatch, first, second, third, verdict, replaced):
    d = described(tmp_path, SMALL)
    v = {0: 1.2, 1: first, 2: second, 3: third}
    f = Fake(monkeypatch, d, lambda n: SIZE(v[min(3, n.count("spacing"))] + .1 * max(0, n.count("spacing") - 3) * (third > second)), wall=1.0)      # the first refinement agrees, the second does not
    r = decks.verify(d, max_minutes=1e9, budget=30, rebuild=lambda c: scene.rebuild(scene.check(SMALL), c))
    assert "spacing-spacing-spacing" in f.seen and [e["replaced_with"] for e in r["earlier"]][:1] == ["spacing"]
    assert (r["verdict"] == "accepted") == (verdict == "accepted") and len(r["earlier"]) == len(replaced)
    if verdict == "accepted":
        assert r["value"]["length"] == second and f.seen.count("spacing-spacing-spacing") == 1 and "spacing-" * 3 + "spacing" not in f.seen


def test_a_class_still_needs_one_refinement(tmp_path, coarse, monkeypatch):
    d = described(tmp_path, json.loads(json.dumps(HIT)))
    f = Fake(monkeypatch, d, lambda n: {"outcome": "cracked", "cracked_fraction": .1})
    r = decks.verify(d, rebuild=lambda c: scene.rebuild(scene.check(HIT), c))
    assert r["verdict"] == "accepted" and "spacing" in f.seen and "spacing-spacing" not in f.seen


def test_a_deck_that_diverged_is_repeated_with_half_the_step(tmp_path, coarse, monkeypatch):
    d, seen = described(tmp_path, SMALL), []

    def run(folder, np_ranks, timeout_s):
        seen.append(folder)
        if len(seen) == 1:
            raise PeriError("RUN_FAILED:E3", "solver run failed")
        return folder, {"state": "solver_completed", "wall_s": 1.0}
    monkeypatch.setattr(decks, "_done", run)
    folder, _, _ = decks._solve(d, 4, 60, lambda m: None)
    a, b = C.load(d), C.load(folder)
    assert b["numerics"]["dt"] == pytest.approx(a["numerics"]["dt"] / 2, rel=1e-3) and not C.compare(a, b, ())


def test_a_finer_grid_keeps_the_contact_pressure(tmp_path):
    """Peridigm's contact force falls with (h / horizon)^5: with an unchanged spring a thrown rod went through its wall."""
    d = described(tmp_path, HIT)
    c = C.load(d)
    p = lambda n: n["contact_spring"] * n["h"] ** 5
    probe.derive(d, tmp_path / "a", "spacing", scene.rebuild(scene.check(json.loads(json.dumps(HIT))), c))
    a = C.load(tmp_path / "a")
    assert a["numerics"]["h"] < c["numerics"]["h"] and p(a["numerics"]) == pytest.approx(p(c["numerics"]), rel=1e-3)
    assert a["numerics"]["dt"] <= 1.05 * c["numerics"]["dt"]
    probe.derive(d, tmp_path / "b", "spacing")                   # resampled points, as for a user's own file
    b = C.load(tmp_path / "b")
    assert p(b["numerics"]) == pytest.approx(p(c["numerics"]), rel=1e-3)


def test_the_end_of_a_crack_avoids_every_tie():
    from peripilot import profile
    for f, m in ((25.0312, 4.5225), (20.0, 3.015), (15.13, 3.77), (17.5, 5.03)):
        x = f + scene._off_ties(f, m)
        ties = {(.5 + k * (a + .5) / n) % 1 for n in range(1, int(m) + 1) for a in range(n) for k in range(-int(m), int(m) + 1)}
        assert min(abs((x - t + .5) % 1 - .5) for t in ties) > profile.PC_END_TIE_TOL
