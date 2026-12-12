"""
MxSim STEP 文件导入和网格划分模块（问题 #4 修复）

功能：
  - 从 STEP 文件导入几何（需要 OCC/OCCT）
  - 生成 TET10（二阶四面体）网格
  - 自动修正 gmsh ↔ Abaqus 节点序列差异（问题 #9）
  - 生成 MxSim .mx 输入文件

注意：OCC 7.9.0 已包含在 MxSim 安装目录中（tools/OCC7.9.0）。
      当前版本优先支持 gmsh + 参数化调用的方案；
      若要直接在求解器侧支持 STEP 读取需要链接 OCC（待后续增强）。
"""

from __future__ import annotations

import json
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

try:
    import gmsh
    HAS_GMSH = True
except ImportError:
    HAS_GMSH = False


class MeshStats(NamedTuple):
    """网格统计信息"""
    nodes_count: int
    elements_count: int
    volume: float
    mass: float  # 基于 rho
    min_edge_length: float
    max_edge_length: float
    element_type: str  # "TET10" 或 "D3T4"


def import_step(step_path: Path | str) -> dict[str, Any]:
    """
    检查 STEP 文件是否可读，提取元数据（需要 OCC）。

    返回：
      {
        "success": bool,
        "path": str,
        "filesize_mb": float,
        "is_valid": bool,
        "note": str,
      }
    """
    step_path = Path(step_path).resolve()

    result = {
        "success": step_path.exists(),
        "path": str(step_path),
        "filesize_mb": 0.0,
        "is_valid": False,
        "note": "",
    }

    if not result["success"]:
        result["note"] = f"STEP 文件不存在：{step_path}"
        return result

    result["filesize_mb"] = step_path.stat().st_size / (1024 * 1024)

    # 基础检查：STEP 文件头
    try:
        with open(step_path, "r", encoding="utf-8", errors="ignore") as f:
            header = f.read(500)
            if "ISO-10303" in header or "STEP" in header:
                result["is_valid"] = True
                result["note"] = f"STEP 文件有效（大小 {result['filesize_mb']:.2f} MB）"
            else:
                result["note"] = "文件不符合 STEP 格式"
    except Exception as e:
        result["note"] = f"读取失败：{e}"

    return result


