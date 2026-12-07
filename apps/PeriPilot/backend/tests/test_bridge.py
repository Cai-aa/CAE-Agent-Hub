"""Tests for the PeriPilot Desktop HTTP/SSE bridge and SolverBackend switching."""
from __future__ import annotations

import base64
from pathlib import Path

import numpy as np
from starlette.testclient import TestClient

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
