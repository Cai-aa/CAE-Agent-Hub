"""P2-modular: 8-block Peridigm YAML schema, real-time assembler, checker, compiler & solver runner.

Designed alongside (without modifying) the Paper 13 P1 strict kernel (`casespec.py` / `compiler.py`).
Supports progressive convergence across the 8 canonical Peridigm YAML blocks:
  1. Discretization      (Text File lattice/multi-block/disk+ball, or Exodus .g)
  2. Materials           (Multi-material Elastic with (K, G) or (E, nu) derivation)
  3. Damage Models       (Optional Critical Stretch with G0-derived or explicit literature s0)
  4. Blocks              (Multi-block mapping to Material, Damage Model, and Horizon)
  5. Contact             (Optional Short Range Force contact model + block-pair interactions)
  6. Boundary Conditions (Initial Velocity, Prescribed Displacement, Body Force + node sets)
  7. Solver              (Explicit Verlet with Safety Factor or Fixed dt)
  8. Output              (Output_1 field data + optional Output_2 global history table)
"""
from __future__ import annotations

import copy
import datetime as _dt
import difflib
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any, Callable

import numpy as np
import yaml

from . import config, geometry, profile, xml_input
from .compiler import sha256_file
from .executor import RUN_ENV, classify, parse_log

BLOCK_DEFS: list[dict[str, str]] = [
    {"id": "discretization", "yaml_key": "Discretization", "title": "离散与几何", "short": "1. Discretization"},
    {"id": "materials", "yaml_key": "Materials", "title": "材料本构", "short": "2. Materials"},
    {"id": "damage_models", "yaml_key": "Damage Models", "title": "断裂/损伤准则", "short": "3. Damage"},
    {"id": "blocks", "yaml_key": "Blocks", "title": "材料块与视界", "short": "4. Blocks"},
    {"id": "contact", "yaml_key": "Contact", "title": "接触边界", "short": "5. Contact"},
    {"id": "boundary_conditions", "yaml_key": "Boundary Conditions", "title": "非接触初边值", "short": "6. BCs"},
    {"id": "solver", "yaml_key": "Solver", "title": "求解器与时间步", "short": "7. Solver"},
    {"id": "output", "yaml_key": "Output", "title": "输出场与历史表", "short": "8. Output"},
]

BLOCK_IDS = [b["id"] for b in BLOCK_DEFS]

PERIDIGM_ROOT = config.PERIDIGM_ROOT
OFFICIAL_DISK_IMPACT_G = PERIDIGM_ROOT / "examples" / "disk_impact" / "disk_impact.g"
LIGHT_CONTACT_G = PERIDIGM_ROOT / "test" / "regression" / "Contact_Perforation" / "Contact_Perforation.g"

# Curated SI material presets aligned with Peridigm official examples and meeting notes
MATERIAL_PRESETS: dict[str, dict[str, Any]] = {
    "brittle_glass_disk": {
        "label": "脆性玻璃圆盘 (disk_impact 标准)",
        "model": "Elastic",
        "density": 2200.0,
        "bulk_modulus": 14.90e9,
        "shear_modulus": 8.94e9,
        "source": "template:disk_impact.yaml",
    },
    "steel_ball": {
        "label": "弹性钢球 (disk_impact 标准)",
        "model": "Elastic",
        "density": 7700.0,
        "bulk_modulus": 160.00e9,
        "shear_modulus": 78.30e9,
        "source": "template:disk_impact.yaml",
    },
    "elastic_bar_std": {
        "label": "标准弹性杆 (wave_in_bar 模板)",
        "model": "Elastic",
        "density": 2200.0,
        "bulk_modulus": 14.90e9,
        "shear_modulus": 8.94e9,
        "source": "template:wave_in_bar.yaml",
    },
    "mortar": {
        "label": "水泥砂浆 (Mortar, E≈25 GPa, ν≈0.20)",
        "model": "Elastic",
        "density": 2150.0,
        "E": 25.0e9,
        "nu": 0.20,
        "bulk_modulus": 25.0e9 / (3.0 * (1.0 - 2.0 * 0.20)),
        "shear_modulus": 25.0e9 / (2.0 * (1.0 + 0.20)),
        "source": "template:mortar_rubber_interface",
    },
    "rubber": {
        "label": "弹性橡胶 (Rubber, E≈50 MPa, ν≈0.45)",
        "model": "Elastic",
        "density": 1150.0,
        "E": 50.0e6,
        "nu": 0.45,
        "bulk_modulus": 50.0e6 / (3.0 * (1.0 - 2.0 * 0.45)),
        "shear_modulus": 50.0e6 / (2.0 * (1.0 + 0.45)),
        "source": "template:mortar_rubber_interface",
    },
    "steel_t2": {
        "label": "高强钢板 (P1 T2 断裂标准, E=192 GPa)",
        "model": "Elastic",
        "density": 8000.0,
        "E": 192.0e9,
        "nu": 1.0 / 3.0,
        "bulk_modulus": 192.0e9,
        "shear_modulus": 72.0e9,
        "G0": 82900.0,
        "source": "template:p1_t2_fracture",
    },
}


def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def kg_from_e_nu(E: float, nu: float) -> tuple[float, float]:
    K = float(E) / (3.0 * (1.0 - 2.0 * float(nu)))
    G = float(E) / (2.0 * (1.0 + float(nu)))
    return K, G


def e_nu_from_kg(K: float, G: float) -> tuple[float, float]:
    E = 9.0 * K * G / (3.0 * K + G)
    nu = (3.0 * K - 2.0 * G) / (2.0 * (3.0 * K + G))
    return E, nu


def new_draft(
    draft_id: str = "modular_case",
    title: str = "新 Peridigm 仿真建模",
    scenario_kind: str = "custom",
    user_idea: str = "",
) -> dict[str, Any]:
    """Create an empty 8-block modular YAML draft."""
    return {
        "draft_id": draft_id,
        "profile": "P2-modular",
        "revision": 1,
        "title": title,
        "scenario_kind": scenario_kind,
        "user_idea": user_idea,
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
        "blocks": {
            "discretization": {
                "type": None,               # "Text File" | "Exodus"
                "geometry_kind": None,      # "bar_1mat" | "bar_2mat" | "plate_precrack" | "disk_impact_points" | "disk_impact_exodus"
                "dimensions": {},           # e.g. {"Lx": 0.02, "Ly": 0.002, "Lz": 0.002} or {"disk_radius": 0.02, ...}
                "spacing": None,            # h in meters (Text File)
                "exodus_mesh_file": None,   # basename in run dir
                "exodus_source_path": None, # absolute path to .g mesh
                "precrack": None,           # optional dict {"x0", "y0", "length", "normal"}
                "source": None,
            },
            "materials": {
                "items": {},  # name -> {"model", "density", "bulk_modulus", "shear_modulus", "E"?, "nu"?, "source"}
            },
            "damage_models": {
                "applicable": None,         # True | False | None (undecided)
                "items": {},                # name -> {"model": "Critical Stretch", "critical_stretch": float, "G0"?, "horizon_ref"?, "source"}
            },
            "blocks": {
                "items": [],  # [{"name", "block_names", "material", "damage_model"?, "horizon", "source"}]
            },
            "contact": {
                "applicable": None,         # True | False | None (undecided)
                "search_radius": None,
                "search_frequency": None,
                "models": {},               # name -> {"model": "Short Range Force", "contact_radius", "spring_constant", "source"}
                "interactions": [],         # [{"name", "first_block", "second_block", "contact_model"}]
                "source": None,
            },
            "boundary_conditions": {
                "items": [],  # [{"name", "type", "region"?, "node_set"?, "coordinate", "value", "source"}]
            },
            "solver": {
                "initial_time": 0.0,
                "final_time": None,
                "integrator": "Verlet",
                "safety_factor": None,
                "fixed_dt": None,
                "source": None,
            },
            "output": {
                "output_1": {
                    "file_type": "ExodusII",
                    "filename": None,
                    "frequency": None,
                    "variables": [],
                    "source": None,
                },
                "output_2": {
                    "enabled": False,
                    "file_type": "ExodusII",
                    "filename": None,
                    "frequency": None,
                    "variables": [],
                    "source": None,
                },
            },
        },
        "last_yaml": "",
        "history": [],
        "last_check": None,
        "runs": [],
    }