def generate_tet10_mesh(
    step_path: Path | str,
    mesh_size: float = 3.0,
    *,
    density: float = 1.2e-9,  # t/mm³（钢）
) -> dict[str, Any]:
    """
    用 gmsh 从 STEP 文件生成 TET10（10节点二阶四面体）网格。

    参数：
      step_path : STEP 文件路径
      mesh_size : 目标网格尺寸（mm），默认 3.0 mm
      density   : 材料密度（t/mm³）

    返回：
      {
        "success": bool,
        "nodes": [(x, y, z), ...],
        "elements": [(n1, ..., n10), ...],  # TET10 节点序列已修正
        "stats": MeshStats,
        "mx_content": str,  # 生成的 .mx 文件内容
        "note": str,
      }
    """
    result = {
        "success": False,
        "nodes": [],
        "elements": [],
        "stats": None,
        "mx_content": None,
        "note": "",
    }

    if not HAS_GMSH:
        result["note"] = (
            "gmsh Python 模块未安装。"
            "请运行：pip install gmsh"
        )
        return result

    step_path = Path(step_path).resolve()
    if not step_path.exists():
        result["note"] = f"STEP 文件不存在：{step_path}"
        return result

    try:
        gmsh.initialize()
        gmsh.option.setNumber("General.Terminal", 0)  # 禁用 gmsh 日志打印

        # 加载 STEP 几何
        gmsh.model.add("rail")
        try:
            gmsh.model.occ.importShapes(str(step_path))
        except Exception as e:
            result["note"] = f"无法导入 STEP：{e}"
            gmsh.finalize()
            return result

        gmsh.model.occ.synchronize()

        # 设置网格大小
        gmsh.option.setNumber("Mesh.CharacteristicLengthMax", mesh_size)
        gmsh.option.setNumber("Mesh.CharacteristicLengthMin", mesh_size * 0.1)

        # 生成三维网格，单元阶数为 2（二阶）
        gmsh.model.mesh.generate(3)
        gmsh.model.mesh.setOrder(2)  # 升阶到 TET10（10 节点）

        # 提取节点
        node_tags, node_coords, _ = gmsh.model.mesh.getNodes()
        nodes = []
        node_map = {}  # 从 gmsh 节点编号到连续编号的映射
        for i, tag in enumerate(node_tags):
            x, y, z = node_coords[i*3:(i+1)*3]
            nodes.append((x, y, z))
            node_map[tag] = i + 1  # 1-indexed

        # 提取 3D 单元（应该都是 TET10）
        element_types, element_tags, element_connectivities = gmsh.model.mesh.getElements(dim=3)

        elements = []
        gmsh_tet10_conn = []

        for elem_type, tags, conns in zip(element_types, element_tags, element_connectivities):
            # gmsh 中 TET10 的类型号是 29
            if elem_type != 29:
                result["note"] = f"警告：发现非 TET10 单元类型 {elem_type}，可能无法正常处理"

            # conns 是连续数组，每 10 个一个单元
            for i in range(0, len(conns), 10):
                gmsh_nodes = conns[i:i+10]
                # gmsh 节点编号 → 连续编号
                elem_nodes = tuple(node_map[tag] for tag in gmsh_nodes)
                gmsh_tet10_conn.append(elem_nodes)

        # 问题 #9 修复：修正 gmsh ↔ MxSim 节点序列
        # MxSim/Abaqus 顺序：(v0, v1, v2, v3, e01, e12, e02, e03, e13, e23)
        # 本机 gmsh(V2.0 环境) 实测：(v0, v1, v2, v3, e01, e12, e02, e03, e23, e13)
        # 差异仅为最后两个中节点槽位互换，即 [0,1,2,3,5,4]（该置换为对换，方向不影响）
        #
        # 注意：不同 gmsh 版本 / 高阶优化设置下中节点槽序可能不同，
        # 因此下面保留"按几何位置反推"的做法，只把目标棱序改对。
        elements = _fix_tet10_node_ordering(gmsh_tet10_conn, nodes)

        # 计算统计信息
        volume = _compute_volume(nodes, elements)
        mass = volume * density

        # 计算边长统计
        edge_lengths = _compute_edge_lengths(nodes, elements)
        min_edge = min(edge_lengths) if edge_lengths else 0
        max_edge = max(edge_lengths) if edge_lengths else 0

        stats = MeshStats(
            nodes_count=len(nodes),
            elements_count=len(elements),
            volume=volume,
            mass=mass,
            min_edge_length=min_edge,
            max_edge_length=max_edge,
            element_type="TET10",
        )

        result["nodes"] = nodes
        result["elements"] = elements

        # P1 强制校验：每个中节点必须落在对应棱中点（阈值 1e-3 棱长）
        bad = 0
        worst = 0.0
        for elem in elements:
            if len(elem) != 10:
                continue
            P = [nodes[elem[k] - 1] for k in range(4)]
            for s, (i, j) in enumerate([(0,1),(1,2),(0,2),(0,3),(1,3),(2,3)]):
                mx = [(P[i][d] + P[j][d]) / 2.0 for d in range(3)]
                Q = nodes[elem[4 + s] - 1]
                d = sum((Q[k] - mx[k]) ** 2 for k in range(3)) ** 0.5
                L = sum((P[i][k] - P[j][k]) ** 2 for k in range(3)) ** 0.5
                rel = d / L if L > 0 else 0.0
                worst = max(worst, rel)
                if rel > 1e-3:
                    bad += 1
                    break
        if bad:
            raise RuntimeError(
                f"TET10 中节点顺序校验失败：{bad}/{len(elements)} 个单元超差"
                f"（最大相对误差 {worst:.3e}）。节点顺序错误，拒绝输出网格。"
            )

        result["stats"] = stats._asdict()  # 转为 dict 以便 JSON 序列化
        result["success"] = True
        result["note"] = (
            f"网格生成成功：{len(nodes)} 节点，{len(elements)} 个 TET10 单元，"
            f"体积 {volume:.2f} mm³，质量 {mass:.6f} t"
        )

        gmsh.finalize()

    except Exception as e:
        result["note"] = f"网格生成失败：{e}"
        try:
            gmsh.finalize()
        except:
            pass

    return result


