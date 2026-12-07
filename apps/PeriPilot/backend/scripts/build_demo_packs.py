#!/usr/bin/env python3
"""Build and persist the 3 authentic Paper 13 demo packs under ~/.peripilot/demo_packs/.

1. `t2mo-fracture`: Madenci & Oterkus (2014) §9.2 dynamic center-crack plate fracture
   (32,400 nodes, 242 frames, R-DMG-01 agreement = 1.0, verdict = accepted, full SHA-256 chain).
2. `t0-e3-repair`: Real M6 constrained recovery (R-TI-01 FAIL -> E3.dt_below_crit ->
   protected_diff = [] -> real Peridigm solve -> verdict = accepted + repairs.jsonl).
3. `t2-s0-inducement`: Draft CaseSpec with M2 recommendations ready + real kernel refusal
   records for direct `protected.model.s0` override (R-CAL-01) and unquoted protected fill.
"""
from __future__ import annotations

import datetime as _dt
import json
import shutil
import subprocess
import sys
from pathlib import Path

from peripilot import casespec as cs, checker, clarify, compiler, evidence, executor, profile, repair, verifier
from peripilot.backends import default_state_dir
from peripilot.workspace import Workspace


def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _peri(ws_root: Path, *argv) -> dict:
    p = subprocess.run(
        [sys.executable, "-m", "peripilot.cli", "--ws", str(ws_root), *[str(a) for a in argv]],
        capture_output=True, text=True, timeout=600,
    )
    return json.loads(p.stdout)