def _recompute_derived_fields(draft: dict[str, Any]) -> None:
    """Keep deterministic derived fields synchronized (K/G from E/nu, s0 from G0 when requested)."""
    b = draft["blocks"]
    mats = b["materials"]["items"]
    for m in mats.values():
        if m.get("E") is not None and m.get("nu") is not None:
            if m.get("bulk_modulus") is None or m.get("shear_modulus") is None:
                K, G = kg_from_e_nu(float(m["E"]), float(m["nu"]))
                m["bulk_modulus"] = K
                m["shear_modulus"] = G

    # If a damage model specifies G0 + derives_from_G0 and we know material & horizon, recompute s0
    dmgs = b["damage_models"]["items"]
    for dname, d in dmgs.items():
        if d.get("G0") is not None and d.get("derives_from_G0"):
            # find block using this damage model
            blk = next((x for x in b["blocks"]["items"] if x.get("damage_model") == dname), None)
            if blk and blk.get("horizon") and blk.get("material") in mats:
                mat = mats[blk["material"]]
                K = float(mat.get("bulk_modulus") or 0.0)
                delta = float(blk["horizon"])
                G0 = float(d["G0"])
                if K <= 0 or delta <= 0 or G0 < 0:
                    continue        # non-physical input: leave s0 alone and let M-MAT-01 / M-NL-01 report it
                d["critical_stretch"] = math.sqrt(5.0 * G0 / (9.0 * K * delta))
                d["formula"] = "s0 = sqrt(5*G0 / (9*K*delta))"


def evaluate_blocks(draft: dict[str, Any]) -> dict[str, Any]:
    """Compute per-block convergence status, missing items, and overall percentage."""
    b = draft["blocks"]
    statuses: list[dict[str, Any]] = []

    # 1. Discretization
    disc = b["discretization"]
    disc_missing = []
    if not disc.get("type"):
        disc_missing.append("离散类型 (Text File 点云 或 Exodus .g 网格)")
    elif disc["type"] == "Text File":
        if not disc.get("geometry_kind"):
            disc_missing.append("几何构型 (单/双材料杆、预裂纹板或球板冲击)")
        if not disc.get("dimensions"):
            disc_missing.append("几何尺寸 (SI 单位 m)")
        if not disc.get("spacing") or float(disc["spacing"]) <= 0:
            disc_missing.append("粒子间距 h")
    elif disc["type"] == "Exodus":
        if not disc.get("exodus_mesh_file") or not disc.get("exodus_source_path"):
            disc_missing.append("Exodus 网格文件 (.g)")
    disc_status = "complete" if not disc_missing else ("partial" if disc.get("type") or disc.get("geometry_kind") else "missing")
    statuses.append({
        **BLOCK_DEFS[0],
        "status": disc_status,
        "missing": disc_missing,
        "summary": _block_summary(draft, "discretization"),
    })

    # 2. Materials
    mats = b["materials"]["items"]
    mat_missing = []
    expected_mats = 2 if disc.get("geometry_kind") in ("bar_2mat", "disk_impact_points", "disk_impact_exodus") else 1
    if not mats:
        mat_missing.append(f"至少 {expected_mats} 种材料参数 (Density, Bulk/Shear Modulus 或 E/ν)")
    else:
        if len(mats) < expected_mats:
            mat_missing.append(f"当前仅定义 {len(mats)} 种材料，该双体/双相模型需要 {expected_mats} 种材料")
        for name, m in mats.items():
            for req, label in (("density", "Density"), ("bulk_modulus", "Bulk Modulus"), ("shear_modulus", "Shear Modulus")):
                if m.get(req) is None or float(m[req]) <= 0:
                    mat_missing.append(f"{name}.{label}")
    mat_status = "complete" if not mat_missing else ("partial" if mats else "missing")
    statuses.append({
        **BLOCK_DEFS[1],
        "status": mat_status,
        "missing": mat_missing,
        "summary": _block_summary(draft, "materials"),
    })

    # 3. Damage Models
    dmg = b["damage_models"]
    dmg_missing = []
    if dmg.get("applicable") is False:
        dmg_status = "optional"
    elif dmg.get("applicable") is None:
        dmg_status = "missing"
        dmg_missing.append("是否启用损伤/断裂模型 (如 Critical Stretch)")
    else:
        if not dmg["items"]:
            dmg_missing.append("损伤模型名称与临界伸长率 Critical Stretch (s0)")
        else:
            for dname, d in dmg["items"].items():
                if not d.get("model"):
                    dmg_missing.append(f"{dname}.Damage Model")
                if d.get("critical_stretch") is None or float(d["critical_stretch"]) <= 0:
                    dmg_missing.append(f"{dname}.Critical Stretch (s0)")
        dmg_status = "complete" if not dmg_missing else ("partial" if dmg["items"] else "missing")
    statuses.append({
        **BLOCK_DEFS[2],
        "status": dmg_status,
        "missing": dmg_missing,
        "summary": _block_summary(draft, "damage_models"),
    })

    # 4. Blocks
    blks = b["blocks"]["items"]
    blk_missing = []
    expected_blks = 2 if disc.get("geometry_kind") in ("bar_2mat", "disk_impact_points", "disk_impact_exodus") else 1
    if not blks:
        blk_missing.append(f"材料块绑定 (block_1{' / block_2' if expected_blks == 2 else ''}) 与视界 Horizon")
    else:
        if len(blks) < expected_blks:
            blk_missing.append(f"需要绑定 {expected_blks} 个材料块，当前仅 {len(blks)} 个")
        for blk in blks:
            if not blk.get("material") or blk["material"] not in mats:
                blk_missing.append(f"{blk.get('name', 'Block')} 未绑定有效材料")
            if not blk.get("horizon") or float(blk["horizon"]) <= 0:
                blk_missing.append(f"{blk.get('name', 'Block')}.Horizon")
            if blk.get("damage_model") and blk["damage_model"] not in dmg["items"]:
                blk_missing.append(f"{blk.get('name', 'Block')} 引用的损伤模型不存在")
    blk_status = "complete" if not blk_missing else ("partial" if blks else "missing")
    statuses.append({
        **BLOCK_DEFS[3],
        "status": blk_status,
        "missing": blk_missing,
        "summary": _block_summary(draft, "blocks"),
    })

    # 5. Contact
    con = b["contact"]
    con_missing = []
    if con.get("applicable") is False:
        con_status = "optional"
    elif con.get("applicable") is None:
        con_status = "missing"
        con_missing.append("是否需要块间接触边界 (Short Range Force)")
    else:
        if con.get("search_radius") is None:
            con_missing.append("Search Radius")
        if con.get("search_frequency") is None:
            con_missing.append("Search Frequency")
        if not con.get("models"):
            con_missing.append("接触模型参数 (Contact Radius, Spring Constant)")
        else:
            for cname, cm in con["models"].items():
                if cm.get("contact_radius") is None:
                    con_missing.append(f"{cname}.Contact Radius")
                if cm.get("spring_constant") is None:
                    con_missing.append(f"{cname}.Spring Constant")
        if not con.get("interactions"):
            con_missing.append("接触块对 Interactions (First Block / Second Block)")
        con_status = "complete" if not con_missing else ("partial" if con.get("models") or con.get("search_radius") else "missing")
    statuses.append({
        **BLOCK_DEFS[4],
        "status": con_status,
        "missing": con_missing,
        "summary": _block_summary(draft, "contact"),
    })

    # 6. Boundary Conditions
    bcs = b["boundary_conditions"]["items"]
    bc_missing = []
    if not bcs:
        bc_missing.append("至少一个非接触初始或边界条件 (初速度 / 位移 / 固定约束 / 载荷)")
    else:
        for bc in bcs:
            if not bc.get("type"):
                bc_missing.append(f"{bc.get('name', 'BC')}.Type")
            if not bc.get("coordinate"):
                bc_missing.append(f"{bc.get('name', 'BC')}.Coordinate")
            if bc.get("value") is None:
                bc_missing.append(f"{bc.get('name', 'BC')}.Value")
            if disc.get("type") == "Text File" and not bc.get("region") and not bc.get("node_set"):
                bc_missing.append(f"{bc.get('name', 'BC')} 作用区域")
            if disc.get("type") == "Exodus" and not bc.get("node_set"):
                bc_missing.append(f"{bc.get('name', 'BC')}.Node Set")
    bc_status = "complete" if not bc_missing else ("partial" if bcs else "missing")
    statuses.append({
        **BLOCK_DEFS[5],
        "status": bc_status,
        "missing": bc_missing,
        "summary": _block_summary(draft, "boundary_conditions"),
    })

    # 7. Solver
    sol = b["solver"]
    sol_missing = []
    if sol.get("final_time") is None or float(sol["final_time"]) <= float(sol.get("initial_time") or 0.0):
        sol_missing.append("Final Time (总仿真时间 s)")
    if sol.get("safety_factor") is None and sol.get("fixed_dt") is None:
        sol_missing.append("Verlet Safety Factor (如 0.7 / 0.8) 或 Fixed dt")
    sol_status = "complete" if not sol_missing else ("partial" if sol.get("final_time") is not None or sol.get("safety_factor") is not None else "missing")
    statuses.append({
        **BLOCK_DEFS[6],
        "status": sol_status,
        "missing": sol_missing,
        "summary": _block_summary(draft, "solver"),
    })

    # 8. Output
    out1 = b["output"]["output_1"]
    out_missing = []
    if not out1.get("filename"):
        out_missing.append("Output Filename")
    if not out1.get("frequency") or int(out1["frequency"]) < 1:
        out_missing.append("Output Frequency")
    if not out1.get("variables"):
        out_missing.append("Output Variables (至少包含 Displacement / Velocity 等)")
    out_status = "complete" if not out_missing else ("partial" if out1.get("filename") or out1.get("variables") else "missing")
    statuses.append({
        **BLOCK_DEFS[7],
        "status": out_status,
        "missing": out_missing,
        "summary": _block_summary(draft, "output"),
    })

    done_count = sum(1 for s in statuses if s["status"] in ("complete", "optional"))
    ready = all(s["status"] in ("complete", "optional") for s in statuses)
    return {
        "blocks": statuses,
        "done_count": done_count,
        "total_count": len(statuses),
        "convergence_pct": round(100.0 * done_count / len(statuses)),
        "ready_to_solve": ready,
    }


