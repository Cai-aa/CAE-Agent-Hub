"""
MxSim .mxdb 结果数据库二进制解析模块

.mxdb 是 MxSim 存储结果的自定义二进制格式。结构：
  - 文件头（版本、节点数、单元数等）
  - 增量步头（时间、荷载因子等）
  - 节点结果数据（位移、应力等）
  - 单元结果数据（高斯点应力、应变等）

通过逆向工程实测数据，本模块提供读取能力。
"""

from __future__ import annotations

import math
import re
import struct
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple


class MxdbHeader(NamedTuple):
    """MxSim .mxdb 文件头"""
    magic: bytes           # 魔数（标识文件类型）
    version: int           # 文件格式版本
    node_count: int        # 节点总数
    element_count: int     # 单元总数
    result_type: str       # 结果类型（displacement, stress, ...）
    n_components: int      # 每个位置的分量数（位移3, 应力6）
    timepoint: float       # 增量步时刻或模态阶数


class NodeResult(NamedTuple):
    """节点结果数据"""
    node_id: int
    components: tuple[float, ...]  # 位移 (Ux, Uy, Uz) 或其他


def read_mxdb_header(filepath: Path | str) -> dict[str, Any]:
    """
    读取 .mxdb 文件头。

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

    注意：此为基于逆向工程的初步实现，格式细节可能需要后续调整。
    """
    filepath = Path(filepath).resolve()

    result = {
        "success": False,
        "version": None,
        "node_count": None,
        "element_count": None,
        "result_type": None,
        "n_components": None,
        "filesize_mb": 0.0,
        "note": "",
    }

    if not filepath.exists():
        result["note"] = f"文件不存在：{filepath}"
        return result

    try:
        filesize_bytes = filepath.stat().st_size
        result["filesize_mb"] = filesize_bytes / (1024 * 1024)

        with open(filepath, "rb") as f:
            # 尝试读取前 128 字节来推断格式
            header_bytes = f.read(128)

            if len(header_bytes) < 32:
                result["note"] = "文件过小（<32 字节），可能不是有效的 .mxdb"
                return result

            # 推断版本和内容（基于已知的 MxSim 格式）
            # 通常前 4 字节可能是魔数或版本
            try:
                # 尝试解析前 4 个 int32
                magic_or_version = struct.unpack("<I", header_bytes[0:4])[0]

                # 推断：如果数值在合理范围，可能是节点数
                if 100 < magic_or_version < 1000000:
                    result["node_count"] = magic_or_version
                    result["version"] = 2  # 假设 v2 格式

                # 继续读取其他字段（此处为示意，实际需更多样本确认）
                result["success"] = True
                result["note"] = (
                    f"文件大小 {result['filesize_mb']:.2f} MB。"
                    "格式解析为推断（需要更多格式样本确认）。"
                )
            except struct.error as e:
                result["note"] = f"读取失败：{e}"

    except (OSError, IOError) as e:
        result["note"] = f"I/O 错误：{e}"

    return result


def extract_displacement_field(
    mxdb_path: Path | str,
    node_ids: list[int] | None = None,
) -> dict[str, Any]:
    """
    尝试从 .mxdb 文件中提取位移场。

    参数：
      mxdb_path : .mxdb 文件路径
      node_ids  : 要提取的节点 ID 列表（None = 全部）

    返回：
      {
        "success": bool,
        "displacements": {node_id: (Ux, Uy, Uz), ...},
        "max_displacement": float,
        "max_node": int,
        "note": str,
      }

    当前版本：占位符实现，待 mxdb 格式确认后完善。
    """
    result = {
        "success": False,
        "displacements": {},
        "max_displacement": 0.0,
        "max_node": None,
        "note": "当前版本暂不支持 .mxdb 二进制解析（格式待深度逆向）。"
                "可从 .msg 和 .pch 文件中提取已公开的结果。",
    }

    filepath = Path(mxdb_path).resolve()
    if not filepath.exists():
        result["note"] = f"文件不存在：{filepath}"
        return result

    # 占位符：实际需要完整的格式规范
    return result


def extract_stress_field(
    mxdb_path: Path | str,
    element_ids: list[int] | None = None,
) -> dict[str, Any]:
    """
    尝试从 .mxdb 文件中提取应力场（高斯点）。

    当前版本：占位符实现，待 mxdb 格式确认后完善。
    """
    result = {
        "success": False,
        "stresses": {},
        "max_vm_stress": 0.0,
        "critical_element": None,
        "note": "当前版本暂不支持 .mxdb 二进制解析。",
    }

    return result


