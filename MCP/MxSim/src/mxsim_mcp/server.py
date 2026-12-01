"""
MxSim.Mechanical MCP 服务器

通过 FastMCP 向 AI 客户端（Codex、Claude Code 等）暴露 MxSim.Mechanical 控制工具。

工作流程（典型）：
  1. mxsim_detect                — 检测软件和许可证
  2. mxsim_write_cantilever_model — 生成 .mx 输入文件（或通过 GUI 准备）
  3. mxsim_run_solver            — 运行求解
  4. mxsim_inspect_job_files     — 查看求解日志
  5. mxsim_extract_results       — 提取数值结果
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env")
except ImportError:
    pass

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent

from .environment import detect_mxsim
from .launcher import (
    inspect_job_files,
    run_distrans,
    run_solver_async,
)
from .file_format import (
    CantileverParams,
    cantilever_analytical,
    generate_cantilever_mx,
    write_mx_file,
)
from .postprocessing import (
    extract_results,
    format_result_summary,
    parse_mxdat_log,
)


INSTRUCTIONS = """
You are controlling MxSim.Mechanical through MCP.

MxSim.Mechanical is an implicit FEM solver (version 2.0.3.0).
Input format: .mx text files (similar to Abaqus .inp, uses *keyword syntax).
Solver executable: MxSim.exe (headless, no GUI required).

Typical workflow:
  1. mxsim_detect            — verify installation and license
  2. mxsim_write_cantilever  — generate a .mx input file for a cantilever beam
     (or supply your own .mx file)
  3. mxsim_run_solver        — run MxSim.exe on the .mx file
  4. mxsim_inspect_job_files — read solver log (.mxdat) for diagnostics
  5. mxsim_extract_results   — parse result files