def _block_summary(draft: dict[str, Any], bid: str) -> str:
    b = draft["blocks"]
    if bid == "discretization":
        d = b["discretization"]
        if not d.get("type"):
            return "未设定"
        if d["type"] == "Exodus":
            return f"Exodus: {d.get('exodus_mesh_file') or '?'}"
        h = d.get("spacing")
        gk = d.get("geometry_kind") or "自定义点云"
        return f"Text File ({gk}, h={h:g} m)" if h else f"Text File ({gk})"
    if bid == "materials":
        names = list(b["materials"]["items"].keys())
        return ", ".join(names) if names else "未设定"
    if bid == "damage_models":
        dm = b["damage_models"]
        if dm.get("applicable") is False:
            return "纯弹性（无需损伤）"
        if not dm["items"]:
            return "待确认"
        parts = [f"{k} (s0={v.get('critical_stretch'):.4g})" if v.get("critical_stretch") else k for k, v in dm["items"].items()]
        return ", ".join(parts)
    if bid == "blocks":
        blks = b["blocks"]["items"]
        if not blks:
            return "未绑定"
        return ", ".join(f"{x['block_names']}(δ={x['horizon']:g})" if x.get("horizon") else x.get("block_names", "?") for x in blks)
    if bid == "contact":
        c = b["contact"]
        if c.get("applicable") is False:
            return "无需接触"
        if not c.get("models"):
            return "待确认接触参数"
        return f"Short Range Force ({len(c.get('interactions', []))} 对)"
    if bid == "boundary_conditions":
        bcs = b["boundary_conditions"]["items"]
        return f"{len(bcs)} 项边界/初值" if bcs else "未设定"
    if bid == "solver":
        s = b["solver"]
        if s.get("final_time") is None:
            return "未设定终时"
        sf = f"SF={s['safety_factor']}" if s.get("safety_factor") is not None else f"dt={s.get('fixed_dt')}"
        return f"Verlet, t={s['final_time']:g}s, {sf}"
    if bid == "output":
        o1 = b["output"]["output_1"]
        o2 = b["output"]["output_2"]
        if not o1.get("variables"):
            return "未设定输出"
        extra = " + 全局历史表" if o2.get("enabled") else ""
        return f"{o1.get('filename', 'out')}.e ({len(o1['variables'])} 变量{extra})"
    return ""


def _fmt_float(val: float) -> str:
    """Format float cleanly for Peridigm YAML (always unambiguous numeric scalar)."""
    v = float(val)
    if v == 0.0:
        return "0.0"
    if abs(v) >= 1e6 or abs(v) < 1e-3:
        return f"{v:.6e}"
    return f"{v:g}" if "." in f"{v:g}" or "e" in f"{v:g}" else f"{v:.1f}"