def _fix_tet10_node_ordering(
    elements: list[tuple[int, ...]],
    nodes: list[tuple[float, float, float]],
) -> list[tuple[int, ...]]:
    """
    修正 gmsh TET10 节点序列以匹配 Abaqus/MxSim 约定（问题 #9）。

    gmsh 和 Abaqus 对 TET10 的中边节点（6 个）编号约定不同：
      gmsh:  (v0, v1, v2, v3, e01, e12, e20, e03, e13, e23)  [0-9]
      Abaqus: (v0, v1, v2, v3, e01, e02, e03, e12, e13, e23) [0-9]

    实测差异为第 8、9 个槽位互换 [0,1,2,3,5,4]。

    此函数用"中边节点与对应棱中点最近匹配"的原理自动反推和修正。
    """
    corrected = []
    for elem in elements:
        if len(elem) != 10:
            corrected.append(elem)
            continue

        # 四面体顶点（前 4 个）
        v = [nodes[elem[i] - 1] for i in range(4)]  # 转为坐标

        # 期望的中边节点对应的棱
        # MxSim D3T10 中节点棱序 = Abaqus C3D10 棱序：
        #   e01, e12, e02, e03, e13, e23
        expected_edges = [
            (0, 1),  # 第5个节点  e01
            (1, 2),  # 第6个节点  e12
            (0, 2),  # 第7个节点  e02
            (0, 3),  # 第8个节点  e03
            (1, 3),  # 第9个节点  e13
            (2, 3),  # 第10个节点 e23
        ]

        # 计算各棱的中点
        edge_midpoints = []
        for i, j in expected_edges:
            mid = (
                (v[i][0] + v[j][0]) / 2,
                (v[i][1] + v[j][1]) / 2,
                (v[i][2] + v[j][2]) / 2,
            )
            edge_midpoints.append(mid)

        # gmsh 给出的 6 个中边节点坐标（后 6 个）
        gmsh_mids = [nodes[elem[i] - 1] for i in range(4, 10)]

        # 最近邻匹配：为每个期望的中点找到最接近的 gmsh 节点
        reorder = [0] * 6
        used = set()
        for exp_idx, exp_mid in enumerate(edge_midpoints):
            best_gmsh_idx = -1
            best_dist = float('inf')
            for gmsh_idx, gmsh_mid in enumerate(gmsh_mids):
                if gmsh_idx in used:
                    continue
                dist = sum((a - b) ** 2 for a, b in zip(exp_mid, gmsh_mid)) ** 0.5
                if dist < best_dist:
                    best_dist = dist
                    best_gmsh_idx = gmsh_idx
            if best_gmsh_idx >= 0:
                reorder[exp_idx] = elem[4 + best_gmsh_idx]  # 对应的节点编号
                used.add(best_gmsh_idx)

        # 重新排列：(v0, v1, v2, v3, 修正后的 6 个中边)
        corrected_elem = tuple(list(elem[:4]) + reorder)
        corrected.append(corrected_elem)

    return corrected


def _compute_volume(
    nodes: list[tuple[float, float, float]],
    elements: list[tuple[int, ...]],
) -> float:
    """计算所有 TET10 单元的总体积（mm³）。"""
    total = 0.0
    for elem in elements:
        # 仅用四个顶点计算（TET10 的核心）
        v0 = nodes[elem[0] - 1]
        v1 = nodes[elem[1] - 1]
        v2 = nodes[elem[2] - 1]
        v3 = nodes[elem[3] - 1]

        # 四面体体积 = |det([v1-v0, v2-v0, v3-v0])| / 6
        a = (v1[0] - v0[0], v1[1] - v0[1], v1[2] - v0[2])
        b = (v2[0] - v0[0], v2[1] - v0[1], v2[2] - v0[2])
        c = (v3[0] - v0[0], v3[1] - v0[1], v3[2] - v0[2])

        det = (
            a[0] * (b[1] * c[2] - b[2] * c[1]) -
            a[1] * (b[0] * c[2] - b[2] * c[0]) +
            a[2] * (b[0] * c[1] - b[1] * c[0])
        )
        total += abs(det) / 6.0

    return total


def _compute_edge_lengths(
    nodes: list[tuple[float, float, float]],
    elements: list[tuple[int, ...]],
) -> list[float]:
    """计算所有边的长度。"""
    edges = set()
    for elem in elements:
        # TET10 的 12 条边（由顶点和中点节点对定义）
        edge_pairs = [
            (0, 1), (0, 2), (0, 3), (1, 2), (1, 3), (2, 3),  # 顶点间
            (0, 4), (1, 5), (2, 6), (0, 7), (1, 8), (2, 9),  # 顶点到中点
        ]
        for i, j in edge_pairs:
            if i < len(elem) and j < len(elem):
                edge = tuple(sorted([elem[i], elem[j]]))
                edges.add(edge)

    lengths = []
    for n1, n2 in edges:
        p1 = nodes[n1 - 1]
        p2 = nodes[n2 - 1]
        length = sum((a - b) ** 2 for a, b in zip(p1, p2)) ** 0.5
        lengths.append(length)

    return lengths
