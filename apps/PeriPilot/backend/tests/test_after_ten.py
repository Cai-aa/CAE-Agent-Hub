"""Faults seen in the ten attempts of 2026-12-26, each reproduced from the set-up in which it occurred."""
import json

import numpy as np
import pytest

from peripilot import ask, card, contract as C, decks, diagnose, geometry, independent, scene
from peripilot.errors import PeriError
from test_ask import ws  # noqa: F401  (fixture)
from test_contract import Fake

BENT = ("一根 8 厘米长、1 厘米见方的玻璃条，两头垫起来，中间往下压 0.3 毫米，会断吗？ supports: bottom face, 31 to 35 mm from the middle. "
        "beam: 80 x 10 x 10 mm; soda-lime glass: 2440 kg/m3, 72 GPa, 0.22, G0 3.8 J/m2, tensile strength 45 MPa; moved down 0.3 mm within 1.5 ms")
BEAM = {"bodies": [{"name": "bar", "shape": "box", "size": [.08, .01, .01], "material": {"like": "glass", "rho": 2440, "E": 72e9, "nu": .22, "G0": 3.8, "ft": 45e6}}],
        "actions": [{"body": "bar", "where": "abs(x) >= 0.031 and abs(x) <= 0.035 and z <= -0.004", "do": "hold", "dir": "z"},
                    {"body": "bar", "where": "abs(x) <= 0.003 and z >= 0.004", "do": "move", "dir": "z", "distance": -.0003}],
        "duration": .0015, "question": {"id": "breaks", "body": "bar"},
        "stated": {"bodies.0.size": "beam: 80 x 10 x 10 mm", "bodies.0.material.rho": "2440 kg/m3", "bodies.0.material.E": "72 GPa", "bodies.0.material.nu": "0.22",
                   "bodies.0.material.G0": "G0 3.8 J/m2", "bodies.0.material.ft": "tensile strength 45 MPa", "actions.0.where": "supports: bottom face, 31 to 35 mm from the middle",
                   "actions.1.distance": "moved down 0.3 mm", "duration": "within 1.5 ms", "question.id": "会断吗"}}


def column(top):
    load = lambda z, v: {"body": 0, "kind": "Prescribed Displacement", "dir": "z", "value": [0.0, v], "whole": False, "centre": [0, 0, z], "size": [.02, .02, .004]}
    return {"question": {"id": "final_size", "body": 0}, "numerics": {"h": .001, "points": 1}, "physics": {"cracks": [], "loads": [load(-.023, 0.0), load(.023, top)],
            "bodies": [{"size": [.02, .02, .05], "centre": [0.0, 0.0, 0.0], "mass": 1.0, "volume": 1.0, "material": {"E": 5e6, "nu": .45}, "breaks_at": None}]}}


@pytest.mark.parametrize("top, wide", [(-.01, 1.130), (.01, .908)])
def test_a_squeezed_column_gets_wider_and_a_stretched_one_thinner(top, wide):
    o = independent.opinion(None, column(top), {"middle_width": wide})
    assert o["value"] == pytest.approx(wide, abs=1e-3) and o["agrees"]
    assert independent.opinion(None, column(-top), {"middle_width": wide})["agrees"] is False


def test_both_ends_count_and_a_shift_of_the_whole_is_no_strain():
    c = column(.005)
    c["physics"]["loads"][0]["value"] = [0.0, -.005]
    assert independent.opinion(None, c, {"middle_width": .908})["value"] == pytest.approx(.908, abs=1e-3)
    c["physics"]["loads"][0]["value"] = [0.0, .005]
    assert independent.opinion(None, c, {"middle_width": 1.0}) is None


def test_what_the_user_gave_is_not_shown_as_chosen_or_unused(tmp_path):
    t = scene.new(tmp_path, "b", BENT, BEAM)["text"]
    said, chosen = t.split("**我替你定的**")
    assert "bar 的材料：玻璃" in said and "没用上" not in t
    line = next(x for x in chosen.splitlines() if "材料常数" in x)
    assert "手册常用值" not in line and "你给的" in line
    assert "31 to 35 mm" in next(x for x in chosen.splitlines() if "0.031" in x)          # the user's words stand beside the region made from them


