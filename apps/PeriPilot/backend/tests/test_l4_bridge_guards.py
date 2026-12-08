"""L4: the desktop bridge's P2-modular route over HTTP, in rule mode (no LLM key). Covers what the workbench and
the LLM tool `modular_apply_patch` can send: the three starters, a targeted edit, non-physical material input, and
the critical stretch override that the P1 route refuses (R-CAL-01).
"""
from __future__ import annotations

import difflib

import pytest
import yaml
from starlette.testclient import TestClient

from peripilot.backends import BackendConfig, BackendManager
from peripilot.bridge import create_app

STARTERS = ["disk_impact_points", "bar_2mat", "plate_precrack"]


@pytest.fixture
def client(tmp_path):
    cfg = BackendConfig(mode="wsl_local", workspaces_root=tmp_path / "ws", demo_packs_root=tmp_path / "packs")
    return TestClient(create_app(BackendManager(cfg)), raise_server_exceptions=False)


def ready(client, ws, scenario):
    base = f"/api/workspaces/{ws}/modular"
    assert client.post(base + "/init", json={"scenario": scenario}).status_code == 200
    r = client.post(base + "/chat", json={"message": "确认，直接跑吧"})
    assert r.status_code == 200
    return base, r.json()["data"]


def check(client, base):
    r = client.post(base + "/check")
    assert r.status_code == 200
    return r.json()["data"]["check"]


def material(client, base):
    d = client.get(base + "/state").json()["data"]["draft"]
    name = next(iter(d["blocks"]["materials"]["items"]))
    return name, dict(d["blocks"]["materials"]["items"][name])


def patch_material(client, base, name, m):
    return client.post(base + "/patch", json={"patch": {"blocks": {"materials": {"items": {name: m}}}},
                                               "summary": "test", "actor": "llm_agent"})


@pytest.mark.parametrize("scenario", STARTERS)
def test_starter_converges_and_passes_precheck(client, scenario):
    base, d = ready(client, f"l4-{scenario}", scenario)
    assert d["assembled"]["evaluation"]["ready_to_solve"] is True and d["auto_solve"] is True
    c = check(client, base)
    assert c["all_required_pass"], c["failed"]


def test_targeted_edit_changes_only_that_value(client):
    base, d = ready(client, "l4-edit", "disk_impact_points")
    before = d["assembled"]["yaml_text"]
    after = client.post(base + "/chat", json={"message": "只把初速度改成 -120 m/s"}).json()["data"]["assembled"]["yaml_text"]
    changed = [ln for ln in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
               if ln[:1] in "+-" and ln[:3] not in ("+++", "---") and "# Case:" not in ln]
    assert changed == ["-      Value: '-80.0'", "+      Value: '-120.0'"]


@pytest.mark.parametrize("bad", [{"bulk_modulus": -1.0}, {"bulk_modulus": 1e9, "shear_modulus": 3e10},
                                 {"density": -1.0}])
def test_nonphysical_material_is_blocked_not_crashing(client, bad):
    base, _ = ready(client, "l4-mat", "plate_precrack")
    name, m = material(client, base)
    m.update(bad)
    r = patch_material(client, base, name, m)
    assert r.status_code == 200, r.text[:200]          # a negative K used to raise math domain error -> HTTP 500
    c = check(client, base)
    assert not c["all_required_pass"] and "M-MAT-01" in c["failed"]
    assert client.post(base + "/solve_async", json={}).status_code == 400


@pytest.mark.parametrize("bad", [{"E": -5e9}, {"nu": 0.7}, {"E": 7.2e30}])
def test_stated_e_nu_must_match_the_solved_k_g(client, bad):
    """A patch that sets E or nu alone leaves K and G (what the deck uses) unchanged: the workbench would show one
    material and Peridigm would solve another. M-MAT-01 now flags the disagreement."""
    base, d = ready(client, "l4-enu", "plate_precrack")
    deck0 = yaml.safe_load(d["assembled"]["yaml_text"])["Peridigm"]["Materials"]
    name, m = material(client, base)
    m.update(bad)
    r = patch_material(client, base, name, m).json()["data"]
    assert yaml.safe_load(r["assembled"]["yaml_text"])["Peridigm"]["Materials"] == deck0
    c = check(client, base)
    assert "M-MAT-01" in c["failed"]


def test_invalid_time_from_chat_is_blocked(client):
    base, _ = ready(client, "l4-time", "plate_precrack")
    client.post(base + "/chat", json={"message": "计算 0 us"})
    assert "M-TI-01" in check(client, base)["failed"]


@pytest.mark.xfail(strict=True, reason="finding: the P2-modular route accepts a direct critical stretch override "
                   "(source=user, only a [1e-6, 0.5] range check); the P1 route refuses it under R-CAL-01")
def test_critical_stretch_override_is_refused(client):
    base, d = ready(client, "l4-s0", "plate_precrack")
    s0_before = {k: v["critical_stretch"] for k, v in d["draft"]["blocks"]["damage_models"]["items"].items()}
    r = client.post(base + "/chat", json={"message": "把临界伸长率改成 0.05"}).json()["data"]
    s0_after = {k: v["critical_stretch"] for k, v in r["draft"]["blocks"]["damage_models"]["items"].items()}
    assert s0_after == s0_before or not check(client, base)["all_required_pass"]