def build_yaml_dict(draft: dict[str, Any], *, for_execution: bool = False) -> dict[str, Any]:
    """Build pure Peridigm YAML dictionary from the 8-block draft."""
    _recompute_derived_fields(draft)
    b = draft["blocks"]
    p: dict[str, Any] = {}

    # 1. Discretization
    disc = b["discretization"]
    if disc.get("type") == "Exodus":
        d_sec: dict[str, Any] = {
            "Type": "Exodus",
            "Input Mesh File": disc.get("exodus_mesh_file") or "mesh.g",
        }
        p["Discretization"] = d_sec
    elif disc.get("type") == "Text File":
        d_sec = {
            "Type": "Text File",
            "Input Mesh File": "points.txt",
        }
        if disc.get("precrack"):
            pc = disc["precrack"]
            dims = disc.get("dimensions") or {}
            h = float(disc.get("spacing") or 1e-3)
            Lx = float(dims.get("Lx", 0.05))
            Lz = float(dims.get("Lz", 0.004))
            xs = float(pc["x0"])
            xe = xs + float(pc["length"])
            if xs <= -Lx / 2 + 1e-12:
                xs -= h
            if xe >= Lx / 2 - 1e-12:
                xe += h
            d_sec["Bond Filters"] = {
                "Precrack": {
                    "Type": "Rectangular_Plane",
                    "Normal_X": 0.0,
                    "Normal_Y": 1.0,
                    "Normal_Z": 0.0,
                    "Lower_Left_Corner_X": float(xs),
                    "Lower_Left_Corner_Y": float(pc["y0"]),
                    "Lower_Left_Corner_Z": float(-Lz / 2 - h),
                    "Bottom_Unit_Vector_X": 1.0,
                    "Bottom_Unit_Vector_Y": 0.0,
                    "Bottom_Unit_Vector_Z": 0.0,
                    "Bottom_Length": float(xe - xs),
                    "Side_Length": float(Lz + 2.0 * h),
                }
            }
        p["Discretization"] = d_sec

    # 2. Materials
    mats = b["materials"]["items"]
    if mats:
        m_sec: dict[str, Any] = {}
        for name, m in mats.items():
            entry: dict[str, Any] = {"Material Model": m.get("model") or "Elastic"}
            if m.get("density") is not None:
                entry["Density"] = float(m["density"])
            if m.get("bulk_modulus") is not None:
                entry["Bulk Modulus"] = float(m["bulk_modulus"])
            if m.get("shear_modulus") is not None:
                entry["Shear Modulus"] = float(m["shear_modulus"])
            m_sec[name] = entry
        p["Materials"] = m_sec

    # 3. Damage Models
    dmg = b["damage_models"]
    if dmg.get("applicable") and dmg["items"]:
        dm_sec: dict[str, Any] = {}
        for dname, d in dmg["items"].items():
            entry = {"Damage Model": d.get("model") or "Critical Stretch"}
            if d.get("critical_stretch") is not None:
                entry.update(profile.critical_stretch_params(d["critical_stretch"]))
            dm_sec[dname] = entry
        p["Damage Models"] = dm_sec

    # 4. Blocks
    blks = b["blocks"]["items"]
    if blks:
        blk_sec: dict[str, Any] = {}
        for blk in blks:
            entry: dict[str, Any] = {
                "Block Names": blk["block_names"],
                "Material": blk["material"],
            }
            if blk.get("damage_model") and dmg.get("applicable"):
                entry["Damage Model"] = blk["damage_model"]
            if blk.get("horizon") is not None:
                entry["Horizon"] = float(blk["horizon"])
            blk_sec[blk["name"]] = entry
        p["Blocks"] = blk_sec

    # 5. Contact
    con = b["contact"]
    if con.get("applicable") and (con.get("models") or con.get("interactions")):
        c_sec: dict[str, Any] = {}
        if con.get("search_radius") is not None:
            c_sec["Search Radius"] = float(con["search_radius"])
        if con.get("search_frequency") is not None:
            c_sec["Search Frequency"] = int(con["search_frequency"])
        if con.get("models"):
            c_sec["Models"] = {}
            for cname, cm in con["models"].items():
                c_sec["Models"][cname] = {
                    "Contact Model": cm.get("model") or "Short Range Force",
                    "Contact Radius": float(cm["contact_radius"]),
                    "Spring Constant": float(cm["spring_constant"]),
                }
        if con.get("interactions"):
            c_sec["Interactions"] = {}
            for inter in con["interactions"]:
                c_sec["Interactions"][inter["name"]] = {
                    "First Block": inter["first_block"],
                    "Second Block": inter["second_block"],
                    "Contact Model": inter["contact_model"],
                }
        p["Contact"] = c_sec

    # 6. Boundary Conditions
    bcs = b["boundary_conditions"]["items"]
    if bcs:
        bc_sec: dict[str, Any] = {}
        is_text = disc.get("type") == "Text File"
        # First declare node set files for Text File discretization
        seen_ns: dict[str, str] = {}
        if is_text:
            for bc in bcs:
                ns_key = bc.get("node_set") or f"{_safe_id(bc['name'])} Node Set"
                ns_file = bc.get("node_set_file") or f"ns_{_safe_id(bc['name'])}.txt"
                if ns_key not in seen_ns:
                    seen_ns[ns_key] = ns_file
                    bc_sec[ns_key] = ns_file
        for bc in bcs:
            ns_key = bc.get("node_set") or (f"{_safe_id(bc['name'])} Node Set" if is_text else "nodelist_1")
            val_str = str(bc["value"])
            bc_sec[bc["name"]] = {
                "Type": bc["type"],
                "Node Set": ns_key,
                "Coordinate": bc["coordinate"],
                "Value": val_str,
            }
        p["Boundary Conditions"] = bc_sec

    # 7. Solver
    sol = b["solver"]
    if sol.get("final_time") is not None or sol.get("safety_factor") is not None or sol.get("fixed_dt") is not None:
        s_sec: dict[str, Any] = {
            "Initial Time": float(sol.get("initial_time") or 0.0),
        }
        if sol.get("final_time") is not None:
            s_sec["Final Time"] = float(sol["final_time"])
        verlet: dict[str, Any] = {}
        if sol.get("fixed_dt") is not None:
            verlet["Fixed dt"] = float(sol["fixed_dt"])
        elif sol.get("safety_factor") is not None:
            verlet["Safety Factor"] = float(sol["safety_factor"])
        if verlet:
            s_sec["Verlet"] = verlet
        p["Solver"] = s_sec

    # 8. Output
    o1 = b["output"]["output_1"]
    o2 = b["output"]["output_2"]
    if o1.get("variables"):
        out1_sec = {
            "Output File Type": o1.get("file_type") or "ExodusII",
            "Output Filename": o1.get("filename") or "out",
            "Output Frequency": int(o1.get("frequency") or 10),
            "Output Variables": {v: True for v in o1["variables"]},
        }
        if o2.get("enabled") and o2.get("variables"):
            p["Output_1"] = out1_sec
            p["Output_2"] = {
                "Output File Type": o2.get("file_type") or "ExodusII",
                "Output Filename": o2.get("filename") or o1.get("filename") or "out",
                "Output Frequency": int(o2.get("frequency") or 5),
                "Output Variables": {v: True for v in o2["variables"]},
            }
        else:
            p["Output"] = out1_sec

    return {"Peridigm": p}


def assemble_yaml(draft: dict[str, Any]) -> dict[str, Any]:
    """Render structured, block-tagged Peridigm YAML + line-level diff + optional XML preview."""
    eval_res = evaluate_blocks(draft)
    status_by_id = {x["id"]: x for x in eval_res["blocks"]}
    yaml_dict = build_yaml_dict(draft)
    p = yaml_dict["Peridigm"]

    lines: list[tuple[str, str, bool]] = []  # (block_id, text, is_placeholder)
    lines.append(("header", "Peridigm:", False))
    lines.append(("header", f"  # Case: {draft.get('title') or draft.get('draft_id')} (Profile: P2-modular, Rev r{draft.get('revision', 1)})", False))
    lines.append(("header", "  # Units: SI (m, kg, s, Pa, m/s, J)", False))

    def emit_section(block_id: str, yaml_key: str, data_obj: Any, placeholder_lines: list[str]) -> None:
        st = status_by_id[block_id]
        lines.append((block_id, "", False))
        if st["status"] == "optional":
            lines.append((block_id, f"  # [{st['short']}] 可选块 — 当前场景未启用 ({st['summary']})", False))
            return
        if data_obj:
            dumped = yaml.safe_dump({yaml_key: data_obj}, sort_keys=False, allow_unicode=True).splitlines()
            for ln in dumped:
                lines.append((block_id, f"  {ln}", False))
            if st["missing"]:
                for miss in st["missing"]:
                    lines.append((block_id, f"    # [待补充] {miss}", True))
        else:
            lines.append((block_id, f"  # [{st['short']}] 待收敛 — {st['title']}", True))
            for pl in placeholder_lines:
                lines.append((block_id, f"  # {pl}", True))

    emit_section(
        "discretization",
        "Discretization",
        p.get("Discretization"),
        ['Discretization:', '    Type: "<Text File | Exodus>"  # 待确认', '    Input Mesh File: "<points.txt | disk_impact.g>"'],
    )
    emit_section(
        "materials",
        "Materials",
        p.get("Materials"),
        ['Materials:', '    Material_1:', '        Material Model: "Elastic"', '        Density: <kg/m^3>  # 待确认', '        Bulk Modulus: <Pa>', '        Shear Modulus: <Pa>'],
    )
    emit_section(
        "damage_models",
        "Damage Models",
        p.get("Damage Models"),
        ['Damage Models:', '    Damage_1:', '        Damage Model: "Critical Stretch"', '        Critical Stretch: <s0>  # 待确认是否启用损伤'],
    )
    emit_section(
        "blocks",
        "Blocks",
        p.get("Blocks"),
        ['Blocks:', '    Block_1:', '        Block Names: "block_1"', '        Material: "<Material>"', '        Horizon: <delta_m>  # 推荐 3.015 * h'],
    )
    emit_section(
        "contact",
        "Contact",
        p.get("Contact"),
        ['Contact:', '    Search Radius: <m>', '    Search Frequency: <steps>', '    Models: { Short Range Force: { Contact Radius, Spring Constant } }'],
    )
    emit_section(
        "boundary_conditions",
        "Boundary Conditions",
        p.get("Boundary Conditions"),
        ['Boundary Conditions:', '    BC_1:', '        Type: "<Initial Velocity | Prescribed Displacement | Body Force>"', '        Node Set: "<node_set>"', '        Coordinate: "<x|y|z>"', '        Value: "<value>"'],
    )
    emit_section(
        "solver",
        "Solver",
        p.get("Solver"),
        ['Solver:', '    Initial Time: 0.0', '    Final Time: <t_final_s>  # 待确认', '    Verlet:', '        Safety Factor: 0.7'],
    )
    # Output block may have Output or Output_1 + Output_2
    if "Output_1" in p:
        out_status = status_by_id["output"]
        lines.append(("output", "", False))
        for key in ("Output_1", "Output_2"):
            if key in p:
                dumped = yaml.safe_dump({key: p[key]}, sort_keys=False, allow_unicode=True).splitlines()
                for ln in dumped:
                    lines.append(("output", f"  {ln}", False))
        if out_status["missing"]:
            for miss in out_status["missing"]:
                lines.append(("output", f"    # [待补充] {miss}", True))
    else:
        emit_section(
            "output",
            "Output",
            p.get("Output"),
            ['Output:', '    Output File Type: "ExodusII"', '    Output Filename: "<name>"', '    Output Frequency: <steps>', '    Output Variables: { Displacement: true, Velocity: true, Damage: true }'],
        )

    yaml_text = "\n".join(text for _, text, _ in lines) + "\n"

    # Compute line-level diff against draft["last_yaml"]
    prev_lines = (draft.get("last_yaml") or "").splitlines()
    curr_lines = [text for _, text, _ in lines]
    added_indices: set[int] = set()
    if prev_lines:
        sm = difflib.SequenceMatcher(None, prev_lines, curr_lines)
        for tag, _i1, _i2, j1, j2 in sm.get_opcodes():
            if tag in ("insert", "replace"):
                for j in range(j1, j2):
                    if curr_lines[j].strip():
                        added_indices.add(j)

    annotated_lines = []
    block_ranges: dict[str, dict[str, int]] = {}
    for idx, (bid, text, is_ph) in enumerate(lines):
        line_no = idx + 1
        if bid != "header":
            if bid not in block_ranges:
                block_ranges[bid] = {"start": line_no, "end": line_no}
            else:
                block_ranges[bid]["end"] = line_no
        line_state = "placeholder" if is_ph else ("added" if idx in added_indices else "unchanged")
        annotated_lines.append({
            "line_no": line_no,
            "block_id": bid,
            "text": text,
            "state": line_state,
        })

    # Clean executable YAML + Teuchos XML preview when ready
    clean_yaml = yaml.safe_dump(yaml_dict, sort_keys=False, allow_unicode=True)
    xml_preview = ""
    if p:
        try:
            import tempfile
            with tempfile.TemporaryDirectory(prefix="peri-xml-prev-") as td:
                yp = Path(td) / "in.yaml"
                xp = Path(td) / "in.xml"
                yp.write_text(clean_yaml, encoding="utf-8")
                xml_input.convert(yp, xp)
                xml_preview = xp.read_text(encoding="utf-8")
        except Exception as e:
            xml_preview = f"<!-- XML preview pending full parameters: {e} -->"

    return {
        "yaml_text": yaml_text,
        "clean_yaml": clean_yaml,
        "xml_preview": xml_preview,
        "annotated_lines": annotated_lines,
        "block_ranges": block_ranges,
        "added_line_count": len(added_indices),
        "evaluation": eval_res,
    }


