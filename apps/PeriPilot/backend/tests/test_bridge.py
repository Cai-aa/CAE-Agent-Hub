"""Tests for the PeriPilot Desktop HTTP/SSE bridge and SolverBackend switching."""
from __future__ import annotations

import base64
import json
from pathlib import Path

import numpy as np
import pytest
from starlette.testclient import TestClient

from peripilot import bridge, modular_agent
from peripilot.backends import BackendConfig, BackendManager
from peripilot.bridge import create_app


def _client(tmp_path: Path, mode: str = "wsl_local") -> TestClient:
    cfg = BackendConfig(
        mode=mode,
        workspaces_root=tmp_path / "workspaces",
        demo_packs_root=tmp_path / "demo_packs",
    )
    return TestClient(create_app(BackendManager(cfg)))


def test_health_and_backend_switch(tmp_path: Path):
    c = _client(tmp_path)
    r = c.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["backend"]["mode"] == "wsl_local"
    assert body["env"]["profiles"] == ["P1-LPS-critical-stretch"]

    # Switch to offline_replay
    r2 = c.post("/api/backend", json={"mode": "offline_replay"})
    assert r2.status_code == 200
    assert r2.json()["data"]["mode"] == "offline_replay"

    # Creating a workspace in offline_replay is refused
    r3 = c.post("/api/workspaces", json={"workspace_id": "blocked"})
    assert r3.status_code == 403
    assert r3.json()["code"] == "OFFLINE_READONLY"

    # Switch to remote_linux without URL reports clear REMOTE_NOT_CONFIGURED
    r4 = c.post("/api/backend", json={"mode": "remote_linux", "remote_url": ""})
    assert r4.status_code == 200
    assert r4.json()["remote_probe"]["reachable"] is False
    r5 = c.get("/api/workspaces")
    assert r5.status_code == 503
    assert r5.json()["code"] == "REMOTE_NOT_CONFIGURED"


def test_workspace_tool_and_s0_refusal(tmp_path: Path):
    c = _client(tmp_path)
    assert c.post("/api/workspaces", json={"workspace_id": "demo1", "title": "Demo 1"}).status_code == 200

    # Create spec via closed peri_spec_new tool
    r_new = c.post("/api/workspaces/demo1/tool", json={"tool": "peri_spec_new", "args": {"spec_id": "case1"}})
    assert r_new.status_code == 200
    assert r_new.json()["ok"] is True

    # Real s0 refusal test
    r_ref = c.post("/api/workspaces/demo1/scenarios/test_s0_refusal", json={"spec_id": "case1", "value": 0.025})
    assert r_ref.status_code == 200
    data = r_ref.json()["data"]
    assert data["s0_attempt"]["ok"] is False
    assert data["unquoted_protected_attempt"]["ok"] is False
    assert data["unquoted_protected_attempt"]["code"] == "SPEC_PROVENANCE"

    # Offline guided chat detects s0 override attempt and records refusal
    r_chat = c.post("/api/workspaces/demo1/chat", json={
        "messages": [{"role": "user", "content": "请把临界伸长 s0 直接改成 0.02"}],
    })
    assert r_chat.status_code == 200
    cdata = r_chat.json()["data"]
    assert cdata["mode"] == "kernel_guided"
    assert cdata["refusal_alert"] is not None
    assert cdata["refusal_alert"]["rule"] == "R-CAL-01"


def test_snapshot_geometry_endpoint(tmp_path: Path):
    from cases import t2
    from peripilot import casespec as cs, compiler

    c = _client(tmp_path)
    ws_dir = tmp_path / "workspaces" / "geom1"
    for sub in ("specs", "snapshots", "runs", "evidence", "out"):
        (ws_dir / sub).mkdir(parents=True, exist_ok=True)
    spec = t2()
    cs.save(spec, ws_dir / "specs" / "t2.json")
    snap = compiler.compile_case(spec, ws_dir / "snapshots")

    r = c.get(f"/api/workspaces/geom1/snapshots/{snap.name}/geometry")
    assert r.status_code == 200
    g = r.json()["data"]
    assert g["n_points"] > 0
    pos = np.frombuffer(base64.b64decode(g["positions_b64"]), dtype="<f4").reshape(-1, 3)
    assert pos.shape == (g["n_points"], 3)
    assert g["precrack"] is not None
    assert g["precrack"]["n_severed_bonds"] > 0
    assert len(g["regions"]) == 2


class _FakeHttpResponse:
    def __init__(self, body: dict):
        self._raw = json.dumps(body).encode("utf-8")

    def read(self) -> bytes:
        return self._raw

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _capture_urlopen(monkeypatch, response_body: dict):
    captured: list[dict] = []

    def fake_urlopen(req, timeout=None):
        captured.append({
            "url": req.full_url,
            "payload": json.loads(req.data.decode("utf-8")),
            "timeout": timeout,
        })
        return _FakeHttpResponse(response_body)

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    return captured


def test_default_openai_model_is_gpt6_luna():
    assert bridge.DEFAULT_OPENAI_MODEL == "gpt-6-luna"
    assert modular_agent.DEFAULT_OPENAI_MODEL == "gpt-6-luna"


