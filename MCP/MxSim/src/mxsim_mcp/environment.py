"""
MxSim.Mechanical 环境检测模块

检测 MxSim.Mechanical 安装路径、版本、许可证状态。
支持通过环境变量 MXSIM_ROOT 覆盖默认搜索路径。
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any


# 常见安装路径（按优先级）
_COMMON_ROOTS: list[Path] = [
    Path("E:/MxSim.Mechanical"),
    Path("C:/Program Files/MxSim.Mechanical"),
    Path("C:/Program Files (x86)/MxSim.Mechanical"),
    Path("D:/MxSim.Mechanical"),
]


def _find_root() -> Path | None:
    """按优先级查找安装目录：环境变量 → PATH → 常见路径。"""
    env_root = os.environ.get("MXSIM_ROOT", "").strip()
    if env_root:
        p = Path(env_root)
        if p.exists():
            return p.resolve()

    # PATH 中搜索 MechLauncher.exe
    found = shutil.which("MechLauncher")
    if found:
        return Path(found).resolve().parent

    # 常见安装路径
    for candidate in _COMMON_ROOTS:
        try:
            if (candidate / "Application" / "MxMech.exe").exists():
                return candidate.resolve()
        except OSError:
            continue

    return None


def _probe_version(solver_exe: Path) -> dict[str, Any]:
    """
    通过运行求解器（带虚假输入文件）捕获横幅中的版本号和许可证信息。
    返回 {"version": str|None, "license_days": int|None, "license_mac": str|None}
    """
    result: dict[str, Any] = {
        "version": None,
        "license_days": None,
        "license_mac": None,
    }

    # 创建一个临时的假输入，让求解器打印横幅后报告文件不存在
    with tempfile.TemporaryDirectory() as tmp:
        fake_input = Path(tmp) / "_probe.mx"
        fake_input.write_text("")  # 空文件触发快速退出

        env = _build_env(solver_exe.parent.parent.parent)  # root
        try:
            proc = subprocess.run(
                [str(solver_exe), str(fake_input)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=15,
                env=env,
                cwd=str(tmp),
            )
            output = proc.stdout + proc.stderr
        except (subprocess.TimeoutExpired, OSError):
            return result

    for line in output.splitlines():
        # 版本行: "**  version  2.0.3.0  **"
        if "version" in line.lower() and not result["version"]:
            parts = line.split()
            for i, p in enumerate(parts):
                if p == "version" and i + 1 < len(parts):
                    v = parts[i + 1].strip("*").strip()
                    if v and v[0].isdigit():
                        result["version"] = v
                        break

        # 许可证行: "许可剩余时间: 210 天"
        if "许可" in line and "天" in line and not result["license_days"]:
            parts = line.replace(":", " ").split()
            for i, p in enumerate(parts):
                if p.isdigit():
                    result["license_days"] = int(p)
                    break

        # MAC 地址行: "MAC地址验证通过，匹配项：<mac_address>"
        if "MAC" in line and "匹配" in line and not result["license_mac"]:
            parts = line.split("：")
            if len(parts) >= 2:
                result["license_mac"] = parts[-1].strip()

    return result


def _build_env(root: Path) -> dict[str, str]:
    """
    按照 launcher.config 中的 rpath 构建 PATH 环境变量。
    仅在原有 PATH 前追加，不替换系统路径。
    """
    rpath_dirs = [
        root / "tools" / "OCC7.9.0" / "bin",
        root / "tools" / "MSVC",
        root / "tools" / "OpenSceneGraph" / "bin" / "release",
        root / "tools" / "freetype_2.10.4" / "bin",
        root / "tools" / "TBB" / "redist" / "intel64" / "vc14",
        root / "tools" / "GCLM" / "bin",
        root / "tools" / "Qwt" / "bin",
        root / "tools" / "LayoutSystem" / "bin",
        root / "tools" / "muparser" / "bin",
        root / "tools" / "openssl" / "bin",
        root / "tools" / "Python37",
        root / "tools" / "libomp140",
        root / "Application" / "ffmpeg" / "bin",
        root / "Application" / "Data",
        root / "Application" / "ModelData",
        root / "Application" / "Framework",
        root / "Application" / "Function",
        root / "Application" / "Geometry",
        root / "Application" / "Meshing",
        root / "Application" / "PlotView",
        root / "Application" / "Post",
        root / "Application" / "Rendering",
        root / "Application" / "mxlibi",
    ]
    extra = os.pathsep.join(str(d) for d in rpath_dirs if d.exists())
    base = os.environ.get("PATH", "")
    env = dict(os.environ)
    env["PATH"] = extra + os.pathsep + base if extra else base
    return env


def detect_mxsim() -> dict[str, Any]:
    """
    检测 MxSim.Mechanical 安装。

    返回字典包含：
      found         bool  — 是否找到安装
      root          str   — 安装根目录
      launcher_exe  str   — MechLauncher.exe 路径
      gui_exe       str   — MxMech.exe 路径
      solver_exe    str   — MxSim.exe（求解器）路径
      distrans_exe  str   — DISATrans.exe 路径
      python_exe    str   — 随附的 Python 3.7 路径
      version       str   — 求解器版本号
      license_days  int   — 许可证剩余天数
      license_mac   str   — 许可证绑定 MAC
      warnings      list  — 非致命问题列表
    """
    result: dict[str, Any] = {
        "found": False,
        "root": None,
        "launcher_exe": None,
        "gui_exe": None,
        "solver_exe": None,
        "distrans_exe": None,
        "python_exe": None,
        "version": None,
        "license_days": None,
        "license_mac": None,
        "warnings": [],
    }

    root = _find_root()
    if root is None:
        result["warnings"].append(
            "未找到 MxSim.Mechanical 安装目录。"
            "请设置环境变量 MXSIM_ROOT=<安装路径> 或将其安装到标准位置。"
        )
        return result

    result["root"] = str(root)
    result["found"] = True

    # 检查各关键可执行文件
    binaries = {
        "launcher_exe": root / "MechLauncher.exe",
        "gui_exe": root / "Application" / "MxMech.exe",
        "solver_exe": root / "Application" / "mxlibi" / "MxSim.exe",
        "distrans_exe": root / "Application" / "mxlibi" / "DISATrans.exe",
        "python_exe": root / "tools" / "Python37" / "python.exe",
    }
    for key, path in binaries.items():
        if path.exists():
            result[key] = str(path)
        else:
            result["warnings"].append(f"未找到 {path.name}（路径：{path}）")

    # 探测版本和许可证
    if result["solver_exe"]:
        probe = _probe_version(Path(result["solver_exe"]))
        result.update(probe)
        if result["license_days"] is not None and result["license_days"] < 30:
            result["warnings"].append(
                f"许可证即将到期，剩余 {result['license_days']} 天。"
            )

    return result


def get_solver_env(root: Path | str) -> dict[str, str]:
    """返回运行求解器所需的环境变量字典（供 launcher.py 使用）。"""
    return _build_env(Path(root))