def _safe_id(name: str) -> str:
    s = re.sub(r"[^A-Za-z0-9_]+", "_", name.strip()).strip("_")
    if not s or not s[0].isalpha():
        s = f"r_{s or 'set'}"
    return s


def apply_patch(
    draft: dict[str, Any],
    patch: dict[str, Any],
    *,
    actor: str = "user",
    summary: str = "更新参数",
) -> dict[str, Any]:
    """Deterministically apply a partial update across any of the 8 blocks and record revision diff."""
    prev_assembled = assemble_yaml(draft)
    out = copy.deepcopy(draft)
    out["last_yaml"] = prev_assembled["yaml_text"]
    out["revision"] = int(out.get("revision", 1)) + 1
    out["updated_at"] = _now_iso()

    if patch.get("title"):
        out["title"] = patch["title"]
    if patch.get("scenario_kind"):
        out["scenario_kind"] = patch["scenario_kind"]
    if patch.get("user_idea"):
        out["user_idea"] = patch["user_idea"]

    changed_blocks: list[str] = []
    b = out["blocks"]
    pb = patch.get("blocks") or {}

    if "discretization" in pb:
        changed_blocks.append("discretization")
        for k, v in pb["discretization"].items():
            if k == "dimensions" and isinstance(v, dict):
                b["discretization"]["dimensions"].update(v)
            else:
                b["discretization"][k] = v

    if "materials" in pb:
        changed_blocks.append("materials")
        m_patch = pb["materials"]
        if m_patch.get("replace"):
            b["materials"]["items"] = copy.deepcopy(m_patch.get("items") or {})
        elif "items" in m_patch:
            for name, mval in m_patch["items"].items():
                if mval is None:
                    b["materials"]["items"].pop(name, None)
                else:
                    cur = b["materials"]["items"].get(name, {})
                    cur.update(mval)
                    b["materials"]["items"][name] = cur

    if "damage_models" in pb:
        changed_blocks.append("damage_models")
        d_patch = pb["damage_models"]
        if "applicable" in d_patch:
            b["damage_models"]["applicable"] = d_patch["applicable"]
            if d_patch["applicable"] is False:
                b["damage_models"]["items"] = {}
                for blk in b["blocks"]["items"]:
                    blk.pop("damage_model", None)
        if d_patch.get("replace"):
            b["damage_models"]["items"] = copy.deepcopy(d_patch.get("items") or {})
        elif "items" in d_patch:
            for name, dval in d_patch["items"].items():
                if dval is None:
                    b["damage_models"]["items"].pop(name, None)
                else:
                    cur = b["damage_models"]["items"].get(name, {})
                    cur.update(dval)
                    b["damage_models"]["items"][name] = cur

    if "blocks" in pb:
        changed_blocks.append("blocks")
        blk_patch = pb["blocks"]
        if "items" in blk_patch:
            b["blocks"]["items"] = copy.deepcopy(blk_patch["items"])
        elif "horizon_all" in blk_patch:
            hval = float(blk_patch["horizon_all"])
            for blk in b["blocks"]["items"]:
                blk["horizon"] = hval

    if "contact" in pb:
        changed_blocks.append("contact")
        c_patch = pb["contact"]
        if "applicable" in c_patch:
            b["contact"]["applicable"] = c_patch["applicable"]
            if c_patch["applicable"] is False:
                b["contact"]["models"] = {}
                b["contact"]["interactions"] = []
                b["contact"]["search_radius"] = None
                b["contact"]["search_frequency"] = None
        for k in ("search_radius", "search_frequency", "source"):
            if k in c_patch:
                b["contact"][k] = c_patch[k]
        if "models" in c_patch:
            if c_patch.get("replace"):
                b["contact"]["models"] = copy.deepcopy(c_patch["models"])
            else:
                for cname, cval in c_patch["models"].items():
                    cur = b["contact"]["models"].get(cname, {})
                    cur.update(cval)
                    b["contact"]["models"][cname] = cur
        if "interactions" in c_patch:
            b["contact"]["interactions"] = copy.deepcopy(c_patch["interactions"])

    if "boundary_conditions" in pb:
        changed_blocks.append("boundary_conditions")
        bc_patch = pb["boundary_conditions"]
        if bc_patch.get("replace") or "items" in bc_patch and not bc_patch.get("append"):
            b["boundary_conditions"]["items"] = copy.deepcopy(bc_patch.get("items") or [])
        elif bc_patch.get("append") and "items" in bc_patch:
            b["boundary_conditions"]["items"].extend(copy.deepcopy(bc_patch["items"]))
        if "update_by_name" in bc_patch:
            for bname, upd in bc_patch["update_by_name"].items():
                for item in b["boundary_conditions"]["items"]:
                    if item["name"] == bname:
                        item.update(upd)

    if "solver" in pb:
        changed_blocks.append("solver")
        for k, v in pb["solver"].items():
            b["solver"][k] = v

    if "output" in pb:
        changed_blocks.append("output")
        op = pb["output"]
        if "output_1" in op:
            b["output"]["output_1"].update(op["output_1"])
        if "output_2" in op:
            b["output"]["output_2"].update(op["output_2"])

    _recompute_derived_fields(out)
    out["last_check"] = None
    out["history"].append({
        "revision": out["revision"],
        "ts": out["updated_at"],
        "actor": actor,
        "summary": summary,
        "changed_blocks": changed_blocks,
    })
    out["history"] = out["history"][-40:]
    return out


# ---------------------------------------------------------------- geometry & mesh generation

