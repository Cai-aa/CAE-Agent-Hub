"""End-to-end tests for P2-modular 8-block YAML progressive convergence,
XML conversion, bridge API, and real local WSL Peridigm solves across all 3 benchmarks:
  1. Single-material & bi-material (rubber-mortar) elastic stress-wave bar
  2. 3D precracked plate tensile fracture (Bond Filters + Critical Stretch)
  3. 3D sphere-on-disk impact fracture (Text File 2-block + Contact SRF, and Exodus Contact_Perforation.g)
"""
from __future__ import annotations

from pathlib import Path

from starlette.testclient import TestClient

from peripilot import bridge, modular_agent as ma, modular_yaml as my
from peripilot.backends import BackendConfig, BackendManager


def _converge_by_options(draft: dict) -> dict:
    """Simulate a user clicking the first recommended option card block-by-block until 8/8 converged."""
    cur = draft
    for _ in range(12):
        qs = ma.generate_next_questions(cur)
        if not qs:
            break
        opt = qs[0]["options"][0]
        cur = my.apply_patch(cur, opt["patch"], actor="test_user", summary=opt["label"])
    return cur


def test_progressive_convergence_and_incremental_edit():
    d = my.new_draft("bar_demo", title="测试杆")
    # Blank draft waits for user's initial idea (no upfront form wall)
    assert ma.generate_next_questions(d) == []

    t1 = ma.run_modular_chat_turn(
        d,
        "建立一根 20x2x2 mm 的单材料弹性杆，粒子间距 0.5 mm，左端给 +x 方向 1 m/s 初速度，右端三向固定，算 8 us",
    )
    d = t1["draft"]
    ev1 = t1["assembled"]["evaluation"]
    assert d["blocks"]["discretization"]["geometry_kind"] == "bar_1mat"
    assert abs(d["blocks"]["discretization"]["spacing"] - 0.0005) < 1e-12
    assert abs(d["blocks"]["solver"]["final_time"] - 8e-6) < 1e-12
    assert ev1["convergence_pct"] > 0 and not ev1["ready_to_solve"]
    # Strictly ONE focused question at a time
    assert len(t1["questions"]) == 1

    # Finish remaining blocks via one-click recommendation cards
    d = _converge_by_options(d)
    asm_full = my.assemble_yaml(d)
    assert asm_full["evaluation"]["ready_to_solve"] is True
    assert asm_full["evaluation"]["convergence_pct"] == 100

    # Incremental edit: change only initial velocity to 2 m/s and verify line diff highlights it
    t2 = ma.run_modular_chat_turn(d, "只把左端初速度改成 2 m/s")
    d2 = t2["draft"]
    asm2 = t2["assembled"]
    assert asm2["added_line_count"] >= 1
    assert any("2.0" in ln["text"] and ln["state"] == "added" for ln in asm2["annotated_lines"])
    # Check material/geometry preserved
    assert d2["blocks"]["discretization"]["spacing"] == 0.0005


def test_real_solve_bimaterial_stress_wave_bar(tmp_path: Path):
    """Benchmark 1: Rubber-Mortar 2-block stress-wave bar solves cleanly on WSL Peridigm."""
    d = my.new_draft("bar2mat", title="双材料杆")
    d = ma.run_modular_chat_turn(d, "建立一根 20x2x2 mm 的橡胶和砂浆双材料弹性杆，粒子间距 0.5 mm")["draft"]
    d = _converge_by_options(d)
    chk = my.check_draft(d)
    assert chk["all_required_pass"], chk

    rec = my.run_modular_solve(tmp_path, d, np_ranks=1, timeout_s=60)
    assert rec["state"] == "verified", rec
    assert rec["returncode"] == 0
    meta = bridge.run_frames_meta(tmp_path, rec["run_id"])
    assert meta["num_nodes"] == 640
    assert meta["num_steps"] >= 2
    fr = bridge.run_frame(tmp_path, rec["run_id"], meta["num_steps"] - 1)
    assert fr["stats"]["u_max"] > 0.0


def test_real_solve_precracked_plate(tmp_path: Path):
    """Benchmark 2: 3D precracked plate with Bond Filters & Critical Stretch solves cleanly."""
    d = my.new_draft("plate_pc", title="预裂纹板")
    d = ma.run_modular_chat_turn(d, "我想做一个 3D 预裂纹板的拉伸断裂仿真")["draft"]
    # Pick standard plate geometry + steel material + critical stretch + tension
    d = _converge_by_options(d)
    # Keep a short test final_time for fast unit test execution
    d = my.apply_patch(d, {"blocks": {"solver": {"final_time": 1.0e-5}, "output": {"output_1": {"frequency": 5}}}}, summary="缩短测试终时")
    chk = my.check_draft(d)
    assert chk["all_required_pass"], chk

    rec = my.run_modular_solve(tmp_path, d, np_ranks=1, timeout_s=60)
    assert rec["state"] == "verified", rec
    meta = bridge.run_frames_meta(tmp_path, rec["run_id"])
    assert meta["has_damage"] is True
    assert meta["num_steps"] >= 2


