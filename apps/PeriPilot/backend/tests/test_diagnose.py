"""Diagnostic cases change one thing, pass the pre-run rules, and never touch the physics."""
from pathlib import Path

import pytest

from peripilot import card, casespec as cs, checker, compiler, config, diagnose as dg
from peripilot.errors import PeriError

CASES = {"plate": "一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？", "ball": "一颗直径12毫米的钢球以20m/s撞击一块40x40x6毫米的玻璃板",
         "drop": "一块60x40x8毫米的玻璃从1米高掉下来，角先着地"}


@pytest.fixture(scope="module", params=CASES)
def parent(request, tmp_path_factory):
    if not Path(config.PERIDIGM_BIN).is_file():
        pytest.skip("needs a Peridigm binary (PERIDIGM_BIN)")       # compiling records its hash
    d = tmp_path_factory.mktemp("dg")
    r = card.new(d, "c", CASES[request.param])
    return request.param, cs.freeze(card.confirm(d, "c", r["token"], "可以", d / "l.json"))


def actions(name):
    return ("time_step", "longer", "spacing") if name == "plate" else tuple(dg.ALLOWED)


def test_children_pass_the_rules_and_keep_the_physics(parent, tmp_path):
    name, s = parent
    for a in actions(name):
        c = dg.derive(s, a)
        changed = {p for p, v in dg._values(c).items() if dg._values(s).get(p) != v}
        assert changed == ({"protected.striker.offset"} if a == "nudge" else dg.ALLOWED[a] if a == "calibration" else
                           {"protected.contact.radius"} if a == "spacing" and name != "plate" else set())
        snap = compiler.compile_case(c, tmp_path)
        with dg.fixed_horizon(a):
            rep = checker.check(c, snap)
        assert rep["all_required_pass"], (a, [r for r in rep["results"] if r["status"] not in ("PASS", "N/A")])
    assert cs.value(dg.derive(s, "spacing"), "protected.model.horizon") == cs.value(s, "protected.model.horizon")


def test_a_diagnostic_that_changes_physics_is_an_error(parent):
    _, s = parent
    bad = cs.set_field({**s, "status": "draft"}, "protected.material.E", 1e9, "user", quote="x")
    with pytest.raises(PeriError) as e:
        dg.only_allowed(s, bad, "time_step")
    assert e.value.code == "REPAIR_PROTECTED_DIFF"


def test_impact_only_actions_do_not_apply_to_a_plate(parent):
    name, s = parent
    if name == "plate":
        with pytest.raises(PeriError):
            dg.derive(s, "nudge")


def test_report_names_the_change_that_broke_the_conclusion():
    f = {"scene": "drop", "verdict": "accepted", "failed": [], "speed_in_m_s": 5.4, "speed_out_m_s": 1.0, "passed_through": False,
         "first_damage_s": 1e-5, "large_pieces": 2, "cracked_fraction": .06}
    r = dg.trust.assess(dg.claim(f), lambda a: {"outcome": "cracked" if a == "nudge" else "broken", "cracked_fraction": .05})
    assert r["verdict"] == "unresolved" and r["unstable"] == "nudge"
    t = dg.text(dg.quantity(f), r)
    assert "无法确定" in t and "错开" in t and "变了" in t


FACTS = {"scene": "drop", "verdict": "accepted", "failed": [], "speed_in_m_s": 5.4, "speed_out_m_s": 1.0, "passed_through": False,
         "first_damage_s": 1e-5, "large_pieces": 1, "cracked_fraction": .09}


def test_half_a_plate_crushed_is_not_called_whole():
    from peripilot.explain import grade
    assert grade(FACTS) == "cracked" and grade(FACTS | {"cracked_fraction": .48}) == "crushed"


def test_a_stable_outcome_survives_an_unstable_number():
    r = dg.trust.assess(dg.claim(FACTS), lambda a: {"outcome": "cracked", "cracked_fraction": .22 if a == "calibration" else .09}, 5)
    assert r["verdict"] == "accepted" and r["parts"]["cracked_fraction"]["verdict"] == "unresolved" and len(r["actions"]) == 4
    t = dg.text(dg.quantity(FACTS), r)
    assert "不能给出一个数" in t and "9% 到 22%" in t


def test_an_unfinished_run_is_replaced_by_the_longer_one_and_checked_again(parent):
    name, s = parent
    if name != "drop":
        return
    hurried = FACTS | {"speed_out_m_s": -1.6, "large_pieces": 2}
    seen = []

    def run(child):
        seen.append(child["spec_id"])
        assert dg.cs.value(child, "protected.model.horizon") == dg.cs.value(s, "protected.model.horizon")
        return FACTS
    r = dg.verify(s, hurried, run, 5)
    assert r["verdict"] == "accepted" and r["case"].endswith("-longer") and len(r["earlier"]) == 1 and len(seen) == 5
    assert "不够久" in dg.text(dg.quantity(hurried), r)
    assert dg.verify(s, hurried, run, 1)["verdict"] == "rejected"           # no budget left to check the replacement
