"""
MxSim .mx 输入文件生成模块

.mx 格式与 Abaqus .inp 高度相似，使用 *keyword 语法。

已确认的关键字（来自实验资料 NL.mx 和实际求解器测试）：
  *implicit_analysis
  *subcase, name = "..."
  *analysis, type = nonlinear, nlgeo = yes|no, sparsematrix = symm, direct = no
  *static
  <tinc>, <nstep>, <tinc_min>, <tinc_max>   (时间步参数)
  *spc
  "SPC_NAME"       (在控制块中引用 SPC 名称)
  *output
  displacement
  estress
  *node
  *element, type = D3T4, part = "...", section = "..."   ← MxSim 用 D3T4，非 C3D8
  *material, type = isolinearelastic, name = "..."
  <E>, <nu>
  *density
  <rho>
  *section, type = structural, name = "...", mat = "..."
  *solidsection
  *set, type = node|element|elementsurface, name = "..."
  *spc, set = "...", name = "..."
  encastre | <dof>, <value>
  *cload, set = "...", name = "..."    (在数据区，非控制块)
  <dof>, <force>
  *globaloutput
  stress
  displacement
  *end*

注意：
  - 线性静态用 type = nonlinear, nlgeo = no
  - 单元类型：D3T4（四节点四面体），D3H8 待确认
  - 控制块中 *spc 只列名称，不用 *cload；载荷在数据区定义
"""

from __future__ import annotations

import math
from typing import NamedTuple


# ─── 参数结构 ─────────────────────────────────────────────────────────────────

class MaterialLinearElastic(NamedTuple):
    name: str
    E: float       # 杨氏模量 (MPa)
    nu: float      # 泊松比
    rho: float     # 密度 (t/mm³) = kg/mm³ × 1e-3 for steel: 7.85e-9


class CantileverParams(NamedTuple):
    """悬臂梁参数（单位：mm, MPa, N）"""
    length: float = 200.0
    width: float = 10.0
    height: float = 10.0
    E: float = 210000.0    # 钢材杨氏模量 (MPa)
    nu: float = 0.3
    rho: float = 7.85e-9   # 密度 (t/mm³)
    tip_load: float = 1000.0   # 右端集中力 Z 方向 (N)
    mesh_size: float = 2.0     # 网格尺寸 (mm)


# ─── 解析解 ───────────────────────────────────────────────────────────────────

def cantilever_analytical(params: CantileverParams) -> dict[str, float]:
    """
    欧拉-伯努利悬臂梁解析解。

    假设：
      - 梁沿 X 轴，长度 L
      - 截面 b×h（宽×高）
      - Z 方向弯曲（高度方向）
      - 右端（x=L）施加集中力 F（Z 方向）

    返回：
      tip_displacement_mm : 端部 Z 方向位移 (mm)
      max_stress_MPa      : 固定端最大弯曲应力 (MPa)
      moment_of_inertia   : 截面惯性矩 (mm⁴)
    """
    L = params.length
    b = params.width
    h = params.height
    E = params.E
    F = params.tip_load

    I = b * h**3 / 12.0
    delta = F * L**3 / (3.0 * E * I)
    sigma_max = F * L * (h / 2.0) / I

    return {
        "tip_displacement_mm": round(delta, 6),
        "max_stress_MPa": round(sigma_max, 4),
        "moment_of_inertia_mm4": round(I, 4),
        "formula": "δ = F·L³/(3·E·I), σ_max = M·c/I",
    }


# ─── 网格生成（D3T4 四面体网格） ──────────────────────────────────────────────

def _generate_tet_mesh(
    length: float, width: float, height: float, mesh_size: float
) -> tuple[list[tuple[float, float, float]], list[tuple[int, ...]]]:
    """
    将梁体分割为规则的 D3T4 四节点四面体单元。

    先生成结构化六面体网格，每个六面体拆分为 5 个四面体。

    坐标系：
      X: 梁轴方向（0 → length）
      Y: 宽度方向（0 → width）
      Z: 高度方向（0 → height）

    返回 (nodes, elements)
      nodes    : [(x, y, z), ...]，1-indexed ID = index+1
      elements : [(n1, n2, n3, n4), ...]，4节点四面体
    """
    nx = max(2, round(length / mesh_size) + 1)
    ny = max(2, round(width / mesh_size) + 1)
    nz = max(2, round(height / mesh_size) + 1)

    dx = length / (nx - 1)
    dy = width / (ny - 1)
    dz = height / (nz - 1)

    nodes: list[tuple[float, float, float]] = []
    for k in range(nz):
        for j in range(ny):
            for i in range(nx):
                nodes.append((i * dx, j * dy, k * dz))

    def node_id(i: int, j: int, k: int) -> int:
        return k * ny * nx + j * nx + i + 1  # 1-indexed

    # 每个六面体拆为 5 个四面体（标准拆分方式）
    elements: list[tuple[int, ...]] = []
    for k in range(nz - 1):
        for j in range(ny - 1):
            for i in range(nx - 1):
                # 六面体的 8 个节点
                v0 = node_id(i,     j,     k)
                v1 = node_id(i + 1, j,     k)
                v2 = node_id(i + 1, j + 1, k)
                v3 = node_id(i,     j + 1, k)
                v4 = node_id(i,     j,     k + 1)
                v5 = node_id(i + 1, j,     k + 1)
                v6 = node_id(i + 1, j + 1, k + 1)
                v7 = node_id(i,     j + 1, k + 1)

                # 拆为 5 个四面体（标准拆分，保证正雅克比）
                elements.append((v0, v1, v3, v4))
                elements.append((v1, v2, v3, v6))
                elements.append((v1, v5, v6, v4))   # 注意：非 (v4,v5,v6,v1)，后者雅克比为负
                elements.append((v3, v4, v6, v7))
                elements.append((v1, v3, v4, v6))

    return nodes, elements