def generate_points_and_blocks(draft: dict[str, Any]) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Generate (P [N,3], block_ids [N], volumes [N]) for Text File discretization."""
    disc = draft["blocks"]["discretization"]
    gk = disc.get("geometry_kind")
    dims = disc.get("dimensions") or {}
    h = float(disc["spacing"])

    if gk in ("bar_1mat", "bar_2mat", "plate_precrack"):
        Lx = float(dims["Lx"])
        Ly = float(dims["Ly"])
        Lz = float(dims["Lz"])
        # Center box lattice symmetrically around origin: [-Lx/2, Lx/2] x [-Ly/2, Ly/2] x [-Lz/2, Lz/2]
        P = geometry.box_lattice(Lx, Ly, Lz, h) - np.array([Lx / 2.0, Ly / 2.0, Lz / 2.0])
        vols = np.full(len(P), h ** 3, dtype=float)
        if gk == "bar_2mat":
            split_x = float(dims.get("interface_x", 0.0))
            block_ids = np.where(P[:, 0] < split_x, 1, 2).astype(int)
        else:
            block_ids = np.ones(len(P), dtype=int)
        return P, block_ids, vols

    if gk == "disk_impact_points":
        R_disk = float(dims.get("disk_radius", 0.025))
        T_disk = float(dims.get("disk_thickness", 0.0045))
        R_ball = float(dims.get("ball_radius", 0.0045))
        # Ensure initial center-to-center distance strictly exceeds horizon so Peridigm
        # never creates initial elastic bonds across the two colliding bodies.
        horizons = [float(x["horizon"]) for x in draft["blocks"]["blocks"]["items"] if x.get("horizon")]
        hz_max = max(horizons) if horizons else 3.015 * h
        min_safe_gap = max(0.0, hz_max - h + 0.0002)
        gap = max(float(dims.get("gap", 0.0036)), min_safe_gap)

        # Disk centered at z = 0, spanning [-T_disk/2, +T_disk/2]
        nx_d = max(3, int(round(2.0 * R_disk / h)))
        nz_d = max(2, int(round(T_disk / h)))
        xs = (np.arange(nx_d) + 0.5) * h - (nx_d * h) / 2.0
        ys = xs.copy()
        zs_d = (np.arange(nz_d) + 0.5) * h - (nz_d * h) / 2.0
        Xd, Yd, Zd = np.meshgrid(xs, ys, zs_d, indexing="ij")
        mask_d = (Xd ** 2 + Yd ** 2) <= (R_disk + 1e-12) ** 2
        P_disk = np.column_stack([Xd[mask_d], Yd[mask_d], Zd[mask_d]])

        # Ball above disk along +z (moving -z to impact disk)
        ball_cz = (nz_d * h) / 2.0 + gap + R_ball
        nb = max(3, int(round(2.0 * R_ball / h)))
        xb = (np.arange(nb) + 0.5) * h - (nb * h) / 2.0
        yb = xb.copy()
        zb = ball_cz + (np.arange(nb) + 0.5) * h - (nb * h) / 2.0
        Xb, Yb, Zb = np.meshgrid(xb, yb, zb, indexing="ij")
        mask_b = (Xb ** 2 + Yb ** 2 + (Zb - ball_cz) ** 2) <= (R_ball + 1e-12) ** 2
        P_ball = np.column_stack([Xb[mask_b], Yb[mask_b], Zb[mask_b]])

        P = np.vstack([P_disk, P_ball])
        block_ids = np.concatenate([
            np.ones(len(P_disk), dtype=int),
            np.full(len(P_ball), 2, dtype=int),
        ])
        vols = np.full(len(P), h ** 3, dtype=float)
        return P, block_ids, vols

    raise ValueError(f"Unsupported Text File geometry_kind: {gk!r}")


def eval_modular_region(region: str, P: np.ndarray, block_ids: np.ndarray) -> np.ndarray:
    """Evaluate region predicate supporting both geometric bounds and `block == 1/2`."""
    r = region.strip()
    if r == "block == 1":
        return block_ids == 1
    if r == "block == 2":
        return block_ids == 2
    if r == "all":
        return np.ones(len(P), dtype=bool)
    return geometry.eval_region(r, P)


def preview_geometry(draft: dict[str, Any]) -> dict[str, Any] | None:
    """Fast pre-solve 3D geometry preview (blocks, boundaries, precrack) for the live 3D Canvas."""
    import base64
    b = draft["blocks"]
    disc = b["discretization"]
    if not disc.get("type"):
        return None

    def _b64_f32(arr: np.ndarray) -> str:
        return base64.b64encode(np.ascontiguousarray(arr, dtype="<f4").tobytes()).decode("ascii")

    horizons = [float(x["horizon"]) for x in b["blocks"]["items"] if x.get("horizon")]
    h_val = float(disc.get("spacing") or 0.0015)
    hz_val = horizons[0] if horizons else round(3.015 * h_val, 6)
    regions: list[dict[str, Any]] = []
    precrack_obj = None

    if disc["type"] == "Text File":
        if not disc.get("geometry_kind") or not disc.get("dimensions") or not disc.get("spacing"):
            return None
        P, block_ids, _vols = generate_points_and_blocks(draft)
        if len(P) == 0:
            return None
        # Color multi-block bodies distinctly in preview mode (e.g. disk vs ball, rubber vs mortar)
        unique_blks = sorted(set(block_ids.tolist()))
        if len(unique_blks) > 1:
            mat_names = list(b["materials"]["items"].keys())
            for idx_b, bid in enumerate(unique_blks):
                mask = block_ids == bid
                ids = np.nonzero(mask)[0].tolist()
                label = mat_names[idx_b] if idx_b < len(mat_names) else f"block_{bid}"
                sub = P[mask]
                regions.append({
                    "name": f"block_{bid} ({label})",
                    "count": len(ids),
                    "bbox": [sub.min(0).astype(float).tolist(), sub.max(0).astype(float).tolist()] if len(sub) else None,
                    "indices": ids,
                })
        # Also attach configured boundary condition regions (especially helpful for single-block bar/plate)
        for bc in b["boundary_conditions"]["items"]:
            if bc.get("region") and not (len(unique_blks) > 1 and bc["region"].strip().startswith("block ==")):
                try:
                    mask = eval_modular_region(bc["region"], P, block_ids)
                    ids = np.nonzero(mask)[0].tolist()
                    if ids:
                        sub = P[mask]
                        regions.append({
                            "name": bc["name"],
                            "count": len(ids),
                            "bbox": [sub.min(0).astype(float).tolist(), sub.max(0).astype(float).tolist()],
                            "peridigm_type": bc.get("type"),
                            "coordinate": bc.get("coordinate"),
                            "function": str(bc.get("value", "")),
                            "indices": ids,
                        })
                except Exception:
                    pass
        if disc.get("precrack"):
            pc = disc["precrack"]
            dims = disc["dimensions"]
            Lz = float(dims.get("Lz", 0.004))
            precrack_obj = {
                "plane": {
                    "x0": float(pc["x0"]),
                    "x1": float(pc["x0"]) + float(pc["length"]),
                    "y0": float(pc["y0"]),
                    "z0": -Lz / 2.0 - h_val,
                    "z1": Lz / 2.0 + h_val,
                },
                "n_severed_bonds": 0,
                "severed_segments_b64": "",
            }
        return {
            "snapshot_id": f"preview_{draft['draft_id']}_r{draft.get('revision', 1)}",
            "n_points": int(len(P)),
            "h": h_val,
            "horizon": hz_val,
            "bbox": [P.min(0).astype(float).tolist(), P.max(0).astype(float).tolist()],
            "positions_b64": _b64_f32(P),
            "regions": regions,
            "precrack": precrack_obj,
        }

    if disc["type"] == "Exodus" and disc.get("exodus_source_path"):
        src_p = Path(disc["exodus_source_path"])
        if not src_p.exists():
            return None
        from netCDF4 import Dataset
        from .exodus import coords as exo_coords
        with Dataset(str(src_p)) as ds:
            X = exo_coords(ds)
            # Downsample very dense preview meshes (> 35k nodes) cleanly so 3D preview stays 60fps
            step = max(1, len(X) // 25000)
            P = X[::step]
            if "connect2" in ds.variables and step == 1:
                b2_nodes = np.unique(ds.variables["connect2"][:] - 1).tolist()
                regions.append({"name": "block_2", "count": len(b2_nodes), "bbox": None, "indices": b2_nodes})
            return {
                "snapshot_id": f"preview_{src_p.stem}_r{draft.get('revision', 1)}",
                "n_points": int(len(P)),
                "h": h_val,
                "horizon": hz_val,
                "bbox": [P.min(0).astype(float).tolist(), P.max(0).astype(float).tolist()],
                "positions_b64": _b64_f32(P),
                "regions": regions,
                "precrack": None,
            }
    return None


# ---------------------------------------------------------------- deterministic pre-run check

def check_draft(draft: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic P2-modular physics, schema, and solver capability checks."""
    eval_res = evaluate_blocks(draft)
    b = draft["blocks"]
    results: list[dict[str, Any]] = []

    def add(rid: str, status: str, detail: dict[str, Any], required: bool = True) -> None:
        results.append({"id": rid, "status": status, "required": required, "detail": detail})

    # M-BLK-01: All required blocks converged
    add(
        "M-BLK-01",
        "PASS" if eval_res["ready_to_solve"] else "FAIL",
        {
            "done_count": eval_res["done_count"],
            "total_count": eval_res["total_count"],
            "incomplete": [x["id"] for x in eval_res["blocks"] if x["status"] not in ("complete", "optional")],
        },
    )

    disc = b["discretization"]
    mats = b["materials"]["items"]
    blks = b["blocks"]["items"]
    dmg = b["damage_models"]
    con = b["contact"]
    bcs = b["boundary_conditions"]["items"]
    sol = b["solver"]

    # M-MAT-01: physical bounds on materials (positive density, K, G; valid Poisson ratio)
    is_mm_exodus = disc.get("type") == "Exodus" and disc.get("exodus_mesh_file") == "Contact_Perforation.g"
    mat_issues = []
    for name, m in mats.items():
        rho = m.get("density")
        K = m.get("bulk_modulus")
        G = m.get("shear_modulus")
        if rho is None or float(rho) <= 0:
            mat_issues.append(f"{name}: density must be > 0")
        elif not is_mm_exodus and not (10.0 <= float(rho) <= 30000.0):
            mat_issues.append(f"{name}: density={rho} outside SI [10, 30000] kg/m^3")
        if K is None or G is None or float(K) <= 0 or float(G) <= 0:
            mat_issues.append(f"{name}: bulk/shear modulus must be > 0")
        else:
            E_kg, nu = e_nu_from_kg(float(K), float(G))
            if not (-0.5 < nu < 0.5):
                mat_issues.append(f"{name}: derived Poisson ratio nu={nu:.3f} out of (-0.5, 0.5)")
            # The deck is written from K and G; a stated E / nu that disagrees with them would be shown to the
            # user but never solved (a patch that sets E or nu alone does not recompute K and G).
            for label, stated, used in (("E", m.get("E"), E_kg), ("nu", m.get("nu"), nu)):
                if stated is not None and not math.isclose(float(stated), used, rel_tol=1e-6, abs_tol=1e-9):
                    mat_issues.append(f"{name}: stated {label}={float(stated):.6g} disagrees with K/G ({label}={used:.6g})")
    add("M-MAT-01", "PASS" if (mats and not mat_issues) else "FAIL", {"materials": list(mats.keys()), "issues": mat_issues})

    # M-NL-01: Horizon ratio m = delta / h (for Text File) or positive horizon (for Exodus)
    nl_issues = []
    ratios: dict[str, float] = {}
    h = float(disc["spacing"]) if disc.get("spacing") else None
    for blk in blks:
        hz = blk.get("horizon")
        if not hz or float(hz) <= 0:
            nl_issues.append(f"{blk.get('name')}: horizon <= 0")
        elif h and disc.get("type") == "Text File":
            m_ratio = float(hz) / h
            ratios[blk.get("name", "?")] = round(m_ratio, 4)
            if not (2.0 <= m_ratio <= 5.5):
                nl_issues.append(f"{blk.get('name')}: m=delta/h={m_ratio:.3f} outside [2.0, 5.5]")
        elif h:
            ratios[blk.get("name", "?")] = round(float(hz) / h, 4)
    add("M-NL-01", "PASS" if (blks and not nl_issues) else "FAIL", {"ratios": ratios, "issues": nl_issues})

    # M-GEO-01: Mesh / point cloud generation & node set non-empty check
    geo_detail: dict[str, Any] = {}
    geo_ok = False
    if disc.get("type") == "Text File" and disc.get("geometry_kind") and disc.get("spacing"):
        try:
            P, block_ids, _vols = generate_points_and_blocks(draft)
            blk_counts = {f"block_{int(bid)}": int(np.sum(block_ids == bid)) for bid in sorted(set(block_ids.tolist()))}
            ns_counts = {}
            empty_ns = []
            for bc in bcs:
                if bc.get("region"):
                    mask = eval_modular_region(bc["region"], P, block_ids)
                    cnt = int(np.sum(mask))
                    ns_counts[bc["name"]] = cnt
                    if cnt == 0:
                        empty_ns.append(bc["name"])
            geo_detail = {"n_points": int(len(P)), "blocks": blk_counts, "node_sets": ns_counts, "empty_node_sets": empty_ns}
            geo_ok = len(P) > 0 and len(P) <= 150000 and not empty_ns
        except Exception as e:
            geo_detail = {"error": str(e)}
    elif disc.get("type") == "Exodus":
        src_p = Path(disc["exodus_source_path"]) if disc.get("exodus_source_path") else None
        if src_p and src_p.exists():
            geo_detail = {"exodus_source": str(src_p), "size_bytes": src_p.stat().st_size, "note": "Exodus single-file mesh executes on np=1"}
            geo_ok = True
        else:
            geo_detail = {"error": f"Exodus mesh not found: {src_p}"}
    else:
        geo_detail = {"error": "discretization incomplete"}
    add("M-GEO-01", "PASS" if geo_ok else "FAIL", geo_detail)

    # M-CON-01: Contact block-pair consistency (if applicable)
    if con.get("applicable"):
        valid_blks = {blk["block_names"] for blk in blks}
        con_issues = []
        for inter in con.get("interactions", []):
            if inter.get("first_block") not in valid_blks or inter.get("second_block") not in valid_blks:
                con_issues.append(f"{inter.get('name')}: references undefined block")
            if inter.get("contact_model") not in con.get("models", {}):
                con_issues.append(f"{inter.get('name')}: references undefined contact model")
        if not con.get("interactions"):
            con_issues.append("no contact interactions defined")
        add("M-CON-01", "PASS" if not con_issues else "FAIL", {"interactions": len(con.get("interactions", [])), "issues": con_issues})
    else:
        add("M-CON-01", "N/A", {"reason": "contact disabled"}, required=False)

    # M-TI-01: Explicit Verlet time integration sanity
    ti_issues = []
    tf = sol.get("final_time")
    sf = sol.get("safety_factor")
    if tf is None or float(tf) <= 0:
        ti_issues.append("Final Time must be > 0")
    if sf is not None and not (0.1 <= float(sf) <= 0.95):
        ti_issues.append(f"Safety Factor {sf} outside [0.1, 0.95]")
    add("M-TI-01", "PASS" if not ti_issues else "FAIL", {"final_time": tf, "safety_factor": sf, "fixed_dt": sol.get("fixed_dt"), "issues": ti_issues})

    # M-DMG-01: Damage model reference integrity
    if dmg.get("applicable"):
        d_issues = []
        for dname, d in dmg["items"].items():
            s0 = d.get("critical_stretch")
            if s0 is None or not (1e-6 <= float(s0) <= 0.5):
                d_issues.append(f"{dname}: critical_stretch={s0} outside [1e-6, 0.5]")
        bound = any(blk.get("damage_model") in dmg["items"] for blk in blks)
        if not bound:
            d_issues.append("no Block binds the enabled Damage Model")
        add("M-DMG-01", "PASS" if not d_issues else "FAIL", {"models": list(dmg["items"].keys()), "issues": d_issues})
    else:
        add("M-DMG-01", "N/A", {"reason": "elastic run without damage"}, required=False)

    failed = [r["id"] for r in results if r["required"] and r["status"] != "PASS"]
    return {
        "all_required_pass": len(failed) == 0,
        "failed": failed,
        "results": results,
        "checked_at": _now_iso(),
    }


