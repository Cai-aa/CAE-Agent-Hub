"""Skills reference only existing rules, actions and tools, and carry no thresholds (those live in code)."""
import re
from pathlib import Path

import yaml

from peripilot import checker, clarify, mcp_server, profile, repair

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
VERIFY_RULES = {"R-RUN-01", "R-RUN-02", "R-RUN-03", "R-PHY-01", "R-PHY-02", "R-PHY-03", "R-DMG-01", "R-DMG-02"}


def texts():
    return {p: p.read_text() for p in SKILLS.rglob("*.md")}


def test_four_skills_with_front_matter():
    names = set()
    for d in sorted(p for p in SKILLS.iterdir() if p.is_dir()):
        t = (d / "SKILL.md").read_text()
        fm = yaml.safe_load(t.split("---")[1])
        assert fm["name"] == d.name and len(fm["description"]) > 40
        names.add(d.name)
    assert names == {"peridigm-fracture", "pd-model-profile", "pd-diagnosis", "pd-postprocess"}
    assert len(list((SKILLS / "peridigm-fracture" / "stages").glob("*.md"))) == 10


def test_references_exist():
    rules = {r.id for r in checker.RULES} | VERIFY_RULES | {repair.REPAIR_RULE}
    for p, t in texts().items():
        for r in re.findall(r"R-[A-Z]+-\d\d", t):
            assert r in rules, (p, r)
        for a in re.findall(r"`(E\d\.[a-z_]+)`", t):
            assert a in repair.CATALOG, (p, a)
        for tool in re.findall(r"peri_[a-z_]+", t):
            assert tool in mcp_server.TOOLS or tool.rstrip("_") in {"peri_spec_new/set/show/gaps/recommend/freeze/revise/diff"}, (p, tool)


def _number_forms(x):
    return {repr(x), f"{x:g}", f"{x:.3g}"}


def test_no_threshold_values_in_skills():
    consts = [*profile.M_RANGE, profile.SHELL_CLEARANCE, profile.MIN_OUTPUTS, profile.DAMAGE_AGREEMENT_MIN,
              profile.DAMAGE_CRACK_THRESHOLD, clarify.M_TARGET, clarify.POINTS_ACROSS, clarify.DT_SAFETY_DEFAULT,
              clarify.DT_PER_PERIOD, clarify.TARGET_OUTPUTS, clarify.RANKS_SMALL_N, repair.DT_CRIT_FRACTION]
    # small integers (stage numbers, counts) are too generic to attribute; every other constant must not appear
    forms = {f for f in set().union(*(_number_forms(float(c)) for c in consts)) if not (float(f).is_integer() and float(f) < 10)}
    for p, t in texts().items():
        nums = set(re.findall(r"(?<![\w.\-])\d+(?:\.\d+)?(?:e-?\d+)?(?![\w.])", t))
        hit = {n for n in nums for f in forms if float(n) == float(f)}
        assert not hit, (p, hit)
