"""
MxSim MCP 工程文件（.mxproj）生成模块

.mxproj 是一个 JSON 格式的工程记录文件，在 MCP 完成仿真任务后自动生成。
它不能被 MxSim GUI 直接打开，但完整记录了工程的所有关键信息：
  - 模型配置（STEP 文件路径、网格参数）
  - 材料和截面定义
  - 边界条件和载荷
  - 求解参数
  - 结果摘要（位移、应力、频率等）
  - 文件清单（.mx / .mxdat / .msg / .mxdb 路径）

用途：实验记录、报告撰写、工程复现、团队交接。

文件格式版本：1.0
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
from datetime import datetime
from pathlib import Path
from typing import Any


MXPROJ_VERSION = "1.0"


# ─── 核心构建函数 ──────────────────────────────────────────────────────────────

def build_project_record(
    *,
    project_name: str,
    description: str = "",
    # 模型
    step_file: str | None = None,
    mx_file: str | None = None,
    mesh_params: dict[str, Any] | None = None,
    # 材料
    materials: list[dict[str, Any]] | None = None,
    # 边界条件和载荷
    boundary_conditions: list[dict[str, Any]] | None = None,
    loads: list[dict[str, Any]] | None = None,
    # 分析设置
    analysis_type: str = "nonlinear_static",
    analysis_params: dict[str, Any] | None = None,
    # 求解结果
    solver_result: dict[str, Any] | None = None,
    result_summary: dict[str, Any] | None = None,
    # 文件清单
    job_dir: str | None = None,
    job_name: str | None = None,
    extra_files: dict[str, str] | None = None,
) -> dict[str, Any]:
    """
    构建完整的 .mxproj 工程记录字典。

    所有参数均为可选，传入什么就记录什么，未传入的留空。

    返回：
      可以直接 json.dumps 的字典，包含完整的工程记录。
    """
    now = datetime.now()

    # ── 文件清单（扫描 job_dir） ──
    file_manifest: dict[str, str | None] = {
        "step_file": step_file,
        "mx_file": mx_file,
        "mxdat_file": None,
        "msg_file": None,
        "sta_file": None,
        "echo_file": None,
        "mxdb_files": [],
    }

    if job_dir and job_name:
        d = Path(job_dir)
        for ext in ("mxdat", "msg", "sta", "echo"):
            p = d / f"{job_name}.{ext}"
            file_manifest[f"{ext}_file"] = str(p) if p.exists() else None
        mxdb_list = sorted(d.glob(f"{job_name}_*.mxdb"))
        mxdb0 = d / f"{job_name}.mxdb0"
        file_manifest["mxdb_files"] = (
            [str(mxdb0)] if mxdb0.exists() else []
        ) + [str(f) for f in mxdb_list]

    if extra_files:
        file_manifest.update(extra_files)

    # ── 结果摘要 ──
    result_data: dict[str, Any] = {
        "status": "unknown",
        "solve_time_seconds": None,
        "iterations_total": None,
        "max_displacement_mm": None,
        "max_disp_node": None,
        "max_disp_dof": None,
        "max_stress_mpa": None,
        "eigenvalues": [],
        "errors": [],
        "warnings": [],
    }
    if solver_result:
        result_data.update({
            "status": "completed" if solver_result.get("success") else "failed",
            "exit_code": solver_result.get("exit_code"),
            "solve_time_seconds": solver_result.get("runtime_seconds"),
            "errors": solver_result.get("progress", {}).get("errors", []),
            "warnings": solver_result.get("progress", {}).get("warnings", []),
        })
    if result_summary:
        # result_summary 来自 postprocessing.extract_results()
        result_data.update({
            "status": result_summary.get("status", result_data["status"]),
            "solve_time_seconds": result_summary.get("solve_time_sec"),
            "eigenvalues": result_summary.get("eigenvalues", []),
        })
        disp = result_summary.get("displacement")
        if disp:
            result_data["max_displacement_mm"] = disp.get("max_mm")
            result_data["max_disp_node"] = disp.get("node")
            result_data["max_disp_dof"] = disp.get("dof_label")
        msg = result_summary.get("msg_summary", {})
        if msg.get("iterations_total"):
            result_data["iterations_total"] = msg["iterations_total"]

    # ── mx_file 哈希（便于验证文件完整性） ──
    mx_hash = None
    if mx_file and Path(mx_file).exists():
        try:
            data = Path(mx_file).read_bytes()
            mx_hash = hashlib.md5(data).hexdigest()
        except OSError:
            pass

    # ── 构建完整记录 ──
    record: dict[str, Any] = {
        "mxproj_version": MXPROJ_VERSION,
        "created_at": now.isoformat(),
        "created_by": "mxsim-mcp",
        "project": {
            "name": project_name,
            "description": description,
            "analysis_type": analysis_type,
        },
        "environment": {
            "hostname": platform.node(),
            "os": f"{platform.system()} {platform.release()}",
            "python_version": platform.python_version(),
            "cwd": os.getcwd(),
        },
        "model": {
            "step_file": step_file,
            "mx_file": mx_file,
            "mx_md5": mx_hash,
            "mesh": mesh_params or {},
        },
        "materials": materials or [],
        "boundary_conditions": boundary_conditions or [],
        "loads": loads or [],
        "analysis": {
            "type": analysis_type,
            "params": analysis_params or {},
        },
        "results": result_data,
        "files": file_manifest,
    }

    return record


# ─── 文件写入 ─────────────────────────────────────────────────────────────────

def save_project(
    record: dict[str, Any],
    output_path: str | Path,
    *,
    indent: int = 2,
    overwrite: bool = True,
) -> dict[str, Any]:
    """
    将工程记录写入 .mxproj 文件（JSON 格式）。

    参数：
      record      : build_project_record() 返回的字典
      output_path : 保存路径（建议使用 .mxproj 扩展名）
      indent      : JSON 缩进（默认 2）
      overwrite   : 是否覆盖已有文件（默认 True）

    返回：
      {
        "success": bool,
        "path": str,
        "size_bytes": int,
        "message": str,
      }
    """
    path = Path(output_path)

    if path.exists() and not overwrite:
        return {
            "success": False,
            "path": str(path),
            "size_bytes": 0,
            "message": f"文件已存在，未覆盖：{path}",
        }

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        content = json.dumps(record, indent=indent, ensure_ascii=False)
        path.write_text(content, encoding="utf-8")
        size = path.stat().st_size
        return {
            "success": True,
            "path": str(path),
            "size_bytes": size,
            "message": f"工程文件已保存：{path}（{size} 字节）",
        }
    except (OSError, ValueError, TypeError) as e:
        return {
            "success": False,
            "path": str(output_path),
            "size_bytes": 0,
            "message": f"保存失败：{e}",
        }


# ─── 一步完成：构建 + 保存 ────────────────────────────────────────────────────

def create_project_file(
    output_path: str | Path,
    *,
    project_name: str,
    description: str = "",
    step_file: str | None = None,
    mx_file: str | None = None,
    mesh_params: dict[str, Any] | None = None,
    materials: list[dict[str, Any]] | None = None,
    boundary_conditions: list[dict[str, Any]] | None = None,
    loads: list[dict[str, Any]] | None = None,
    analysis_type: str = "nonlinear_static",
    analysis_params: dict[str, Any] | None = None,
    solver_result: dict[str, Any] | None = None,
    result_summary: dict[str, Any] | None = None,
    job_dir: str | None = None,
    job_name: str | None = None,
    extra_files: dict[str, str] | None = None,
    overwrite: bool = True,
) -> dict[str, Any]:
    """
    一步完成工程文件的构建和保存。

    这是 MCP 工具层直接调用的入口函数。

    返回 save_project() 的结果，附加 "record" 字段供检查。
    """
    record = build_project_record(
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
        extra_files=extra_files,
    )
    result = save_project(record, output_path, overwrite=overwrite)
    result["record"] = record
    return result


# ─── 读取已有工程文件 ─────────────────────────────────────────────────────────

def load_project(path: str | Path) -> dict[str, Any]:
    """
    读取 .mxproj 文件，返回工程记录字典。

    参数：
      path : .mxproj 文件路径

    返回：
      {
        "success": bool,
        "record": dict | None,
        "message": str,
      }
    """
    p = Path(path)
    if not p.exists():
        return {"success": False, "record": None, "message": f"文件不存在：{p}"}

    try:
        content = p.read_text(encoding="utf-8")
        record = json.loads(content)
        version = record.get("mxproj_version", "unknown")
        return {
            "success": True,
            "record": record,
            "message": f"已加载工程文件（版本 {version}）：{p}",
        }
    except (OSError, json.JSONDecodeError) as e:
        return {"success": False, "record": None, "message": f"读取失败：{e}"}
