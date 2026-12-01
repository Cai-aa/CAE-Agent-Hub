"""
悬臂梁演示：MxSim.Mechanical 端到端验证

模型：
  钢梁，长 200mm，截面 10×10mm
  左端固定（encastre），右端集中力 1000N 向下（Z 方向）

Euler-Bernoulli 解析解：
  δ_tip = F·L³ / (3·E·I) = 1000 × 200³ / (3 × 210000 × 833.33) = 15.238 mm
  σ_max = M·c / I = (1000×200) × 5 / 833.33 = 1200 MPa (固定端根部)

运行方式：
  python examples/cantilever_demo.py

前提：
  - MxSim.Mechanical 安装在 E:\\MxSim.Mechanical
  - 或设置环境变量 MXSIM_ROOT=<安装路径>
  - 安装依赖: pip install -e .
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

# 允许从源码树直接运行
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mxsim_mcp.environment import detect_mxsim
from mxsim_mcp.file_format import CantileverParams, cantilever_analytical, generate_cantilever_mx, write_mx_file
from mxsim_mcp.launcher import run_solver_sync, inspect_job_files
from mxsim_mcp.postprocessing import extract_results, format_result_summary


def main() -> None:
    print("=" * 60)
    print("MxSim.Mechanical 悬臂梁演示")
    print("=" * 60)

    # ── 1. 检测安装 ──────────────────────────────────────────────
    print("\n[1/5] 检测 MxSim.Mechanical 安装...")
    info = detect_mxsim()
    if not info["found"]:
        print("❌ 未找到 MxSim.Mechanical！")
        for w in info["warnings"]:
            print(f"   {w}")
        print("\n请设置环境变量 MXSIM_ROOT=<安装路径> 后重试。")
        sys.exit(1)

    print(f"   ✅ 安装目录: {info['root']}")
    print(f"   ✅ 求解器:   {info['solver_exe']}")
    print(f"   ✅ 版本:     {info.get('version', '未知')}")
    print(f"   ✅ 许可证:   剩余 {info.get('license_days', '?')} 天")
    if info["warnings"]:
        for w in info["warnings"]:
            print(f"   ⚠️  {w}")

    # ── 2. 解析解 ─────────────────────────────────────────────────
    params = CantileverParams(
        length=200.0,
        width=10.0,
        height=10.0,
        E=210000.0,
        nu=0.3,
        rho=7.85e-9,
        tip_load=1000.0,
        mesh_size=2.0,
    )

    print("\n[2/5] 计算解析解...")
    analytical = cantilever_analytical(params)
    print(f"   δ_tip (解析) = {analytical['tip_displacement_mm']:.4f} mm")
    print(f"   σ_max (解析) = {analytical['max_stress_MPa']:.2f} MPa")
    print(f"   I = {analytical['moment_of_inertia_mm4']:.2f} mm⁴")

    # ── 3. 生成 .mx 文件 ──────────────────────────────────────────
    print("\n[3/5] 生成 .mx 输入文件...")
    work_dir = Path(tempfile.mkdtemp(prefix="mxsim_cantilever_"))
    mx_path = work_dir / "cantilever.mx"

    content = generate_cantilever_mx(params)
    write_mx_file(content, str(mx_path))
    print(f"   ✅ 文件路径: {mx_path}")
    print(f"   ✅ 文件大小: {mx_path.stat().st_size:,} 字节")
    print(f"   ✅ 工作目录: {work_dir}")

    # ── 4. 运行求解器 ─────────────────────────────────────────────
    print("\n[4/5] 运行 MxSim.exe 求解（线性静态）...")
    print("   （等待求解完成，可能需要 30-120 秒）")

    result = run_solver_sync(mx_path, working_dir=work_dir, timeout=300)

    print(f"   退出码: {result['exit_code']}")
    print(f"   耗时:   {result['runtime_seconds']:.1f} 秒")
    print(f"   日志:   {result.get('log_file', '未生成')}")

    if not result["success"]:
        print("\n❌ 求解失败！")
        prog = result.get("progress", {})
        for err in prog.get("errors", []):
            print(f"   {err}")
        # 打印日志尾部帮助诊断
        job_info = inspect_job_files(work_dir, "cantilever", tail_lines=20)
        if job_info.get("mxdat_tail"):
            print("\n--- .mxdat 末尾 ---")
            for line in job_info["mxdat_tail"]:
                print(f"  {line}")
        sys.exit(1)

    print("   ✅ 求解完成！")
    prog = result.get("progress", {})
    if prog.get("warnings"):
        print(f"   ⚠️  {len(prog['warnings'])} 个警告")

    # ── 5. 结果提取和验证 ──────────────────────────────────────────
    print("\n[5/5] 提取结果并与解析解对比...")
    ext = extract_results(str(work_dir), "cantilever")

    print(format_result_summary(ext))

    if ext.get("displacement"):
        d = ext["displacement"]
        ref = analytical["tip_displacement_mm"]
        if isinstance(d, dict) and d.get("max_mm") is not None:
            fem_disp = d["max_mm"]
            error_pct = abs(fem_disp - ref) / ref * 100
            dof_name = d.get("dof_label", "?")
            print(f"\n   📐 FEM 最大位移 (节点 {d.get('node','?')}, {dof_name}方向):")
            print(f"      FEM 值:     {fem_disp:.4f} mm")
            print(f"      解析参考:   {ref:.4f} mm")
            print(f"      差异:       {error_pct:.2f}%")
            if error_pct < 5.0:
                print("   ✅ FEM 收敛正常，与解析参考偏差 < 5%！")
            else:
                print("   ⚠️  偏差超过 5%。位移驱动分析，可增大网格密度验证应力。")
        else:
            print(f"   位移结果: {d}")
    else:
        print("\n   ⚠️  未能从 .msg 提取位移数据。")
        print(f"   作业输出目录: {work_dir}")

    print("\n" + "=" * 60)
    print(f"演示完成。工作目录: {work_dir}")
    print("=" * 60)


if __name__ == "__main__":
    main()
