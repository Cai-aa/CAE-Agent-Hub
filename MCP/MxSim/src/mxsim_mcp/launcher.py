"""
MxSim.Mechanical 进程启动和作业管理模块

负责：
  - 运行 MxSim.exe（无头求解器）
  - 运行 DISATrans.exe（前处理文件转 .mx）
  - 实时读取求解器日志
  - 解析求解进度和错误
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import time
from pathlib import Path
from typing import Any

from .environment import detect_mxsim, get_solver_env


# ─── 常数 ──────────────────────────────────────────────────────────────────

MAX_LOG_CHARS = 8000  # P6：返回值中 stdout/stderr 的最大字符数
BENIGN_STDERR = ("'wmic' is not recognized", "wmic")  # P11：无害的 stderr 消息


# ─── 工具函数 ──────────────────────────────────────────────────────────────────

def _tail(text: str, limit: int = MAX_LOG_CHARS) -> str:
    """P6：截尾返回文本，超过 limit 字符则只返回后 limit 个字符。"""
    if not text:
        return ""
    return text if len(text) <= limit else text[-limit:]


def _assert_ascii_path(p: Path, what: str = "路径") -> None:
    """P12：校验路径是否为 ASCII 字符，非 ASCII 时抛出异常。"""
    s = str(p)
    if not s.isascii():
        raise ValueError(
            f"{what}含非 ASCII 字符，MxSim.exe 无法处理：{s}\n"
            f"请改用纯英文/数字路径，例如 E:\\mxsim_runs\\case01"
        )


def _filter_benign_stderr(stderr: str) -> str:
    """P11：过滤已知无害的 stderr 行。"""
    if not stderr:
        return ""
    return "\n".join(
        l for l in stderr.splitlines()
        if not any(b.lower() in l.lower() for b in BENIGN_STDERR)
    )


# ─── 进度解析 ──────────────────────────────────────────────────────────────────

def _parse_progress(lines: list[str]) -> dict[str, Any]:
    """
    从 .mxdat 日志行中提取关键进度信息。

    MxSim 日志示例（线性静态）：
      SUBCASE  1 NONLINEAR STATIC
      STEP     1  LOAD FACTOR = 1.00000E+00
      ITER     3  NORM = 1.23456E-08  ...
      COMPLETED SUBCASE  1

    返回 {"step": int, "iteration": int, "norm": float,
           "completed": bool, "error_count": int, "analysis_summary_seen": bool,
           "errors": list[str], "warnings": list[str]}

    P7 修复：用「分析总结」块的错误数判断完成
    P8 修复：增加 error_count 字段以备扫 .msg
    """
    info: dict[str, Any] = {
        "step": None,
        "iteration": None,
        "norm": None,
        "completed": False,
        "error_count": None,
        "analysis_summary_seen": False,
        "errors": [],
        "warnings": [],
    }
    for line in lines:
        lower = line.lower()
        if "***error" in lower or "***错误" in lower:
            info["errors"].append(line.strip())
        elif "***warning" in lower or "***警告" in lower:
            info["warnings"].append(line.strip())
        elif "step" in lower and "load factor" in lower:
            parts = line.split()
            for i, p in enumerate(parts):
                if p.upper() == "STEP" and i + 1 < len(parts):
                    try:
                        info["step"] = int(parts[i + 1])
                    except ValueError:
                        pass
        elif "iter" in lower and "norm" in lower:
            parts = line.split()
            for i, p in enumerate(parts):
                if p.upper() in ("ITER", "ITERATION") and i + 1 < len(parts):
                    try:
                        info["iteration"] = int(parts[i + 1])
                    except ValueError:
                        pass
                if p.upper() == "NORM" and "=" in line:
                    idx = line.upper().find("NORM")
                    sub = line[idx:].split("=")
                    if len(sub) >= 2:
                        try:
                            info["norm"] = float(sub[1].split()[0])
                        except (ValueError, IndexError):
                            pass

        # P7 修复：从「分析总结」块判断完成与错误数
        if "错误信息" in line:
            import re
            m = re.search(r"错误信息[\s:：]+(\d+)", line)
            if m:
                info["error_count"] = int(m.group(1))
                info["analysis_summary_seen"] = True
                if int(m.group(1)) == 0:
                    info["completed"] = True

    return info


# ─── 同步求解器包装 ────────────────────────────────────────────────────────────

def run_solver_sync(
    mx_file: Path | str,
    *,
    root: Path | str | None = None,
    timeout: float = 3600,
    working_dir: Path | str | None = None,
) -> dict[str, Any]:
    """
    运行 MxSim.exe 求解 .mx 文件（阻塞）。

    参数
    ----
    mx_file     : .mx 输入文件（绝对路径）
    root        : MxSim 安装目录（None 时自动检测）
    timeout     : 最长等待时间（秒）
    working_dir : 工作目录（None 时使用 mx_file 所在目录）

    返回
    ----
    {
      "success": bool,
      "exit_code": int,
      "runtime_seconds": float,
      "log_file": str,        # .mxdat 路径
      "msg_file": str,        # .msg 路径
      "progress": dict,       # 解析的进度信息
      "stdout": str,
      "stderr": str,
    }
    """
    mx_file = Path(mx_file).resolve()
    if not mx_file.exists():
        return {
            "success": False,
            "exit_code": -1,
            "runtime_seconds": 0.0,
            "log_file": None,
            "msg_file": None,
            "progress": {"errors": [f".mx 文件不存在：{mx_file}"]},
            "stdout": "",
            "stderr": "",
        }

    # P12 修复：校验路径是否为 ASCII
    _assert_ascii_path(mx_file, ".mx 文件路径")
    if working_dir:
        _assert_ascii_path(Path(working_dir), "工作目录路径")

    # 解析安装根目录
    if root is None:
        info = detect_mxsim()
        if not info["found"] or not info["solver_exe"]:
            return {
                "success": False,
                "exit_code": -1,
                "runtime_seconds": 0.0,
                "log_file": None,
                "msg_file": None,
                "progress": {"errors": ["未找到 MxSim.Mechanical 安装。请设置 MXSIM_ROOT。"]},
                "stdout": "",
                "stderr": "",
            }
        solver_exe = Path(info["solver_exe"])
        root = Path(info["root"])
    else:
        root = Path(root)
        solver_exe = root / "Application" / "mxlibi" / "MxSim.exe"

    cwd = Path(working_dir) if working_dir else mx_file.parent
    env = get_solver_env(root)

    # 预期的输出文件（MxSim 以 jobname 命名，jobname = mx_file stem）
    job_name = mx_file.stem
    log_file = cwd / f"{job_name}.mxdat"
    msg_file = cwd / f"{job_name}.msg"

    start = time.monotonic()
    try:
        proc = subprocess.run(
            [str(solver_exe), str(mx_file)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=str(cwd),
        )
        exit_code = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "exit_code": -2,
            "runtime_seconds": time.monotonic() - start,
            "log_file": str(log_file) if log_file.exists() else None,
            "msg_file": str(msg_file) if msg_file.exists() else None,
            "progress": {"errors": [f"求解超时（>{timeout}s）"]},
            "stdout": "",
            "stderr": "",
        }

    runtime = time.monotonic() - start

    # 解析 .mxdat 日志
    progress: dict[str, Any] = {}
    if log_file.exists():
        try:
            log_lines = log_file.read_text(encoding="utf-8", errors="replace").splitlines()
            progress = _parse_progress(log_lines)
        except OSError:
            progress = {"errors": ["无法读取 .mxdat 日志文件"]}

    # P8 修复：.mxdat 通常不含 ***ERROR（错误都在 .msg 里），补扫
    if msg_file.exists():
        try:
            txt = msg_file.read_text(encoding="utf-8", errors="replace")
            errs = [l.strip() for l in txt.splitlines()
                    if "***ERROR" in l or "***错误" in l]
            if errs:
                progress["error_count"] = len(errs)
                progress.setdefault("errors", [])
                # 只回前 20 条，避免撑爆返回体
                known = set(progress["errors"])
                progress["errors"] += [e for e in errs[:20] if e not in known]
        except OSError:
            pass

    # 判断成功：exit_code == 0 且无 ***ERROR
    success = (exit_code == 0) and not progress.get("errors")

    # P6 修复：截尾返回 + 全文落盘
    if stdout:
        try:
            (cwd / f"{job_name}_stdout.txt").write_text(stdout, encoding="utf-8")
        except OSError:
            pass

    # P11 修复：过滤已知无害的 stderr
    stderr = _filter_benign_stderr(stderr)

    return {
        "success": success,
        "exit_code": exit_code,
        "runtime_seconds": round(runtime, 2),
        "log_file": str(log_file) if log_file.exists() else None,
        "msg_file": str(msg_file) if msg_file.exists() else None,
        "progress": progress,
        "stdout": _tail(stdout),
        "stderr": _tail(stderr, 2000),
        "stdout_truncated": len(stdout) > MAX_LOG_CHARS,
        "stdout_file": str(cwd / f"{job_name}_stdout.txt"),
        "stdout_chars": len(stdout),
    }


async def run_solver_async(
    mx_file: Path | str,
    *,
    root: Path | str | None = None,
    timeout: float = 3600,
    working_dir: Path | str | None = None,
) -> dict[str, Any]:
    """异步版本（在线程池中运行，不阻塞事件循环）。"""
    return await asyncio.to_thread(
        run_solver_sync,
        mx_file,
        root=root,
        timeout=timeout,
        working_dir=working_dir,
    )


# ─── DISATrans 包装 ───────────────────────────────────────────────────────────

def run_distrans(
    preprocessing_file: Path | str,
    *,
    root: Path | str | None = None,
    timeout: float = 300,
) -> dict[str, Any]:
    """
    运行 DISATrans.exe 将 GUI 前处理文件转换为 .mx 求解文件。

    参数
    ----
    preprocessing_file : MxSim GUI 保存的前处理文件路径
    root               : MxSim 安装目录（None 时自动检测）
    timeout            : 最长等待时间（秒）

    返回
    ----
    {
      "success": bool,
      "mx_file": str | None,   # 生成的 .mx 文件路径
      "exit_code": int,
      "stdout": str,
      "stderr": str,
    }
    """
    preprocessing_file = Path(preprocessing_file).resolve()

    if root is None:
        info = detect_mxsim()
        if not info["found"] or not info["distrans_exe"]:
            return {
                "success": False,
                "mx_file": None,
                "exit_code": -1,
                "stdout": "",
                "stderr": "未找到 DISATrans.exe。请设置 MXSIM_ROOT。",
            }
        distrans_exe = Path(info["distrans_exe"])
        root = Path(info["root"])
    else:
        root = Path(root)
        distrans_exe = root / "Application" / "mxlibi" / "DISATrans.exe"

    env = get_solver_env(root)
    cwd = preprocessing_file.parent

    try:
        proc = subprocess.run(
            [str(distrans_exe), str(preprocessing_file)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            env=env,
            cwd=str(cwd),
        )
        exit_code = proc.returncode
        stdout = proc.stdout
        stderr = proc.stderr
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "mx_file": None,
            "exit_code": -2,
            "stdout": "",
            "stderr": f"DISATrans 超时（>{timeout}s）",
        }

    # DISATrans 通常在相同目录输出同名 .mx 文件
    expected_mx = cwd / (preprocessing_file.stem + ".mx")
    mx_file = str(expected_mx) if expected_mx.exists() else None

    return {
        "success": exit_code == 0 and mx_file is not None,
        "mx_file": mx_file,
        "exit_code": exit_code,
        "stdout": stdout,
        "stderr": stderr,
    }


# ─── 作业文件读取 ──────────────────────────────────────────────────────────────

def inspect_job_files(
    job_dir: Path | str,
    job_name: str,
    *,
    tail_lines: int = 20,
) -> dict[str, Any]:
    """
    读取求解作业的日志文件，不需要活动会话。

    返回
    ----
    {
      "job_name": str,
      "job_dir": str,
      "mxdat_path": str | None,
      "msg_path": str | None,
      "mxdat_tail": list[str],    # .mxdat 末尾 N 行
      "msg_content": list[str],   # .msg 全部内容
      "errors": list[str],
      "warnings": list[str],
      "completed": bool,
    }
    """
    job_dir = Path(job_dir)
    mxdat = job_dir / f"{job_name}.mxdat"
    msg = job_dir / f"{job_name}.msg"

    result: dict[str, Any] = {
        "job_name": job_name,
        "job_dir": str(job_dir),
        "mxdat_path": str(mxdat) if mxdat.exists() else None,
        "msg_path": str(msg) if msg.exists() else None,
        "mxdat_tail": [],
        "msg_content": [],
        "errors": [],
        "warnings": [],
        "completed": False,
    }

    if mxdat.exists():
        try:
            lines = mxdat.read_text(encoding="utf-8", errors="replace").splitlines()
            result["mxdat_tail"] = lines[-tail_lines:]
            progress = _parse_progress(lines)
            result["errors"] = progress.get("errors", [])
            result["warnings"] = progress.get("warnings", [])
            result["completed"] = progress.get("completed", False)
        except OSError as e:
            result["errors"].append(f"读取 .mxdat 失败：{e}")

    if msg.exists():
        try:
            result["msg_content"] = msg.read_text(
                encoding="utf-8", errors="replace"
            ).splitlines()
        except OSError as e:
            result["errors"].append(f"读取 .msg 失败：{e}")

    return result