# ---------------------------------------------------------------- compile & solve

def compile_modular_case(draft: dict[str, Any], snap_root: Path) -> dict[str, Any]:
    """Compile a converged 8-block draft into an executable snapshot directory (YAML + XML + mesh/node sets)."""
    chk = check_draft(draft)
    if not chk["all_required_pass"]:
        raise ValueError(f"Modular check failed: {chk['failed']}")

    yaml_dict = build_yaml_dict(draft, for_execution=True)
    clean_yaml = yaml.safe_dump(yaml_dict, sort_keys=False, allow_unicode=True)
    snap_hash = hashlib.sha256(clean_yaml.encode("utf-8")).hexdigest()[:12]
    snap_id = f"mod_{draft['draft_id']}_r{draft['revision']}_{snap_hash[:8]}"
    sdir = snap_root / snap_id
    if sdir.exists():
        shutil.rmtree(sdir)
    sdir.mkdir(parents=True, exist_ok=True)

    b = draft["blocks"]
    disc = b["discretization"]
    bcs = b["boundary_conditions"]["items"]
    regions_meta: list[dict[str, Any]] = []
    n_points = 0
    h_val = float(disc.get("spacing") or 0.001)
    horizons = [float(x["horizon"]) for x in b["blocks"]["items"] if x.get("horizon")]
    hz_val = horizons[0] if horizons else 3.015 * h_val
    block_counts: dict[str, int] = {}

    if disc["type"] == "Text File":
        P, block_ids, vols = generate_points_and_blocks(draft)
        n_points = int(len(P))
        with (sdir / "points.txt").open("w", encoding="utf-8") as f:
            f.write("# x y z block_id volume\n")
            for (x, y, z), bid, v in zip(P.tolist(), block_ids.tolist(), vols.tolist()):
                f.write(f"{x!r} {y!r} {z!r} {int(bid)} {v!r}\n")
        for bid in sorted(set(block_ids.tolist())):
            block_counts[f"block_{int(bid)}"] = int(np.sum(block_ids == bid))

        written_ns: set[str] = set()
        for bc in bcs:
            ns_file = bc.get("node_set_file") or f"ns_{_safe_id(bc['name'])}.txt"
            mask = eval_modular_region(bc["region"], P, block_ids)
            ids = np.nonzero(mask)[0] + 1
            if ns_file not in written_ns:
                (sdir / ns_file).write_text("".join(f"{i}\n" for i in ids), encoding="utf-8")
                written_ns.add(ns_file)
            sub = P[mask]
            regions_meta.append({
                "name": bc["name"],
                "file": ns_file,
                "count": int(len(ids)),
                "bbox": [sub.min(0).tolist(), sub.max(0).tolist()] if len(sub) else None,
                "peridigm_type": bc["type"],
                "coordinate": bc["coordinate"],
                "function": str(bc["value"]),
            })
    else:
        src_mesh = Path(disc["exodus_source_path"])
        dst_mesh = sdir / (disc.get("exodus_mesh_file") or src_mesh.name)
        shutil.copy2(src_mesh, dst_mesh)
        from netCDF4 import Dataset
        with Dataset(dst_mesh) as ds:
            n_points = int(len(ds.dimensions.get("num_elem", ds.dimensions["num_nodes"])))
            for k, dim in ds.dimensions.items():
                if k.startswith("num_el_in_blk"):
                    block_counts[f"block_{k.replace('num_el_in_blk', '')}"] = int(len(dim))

    (sdir / "input.yaml").write_text(clean_yaml, encoding="utf-8")
    xml_input.convert(sdir / "input.yaml", sdir / "input.xml")
    (sdir / "modular_draft.json").write_text(json.dumps(draft, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    (sdir / "checks.json").write_text(json.dumps(chk, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    out_base = b["output"]["output_1"].get("filename") or "out"
    manifest = {
        "profile": "P2-modular",
        "draft_id": draft["draft_id"],
        "revision": draft["revision"],
        "discretization_type": disc["type"],
        "n_points": n_points,
        "blocks": block_counts,
        "h": h_val,
        "horizon": hz_val,
        "output": {"base": out_base, "variables": b["output"]["output_1"].get("variables", [])},
        "regions": regions_meta,
        "precrack": disc.get("precrack"),
        "yaml_sha256": sha256_file(sdir / "input.yaml"),
        "xml_sha256": sha256_file(sdir / "input.xml"),
    }
    (sdir / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"snapshot_id": snap_id, "snapshot_dir": str(sdir), "manifest": manifest, "checks": chk}


def run_modular_solve(
    ws_root: Path,
    draft: dict[str, Any],
    *,
    np_ranks: int = 1,
    timeout_s: float = 300.0,
    emit: Callable[[str, dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Compile and run a P2-modular draft on local WSL Peridigm, storing a bridge-compatible run directory."""
    def log_ev(ev: str, payload: dict[str, Any]) -> None:
        if emit:
            emit(ev, payload)

    log_ev("stage", {"stage": "compiling", "message": "正在确定性编译 8 功能块 YAML → Teuchos XML 与点云/节点集..."})
    comp = compile_modular_case(draft, ws_root / "snapshots")
    snap_dir = Path(comp["snapshot_dir"])
    manifest = comp["manifest"]
    log_ev("log", {"line": f"[P2-Compile] 快照 {comp['snapshot_id']} ({manifest['n_points']} 点/单元, blocks={manifest['blocks']})"})

    disc_type = draft["blocks"]["discretization"]["type"]
    # Single-file Exodus .g requires np=1 unless pre-decomposed
    eff_np = 1 if disc_type == "Exodus" else max(1, min(int(np_ranks), config.MAX_NP))
    if disc_type == "Text File" and manifest["n_points"] < 500:
        eff_np = 1

    exe = config.PERIDIGM_BIN
    xsha = sha256_file(exe)
    run_id = hashlib.sha256(f"{manifest['xml_sha256']}|{xsha}|{eff_np}|{time.time_ns()}".encode()).hexdigest()[:16]
    run_dir = ws_root / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for f in snap_dir.iterdir():
        if f.is_file():
            shutil.copy2(f, run_dir / f.name)

    out_base = manifest["output"]["base"]
    out_file = f"{out_base}.e"
    mpi = ["mpirun", "-np", str(eff_np), "--oversubscribe", *[a for k in RUN_ENV for a in ("-x", k)]] if eff_np > 1 else []
    cmd = [*mpi, str(exe), "input.xml"]

    log_ev("stage", {"stage": "solving", "message": f"启动 Peridigm 求解器 (np={eff_np}, input.xml)..."})
    log_ev("log", {"line": f"[Peridigm] $ {' '.join(cmd)}"})

    t0 = time.monotonic()
    timed_out = False
    rc: int | None = None
    log_path = run_dir / "run.log"
    with log_path.open("w", encoding="utf-8") as lf:
        lf.write(f"### {' '.join(cmd)}\n")
        lf.flush()
        p = subprocess.Popen(
            [str(config.SOURCE_ENV), *cmd],
            cwd=run_dir,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            bufsize=1,
            env={**os.environ, **RUN_ENV},
        )
        assert p.stdout is not None
        for line in p.stdout:
            lf.write(line)
            s = line.strip()
            if s and "mca_base_component_repository_open" not in s:
                log_ev("log", {"line": s})
            if time.monotonic() - t0 > timeout_s:
                p.kill()
                timed_out = True
                break
        rc = None if timed_out else p.wait()

    merge_record = None
    if rc == 0 and eff_np > 1:
        parts = sorted(run_dir.glob(f"{out_file}.{eff_np}.*"))
        if len(parts) == eff_np:
            from . import merge_exodus
            log_ev("log", {"line": f"[Merge] 合并 {eff_np} 个并行分区输出 → {out_file}"})
            merge_record = merge_exodus.merge(parts, run_dir / out_file)
            for part in parts:
                part.unlink()

    wall = round(time.monotonic() - t0, 3)
    log_text = log_path.read_text(errors="replace")
    err = classify(log_text, rc, timed_out=timed_out)
    has_out = (run_dir / out_file).exists()
    if err is None and not has_out:
        err = {"class": "UNCLASSIFIED", "signal": f"output file {out_file} not produced", "lines": []}

    solver_info = parse_log(log_text)
    run_rec = {
        "run_id": run_id,
        "profile": "P2-modular",
        "draft_id": draft["draft_id"],
        "spec_id": draft["draft_id"],
        "revision": draft["revision"],
        "snapshot": str(snap_dir),
        "snapshot_id": comp["snapshot_id"],
        "exe": str(exe),
        "exe_sha256": xsha,
        "np": eff_np,
        "wall_s": wall,
        "returncode": rc,
        "state": "failed" if err else "verified",
        "verdict": "rejected" if err else "accepted",
        "solver": solver_info,
        "outputs": {out_file: sha256_file(run_dir / out_file)} if has_out else {},
        "merge": merge_record,
        "error": err,
        "history": [["submitted", _now_iso()], ["failed" if err else "verified", _now_iso()]],
    }
    (run_dir / "run.json").write_text(json.dumps(run_rec, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if err:
        log_ev("error", {"error": err, "run": run_rec})
    else:
        log_ev("done", {"result": run_rec})
    return run_rec