def test_real_solve_disk_impact_points_and_exodus(tmp_path: Path):
    """Benchmark 3a & 3b: 2-block sphere-on-disk impact (Text File) + official Exodus Contact_Perforation.g."""
    # 3a: Text File 2-block disk + ball with Short Range Force Contact & Damage
    d = my.new_draft("disk_pts", title="球撞圆盘点云")
    d = ma.run_modular_chat_turn(d, "我想做一个钢球撞击脆性圆盘的 3D 冲击断裂仿真")["draft"]
    d = _converge_by_options(d)
    d = my.apply_patch(d, {"blocks": {"solver": {"final_time": 1.5e-5}, "output": {"output_1": {"frequency": 5}}}}, summary="快速测试步长")
    chk = my.check_draft(d)
    assert chk["all_required_pass"], chk

    ws1 = tmp_path / "ws_pts"
    rec1 = my.run_modular_solve(ws1, d, np_ranks=1, timeout_s=90)
    assert rec1["state"] == "verified", rec1
    meta1 = bridge.run_frames_meta(ws1, rec1["run_id"])
    assert meta1["num_nodes"] > 500
    assert meta1["has_damage"] is True
    fr1 = bridge.run_frame(ws1, rec1["run_id"], meta1["num_steps"] - 1)
    assert fr1["stats"]["u_max"] > 0.0

    # 3b: Official Exodus Contact_Perforation.g (run when PERIDIGM_ROOT contains the upstream mesh)
    if not my.LIGHT_CONTACT_G.is_file():
        return
    d_exo = my.new_draft("disk_exo", title="官方 Exodus 冲击")
    d_exo = ma.run_modular_chat_turn(d_exo, "我想基于官方 Exodus .g 网格做弹体穿孔冲击仿真")["draft"]
    d_exo = _converge_by_options(d_exo)
    # Match Contact_Perforation mm-ms-MPa unit system cleanly with short final time
    d_exo = my.apply_patch(
        d_exo,
        {
            "blocks": {
                "materials": {
                    "replace": True,
                    "items": {
                        "Projectile Material": {"model": "Elastic", "density": 2.2e-3, "bulk_modulus": 160.0e3, "shear_modulus": 79.3e3, "source": "template:Contact_Perforation"},
                        "Target Material": {"model": "Elastic", "density": 2.2e-3, "bulk_modulus": 14.9e3, "shear_modulus": 8.94e3, "source": "template:Contact_Perforation"},
                    },
                },
                "solver": {"final_time": 5.0e-3, "safety_factor": 0.8},
                "output": {"output_1": {"frequency": 20}},
            }
        },
        summary="对齐 Contact_Perforation.g 几何尺度",
    )
    ws2 = tmp_path / "ws_exo"
    rec2 = my.run_modular_solve(ws2, d_exo, np_ranks=1, timeout_s=90)
    assert rec2["state"] == "verified", rec2
    meta2 = bridge.run_frames_meta(ws2, rec2["run_id"])
    assert meta2["num_steps"] >= 2


def test_bridge_modular_endpoints(tmp_path: Path):
    cfg = BackendConfig(mode="wsl_local", workspaces_root=tmp_path / "ws", demo_packs_root=tmp_path / "packs")
    app = bridge.create_app(BackendManager(cfg))
    client = TestClient(app)

    r0 = client.get("/api/modular/starters")
    assert r0.status_code == 200 and len(r0.json()["data"]["starters"]) >= 4

    r1 = client.post("/api/workspaces/modular-studio/modular/init", json={"scenario": "disk_impact_points"})
    assert r1.status_code == 200
    data1 = r1.json()["data"]
    assert data1["draft"]["scenario_kind"] == "disk_impact_points"
    assert len(data1["questions"]) == 1

    r2 = client.post("/api/workspaces/modular-studio/modular/chat", json={"message": "确认，直接跑吧"})
    assert r2.status_code == 200
    data2 = r2.json()["data"]
    assert data2["assembled"]["evaluation"]["ready_to_solve"] is True
    assert data2["auto_solve"] is True

    r3 = client.post("/api/workspaces/modular-studio/modular/check")
    assert r3.status_code == 200
    assert r3.json()["data"]["check"]["all_required_pass"] is True

    r_prev = client.get("/api/workspaces/modular-studio/modular/preview_geometry")
    assert r_prev.status_code == 200
    geom = r_prev.json()["data"]
    assert geom is not None and geom["n_points"] > 2000 and len(geom["regions"]) == 2

    r_new = client.post("/api/modular/sessions", json={"title": "新建测试仿真"})
    assert r_new.status_code == 200
    r_list = client.get("/api/modular/sessions")
    assert r_list.status_code == 200 and len(r_list.json()["data"]) >= 2
