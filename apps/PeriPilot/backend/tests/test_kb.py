from peripilot import kb


def test_kb_finds_frozen_build_parameters_and_reviewed_cases():
    hits = kb.search("Critical Stretch params.get", k=5)
    assert any("damage-critical-stretch" in h["file"] for h in hits)
    hits = kb.search("Peridigm stable time step unsafe two-point", k=5)
    assert any("reviewed-cases/t0" in h["file"] or "critical-time-step" in h["file"] for h in hits)
    assert kb.search("玻璃", k=3)          # CJK bigrams (materials table aliases)
    assert kb.search("zzzqqq nothing") == []