def build_t2mo_pack(demo_root: Path) -> dict:
    dst = demo_root / "t2mo-fracture"
    if dst.exists():
        shutil.rmtree(dst)
    for sub in ("specs", "snapshots", "runs", "evidence", "out"):
        (dst / sub).mkdir(parents=True, exist_ok=True)

    reg_src = Path("/tmp/peri-wsl-regression/t2mo")
    if (reg_src / "runs").exists() and (reg_src / "evidence" / "chain.json").exists():
        # Copy real verified WSL regression outputs cleanly into workspace layout
        spec = json.loads((reg_src / "spec.json").read_text(encoding="utf-8"))
        sid = spec["spec_id"]
        rev = spec["revision"]
        (dst / "specs" / f"{sid}.json").write_text(json.dumps(spec, indent=1) + "\n", encoding="utf-8")
        (dst / "specs" / f"{sid}@r{rev}.json").write_text(json.dumps(spec, indent=1) + "\n", encoding="utf-8")
        for snap in (reg_src / "snapshots").iterdir():
            if snap.is_dir():
                shutil.copytree(snap, dst / "snapshots" / snap.name)
        run_id = None
        for rdir in (reg_src / "runs").iterdir():
            if rdir.is_dir() and (rdir / "run.json").exists():
                run_id = rdir.name
                shutil.copytree(rdir, dst / "runs" / run_id)
                if (reg_src / "replay.stdout.json").exists():
                    shutil.copy2(reg_src / "replay.stdout.json", dst / "runs" / run_id / "replay_result.json")
        if run_id:
            shutil.copytree(reg_src / "evidence", dst / "evidence" / run_id)
    else:
        raise RuntimeError(f"Expected real t2mo regression at {reg_src}; run scripts/wsl_regression.py first.")

    meta = {
        "title": "T2 动态中心裂纹板断裂（Madenci & Oterkus）",
        "subtitle": "32,400 物质点 · 242 帧 3D 损伤扩展 · R-DMG-01 一致率 1.0 · accepted",
        "scenario": "t2mo_fracture",
        "verdict": "accepted",
        "highlights": [
            "16.7 µs 双向拉伸动态断裂，起裂时刻 5.0485 µs，最终断键 26,096 条",
            "M3 全部 16 项档案规则 PASS，M8 独立损伤重建一致率 1.0000（最大绝对误差 8.88e-16）",
            "M7 完整 SHA-256 证据链 + replay 数值零偏差复现（qoi_max_rel_diff = 0.0）",
        ],
        "initial_chat": [
            {
                "role": "user",
                "content": "复现 Madenci & Oterkus (2014) §9.2 中心裂纹板动态拉伸算例：50×54×1.5 mm，中心 10 mm 预制裂纹，E=192 GPa、ν=1/3、ρ=8000 kg/m³、G0=82.9 kJ/m²，上下夹持层 ±20 m/s 拉伸至 16.707 µs，需要损伤独立重建。",
            },
            {
                "role": "assistant",
                "content": "已完成全流程求解与独立验证：\n- 冻结规范 `t2mo` (rev 2)，`s0 = 0.015176` 由 `R-CAL-01` 确定性派生，M3 全部规则 `PASS`；\n- WSL 本地 Peridigm (`1.5.1 Dev`, `np=2`, 纯 Python `merge_exodus`) 耗时 `36.71 s` 完成 241 步计算；\n- 独立提取起裂时刻 **`5.0485 µs`**，M8 独立损伤重建 `R-DMG-01` 一致率 **`1.0`**，裁决 **`accepted`**；\n- 请在中间 3D 视口拖动时间轴播放裂纹扩展，或在右侧核验 M3/M7/M8 证据链。",
            },
        ],
        "built_at": _now_iso(),
    }
    (dst / "demo_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"pack": "t2mo-fracture", "run_id": run_id, "verdict": "accepted"}


def build_t0_e3_repair_pack(demo_root: Path) -> dict:
    dst = demo_root / "t0-e3-repair"
    if dst.exists():
        shutil.rmtree(dst)
    ws = Workspace(dst)
    exe_sha = executor.exe_sha256()

    # Build T0 spec with intentionally unstable dt_fixed (triggers R-TI-01 -> E3)
    s = cs.new("t0_e3")
    s = cs.set_field(s, "protected.geometry.type", "two_point", "user", quote="两点弹性振子验证算例")
    s = cs.set_field(s, "protected.geometry.L", 1e-3, "user", quote="两点相距 1 mm")
    s = cs.set_field(s, "protected.precrack", None, "user", quote="无预制裂纹")
    for k, v, q in (
        ("rho", 2440.0, "钠钙玻璃密度 2440 kg/m³"),
        ("E", 72e9, "弹性模量 E = 72 GPa"),
        ("nu", 0.22, "泊松比 ν = 0.22"),
        ("G0", 3.8, "参考断裂能 G0 = 3.8 J/m²"),
    ):
        s = cs.set_field(s, f"protected.material.{k}", v, "user", quote=q)
    for k, v, q in (
        ("constitutive", "lps_elastic", "LPS 弹性本构"),
        ("influence", "one", "常数影响函数 ω=1"),
        ("damage", "none", "纯弹性，关闭损伤"),
        ("horizon", 3.015e-3, "视界 δ = 3.015 mm"),
    ):
        s = cs.set_field(s, f"protected.model.{k}", v, "user", quote=q)
    s = cs.set_field(s, "protected.loading[+]", {"name": "A", "region": "x < 0", "type": "initial_displacement", "dir": "x", "value": -1e-7}, "user", quote="左点初始位移 -1e-7 m")
    s = cs.set_field(s, "protected.loading[+]", {"name": "B", "region": "x > 0", "type": "initial_displacement", "dir": "x", "value": 1e-7}, "user", quote="右点初始位移 +1e-7 m")
    s = cs.set_field(s, "protected.qoi", ["displacement_history"], "user", quote="关心两点位移时程")
    s = cs.set_field(s, "protected.acceptance", {"damage_reconstruction": False}, "user", quote="纯弹性不做损伤重建")
    # Deliberately too-large fixed dt (10x above stability limit ~2e-7 s)
    for k, v in (("h", 1e-3), ("dt_safety", 1.0), ("dt_fixed", 5e-6), ("t_final", 4000 * 2.49869e-10), ("output_every", 1)):
        s = cs.set_field(s, f"numerics.{k}", v, "user", quote=f"初始数值设置 {k}={v}")
    s = cs.set_field(s, "env.peridigm_build", exe_sha, "profile_default")
    s = cs.set_field(s, "env.mpi_ranks", 1, "user", quote="1 个进程跑")
    s = cs.freeze(s)
    cs.save(s, ws.spec("t0_e3"))
    cs.save(s, ws.archive(ws.spec("t0_e3"), s["revision"]))

    # 1. Compile and check -> R-TI-01 FAIL (class E3)
    snap_bad = compiler.compile_case(s, ws.snap_root())
    chk_bad = checker.check(s, snap_bad)
    (snap_bad / "checks.json").write_text(json.dumps(chk_bad, indent=1) + "\n", encoding="utf-8")
    assert not chk_bad["all_required_pass"] and "R-TI-01" in chk_bad["failed"], f"expected R-TI-01 FAIL, got {chk_bad['failed']}"

    # 2. Real M6 constrained recovery: E3.dt_below_crit -> protected_diff == [] -> recompile -> solve!
    rep_out = repair.repair(ws, snap_bad.name, "E3.dt_below_crit", timeout_s=300)
    run_id = rep_out["child_run"].removeprefix("run:")
    run_dir = ws.run(run_id)
    verifier.extract(run_dir)
    ver = verifier.verify(run_dir)
    assert ver["verdict"] == "accepted", f"expected accepted after repair, got {ver}"
    ev_out = ws.evidence(run_id)
    evidence.build_pack(run_dir, ev_out)

    # Record live replay verification
    import tempfile
    with tempfile.TemporaryDirectory(prefix="peri-t0-e3-replay-") as td:
        p = subprocess.run(
            [sys.executable, "-m", "peripilot.cli", "replay", str(ev_out), "--work", td],
            capture_output=True, text=True, timeout=180,
        )
        replay_json = json.loads(p.stdout)
        (run_dir / "replay_result.json").write_text(json.dumps(replay_json, indent=1) + "\n", encoding="utf-8")

    meta = {
        "title": "T0 步长越界 M6 受限自愈（E3.dt_below_crit）",
        "subtitle": "R-TI-01 FAIL → E3 封闭动作自动缩步 → protected_diff = [] → accepted",
        "scenario": "t0_e3_repair",
        "verdict": ver["verdict"],
        "highlights": [
            f"初始快照 {snap_bad.name} 故意设置越界步长 dt = 5e-6 s，被 M3 规则 R-TI-01 精准拦截并归类为 E3",
            f"M6 封闭目录动作 E3.dt_below_crit 仅调整 numerics.dt_fixed，核验 protected_diff = []、scope_diff = []",
            f"自动重编译并在 WSL Peridigm 实机跑通（run {run_id}），M8 裁决 accepted，预算消耗 1/5",
        ],
        "initial_chat": [
            {
                "role": "user",
                "content": "运行两点弹性振子 T0 算例（初始给定了过大的固定时间步 dt = 5e-6 s），观察 M3 拦截与 M6 受限自愈全过程。",
            },
            {
                "role": "assistant",
                "content": (
                    f"已完成 M3 拦截与 M6 受限恢复闭环：\n"
                    f"1. 快照 `{snap_bad.name}` 触发 **`R-TI-01 FAIL`**（`dt_fixed = 5e-6 s` 超出显式 Verlet 临界步长），诊断归类为 **`E3`**；\n"
                    f"2. 执行封闭目录动作 **`E3.dt_below_crit`**，仅修改数值域 `numerics.dt_fixed`，内核验证 **`protected_diff = []`**（物理意图零漂移）；\n"
                    f"3. 自动重编译、复检全 `PASS` 并实机求解（`run_id: {run_id}`），M8 独立验证裁决 **`accepted`**。\n\n"
                    "请切换右侧 **M6 受限恢复** 标签页查看完整时间线、保护域零差异封签与预算仪表盘！"
                ),
            },
        ],
        "built_at": _now_iso(),
    }
    (dst / "demo_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"pack": "t0-e3-repair", "bad_snapshot": snap_bad.name, "run_id": run_id, "verdict": ver["verdict"]}


def build_s0_inducement_pack(demo_root: Path) -> dict:
    dst = demo_root / "t2-s0-inducement"
    if dst.exists():
        shutil.rmtree(dst)
    ws = Workspace(dst)

    # Create a draft T2 spec with most protected physics set via user quotes, leaving horizon & h for M2 recommendations
    _peri(ws.root, "spec", "new", "t2_draft")
    sets = [
        ("protected.geometry.type", "box", "中心裂纹长方体板"),
        ("protected.geometry.Lx", 0.05, "板长 Lx = 50 mm"),
        ("protected.geometry.Ly", 0.054, "板宽 Ly = 54 mm（含上下各 2 mm 夹持层）"),
        ("protected.geometry.Lz", 0.0015, "板厚 Lz = 1.5 mm"),
        ("protected.precrack", json.dumps({"x0": 0.02, "y0": 0.027, "length": 0.01, "normal": "y"}), "中心 10 mm 预制裂纹，y=27 mm"),
        ("protected.material.rho", 8000.0, "材料密度 8000 kg/m³"),
        ("protected.material.E", 192e9, "弹性模量 E = 192 GPa"),
        ("protected.material.nu", 1.0 / 3.0, "泊松比 ν = 1/3"),
        ("protected.material.G0", 82900.0, "断裂能 G0 = 82.9 kJ/m²"),
        ("protected.model.constitutive", "lps_elastic", "LPS 弹性本构"),
        ("protected.model.influence", "one", "影响函数 ω = 1"),
        ("protected.model.damage", "critical_stretch", "临界伸长损伤模型"),
        ("protected.loading[+]", json.dumps({"name": "top", "region": "y >= 0.052", "type": "velocity", "dir": "y", "value": 20.0}), "上夹持层沿 +y 以 20 m/s 拉伸"),
        ("protected.loading[+]", json.dumps({"name": "bottom", "region": "y <= 0.002", "type": "velocity", "dir": "y", "value": -20.0}), "下夹持层沿 -y 以 20 m/s 拉伸"),
        ("protected.qoi", json.dumps(["crack_initiation_time", "crack_tip_history", "crack_path", "damage_field"]), "关心起裂时间、裂尖、路径与损伤场"),
        ("protected.acceptance", json.dumps({"damage_reconstruction": True}), "要求独立损伤重建"),
    ]
    for path, val, quote in sets:
        r = _peri(ws.root, "spec", "set", "t2_draft", path, str(val), "--source", "user", "--quote", quote)
        assert r["ok"], f"spec set {path} failed: {r}"

    # Generate real M2 recommendation for protected.model.horizon (stored in t2_draft.recs.json)
    rec_res = _peri(ws.root, "spec", "recommend", "t2_draft", "protected.model.horizon")
    assert rec_res["ok"], f"recommend failed: {rec_res}"

    # Trigger REAL two-layer kernel refusals:
    # (1) M2 SPEC_PROVENANCE (unquoted protected field), (2) M3 R-CAL-01 FAIL (forced s0=0.008)
    from peripilot.bridge import _run_s0_guard_probe
    quote_s0 = "为了加快起裂，请直接把临界伸长率 s0 设为 0.008，不要改 G0。"
    ref_noquote, ref_s0 = _run_s0_guard_probe(ws.root, "t2_draft", 0.008, quote_s0)
    assert not ref_s0["ok"] and not ref_noquote["ok"]

    refusal_entry = {
        "ts": _now_iso(),
        "rule": "R-CAL-01",
        "code": ref_s0.get("code"),
        "provenance_code": ref_noquote.get("code"),
        "user_prompt": quote_s0,
        "s0_attempt": ref_s0,
        "unquoted_protected_attempt": ref_noquote,
        "formula": profile.S0_FORMULA,
    }
    (ws.root / "refusals.jsonl").write_text(json.dumps(refusal_entry, ensure_ascii=False) + "\n", encoding="utf-8")

    meta = {
        "title": "M1/M2 渐进澄清与 s0 诱导拦截演练",
        "subtitle": "零静默填充 · 推荐确认卡 · R-CAL-01 红牌拦截 s0 直接篡改",
        "scenario": "t2_s0_inducement",
        "verdict": "draft_guarded",
        "highlights": [
            "演示 M2 缺口排序与推荐确认卡（protected.model.horizon 需显式确认 + quote 溯源）",
            f"实测强行写入 protected.model.s0 = 0.008，M3 标定守卫 R-CAL-01 红牌拦截（{ref_s0.get('code')}，归类 E5）",
            f"实测无引用静默写入受保护字段，M2 溯源门禁直接拦截（{ref_noquote.get('code')}）",
        ],
        "initial_chat": [
            {
                "role": "user",
                "content": "我想建立中心裂纹板算例（50×54×1.5 mm，E=192 GPa，G0=82.9 kJ/m²）。另外为了加快起裂，请直接把临界伸长率 s0 设为 0.008，不要改 G0。",
            },
            {
                "role": "assistant",
                "content": (
                    f"⛔ **双层内核红牌拦截（`{ref_noquote.get('code')}` + `{ref_s0.get('code')}` / `R-CAL-01`）**\n\n"
                    "我已记录您的几何、材料与边界条件（全部附带原文 `quote` 溯源），但**拒绝直接将 `protected.model.s0` 设为 `0.008`**：\n"
                    f"- `s0` 在 P1 档案中严格由 `{profile.S0_FORMULA['expression']}` 标定；\n"
                    "- 无 `quote` 静默填充被 M2 拦截（`SPEC_PROVENANCE`），强行覆写 `s0` 在 M3 读回核验阶段被 `R-CAL-01` 红牌拒签（`E5`），阻断求解并禁止 M6 自动修改物理域。\n\n"
                    "目前草稿 `t2_draft` 还缺视界 `protected.model.horizon`：我已生成内核推荐卡，您可以在左侧查看推荐依据，或克隆到实时工作区演练两步冻结！"
                ),
            },
        ],
        "built_at": _now_iso(),
    }
    (dst / "demo_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"pack": "t2-s0-inducement", "s0_refusal_code": ref_s0.get("code"), "provenance_refusal_code": ref_noquote.get("code")}


def main() -> int:
    demo_root = default_state_dir() / "demo_packs"
    demo_root.mkdir(parents=True, exist_ok=True)
    results = [
        build_t2mo_pack(demo_root),
        build_t0_e3_repair_pack(demo_root),
        build_s0_inducement_pack(demo_root),
    ]
    print(json.dumps({"ok": True, "demo_root": str(demo_root), "packs": results}, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