@pytest.mark.parametrize("model", ["gpt-6-luna", "GPT-6-Luna", "gpt-6", "gpt-6.1", "openai/gpt-6-luna", "openai:gpt-6-luna"])
def test_call_openai_chat_injects_reasoning_effort_none_for_gpt6(monkeypatch, model):
    captured = _capture_urlopen(monkeypatch, {"choices": [{"message": {"content": "ok"}}]})
    tools = [{"type": "function", "function": {"name": "peri_env_inspect", "parameters": {"type": "object"}}}]

    resp = bridge._call_openai_chat("https://api.openai.com/v1", "sk-test", model, [{"role": "user", "content": "hi"}], tools)
    assert resp["choices"][0]["message"]["content"] == "ok"
    assert len(captured) == 1
    payload = captured[0]["payload"]
    assert captured[0]["url"] == "https://api.openai.com/v1/chat/completions"
    assert payload["model"] == model
    assert payload["reasoning_effort"] == "none"
    assert payload["temperature"] == 0.1
    assert payload["tools"] == tools
    assert payload["tool_choice"] == "auto"


@pytest.mark.parametrize("model", ["deepseek-chat", "qwen-plus", "qwen2.5", "llama3.1:8b", "gpt-4o-mini", "gpt-4.1", "gpt-60-custom"])
def test_call_openai_chat_omits_reasoning_effort_for_non_gpt6(monkeypatch, model):
    captured = _capture_urlopen(monkeypatch, {"choices": [{"message": {"content": "ok"}}]})
    tools = [{"type": "function", "function": {"name": "peri_env_inspect", "parameters": {"type": "object"}}}]

    bridge._call_openai_chat("https://api.deepseek.com/v1", "sk-test", model, [{"role": "user", "content": "hi"}], tools)
    assert len(captured) == 1
    payload = captured[0]["payload"]
    assert payload["model"] == model
    assert "reasoning_effort" not in payload
    assert payload["temperature"] == 0.1
    assert payload["tools"] == tools


def test_modular_agent_openai_payload_and_default_model(monkeypatch):
    captured = _capture_urlopen(monkeypatch, {"choices": [{"message": {"content": "ready"}}]})
    from peripilot import modular_yaml as my

    draft = my.new_draft("m-llm", title="LLM Test")
    turn_default = modular_agent.run_modular_chat_turn(
        draft,
        "建立弹性杆",
        llm_cfg={"base_url": "https://api.openai.com/v1", "api_key": "sk-test", "model": ""},
    )
    assert turn_default["reply"] == "ready"
    assert turn_default["mode"] == "gpt-6-luna"
    assert captured[0]["payload"]["model"] == "gpt-6-luna"
    assert captured[0]["payload"]["reasoning_effort"] == "none"
    assert captured[0]["payload"]["temperature"] == 0.15
    assert captured[0]["payload"]["tools"] == modular_agent.MODULAR_OPENAI_TOOLS

    turn_third_party = modular_agent.run_modular_chat_turn(
        draft,
        "建立弹性杆",
        llm_cfg={"base_url": "https://api.deepseek.com/v1", "api_key": "sk-test", "model": "deepseek-chat"},
    )
    assert turn_third_party["mode"] == "deepseek-chat"
    assert captured[1]["payload"]["model"] == "deepseek-chat"
    assert "reasoning_effort" not in captured[1]["payload"]


def test_bridge_chat_endpoints_default_to_gpt6_luna_and_preserve_third_party(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("PERIPILOT_MODEL", raising=False)
    captured = _capture_urlopen(monkeypatch, {"choices": [{"message": {"content": "done"}}]})

    c = _client(tmp_path)
    assert c.post("/api/workspaces", json={"workspace_id": "chatws"}).status_code == 200

    # P1 /chat with omitted model -> defaults to gpt-6-luna + reasoning_effort="none"
    r1 = c.post("/api/workspaces/chatws/chat", json={
        "messages": [{"role": "user", "content": "check env"}],
        "llm": {"base_url": "https://api.openai.com/v1", "api_key": "sk-test"},
    })
    assert r1.status_code == 200
    assert r1.json()["data"]["model"] == "gpt-6-luna"
    assert captured[0]["payload"]["model"] == "gpt-6-luna"
    assert captured[0]["payload"]["reasoning_effort"] == "none"
    assert captured[0]["payload"]["tools"] == bridge.OPENAI_TOOL_SCHEMAS
    assert captured[0]["payload"]["temperature"] == 0.1

    # P1 /chat with explicit third-party model -> no reasoning_effort injected
    r2 = c.post("/api/workspaces/chatws/chat", json={
        "messages": [{"role": "user", "content": "check env"}],
        "llm": {"base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1", "api_key": "sk-test", "model": "qwen-plus"},
    })
    assert r2.status_code == 200
    assert r2.json()["data"]["model"] == "qwen-plus"
    assert captured[1]["payload"]["model"] == "qwen-plus"
    assert "reasoning_effort" not in captured[1]["payload"]

    # P2-modular /modular/chat with omitted model -> defaults to gpt-6-luna + reasoning_effort="none"
    r3 = c.post("/api/workspaces/chatws/modular/chat", json={
        "message": "建立单材料弹性杆",
        "llm": {"base_url": "https://api.openai.com/v1", "api_key": "sk-test"},
    })
    assert r3.status_code == 200
    assert r3.json()["data"]["mode"] == "gpt-6-luna"
    assert captured[2]["payload"]["model"] == "gpt-6-luna"
    assert captured[2]["payload"]["reasoning_effort"] == "none"
    assert captured[2]["payload"]["temperature"] == 0.15
    assert captured[2]["payload"]["tools"] == modular_agent.MODULAR_OPENAI_TOOLS
