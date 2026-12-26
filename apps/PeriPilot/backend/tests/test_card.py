"""One-sentence card: what the user said stays separate from what is recommended, and nothing else is guessed."""
import json
from pathlib import Path

import pytest

from peripilot import card, casespec as cs, cli, config
from peripilot.errors import PeriError
from wscase import peri

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")

ASK = "一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？"


def new(tmp_path, text, **kw):
    return card.new(tmp_path, "c", text, **kw)


@pytest.mark.parametrize("text, want", [
    (ASK, {"material": "soda_lime_glass", "width": .1, "height": .1, "crack_length": .02}),
    ("A 10 cm glass plate with a 2 cm crack, pull it apart", {"material": "soda_lime_glass", "width": .1, "height": .1, "crack_length": .02}),
    ("十厘米见方、厚五毫米的陶瓷板有裂纹，拉断", {"material": "alumina", "width": .1, "height": .1, "thickness": .005}),
    ("一块100x50x4 mm的陶瓷板，左边裂纹长15mm，以0.1 m/s拉开",
     {"material": "alumina", "width": .1, "height": .05, "thickness": .004, "crack_length": .015, "pull_speed": .1}),
    ("有机玻璃板拉断", {"material": "pmma"}),
])
def test_only_stated_values_are_attributed_to_the_user(tmp_path, text, want):
    r = new(tmp_path, text)
    assert {k: d["value"] for k, d in r["said"].items()} == pytest.approx(want) if "material" not in want else \
        {k: d["value"] for k, d in r["said"].items() if k != "material"} == pytest.approx({k: v for k, v in want.items() if k != "material"})
    assert r["said"]["material"]["value"] == want["material"]
    assert not {x["item"] for x in r["recommended"]} & set(r["said"])
    assert {x["item"] for x in r["recommended"]} | set(r["said"]) == set(card.CARD_KEYS)


@pytest.mark.parametrize("text, status, family", [
    ("子弹打穿混凝土墙", "unsupported", "impact"), ("杯子掉地上会碎吗", "unsupported", "impact"),
    ("把一根橡胶条拉长到原来的两倍", "unsupported", "large_deformation"), ("钢球撞钢板", "unsupported", "material"),
    ("混凝土梁三点弯曲断裂", "unsupported", "bending"), ("钢板上有裂纹，拉开会断吗", "unsupported", "material"),
    ("玻璃板中间有两条裂纹，拉开", "unsupported", "crack_layout"), ("帮我算一下", "unclear", None),
])
def test_other_requests_are_refused_not_mapped_to_a_template(tmp_path, text, status, family):
    r = new(tmp_path, text)
    assert (r["status"], r["family"]) == (status, family) and not list(tmp_path.iterdir())


@pytest.mark.parametrize("said", [
    {"thickness": {"value": .005, "quote": "厚5毫米"}},                      # words the user never wrote
    {"crack_length": {"value": .03, "quote": "2 厘米裂纹"}},                 # number changed
    {"material": {"value": "alumina", "quote": "玻璃"}},                     # material changed
    {"width": {"value": .1, "quote": ""}}])
def test_extraction_not_supported_by_the_users_words_is_refused(tmp_path, said):
    with pytest.raises(PeriError) as e:
        new(tmp_path, ASK, said=said)
    assert e.value.code == "SPEC_PROVENANCE"


def test_edit_changes_only_the_named_item(tmp_path):
    a = new(tmp_path, ASK)
    before = card.load(tmp_path, "c")["plan"]["values"]
    r = card.edit(tmp_path, "c", "只把厚度改成 10 毫米")
    assert r["changed"] == {"thickness": {"before": .005, "after": .01}} and r["token"] != a["token"]
    assert card.load(tmp_path, "c")["plan"]["values"] == before | {"thickness": .01}
    assert set(card.edit(tmp_path, "c", "裂纹改成 30 毫米")["changed"]) == {"crack_length"}


@REAL
def test_confirm_freezes_with_sources_and_passes_every_check(tmp_path, capsys):
    rc, out = peri(capsys, tmp_path, "card", "new", "g", ASK)
    tok = out["data"]["token"]
    rc, out = peri(capsys, tmp_path, "card", "run", "g")
    assert out["code"] == "SPEC_NOT_FROZEN"
    rc, out = peri(capsys, tmp_path, "card", "confirm", "g", "0" * 12, "--quote", "可以")
    assert out["code"] == "SPEC_CONFIRM_MISMATCH"
    rc, out = peri(capsys, tmp_path, "card", "confirm", "g", tok, "--quote", "可以")
    assert rc == 0, out
    s = cs.load(tmp_path / "specs" / "g.json")
    src = {p: (x["source"], x.get("quote")) for p, x in cs._leaves(s)}
    assert src["protected.geometry.Lx"] == ("user", "10 厘米")
    assert src["protected.geometry.Lz"] == ("recommended_confirmed", "可以")
    assert src["protected.material.E"] == ("recommended_confirmed", "可以")
    assert src["protected.precrack"][0] == "recommended_confirmed"       # the end moved off a lattice tie
    assert s["protected"]["model"]["s0"]["status"] == "assumed"
    rc, out = peri(capsys, tmp_path, "case", "compile", "g")
    rc, out = peri(capsys, tmp_path, "case", "check", "g", out["data"]["snapshot"])
    assert rc == 0, json.dumps(out)[:2000]
