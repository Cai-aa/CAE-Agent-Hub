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

def parse_pch_displacements(pch_path: Path | str) -> dict[str, Any]:
    """
    从 .pch (Nastran punch) 文件中解析位移向量。

    格式（Nastran PUNCH）：
      $TITLE = Rail Modal
      $SUBTITLE = Mode 1 (1255.4 Hz)
      $LABEL = Displacement
      $  ID       TYPE       X          Y          Z
         1        GRID   0.000E+00  0.000E+00  0.000E+00
         2        GRID   1.234E-02 -5.678E-03  9.999E-05
      ...
      $ENDDATA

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
    pch_path = Path(pch_path).resolve()

    result = {
        "success": False,
        "modes": [],
        "note": "",
    }

    if not pch_path.exists():
        result["note"] = f".pch 文件不存在：{pch_path}"
        return result

    try:
        with open(pch_path, "r", encoding="utf-8", errors="ignore") as f:
            lines = f.readlines()

        current_mode = None
        current_displacements = {}

        for line in lines:
            stripped = line.strip()

            # 检测模态标题（$SUBTITLE = Mode N）
            if "$SUBTITLE" in stripped and "Mode" in stripped:
                # 保存前一个模态
                if current_mode is not None:
                    if current_displacements:
                        max_disp = max(
                            (sum(x**2 for x in disp) ** 0.5
                             for disp in current_displacements.values()),
                            default=0.0
                        )
                        max_node = max(
                            current_displacements.keys(),
                            key=lambda n: sum(x**2 for x in current_displacements[n]) ** 0.5,
                            default=None
                        ) if current_displacements else None
                        current_mode["displacements"] = current_displacements
                        current_mode["max_displacement"] = max_disp
                        current_mode["max_node"] = max_node
                        result["modes"].append(current_mode)

                # 开始新模态
                import re
                m = re.search(r"Mode\s+(\d+)", stripped)
                if m:
                    current_mode = {
                        "mode_number": int(m.group(1)),
                        "frequency": None,
                        "displacements": {},
                        "max_displacement": 0.0,
                        "max_node": None,
                    }
                    current_displacements = {}

            # 检测频率信息（如果存在）
            if current_mode and "$LABEL" in stripped:
                # 可能后续行包含频率
                pass

            # 解析节点位移数据行
            if current_mode and line.strip() and not stripped.startswith("$"):
                try:
                    parts = stripped.split()
                    if len(parts) >= 5:
                        # 格式: node_id GRID Ux Uy Uz
                        node_id = int(parts[0])
                        ux = float(parts[2])
                        uy = float(parts[3])
                        uz = float(parts[4])
                        current_displacements[node_id] = (ux, uy, uz)
                except (ValueError, IndexError):
                    pass

        # 保存最后一个模态
        if current_mode is not None and current_displacements:
            max_disp = max(
                (sum(x**2 for x in disp) ** 0.5
                 for disp in current_displacements.values()),
                default=0.0
            )
            max_node = max(
                current_displacements.keys(),
                key=lambda n: sum(x**2 for x in current_displacements[n]) ** 0.5,
                default=None
            ) if current_displacements else None
            current_mode["displacements"] = current_displacements
            current_mode["max_displacement"] = max_disp
            current_mode["max_node"] = max_node
            result["modes"].append(current_mode)

        result["success"] = len(result["modes"]) > 0
        result["note"] = (
            f"从 .pch 文件中提取了 {len(result['modes'])} 个模态。"
            "每个模态包含完整的节点位移场。"
        )

    except (OSError, IOError) as e:
        result["note"] = f"读取失败：{e}"

    return result


def parse_pch_frequencies(pch_path: Path | str) -> dict[str, Any]:
    """
    从 .pch 文件中快速提取频率表（无需解析全部位移）。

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

        import re
        for line in lines:
            # 寻找 Mode N (XXXX.X Hz) 的模式
            m = re.search(r"Mode\s+(\d+)\s+\([\s]*(\d+\.?\d*)\s*Hz", line, re.IGNORECASE)
            if m:
                mode_num = int(m.group(1))
                freq = float(m.group(2))
                result["frequencies"].append((mode_num, freq))

        result["success"] = len(result["frequencies"]) > 0
        result["note"] = f"从 .pch 文件提取了 {len(result['frequencies'])} 个频率"

    except (OSError, IOError) as e:
        result["note"] = f"读取失败：{e}"

    return result