def _find_fixed_nodes(
    nodes: list[tuple[float, float, float]], tol: float = 1e-6
) -> list[int]:
    """返回 x ≈ 0 的所有节点 ID（固定端）。"""
    return [i + 1 for i, (x, _, _) in enumerate(nodes) if abs(x) < tol]


def _find_tip_nodes(
    nodes: list[tuple[float, float, float]], length: float, tol: float = 1e-6
) -> list[int]:
    """返回 x ≈ length 的所有节点 ID（自由端）。"""
    return [i + 1 for i, (x, _, _) in enumerate(nodes) if abs(x - length) < tol]


# ─── .mx 文件生成 ─────────────────────────────────────────────────────────────

def generate_cantilever_mx(params: CantileverParams | None = None) -> str:
    """
    生成悬臂梁静力分析的 .mx 输入文件内容。

    加载方式：
      - 左端（x=0）完全固定（encastre）
      - 右端（x=L）施加等效端部位移（由 tip_load 通过解析公式换算）
        δ = F·L³/(3·E·I)

    说明：MxSim 命令行求解器（v2.0.3.0）的集中力关键字尚未确认，
    本版本用等效位移驱动以保证求解器接受输入文件。
    应力结果仍可与解析解对比：σ_max = F·L·c / I。

    返回 .mx 文件的完整文本内容。
    """
    if params is None:
        params = CantileverParams()

    nodes, elements = _generate_tet_mesh(
        params.length, params.width, params.height, params.mesh_size
    )

    fixed_nodes = _find_fixed_nodes(nodes)
    tip_nodes = _find_tip_nodes(nodes, params.length)

    # 等效端部位移（由解析公式换算）
    I = params.width * params.height**3 / 12.0
    tip_disp = params.tip_load * params.length**3 / (3.0 * params.E * I)

    lines: list[str] = []

    # ── 分析控制（线性准静态：nonlinear + nlgeo=no）──
    lines += [
        "*implicit_analysis",
        '*subcase, name = "Case_1"',
        "*analysis, type = nonlinear, nlgeo = no, sparsematrix = symm, direct = no",
        "*static",
        "1.0, 1, 0.1, 1.0",
        "*spc",
        '"FIXED"',
        '"TIP_DISP"',
        "*output",
        "displacement",
        "estress",
        "",
    ]

    # ── 节点坐标 ──
    lines.append("*node")
    for i, (x, y, z) in enumerate(nodes):
        lines.append(f"  {i + 1:8d},  {x:16.8f},  {y:16.8f},  {z:16.8f}")
    lines.append("")

    # ── 单元连接（D3T4：四节点四面体，正雅克比顺序）──
    lines.append('*element, type = D3T4, part = "BEAM-1", section = "Property_1"')
    for i, conn in enumerate(elements):
        node_str = ", ".join(str(n) for n in conn)
        lines.append(f"  {i + 1:8d},  {node_str}")
    lines.append("")

    # ── 装配 ──
    lines += [
        '*assembly, name = "cantilever-1"',
        "*subpart",
        '"BEAM-1"',
        "",
    ]

    # ── 材料 ──
    lines += [
        '*material, type = isolinearelastic, name = "STEEL"',
        f"{params.E}, {params.nu}",
        "*density",
        f"{params.rho}",
        "",
        '*section, type = structural, name = "Property_1", mat = "STEEL"',
        "*solidsection",
        "",
    ]

    # ── SPC：固定端（encastre）──
    lines += [
        '*spc, set = "FIXED_NODES", name = "FIXED"',
        "encastre",
        "",
    ]

    # ── SPC：自由端等效位移（Z 方向，向下 = 负）──
    lines += [
        '*spc, set = "TIP_NODES", name = "TIP_DISP"',
        f"3, {-abs(tip_disp):.8f}",
        "",
    ]

    # ── 节点集（在 SPC 定义之后，与 NL.mx 一致）──
    lines.append('*set, type = node, name = "FIXED_NODES"')
    _write_id_list(lines, fixed_nodes)
    lines.append("")

    lines.append('*set, type = node, name = "TIP_NODES"')
    _write_id_list(lines, tip_nodes)
    lines.append("")

    lines += [
        "*globaloutput",
        "stress",
        "displacement",
        "*end*",
    ]

    return "\n".join(lines)

    return "\n".join(lines)


def _write_id_list(lines: list[str], ids: list[int], per_row: int = 16) -> None:
    """将 ID 列表按每行 per_row 个写入。"""
    for i in range(0, len(ids), per_row):
        chunk = ids[i : i + per_row]
        lines.append("   " + ",   ".join(str(x) for x in chunk))


# ─── 通用 .mx 文件写入工具 ────────────────────────────────────────────────────

def write_mx_file(content: str, path: str | None = None) -> str:
    """
    将 .mx 内容写入文件。

    path 为 None 时使用临时文件。
    返回写入的文件路径（字符串）。
    """
    import tempfile
    from pathlib import Path as P

    if path is None:
        fd, path = tempfile.mkstemp(suffix=".mx", prefix="mxsim_")
        import os
        os.close(fd)

    P(path).write_text(content, encoding="utf-8")
    return path
