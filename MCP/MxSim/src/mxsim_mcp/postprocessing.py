"""
MxSim 结果文件解析模块

MxSim 求解完成后生成：
  <jobname>.mxdat  — 主日志（含进度、硬件信息）
  <jobname>.msg    — 详细求解报告（含收敛信息、最大位移、求解时间）★ 文本，易解析
  <jobname>.sta    — 增量步汇总表（文本）
  <jobname>.mxdb   — 结果数据库（二进制，格式为自定义 mxdb，每增量一个文件）
  <jobname>.mxdb0  — 初始状态结果
  <jobname>.echo   — 输入文件回显（供调试）

优先从文本文件（.msg, .sta）提取结果；
.mxdb 二进制解析作为后续增强（格式：52 bytes/node =
  6×float64 + 4 bytes，或 header+node_count+6DOF_data，待确认）。
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any


# ─── .mxdat 日志解析 ──────────────────────────────────────────────────────────

def parse_mxdat_log(log_path: Path | str) -> dict[str, Any]:
    """
    解析 .mxdat 求解日志文件（主要用于提取版本、硬件信息和错误/警告）。

    注意：详细的收敛数据和最大位移请用 parse_msg_file(.msg)，它更完整。
    """
    log_path = Path(log_path)
    if not log_path.exists():
        return {"error": f"日志文件不存在：{log_path}"}

    text = log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    result: dict[str, Any] = {
        "version": None,
        "license_days": None,
        "hardware": {},
        "errors": [],
        "warnings": [],
        "completed": False,
        "raw_line_count": len(lines),
    }

    for line in lines:
        stripped = line.strip()
        lower = stripped.lower()

        if "version" in lower and not result["version"]:
            m = re.search(r"version\s+(\d+\.\d+[\.\d]*)", lower)
            if m:
                result["version"] = m.group(1)

        if "许可剩余时间" in stripped and "天" in stripped:
            m = re.search(r"(\d+)\s*天", stripped)
            if m:
                result["license_days"] = int(m.group(1))

        if "处理器核数" in stripped:
            m = re.search(r"(\d+)", stripped)
            if m:
                result["hardware"]["cpu_cores"] = int(m.group(1))

        if "总物理内存" in stripped:
            m = re.search(r"(\d+)\s*MB", stripped)
            if m:
                result["hardware"]["total_memory_mb"] = int(m.group(1))

        if "completed" in lower:
            result["completed"] = True

        if "***error" in lower or "***错误" in lower:
            result["errors"].append(stripped)

        if "***warning" in lower or "***警告" in lower:
            result["warnings"].append(stripped)

    return result


# ─── .msg 求解报告解析 ────────────────────────────────────────────────────────

def parse_msg_file(msg_path: Path | str) -> dict[str, Any]:
    """
    解析 .msg 求解报告文件（文本格式）。

    提取：
      max_displacement_mm   : 最大增量位移（mm）
      max_disp_node         : 对应节点 ID
      max_disp_dof          : 对应自由度（1=X, 2=Y, 3=Z）
      max_residual_force    : 最大余量力
      residual_node         : 余量力出现节点
      iterations_total      : 总迭代次数
      converged             : 工况是否收敛
      solve_time_seconds    : 总求解时间（秒）
      subcases              : 工况列表
      errors                : 错误列表
      warnings              : 警告列表
    """
    msg_path = Path(msg_path)
    if not msg_path.exists():
        return {"error": f".msg 文件不存在：{msg_path}"}

    text = msg_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    result: dict[str, Any] = {
        "max_displacement_mm": None,
        "max_disp_node": None,
        "max_disp_dof": None,
        "max_residual_force": None,
        "residual_node": None,
        "iterations_total": None,
        "converged": False,
        "solve_time_seconds": None,
        "subcases": [],
        "errors": [],
        "warnings": [],
    }

    current_subcase: str | None = None

    for line in lines:
        stripped = line.strip()

        # 工况开始
        if '"' in stripped and "分    析    工     况" in stripped:
            m = re.search(r'"([^"]+)"', stripped)
            if m:
                current_subcase = m.group(1)
                result["subcases"].append(current_subcase)

        # 工况成功
        if "工    况    成     功" in stripped:
            result["converged"] = True

        # 最大增量位移: "载荷步中的最大增量位移    1.501E+01"
        if "载荷步中的最大增量位移" in stripped:
            m = re.search(r"([\d.eE+\-]+)\s*$", stripped)
            if m:
                try:
                    result["max_displacement_mm"] = float(m.group(1))
                except ValueError:
                    pass

        # 最大增量位移节点和自由度: "该迭代步中最大增量位移    1.501E+01    出现在节点    3332 自由度       3"
        if "出现在节点" in stripped and "自由度" in stripped and "位移" in stripped:
            m = re.search(r"出现在节点\s+(\d+)\s+自由度\s+(\d+)", stripped)
            if m:
                result["max_disp_node"] = int(m.group(1))
                result["max_disp_dof"] = int(m.group(2))

        # 最大余量力
        if "最大余量力" in stripped and "出现在节点" not in stripped:
            m = re.search(r"最大余量力\s+([\d.eE+\-]+)", stripped)
            if m:
                try:
                    result["max_residual_force"] = float(m.group(1))
                except ValueError:
                    pass

        # 总迭代次数
        if "总的迭代步数为" in stripped:
            m = re.search(r"(\d+)\s*$", stripped.replace(".", ""))
            if m:
                try:
                    result["iterations_total"] = int(m.group(1))
                except ValueError:
                    pass

        # 求解时间
        if "总求解时间为" in stripped:
            m = re.search(r"\((\d+[\.\d]*)\s*sec\)", stripped)
            if m:
                try:
                    result["solve_time_seconds"] = float(m.group(1))
                except ValueError:
                    pass

        # 错误
        lower = stripped.lower()
        if "***error" in lower or "***错误" in lower:
            result["errors"].append(stripped)

        # 警告
        if "***warning" in lower or "***警告" in lower:
            result["warnings"].append(stripped)

    return result


def parse_sta_file(sta_path: Path | str) -> dict[str, Any]:
    """
    解析 .sta 增量步汇总文件。

    格式（制表符分隔）：
      STEP  INC  ATT  INRS  TOTAL_TIME  STEP_TIME  INC_TIME

    返回 {"steps": [{step, inc, inrs, total_time, step_time, inc_time}, ...]}
    """
    sta_path = Path(sta_path)
    if not sta_path.exists():
        return {"error": f".sta 文件不存在：{sta_path}", "steps": []}

    text = sta_path.read_text(encoding="utf-8", errors="replace")
    steps = []
    for line in text.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("=") or stripped.startswith("STEP"):
            continue
        parts = stripped.split()
        if len(parts) >= 7:
            try:
                steps.append({
                    "step": int(parts[0]),
                    "inc": int(parts[1]),
                    "att": int(parts[2]),
                    "inrs": int(parts[3]),
                    "total_time": float(parts[4]),
                    "step_time": float(parts[5]),
                    "inc_time": float(parts[6]),
                })
            except (ValueError, IndexError):
                pass
    return {"steps": steps, "total_steps": len(steps)}
    """
    解析 .mxdat 求解日志文件。

    提取：
      version        : 求解器版本
      license_days   : 许可证剩余天数
      hardware       : 硬件信息摘要
      subcases       : 各子工况的求解信息列表
      errors         : 错误消息列表
      warnings       : 警告消息列表
      completed      : 是否正常完成
      solve_time_str : 求解时间字符串（如果日志中有）
    """
    log_path = Path(log_path)
    if not log_path.exists():
        return {"error": f"日志文件不存在：{log_path}"}

    text = log_path.read_text(encoding="utf-8", errors="replace")
    lines = text.splitlines()

    result: dict[str, Any] = {
        "version": None,
        "license_days": None,
        "hardware": {},
        "subcases": [],
        "errors": [],
        "warnings": [],
        "completed": False,
        "solve_time_str": None,
        "raw_line_count": len(lines),
    }

    current_subcase: dict[str, Any] | None = None

    for line in lines:
        stripped = line.strip()
        lower = stripped.lower()

        # 版本
        if "version" in lower and not result["version"]:
            m = re.search(r"version\s+(\d+\.\d+[\.\d]*)", lower)
            if m:
                result["version"] = m.group(1)

        # 许可证
        if "许可剩余时间" in stripped and "天" in stripped:
            m = re.search(r"(\d+)\s*天", stripped)
            if m:
                result["license_days"] = int(m.group(1))

        # 硬件信息
        if "处理器核数" in stripped:
            m = re.search(r"(\d+)", stripped)
            if m:
                result["hardware"]["cpu_cores"] = int(m.group(1))
        if "总物理内存" in stripped:
            m = re.search(r"(\d+)\s*MB", stripped)
            if m:
                result["hardware"]["total_memory_mb"] = int(m.group(1))

        # 子工况开始
        if "subcase" in lower and ("nonlinear" in lower or "linear" in lower or "static" in lower):
            if current_subcase:
                result["subcases"].append(current_subcase)
            current_subcase = {
                "name": stripped,
                "steps": [],
                "iterations": [],
                "norms": [],
            }

        # 收敛迭代（非线性）
        if current_subcase and "iter" in lower and "norm" in lower:
            current_subcase["iterations"].append(stripped)
            m = re.search(r"norm\s*=\s*([\d.eE+\-]+)", lower)
            if m:
                try:
                    current_subcase["norms"].append(float(m.group(1)))
                except ValueError:
                    pass

        # 步进（线性/非线性）
        if current_subcase and "step" in lower and "load" in lower:
            current_subcase["steps"].append(stripped)

        # 完成标志
        if "completed" in lower:
            result["completed"] = True
            if current_subcase:
                current_subcase["completed"] = True

        # 求解时间
        if "elapsed" in lower or "cpu time" in lower or "总时间" in lower:
            result["solve_time_str"] = stripped

        # 错误
        if "***error" in lower or "***错误" in lower:
            result["errors"].append(stripped)

        # 警告
        if "***warning" in lower or "***警告" in lower:
            result["warnings"].append(stripped)

    if current_subcase:
        result["subcases"].append(current_subcase)

    return result


# ─── 结果数值提取（待 MxSim 实际求解后完善） ──────────────────────────────────

def find_result_files(job_dir: Path | str, job_name: str) -> dict[str, str | None]:
    """
    在作业目录中查找所有结果相关文件。

    返回文件路径字典（存在则为路径字符串，不存在则为 None）。
    """
    job_dir = Path(job_dir)
    candidates = {
        "mxdat": job_dir / f"{job_name}.mxdat",
        "msg": job_dir / f"{job_name}.msg",
        "sta": job_dir / f"{job_name}.sta",
        "echo": job_dir / f"{job_name}.echo",
        "mxdb0": job_dir / f"{job_name}.mxdb0",
    }
    # 增量结果文件：<jobname>_<SubcaseName>_<inc>.mxdb
    mxdb_files = list(job_dir.glob(f"{job_name}_*.mxdb"))
    result = {
        ext: str(p) if p.exists() else None
        for ext, p in candidates.items()
    }
    result["mxdb_files"] = [str(f) for f in sorted(mxdb_files)]
    return result


def extract_results(job_dir: Path | str, job_name: str) -> dict[str, Any]:
    """
    从结果文件中提取数值结果。

    来源（优先级由高到低）：
      1. .msg 文件（文本）：最大位移、收敛状态、求解时间 ★
      2. .sta 文件（文本）：增量步汇总
      3. .mxdat 日志（文本）：硬件信息、错误/警告
      4. .mxdb 结果数据库（二进制）：完整结果（格式待深度解析）

    返回包含以下字段的字典：
      status          : "completed" | "failed" | "unknown"
      log_summary     : .mxdat 解析摘要
      msg_summary     : .msg 解析摘要（含最大位移）
      sta_summary     : .sta 解析摘要（含增量步数）
      result_files    : 找到的结果文件
      displacement    : {"max_mm": float, "node": int, "dof": int} 或 None
      solve_time_sec  : 求解耗时
      note            : 说明信息
    """
    job_dir = Path(job_dir)
    result_files = find_result_files(job_dir, job_name)

    output: dict[str, Any] = {
        "status": "unknown",
        "job_name": job_name,
        "job_dir": str(job_dir),
        "log_summary": {},
        "msg_summary": {},
        "sta_summary": {},
        "result_files": result_files,
        "displacement": None,
        "stress": None,
        "solve_time_sec": None,
        "note": "",
    }

    # 1. 解析 .msg（最重要的文本结果文件）
    if result_files.get("msg"):
        msg = parse_msg_file(result_files["msg"])
        output["msg_summary"] = msg
        if msg.get("converged"):
            output["status"] = "completed"
        elif msg.get("errors"):
            output["status"] = "failed"
        if msg.get("max_displacement_mm") is not None:
            output["displacement"] = {
                "max_mm": msg["max_displacement_mm"],
                "node": msg.get("max_disp_node"),
                "dof": msg.get("max_disp_dof"),
                "dof_label": {1: "X", 2: "Y", 3: "Z"}.get(
                    msg.get("max_disp_dof"), "?"
                ),
            }
        if msg.get("solve_time_seconds") is not None:
            output["solve_time_sec"] = msg["solve_time_seconds"]

    # 2. 解析 .sta
    if result_files.get("sta"):
        output["sta_summary"] = parse_sta_file(result_files["sta"])

    # 3. 解析 .mxdat（辅助信息：版本、硬件、错误）
    if result_files.get("mxdat"):
        log_summary = parse_mxdat_log(result_files["mxdat"])
        output["log_summary"] = log_summary
        # 如果 .msg 没有确定状态，用 .mxdat 的错误列表
        if output["status"] == "unknown" and log_summary.get("errors"):
            output["status"] = "failed"

    # 4. .mxdb 存在但暂不解析（格式待确认）
    if result_files.get("mxdb_files"):
        output["note"] = (
            f"结果数据库: {result_files['mxdb_files']}。"
            "完整场量（位移场、应力场）可从 .mxdb 解析，"
            "需要进一步逆向工程 MxSim 的 mxdb 格式。"
        )

    return output


# ─── 结果摘要格式化 ───────────────────────────────────────────────────────────

def format_result_summary(result: dict[str, Any]) -> str:
    """将 extract_results 的返回值格式化为人类可读的摘要字符串。"""
    lines = [
        "=== MxSim 求解结果摘要 ===",
        f"作业名称: {result.get('job_name', '未知')}",
        f"状态:     {result.get('status', '未知')}",
    ]

    log = result.get("log_summary", {})
    if log.get("version"):
        lines.append(f"求解器:   MxSim v{log['version']}")

    msg = result.get("msg_summary", {})
    if msg.get("solve_time_seconds") is not None:
        lines.append(f"求解时间: {msg['solve_time_seconds']:.3f} s")
    if msg.get("iterations_total") is not None:
        lines.append(f"迭代次数: {msg['iterations_total']}")

    disp = result.get("displacement")
    if disp:
        dof_name = disp.get("dof_label", "?")
        lines.append(
            f"\n最大位移: {disp['max_mm']:.4f} mm  "
            f"(节点 {disp.get('node', '?')}, {dof_name} 方向)"
        )

    sta = result.get("sta_summary", {})
    if sta.get("total_steps"):
        lines.append(f"完成增量: {sta['total_steps']} 步")

    errors = msg.get("errors", []) + log.get("errors", [])
    if errors:
        lines.append(f"\n错误 ({len(errors)} 个):")
        for e in errors[:5]:
            lines.append(f"  {e}")

    warnings = log.get("warnings", [])
    if warnings:
        lines.append(f"\n警告 ({len(warnings)} 个):")
        for w in warnings[:3]:
            lines.append(f"  {w}")

    if result.get("note"):
        lines.append(f"\n备注: {result['note']}")

    return "\n".join(lines)
