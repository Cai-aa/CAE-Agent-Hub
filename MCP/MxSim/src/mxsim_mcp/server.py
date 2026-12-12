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
from .geometry import (
    import_step,
    generate_tet10_mesh,
)
from .postprocessing import (
    extract_results,
    format_result_summary,
    parse_mxdat_log,
)
from .result_parsing import (
    read_mxdb_header,
    parse_pch_displacements,
    parse_pch_frequencies,
)
from .project import (
    create_project_file,
    load_project,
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
  6. mxsim_save_project      — save a .mxproj project record file

Always set a dedicated working directory per job.
Check mxsim_inspect_job_files if a job reports errors.
Do not submit a job before confirming mxsim_detect finds the installation.
After a successful solve, call mxsim_save_project to create a .mxproj
project record alongside the job files.
"""

try:
    # MCP v2: FastMCP 更名为 MCPServer
    from mcp.server.mcpserver import MCPServer as FastMCP
    from mcp.types import CallToolResult, TextContent
    is_mcp_v2 = True
except ImportError:
    try:
        # MCP v1 回退
        from mcp.server.fastmcp import FastMCP
        from mcp.types import CallToolResult, TextContent
        is_mcp_v2 = False
    except ImportError:
        raise RuntimeError("MCP 库未安装或版本不兼容，请运行：pip install mcp")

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
def mxsim_set_workdir(working_dir: str) -> dict[str, Any]:
    """
    设置 MCP 会话的工作目录（问题 #2 修复）。

    所有后续的 mxsim_run_solver、mxsim_inspect_job_files 等工具会使用此目录作为默认输出路径。

    参数：
      working_dir : 新的工作目录（绝对路径，必须存在）

    返回：
      success     : bool - 是否设置成功
      cwd         : str - 当前工作目录
      message     : str - 状态信息
    """
    try:
        path = Path(working_dir).resolve()
        if not path.exists():
            return {
                "success": False,
                "cwd": os.getcwd(),
                "message": f"工作目录不存在：{working_dir}"
            }
        if not path.is_dir():
            return {
                "success": False,
                "cwd": os.getcwd(),
                "message": f"路径不是目录：{working_dir}"
            }
        os.chdir(str(path))
        return {
            "success": True,
            "cwd": str(path),
            "message": f"工作目录已设置为：{path}"
        }
    except (OSError, ValueError) as e:
        return {
            "success": False,
            "cwd": os.getcwd(),
            "message": f"设置工作目录失败：{e}"
        }


@mcp.tool()
def mxsim_import_geometry(
    step_path: str,
    mesh_size: float = 3.0,
    density: float = 1.2e-9,
    E: float = 3000.0,
    nu: float = 0.35,
) -> dict[str, Any]:
    """
    导入 STEP 文件并生成 TET10（二阶四面体）网格（问题 #4 修复）。

    参数：
      step_path : STEP 文件绝对路径
      mesh_size : 目标网格尺寸（mm）
      density   : 材料密度（t/mm³），默认 1.2e-9（铝）
      E         : 杨氏模量（MPa）
      nu        : 泊松比

    返回：
      {
        "success": bool,
        "nodes_count": int,
        "elements_count": int,
        "volume_mm3": float,
        "mass_t": float,
        "mx_file_path": str（可选，生成的 .mx 文件）,
        "stats": {...},
        "note": str,
      }

    注意：需要安装 gmsh Python 模块。建议先用 mxsim_check_prerequisites 检查环境。
    """
    result_msg = generate_tet10_mesh(step_path, mesh_size=mesh_size, density=density)

    if not result_msg["success"]:
        return {
            "success": False,
            "nodes_count": 0,
            "elements_count": 0,
            "volume_mm3": 0,
            "mass_t": 0,
            "note": result_msg["note"],
        }

    stats = result_msg.get("stats", {})
    return {
        "success": True,
        "nodes_count": stats.get("nodes_count", 0),
        "elements_count": stats.get("elements_count", 0),
        "volume_mm3": stats.get("volume", 0),
        "mass_t": stats.get("mass", 0),
        "min_edge_mm": stats.get("min_edge_length", 0),
        "max_edge_mm": stats.get("max_edge_length", 0),
        "element_type": "TET10",
        "note": result_msg["note"],
    }


@mcp.tool()
def mxsim_validate_mx_file(mx_file: str) -> dict[str, Any]:
    """
    验证 .mx 输入文件的关键参数，检查已知的陷阱（问题 #7, #8）。

    检查项（按严重程度）：
      1. *implicit_analysis 是否存在（问题 #8：关键字手册缺失但强制要求）
      2. *eigrl 的 V2 参数是否为 0（问题 #7：会导致静默退化为静态求解）
      3. 单元类型是否为 D3T4 或 D3T10
      4. *spc 和 *cload 是否存在
      5. 节点和单元计数

    返回：
      {
        "success": bool,
        "errors": [str],     # 阻塞性错误
        "warnings": [str],   # 非阻塞但需注意的问题
        "info": {...},       # 文件统计信息
      }
    """
    mx_path = Path(mx_file).resolve()
    if not mx_path.exists():
        return {
            "success": False,
            "errors": [f".mx 文件不存在：{mx_path}"],
            "warnings": [],
            "info": {},
        }

    try:
        content = mx_path.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return {
            "success": False,
            "errors": [f"无法读取 .mx 文件：{e}"],
            "warnings": [],
            "info": {},
        }

    errors = []
    warnings = []
    info = {
        "has_implicit_analysis": False,
        "has_eigrl": False,
        "eigrl_v2_value": None,
        "analysis_type": None,
        "element_types": set(),
        "node_count": 0,
        "element_count": 0,
        "has_spc": False,
        "has_cload": False,
    }

    lines = content.splitlines()

    # 检查 *implicit_analysis（问题 #8）
    if "*implicit_analysis" not in content:
        errors.append(
            "缺失 *implicit_analysis 关键字。MxSim 要求此关键字作为首行，"
            "但关键字手册中未记录。请添加该关键字。"
        )
    else:
        info["has_implicit_analysis"] = True

    # 检查 *analysis 和分析类型
    for line in lines:
        if "*analysis" in line.lower():
            info["analysis_type"] = line
            if "type = modes" in line.lower() or "type=modes" in line.lower():
                info["has_eigrl"] = True

    # 如果是模态分析，检查 *eigrl（问题 #7, M6）
    if info["has_eigrl"]:
        for i, line in enumerate(lines):
            if "*eigrl" in line.lower():
                # 寻找后续的数据行（非关键字行）
                for j in range(i + 1, min(i + 5, len(lines))):
                    data_line = lines[j].strip()
                    if data_line and not data_line.startswith("*"):
                        # 解析 V1, V2, NM（频率下界、频率上界、提取阶数）
                        parts = data_line.split(",")
                        if len(parts) >= 2:
                            try:
                                v1 = float(parts[0].strip())
                                v2 = float(parts[1].strip())
                                info["eigrl_v2_value"] = v2

                                # M6 修复 (a)：V1 < 0 时警告
                                if v1 < 0:
                                    warnings.append(
                                        "警告：*eigrl 的 V1（频率下界）< 0。"
                                        "对于自由-自由结构，负频率范围可能导致求解器静默失败。"
                                        "建议改为 V1 >= 0，如 '0, 10000, 10'。"
                                    )

                                # 原有检查：V2 == 0
                                if v2 == 0:
                                    errors.append(
                                        "危险：*eigrl 的 V2（频率上界）为 0。"
                                        "这会导致求解器静默退化为静态求解，不产生频率表。"
                                        "应改为有效的频率范围，如 '0, 10000, 10' "
                                        "表示在 0~10000 Hz 范围内提取 10 阶模态。"
                                    )
                            except ValueError:
                                pass
                        break

    # 统计单元类型
    for line in lines:
        if "*element" in line.lower():
            if "d3t4" in line.lower():
                info["element_types"].add("D3T4")
            elif "d3t10" in line.lower():
                info["element_types"].add("D3T10")
            elif "c3d8" in line.lower():
                info["element_types"].add("C3D8")
            elif "c3d10" in line.lower():
                info["element_types"].add("C3D10")

    # 检查 SPC 和 CLOAD
    info["has_spc"] = "*spc" in content.lower()
    info["has_cload"] = "*cload" in content.lower()

    # 统计节点和单元
    in_node_block = False
    in_element_block = False
    for line in lines:
        if "*node" in line.lower():
            in_node_block = True
            in_element_block = False
            continue
        elif "*element" in line.lower():
            in_element_block = True
            in_node_block = False
            continue
        elif line.startswith("*"):
            in_node_block = False
            in_element_block = False
        elif in_node_block and "," in line:
            info["node_count"] += 1
        elif in_element_block and "," in line:
            info["element_count"] += 1

    # 生成警告
    if not info["has_spc"]:
        warnings.append("未找到 *spc（边界条件）定义。")
    if not info["has_cload"] and "*static" in content.lower():
        warnings.append("静力分析但未找到 *cload（载荷）定义。可能是等效位移加载。")
    analysis_type_lower = (info["analysis_type"] or "").lower()
    if not info["element_types"]:
        warnings.append("未识别到任何单元类型定义。")
    elif "D3T4" in info["element_types"] and (
        "type = modes" in analysis_type_lower or "type=modes" in analysis_type_lower
    ):
        warnings.append(
            "模态分析使用 D3T4（一阶四面体）。建议升级到 D3T10（二阶）"
            "以提高精度（频率误差通常减少 10%）。"
        )

    # M6 修复 (b)：提示求解后检查
    if info["has_eigrl"]:
        warnings.append(
            "提示：求解后，建议用 mxsim_read_pch_frequencies 检查频率表条数。"
            "若实际阶数 < NM（*eigrl 第三行），可能因 V2 频率上界或边界条件问题被截断。"
        )

    info["element_types"] = list(info["element_types"])  # 转为列表便于序列化

    return {
        "success": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "info": info,
    }


@mcp.tool()
def mxsim_check_prerequisites() -> dict[str, Any]:
    """
    检查 MCP 环境和依赖库（gmsh, 其他）。

    返回：
      {
        "mxsim": {"found": bool, "version": str, ...},
        "gmsh": {"available": bool, "version": str, "note": str},
        "recommendations": [str],
      }
    """
    result = {
        "mxsim": detect_mxsim(),
        "gmsh": {
            "available": False,
            "version": None,
            "note": "",
        },
        "recommendations": [],
    }

    # 检查 gmsh
    try:
        import gmsh
        result["gmsh"]["available"] = True
        # gmsh 版本需要通过特定 API 获取
        try:
            result["gmsh"]["version"] = gmsh.model.get("GMSH_API_VERSION")
        except Exception:
            result["gmsh"]["version"] = "unknown"
        result["gmsh"]["note"] = "gmsh Python 模块可用，可进行 STEP 导入和网格生成"
    except ImportError:
        result["gmsh"]["available"] = False
        result["gmsh"]["note"] = (
            "gmsh Python 模块不可用。"
            "要使用 mxsim_import_geometry 工具，请运行：pip install gmsh"
        )
        result["recommendations"].append("安装 gmsh：pip install gmsh")

    # 其他建议
    if not result["mxsim"]["found"]:
        result["recommendations"].append("MxSim.Mechanical 未找到，请设置 MXSIM_ROOT 环境变量")

    if result["mxsim"]["license_days"] is not None and result["mxsim"]["license_days"] < 30:
        result["recommendations"].append(
            f"许可证即将到期（剩余 {result['mxsim']['license_days']} 天），请及时续期"
        )

    return result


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

    问题 #6 修复：文档现已准确说明使用 D3T4（4节点四面体），而非 C3D8。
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
        "mesh_note": f"D3T4 四节点四面体网格，每个六面体拆为5个四面体，目标尺寸 {mesh_size} mm",
        "element_type": "D3T4",
        "element_order": "linear (4-node)",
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


@mcp.tool()
def mxsim_read_mxdb_header(mxdb_file: str) -> dict[str, Any]:
    """
    读取 .mxdb 结果数据库文件头（问题 #5 增强）。

    .mxdb 是 MxSim 二进制结果存储格式。本工具读取文件头获取元数据，
    为后续完整解析做准备。

    参数：
      mxdb_file : .mxdb 文件路径

    返回：
      {
        "success": bool,
        "version": int,
        "node_count": int,
        "element_count": int,
        "result_type": str,
        "n_components": int,
        "filesize_mb": float,
        "note": str,
      }

    注意：当前为基于逆向工程的初步实现。
    """
    return read_mxdb_header(mxdb_file)


@mcp.tool()
def mxsim_read_pch_displacements(pch_file: str) -> CallToolResult:
    """
    从 Nastran PUNCH 文件中解析所有模态的位移向量（问题 #5 增强）。

    .pch 是文本格式，包含每个模态的完整节点位移。
    本工具为每个模态解析出：
      - 模态号和频率（如果有）
      - 每个节点的 (Ux, Uy, Uz)
      - 该模态的最大位移及其位置

    参数：
      pch_file : .pch 文件路径

    返回：
      {
        "success": bool,
        "modes": [
          {
            "mode_number": int,
            "frequency": float,
            "displacements": {node_id: (Ux, Uy, Uz), ...},
            "max_displacement": float,
            "max_node": int,
          },
          ...
        ],
        "note": str,
      }
    """
    result = parse_pch_displacements(pch_file)
    summary = f"从 .pch 解析 {len(result.get('modes', []))} 个模态" if result["success"] else "解析失败"
    return CallToolResult(
        content=[TextContent(type="text", text=_j(result))],
        structuredContent=result,
        isError=not result.get("success", False),
    )


@mcp.tool()
def mxsim_read_pch_frequencies(pch_file: str) -> dict[str, Any]:
    """
    从 .pch 文件中快速提取频率表（问题 #5 增强）。

    相比 mxsim_read_pch_displacements，此工具只提取频率，速度更快。

    参数：
      pch_file : .pch 文件路径

    返回：
      {
        "success": bool,
        "frequencies": [(mode_number, freq_hz), ...],
        "note": str,
      }
    """
    return parse_pch_frequencies(pch_file)


# ─── 工程文件（.mxproj）工具 ──────────────────────────────────────────────────

@mcp.tool()
def mxsim_save_project(
    output_path: str,
    project_name: str,
    description: str = "",
    step_file: str | None = None,
    mx_file: str | None = None,
    mesh_params_json: str | None = None,
    materials_json: str | None = None,
    boundary_conditions_json: str | None = None,
    loads_json: str | None = None,
    analysis_type: str = "nonlinear_static",
    analysis_params_json: str | None = None,
    job_dir: str | None = None,
    job_name: str | None = None,
) -> dict[str, Any]:
    """
    保存 .mxproj 工程记录文件（JSON 格式）。

    在 MCP 完成仿真任务后调用，将工程的所有关键信息固化为一个可读、
    可复现的记录文件，作用相当于 Abaqus 手动操作时保存的 .cae 工程。

    MxSim GUI 无法直接打开 .mxproj（它只认自己的 .mxcae 二进制格式，
    该格式无公开 API，无法从命令行生成）。.mxproj 的价值在于完整记录
    仿真设置和结果，用于实验报告、复查和工程复现。

    参数：
      output_path              : .mxproj 保存路径
      project_name             : 工程名称
      description              : 工程描述（可选）
      step_file                : STEP 几何文件路径（可选）
      mx_file                  : .mx 求解输入文件路径（可选，自动计算 MD5）
      mesh_params_json         : 网格参数（JSON 字符串，如 {"size": 2.0}）
      materials_json           : 材料列表（JSON 字符串）
      boundary_conditions_json : 边界条件列表（JSON 字符串）
      loads_json               : 载荷列表（JSON 字符串）
      analysis_type            : 分析类型（默认 nonlinear_static）
      analysis_params_json     : 分析参数（JSON 字符串）
      job_dir                  : 作业目录（自动扫描 .mxdat/.msg/.mxdb 文件清单）
      job_name                 : 作业名（用于定位结果文件）

    返回：
      {
        "success": bool,
        "path": str,          # 保存路径
        "size_bytes": int,
        "message": str,
        "record": {...},      # 完整记录内容（供检查）
      }
    """
    def _parse_json(name: str, value: str | None) -> Any:
        if not value:
            return None
        try:
            return json.loads(value)
        except json.JSONDecodeError as e:
            raise ValueError(f"{name} 不是有效的 JSON：{e}")

    try:
        mesh_params = _parse_json("mesh_params_json", mesh_params_json)
        materials = _parse_json("materials_json", materials_json)
        boundary_conditions = _parse_json("boundary_conditions_json", boundary_conditions_json)
        loads = _parse_json("loads_json", loads_json)
        analysis_params = _parse_json("analysis_params_json", analysis_params_json)
    except ValueError as e:
        return {
            "success": False,
            "path": output_path,
            "size_bytes": 0,
            "message": str(e),
            "record": None,
        }

    # 自动收集求解结果摘要（如果 job_dir/job_name 提供了）
    solver_result = None
    result_summary = None
    if job_dir and job_name:
        try:
            result_summary = extract_results(job_dir, job_name)
        except Exception as e:
            result_summary = {"status": "unknown", "note": f"结果提取失败：{e}"}

    result = create_project_file(
        output_path,
        project_name=project_name,
        description=description,
        step_file=step_file,
        mx_file=mx_file,
        mesh_params=mesh_params,
        materials=materials,
        boundary_conditions=boundary_conditions,
        loads=loads,
        analysis_type=analysis_type,
        analysis_params=analysis_params,
        solver_result=solver_result,
        result_summary=result_summary,
        job_dir=job_dir,
        job_name=job_name,
    )

    # record 不随返回（可能很大），只返回保存状态
    record = result.pop("record", None)
    result["record_preview"] = {
        "project_name": record["project"]["name"] if record else None,
        "result_status": record["results"]["status"] if record else None,
        "file_count": (
            sum(1 for v in record["files"].values() if v)
            if record else 0
        ),
    }
    return result


@mcp.tool()
def mxsim_load_project(mxproj_file: str) -> dict[str, Any]:
    """
    读取 .mxproj 工程记录文件，返回完整记录内容。

    用于复查之前保存的仿真工程、撰写实验报告或交接。

    参数：
      mxproj_file : .mxproj 文件路径

    返回：
      {
        "success": bool,
        "record": {...} | None,  # 完整工程记录
        "message": str,
      }
    """
    result = load_project(mxproj_file)
    if result["success"]:
        record = result["record"]
        # 摘要信息
        proj = record.get("project", {})
        res = record.get("results", {})
        result["summary"] = {
            "name": proj.get("name"),
            "analysis_type": proj.get("analysis_type"),
            "created_at": record.get("created_at"),
            "result_status": res.get("status"),
            "max_displacement_mm": res.get("max_displacement_mm"),
        }
    return result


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