Always set a dedicated working directory per job.
Check mxsim_inspect_job_files if a job reports errors.
Do not submit a job before confirming mxsim_detect finds the installation.
"""

mcp = FastMCP("mxsim-mcp-server", instructions=INSTRUCTIONS)


def _j(data: Any) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False)


# ─── 工具定义 ─────────────────────────────────────────────────────────────────

@mcp.tool()
def mxsim_detect() -> dict[str, Any]:
    """
    检测 MxSim.Mechanical 安装目录、版本号和许可证状态。

    返回 found、root、solver_exe、version、license_days 等字段。
    运行任何其他工具前请先调用此工具确认软件可用。
    """
    return detect_mxsim()


@mcp.tool()
def mxsim_session_status() -> dict[str, Any]:
    """
    返回当前 MCP 会话状态：工作目录、MxSim 安装状态。
    """
    info = detect_mxsim()
    return {
        "mxsim_found": info["found"],
        "mxsim_root": info.get("root"),
        "mxsim_version": info.get("version"),
        "license_days": info.get("license_days"),
        "cwd": os.getcwd(),
        "mxsim_runs_dir": os.environ.get("MXSIM_MCP_RUNS_DIR", ""),
    }


@mcp.tool()
def mxsim_write_cantilever_model(
    output_path: str,
    length: float = 200.0,
    width: float = 10.0,
    height: float = 10.0,
    E: float = 210000.0,
    nu: float = 0.3,
    rho: float = 7.85e-9,
    tip_load: float = 1000.0,
    mesh_size: float = 2.0,
) -> dict[str, Any]:
    """
    生成悬臂梁静力分析 .mx 输入文件并保存到 output_path。

    参数（单位：mm, MPa, N）：
      output_path : 保存路径（需含 .mx 扩展名）
      length      : 梁长度（默认 200 mm）
      width       : 截面宽度（默认 10 mm）
      height      : 截面高度（默认 10 mm）
      E           : 杨氏模量（默认 210000 MPa 钢材）
      nu          : 泊松比（默认 0.3）
      rho         : 密度（默认 7.85e-9 t/mm³）
      tip_load    : 右端集中力 Z 方向（默认 1000 N，向下）
      mesh_size   : 目标网格尺寸（默认 2.0 mm）

    返回文件路径和解析解（供后续验证）。
    """
    params = CantileverParams(
        length=length, width=width, height=height,
        E=E, nu=nu, rho=rho,
        tip_load=tip_load, mesh_size=mesh_size,
    )
    content = generate_cantilever_mx(params)
    saved = write_mx_file(content, output_path)
    analytical = cantilever_analytical(params)

    return {
        "success": True,
        "mx_file": saved,
        "analytical_solution": analytical,
        "mesh_note": f"结构化 C3D8 网格，目标尺寸 {mesh_size} mm",
    }


@mcp.tool()
def mxsim_analytical_solution(
    length: float = 200.0,
    width: float = 10.0,
    height: float = 10.0,
    E: float = 210000.0,
    tip_load: float = 1000.0,
) -> dict[str, Any]:
    """
    计算悬臂梁的 Euler-Bernoulli 解析解（不运行 FEM）。

    用于验证 FEM 结果的基准。
    单位：mm, MPa, N。
    """
    params = CantileverParams(
        length=length, width=width, height=height, E=E, tip_load=tip_load
    )
    return cantilever_analytical(params)


@mcp.tool()
async def mxsim_run_solver(
    mx_file: str,
    working_dir: str | None = None,
    timeout: float = 3600.0,
) -> CallToolResult:
    """
    运行 MxSim.exe 求解 .mx 输入文件（无头，无需 GUI）。

    参数：
      mx_file     : .mx 文件绝对路径
      working_dir : 输出目录（默认与 mx_file 同目录）
      timeout     : 最长等待秒数（默认 3600）

    返回求解状态、日志路径、进度和错误信息。
    大型模型求解时间较长，建议设置足够的 timeout。
    """
    result = await run_solver_async(
        mx_file,
        working_dir=working_dir,
        timeout=timeout,
    )
    text = _j(result)
    return CallToolResult(
        content=[TextContent(type="text", text=text)],
        structuredContent=result,
        isError=not result.get("success", False),
    )


@mcp.tool()
def mxsim_inspect_job_files(
    job_dir: str,
    job_name: str,
    tail_lines: int = 30,
) -> dict[str, Any]:
    """
    读取求解作业的 .mxdat 日志和 .msg 文件（不需要活动会话）。

    参数：
      job_dir    : 作业输出目录（绝对路径）
      job_name   : 作业名称（.mx 文件名不含扩展名）
      tail_lines : 返回 .mxdat 末尾行数（默认 30）

    用于诊断求解失败或检查进度。
    """
    return inspect_job_files(job_dir, job_name, tail_lines=tail_lines)


@mcp.tool()
def mxsim_extract_results(
    job_dir: str,
    job_name: str,
) -> CallToolResult:
    """
    从求解作业目录中提取结果信息。

    参数：
      job_dir  : 作业输出目录（绝对路径）
      job_name : 作业名称（.mx 文件名不含扩展名）

    当前版本解析 .mxdat 状态；数值结果提取（位移/应力）
    在确认 MxSim 结果文件格式后完善。
    """
    result = extract_results(job_dir, job_name)
    summary = format_result_summary(result)
    return CallToolResult(
        content=[TextContent(type="text", text=summary)],
        structuredContent=result,
        isError=result.get("status") == "failed",
    )


@mcp.tool()
def mxsim_run_distrans(
    preprocessing_file: str,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """
    运行 DISATrans.exe 将 MxSim GUI 前处理文件转换为 .mx 求解格式。

    参数：
      preprocessing_file : MxSim GUI 保存的前处理文件路径
      timeout            : 最长等待秒数

    当需要将 GUI 中创建的模型（.mxcae）转为可提交的 .mx 文件时使用。
    注意：前处理文件格式为 MxSim 内部二进制，需通过 DISATrans 转换。
    """
    return run_distrans(preprocessing_file, timeout=timeout)


@mcp.tool()
def mxsim_parse_log(log_file: str) -> dict[str, Any]:
    """
    解析单个 .mxdat 日志文件，提取版本、错误、警告、收敛信息。

    参数：
      log_file : .mxdat 文件绝对路径
    """
    return parse_mxdat_log(log_file)


# ─── Resources ───────────────────────────────────────────────────────────────

@mcp.resource("mxsim://installation-status")
def installation_status() -> str:
    """实时 MxSim 安装状态。"""
    try:
        info = detect_mxsim()
        return _j(info)
    except Exception as e:
        return _j({"found": False, "error": str(e)})


@mcp.resource("mxsim://agent-instructions")
def agent_instructions() -> str:
    """供 AI 客户端参考的建模指南。"""
    return INSTRUCTIONS


# ─── 入口 ─────────────────────────────────────────────────────────────────────

def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