def test_constants_from_the_table_and_numbers_that_were_missed_are_still_shown(tmp_path):
    s = json.loads(json.dumps(BEAM))
    for k in ("E", "nu"):
        del s["bodies"][0]["material"][k], s["stated"][f"bodies.0.material.{k}"]
    t = scene.new(tmp_path, "b", BENT + "，旁边 7 厘米处有个孔", s)["text"]
    assert "7 厘米" in t.split("没用上")[1]
    line = next(x for x in t.splitlines() if "材料常数" in x)
    assert "密度" in line.split("你给的")[1] and "其余是手册常用值" in line


def test_a_fall_height_used_as_a_speed_counts_as_used():
    s = scene.check({"bodies": [{"name": "b", "shape": "box", "size": [.1, .06, .04], "material": "glass"}], "actions": [{"body": "b", "do": "throw", "dir": "z", "speed": -5.05}]})
    assert scene.unused("从 1.3 米高掉下来", [], s) == [] and scene.unused("从 2 米高掉下来", [], s) == ["2 米"]


def test_a_width_at_both_ends_is_not_the_size_of_the_plate():
    assert not {"width", "height"} & set(card.parse("上下各 6 毫米夹住"))
    assert card.parse("一块 10 厘米的玻璃板")["width"]["value"] == pytest.approx(.1)


def test_an_everyday_name_of_a_material_is_understood():
    assert card.check_said("一块玻璃板", {"material": {"value": "glass", "quote": "玻璃"}})["material"]["value"] == "soda_lime_glass"
    with pytest.raises(PeriError) as e:
        card.check_said("一块混凝土", {"material": {"value": "concrete", "quote": "混凝土"}})
    assert "scene" in e.value.message


def test_regions_joined_by_ampersand():
    X = np.array([[0., 0, 0], [1, 0, 0], [2, 0, 0]])
    assert geometry.eval_region("(x > 0.5) & (x < 1.5)", X).tolist() == [False, True, False]
    assert geometry.eval_region("(x < 0.5) | (x > 1.5)", X).tolist() == [True, False, True]
    with pytest.raises(PeriError) as e:
        geometry.eval_region("x > 0.5 & x < 1.5", X)                                     # python reads 0.5 & x first
    assert "and" in e.value.message


@pytest.mark.parametrize("why", [decks.WHY["calibration"], diagnose.WHY["calibration"]])
def test_two_calibrations_disagree_because_of_the_model_and_not_only_the_data(why):
    assert "缺的是" not in why and "一个断裂参数" in why and "作用范围" in why


def answered(ws, monkeypatch):  # noqa: F811
    r = ask.sentence(ws / "decks", ws / "cards", "a", "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板，会碎吗")
    ask.confirm(ws / "decks", "a", r["token"], "可以")
    Fake(monkeypatch, ws / "decks/a", lambda n: {"outcome": "cracked", "cracked_fraction": .1})
    return ask.run(ws / "decks", "a")


def test_the_language_model_may_object_but_not_replace_the_verdict(ws, monkeypatch):  # noqa: F811
    out = answered(ws, monkeypatch)
    other = "unresolved" if out["verdict"] == "accepted" else "accepted"
    r = ask.dissent(ws / "decks", "a", other, "按接触应力估算，边缘拉应力远超过强度，网格分辨不出来")
    assert r["verdict"] == out["verdict"] and r["answer"] == out["answer"] and r["objections"][0]["verdict"] == other
    assert "结论没有改" in r["text"] and "按接触应力估算" in r["text"] and out["text"] in r["text"]
    assert ask.result(ws / "decks", "a") == r
    for bad in ((other, "  "), ("maybe", "一条足够长的理由，说明为什么不同意"), (out["verdict"], "一条足够长的理由，但是没有任何不同的地方")):
        with pytest.raises(PeriError):
            ask.dissent(ws / "decks", "a", *bad)
    again = ask.run(ws / "decks", "a")                                                    # going on does not lose the record
    assert again["objections"] == r["objections"]


def test_there_is_nothing_to_object_to_before_an_answer(ws):  # noqa: F811
    ask.sentence(ws / "decks", ws / "cards", "a", "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板，会碎吗")
    with pytest.raises(PeriError):
        ask.dissent(ws / "decks", "a", "rejected", "一条足够长的理由，说明为什么不同意")