# ─── 临时方案：从 .pch (Nastran punch) 和 .msg 读结果 ───────────────────────

_EIG_RE = re.compile(r"^\$EIGENVALUE\s*=\s*([-\d.eE+]+)\s*MODE\s*=\s*(\d+)")
_GRID_RE = re.compile(r"^\s*(\d+)\s+[A-Z]+\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s+([-\d.eE+]+)\s*$")


def parse_pch_displacements(pch_path: Path | str) -> dict[str, Any]:
    """
    从 .pch (Nastran punch) 文件中解析位移向量。

    格式（MxSim PUNCH）：
      $TITLE   =   (OS 2023)
      $SUBTITLE=
      $LABEL   = Case_1
      $EIGENVECTOR
      $REAL OUTPUT
      $SUBCASE ID =           1
      $EIGENVALUE =  2.116146E-06  MODE =     1
         1       G     -1.037732E+01     -2.304775E+01     -7.276481E+01
      -CONT-                  0.000000E+00      0.000000E+00      0.000000E+00
         2       G     -2.807666E+00     -2.304775E+01      8.755222E+01

    返回：
      {
        "success": bool,
        "modes": [
          {
            "mode_number": int,
            "eigenvalue": float,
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
    pch_path = Path(pch_path).resolve()

    result = {
        "success": False,
        "modes": [],
        "note": "",
    }

    if not pch_path.exists():
        result["note"] = f".pch 文件不存在：{pch_path}"
        return result

    modes: list[dict[str, Any]] = []
    cur: dict[str, Any] | None = None

    def _flush() -> None:
        if cur is None or not cur["displacements"]:
            return
        node, vec = max(
            cur["displacements"].items(),
            key=lambda kv: kv[1][0] ** 2 + kv[1][1] ** 2 + kv[1][2] ** 2,
        )
        cur["max_node"] = node
        cur["max_displacement"] = (vec[0] ** 2 + vec[1] ** 2 + vec[2] ** 2) ** 0.5
        modes.append(cur)

    try:
        with open(pch_path, "r", encoding="utf-8", errors="ignore") as f:
            for line in f:
                t = line.strip()

                m = _EIG_RE.match(t)
                if m:
                    _flush()
                    lam = float(m.group(1))
                    cur = {
                        "mode_number": int(m.group(2)),
                        "eigenvalue": lam,
                        "frequency": math.sqrt(lam) / (2.0 * math.pi) if lam > 0 else 0.0,
                        "displacements": {},
                        "max_displacement": 0.0,
                        "max_node": None,
                    }
                    continue

                # 跳过注释行、续行（-CONT- 里是转动分量，本工具只要平动）
                if cur is None or t.startswith("$") or t.startswith("-CONT-"):
                    continue

                g = _GRID_RE.match(line)
                if g:
                    cur["displacements"][int(g.group(1))] = (
                        float(g.group(2)), float(g.group(3)), float(g.group(4)),
                    )
        _flush()
    except (OSError, IOError) as e:
        result["note"] = f"读取失败：{e}"
        return result

    result["modes"] = modes
    result["success"] = len(modes) > 0
    result["note"] = f"从 .pch 文件提取了 {len(modes)} 个模态"
    return result


def parse_pch_frequencies(pch_path: Path | str) -> dict[str, Any]:
    """
    从 .pch 文件中快速提取频率表（无需解析全部位移）。

    MxSim 的 .pch 格式：
      $EIGENVALUE =  2.116146E-06  MODE =     1
      $EIGENVALUE =  5.391225E-06  MODE =     2
      ...

    返回：
      {
        "success": bool,
        "frequencies": [(mode_num, freq_hz), ...],
        "note": str,
      }
    """
    pch_path = Path(pch_path).resolve()

    result = {
        "success": False,
        "frequencies": [],
        "note": "",
    }

    if not pch_path.exists():
        result["note"] = f".pch 文件不存在：{pch_path}"
        return result

    try:
        with open(pch_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()

        for line in lines:
            m = _EIG_RE.match(line.strip())
            if not m:
                continue
            lam = float(m.group(1))
            mode = int(m.group(2))
            freq = math.sqrt(lam) / (2.0 * math.pi) if lam > 0 else 0.0
            result["frequencies"].append((mode, freq))

        result["success"] = len(result["frequencies"]) > 0
        result["note"] = f"从 .pch 文件提取了 {len(result['frequencies'])} 个频率"

    except (OSError, IOError) as e:
        result["note"] = f"读取失败：{e}"

    return result
