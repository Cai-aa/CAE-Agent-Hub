"""The one-sentence entry on the main line: the scene of a card has the physics of the card's own deck."""
from pathlib import Path

import pytest

from peripilot import card, card_scene, casespec as cs, compiler, config, contract as C, scene

REAL = pytest.mark.skipif(not Path(config.PERIDIGM_BIN).is_file(), reason="needs a Peridigm binary (PERIDIGM_BIN)")
CASES = {"plate": "一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？", "ball": "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板",
         "corner": "一块60x40x8毫米的玻璃从1米高掉下来，角先着地", "flat": "一块60x42x8毫米的玻璃平着从1米高掉下来"}


@REAL
@pytest.mark.parametrize("name", CASES)
def test_card_and_scene_give_the_same_contract(tmp_path, name):
    r = card.new(tmp_path, "c", CASES[name])
    s = cs.freeze(card.confirm(tmp_path, "c", r["token"], "可以", tmp_path / "l.json"))
    a = C.read(compiler.compile_case(s, tmp_path / "snap") / "input.yaml")
    sc, grid = card_scene.from_spec(s)
    scene.build(scene.check(sc), tmp_path / "s", grid)
    b = C.read(tmp_path / "s/input.yaml")
    assert C.compare(a, b) == []
    assert (a["numerics"]["points"], a["numerics"]["h"], a["numerics"]["t_final"]) == (b["numerics"]["points"], b["numerics"]["h"], b["numerics"]["t_final"])


def test_a_side_that_fits_keeps_its_size():
    b = lambda **k: {"name": "b", "shape": "box", "size": [.07, .03, .008], "crack": None, **k}
    assert (2 * scene.lattice(b(), .002)[1]).tolist() == pytest.approx([.07, .03, .008])
    assert round(2 * scene.lattice(b(crack={"from": "left"}), .002)[1][0] / .002) % 2 == 0           # a crack plane needs even rows
