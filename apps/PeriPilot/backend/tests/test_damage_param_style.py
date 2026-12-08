"""Damage parameter style switch (PERIPILOT_DAMAGE_PARAM_STYLE) for Peridigm builds that split Critical Stretch."""
import pytest
import yaml

import cases
from peripilot import compiler, config, modular_agent as ma, modular_yaml as my, profile


@pytest.fixture
def style(monkeypatch):
    def set_(value, compression=None):
        monkeypatch.setenv("PERIPILOT_DAMAGE_PARAM_STYLE", value)
        if compression is None:
            monkeypatch.delenv("PERIPILOT_CRITICAL_STRETCH_COMPRESSION", raising=False)
        else:
            monkeypatch.setenv("PERIPILOT_CRITICAL_STRETCH_COMPRESSION", str(compression))
    return set_


def test_default_is_upstream(monkeypatch):
    monkeypatch.delenv("PERIPILOT_DAMAGE_PARAM_STYLE", raising=False)
    assert config.damage_param_style() == "standard"
    assert profile.critical_stretch_params(1e-3) == {"Critical Stretch": 1e-3}


def test_split_params_and_readback(style):
    style("split")
    p = profile.critical_stretch_params(2e-4)
    assert p == {"Critical Stretch_tension": 2e-4, "Critical Stretch_compression": -1e30}
    assert profile.read_critical_stretch(p) == 2e-4
    assert profile.read_critical_stretch({"Critical Stretch": 3e-4}) == 3e-4
    style("split", compression=-0.01)
    assert profile.critical_stretch_params(2e-4)["Critical Stretch_compression"] == -0.01


def test_unknown_style_is_refused(style):
    style("tension-only")
    with pytest.raises(ValueError):
        profile.critical_stretch_params(1e-3)


@pytest.mark.parametrize("value", ["standard", "split"])
def test_p1_compile_and_readback(style, value, tmp_path):
    style(value)
    s = cases.t2()
    snap = compiler.compile_case(s, tmp_path / "snaps")
    dm = yaml.safe_load((snap / "input.yaml").read_text())["Peridigm"]["Damage Models"]["Damage"]
    s0 = s["protected"]["model"]["s0"]["value"]
    if value == "split":
        assert "Critical Stretch" not in dm
        assert dm["Critical Stretch_tension"] == pytest.approx(s0) and dm["Critical Stretch_compression"] == -1e30
    else:
        assert dm["Critical Stretch"] == pytest.approx(s0)
    assert compiler.readback(snap)["damage"]["s0"] == pytest.approx(s0)


def test_split_style_changes_snapshot_hash(style, tmp_path):
    s = cases.t2()
    style("standard")
    a = compiler.compile_case(s, tmp_path / "a")
    style("split")
    b = compiler.compile_case(s, tmp_path / "b")
    assert a.name != b.name          # a different deck must never reuse the other style's snapshot or run


def test_modular_yaml_uses_style(style):
    style("split")
    d = ma.run_modular_chat_turn(my.new_draft("plate_split"), "3D 预裂纹板拉伸")["draft"]
    for _ in range(12):
        qs = ma.generate_next_questions(d)
        if not qs:
            break
        d = my.apply_patch(d, qs[0]["options"][0]["patch"], actor="test_user", summary="first option")
    deck = yaml.safe_load(my.assemble_yaml(d)["yaml_text"])
    dms = deck["Peridigm"]["Damage Models"] if "Peridigm" in deck else deck["Damage Models"]
    assert dms and all("Critical Stretch_tension" in v and "Critical Stretch" not in v for v in dms.values())
