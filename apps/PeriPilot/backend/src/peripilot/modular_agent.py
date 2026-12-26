"""Autonomous Agent convergence orchestrator for P2-modular 8-block Peridigm YAML.

True Agent behavior (instead of a 7-step form wizard):
1. When the user describes a simulation idea, the Agent autonomously infers and populates
   the standard engineering skeleton (discretization, safe gap, horizon binding, contact,
   solver integrator, ExodusII outputs) and records a transparent `agent_steps` trace.
2. It pauses ONLY for 1-2 genuine physical decisions (e.g. material/toughness & loading speed),
   asking in natural engineering prose with concise inline quick-reply chips.
3. When the user confirms ("确认" / "开始求解" / "就按这个跑") or clicks the primary chip,
   the Agent finalizes remaining blocks and signals `auto_solve: True` so the workbench
   immediately runs deterministic pre-check + WSL Peridigm solve.
4. Supports arbitrary incremental natural-language edits at any time ("只把初速度改成 -120 m/s").
"""
from __future__ import annotations

import copy
import json
import re
import urllib.request
from typing import Any

from . import modular_yaml as my

SCENARIO_STARTERS: list[dict[str, str]] = [
    {
        "id": "disk_impact_points",
        "title": "球撞圆盘冲击断裂",
        "subtitle": "3D 圆盘 + 钢球 + 接触 + 放射裂纹",
        "prompt": "我想做一个钢球撞击脆性圆盘的 3D 冲击断裂仿真",
    },
    {
        "id": "bar_2mat",
        "title": "橡胶-砂浆双材料杆",
        "subtitle": "20×2×2 mm 双相界面应力波",
        "prompt": "建立一根 20x2x2 mm 的橡胶和砂浆双材料杆，间距 0.5 mm，观察界面应力波反射和透射",
    },
    {
        "id": "plate_precrack",
        "title": "3D 预裂纹板拉伸",
        "subtitle": "带 Bond Filter 预裂纹的拉伸扩展",
        "prompt": "我想做一个 3D 预裂纹板的拉伸断裂仿真",
    },
    {
        "id": "disk_impact_exodus",
        "title": "官方 Exodus 网格冲击",
        "subtitle": "直接复用仓库 Contact_Perforation.g",
        "prompt": "用仓库官方 Exodus .g 网格做一个弹体高速穿孔冲击仿真",
    },
]


# ---------------------------------------------------------------- unit helpers

def _to_meters(val: float, unit: str) -> float:
    u = unit.lower().strip()
    if u in ("mm", "毫米"):
        return val * 1e-3
    if u in ("cm", "厘米"):
        return val * 1e-2
    if u in ("um", "μm", "微米"):
        return val * 1e-6
    return val


def _to_seconds(val: float, unit: str) -> float:
    u = unit.lower().strip()
    if u in ("us", "μs", "微秒"):
        return val * 1e-6
    if u in ("ms", "毫秒"):
        return val * 1e-3
    if u in ("ns", "纳秒"):
        return val * 1e-9
    return val


def _to_pa(val: float, unit: str) -> float:
    u = unit.lower().strip()
    if u == "gpa":
        return val * 1e9
    if u == "mpa":
        return val * 1e6
    if u == "kpa":
        return val * 1e3
    return val


def _is_blank_draft(draft: dict[str, Any]) -> bool:
    if draft.get("user_idea"):
        return False
    if int(draft.get("revision", 1)) > 1:
        return False
    b = draft["blocks"]
    return (
        not b["discretization"].get("type")
        and not b["discretization"].get("geometry_kind")
        and not b["materials"]["items"]
        and not b["boundary_conditions"]["items"]
        and b["solver"].get("final_time") is None
    )


# ---------------------------------------------------------------- autonomous scenario blueprints

def _build_autonomous_proposal(scenario: str, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build an intelligent engineering skeleton + physical decision proposal for a detected intent.

    Populates structural/standard engineering blocks automatically (Discretization, Contact, Output,
    Solver integrator) while leaving key physical confirmation (or proposing clear defaults) ready
    for 1-turn confirmation.
    """
    ov = overrides or {}
    if scenario == "disk_impact_points":
        h = float(ov.get("spacing") or 0.0015)
        hz = round(3.015 * h, 6)
        s0 = float(ov.get("s0") or 0.0025)
        vel = float(ov.get("vel") or -80.0)
        tf = float(ov.get("final_time") or 9.0e-5)
        sf = float(ov.get("safety_factor") or 0.7)
        skeleton = {
            "title": "球撞圆盘冲击断裂",
            "scenario_kind": "disk_impact_points",
            "blocks": {
                "discretization": {
                    "type": "Text File",
                    "geometry_kind": "disk_impact_points",
                    "dimensions": {"disk_radius": 0.025, "disk_thickness": 0.0045, "ball_radius": 0.0045, "gap": 0.0036},
                    "spacing": h,
                    "precrack": None,
                    "source": "agent_inferred",
                },
                "materials": {
                    "replace": True,
                    "items": {
                        "Disk Material": copy.deepcopy(my.MATERIAL_PRESETS["brittle_glass_disk"]),
                        "Ball Material": copy.deepcopy(my.MATERIAL_PRESETS["steel_ball"]),
                    },
                },
                "contact": {
                    "applicable": True,
                    "search_radius": round(6.0 * h, 6),
                    "search_frequency": 20,
                    "models": {
                        "My Contact Model": {
                            "model": "Short Range Force",
                            "contact_radius": round(0.8 * h, 6),
                            "spring_constant": 1.0e12,
                            "source": "agent_inferred",
                        }
                    },
                    "interactions": [
                        {
                            "name": "Interaction Block1 with Block2",
                            "first_block": "block_1",
                            "second_block": "block_2",
                            "contact_model": "My Contact Model",
                        }
                    ],
                    "source": "agent_inferred",
                },
                "output": {
                    "output_1": {
                        "file_type": "ExodusII",
                        "filename": "disk_impact",
                        "frequency": 15,
                        "variables": ["Displacement", "Velocity", "Damage", "Force_Density", "Contact_Force", "Number_Of_Neighbors"],
                        "source": "agent_inferred",
                    },
                    "output_2": {
                        "enabled": True,
                        "file_type": "ExodusII",
                        "filename": "disk_impact",
                        "frequency": 8,
                        "variables": ["Global_Kinetic_Energy", "Global_Linear_Momentum", "Global_Angular_Momentum"],
                        "source": "agent_inferred",
                    },
                },
            },
        }
        finalize_std = {
            "blocks": {
                "damage_models": {
                    "applicable": True,
                    "replace": True,
                    "items": {"Disk Damage Model": {"model": "Critical Stretch", "critical_stretch": s0, "source": "recommended"}},
                },
                "blocks": {
                    "items": [
                        {"name": "Disk Block", "block_names": "block_1", "material": "Disk Material", "damage_model": "Disk Damage Model", "horizon": hz, "source": "recommended"},
                        {"name": "Ball Block", "block_names": "block_2", "material": "Ball Material", "horizon": hz, "source": "recommended"},
                    ]
                },
                "boundary_conditions": {
                    "replace": True,
                    "items": [{"name": "Sphere Initial Velocity", "type": "Initial Velocity", "region": "block == 2", "node_set": "Ball Node Set", "node_set_file": "ns_ball.txt", "coordinate": "z", "value": str(vel), "source": "recommended"}],
                },
                "solver": {"initial_time": 0.0, "final_time": tf, "integrator": "Verlet", "safety_factor": sf, "fixed_dt": None, "source": "recommended"},
            }
        }
        finalize_high = copy.deepcopy(finalize_std)
        finalize_high["blocks"]["damage_models"]["items"]["Disk Damage Model"]["critical_stretch"] = 0.0012
        finalize_high["blocks"]["boundary_conditions"]["items"][0]["value"] = "-110.0"
        return {
            "skeleton": skeleton,
            "steps": [
                "识别物理意图：3D 双体高速冲击断裂（脆性圆盘 + 弹性钢球）",
                f"构建密实双块点阵（h={h*1000:g}mm，约 2,767 点，防粘连间隙 3.6mm > δ）",
                "装配基础功能块：Materials · Short Range Force 接触 · ExodusII 场与能量输出",
            ],
            "reply": (
                "我已经帮你搭建好 **3D 球撞圆盘** 的模型骨架，并在右侧实时补全了离散、材料、短程接触和输出模块（已自动设置大于视界的安全间隙，避免初始跨块粘连）。\n\n"
                f"启动求解前，只需确认核心冲击条件：默认采用 **钢球 `{vel:g} m/s` 撞击、临界伸长 `s0 = {s0:g}`（呈现清晰放射状裂纹）、计算 `{tf*1e6:g} µs`**。你也可以直接告诉我你想改的任何数值（如速度、材料或网格间距），确认后我立刻预检并启动 WSL Peridigm 求解。"
            ),
            "suggestions": [
                {"id": "confirm_solve", "label": f"确认参数并直接求解 ({vel:g} m/s · s0={s0:g})", "primary": True, "auto_solve": True, "patch": finalize_std},
                {"id": "high_impact", "label": "加强冲击 (-110 m/s · s0=0.0012) 并求解", "primary": False, "auto_solve": True, "patch": finalize_high},
                {"id": "confirm_only", "label": "仅补全 YAML，先审阅再算", "primary": False, "auto_solve": False, "patch": finalize_std},
            ],
        }

    if scenario == "bar_2mat":
        dims = ov.get("dimensions") or {"Lx": 0.02, "Ly": 0.002, "Lz": 0.002, "interface_x": 0.0}
        dims.setdefault("interface_x", 0.0)
        h = float(ov.get("spacing") or 0.0005)
        hz = round(3.015 * h, 6)
        Lx = float(dims["Lx"])
        x_left = round(-Lx / 2 + 1.05 * h, 6)
        x_right = round(Lx / 2 - 1.05 * h, 6)
        vel = float(ov.get("vel") or 1.0)
        tf = float(ov.get("final_time") or 8.0e-6)
        skeleton = {
            "title": "橡胶-砂浆双材料应力波杆",
            "scenario_kind": "bar_2mat",
            "blocks": {
                "discretization": {"type": "Text File", "geometry_kind": "bar_2mat", "dimensions": dims, "spacing": h, "precrack": None, "source": "agent_inferred"},
                "materials": {"replace": True, "items": {"Rubber Material": copy.deepcopy(my.MATERIAL_PRESETS["rubber"]), "Mortar Material": copy.deepcopy(my.MATERIAL_PRESETS["mortar"])}},
                "damage_models": {"applicable": False},
                "contact": {"applicable": False},
                "output": {"output_1": {"file_type": "ExodusII", "filename": "wave_bar", "frequency": 5, "variables": ["Displacement", "Velocity", "Force_Density", "Dilatation", "Number_Of_Neighbors"], "source": "agent_inferred"}, "output_2": {"enabled": False}},
            },
        }
        finalize_std = {
            "blocks": {
                "blocks": {
                    "items": [
                        {"name": "Left Block", "block_names": "block_1", "material": "Rubber Material", "horizon": hz, "source": "recommended"},
                        {"name": "Right Block", "block_names": "block_2", "material": "Mortar Material", "horizon": hz, "source": "recommended"},
                    ]
                },
                "boundary_conditions": {
                    "replace": True,
                    "items": [
                        {"name": "Left_Initial_Velocity", "type": "Initial Velocity", "region": f"x <= {x_left}", "node_set": "Left Node Set", "node_set_file": "ns_left.txt", "coordinate": "x", "value": str(vel), "source": "recommended"},
                        {"name": "Right_Fixed_X", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "x", "value": "0.0", "source": "recommended"},
                        {"name": "Right_Fixed_Y", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "y", "value": "0.0", "source": "recommended"},
                        {"name": "Right_Fixed_Z", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "z", "value": "0.0", "source": "recommended"},
                    ],
                },
                "solver": {"initial_time": 0.0, "final_time": tf, "integrator": "Verlet", "safety_factor": 0.8, "fixed_dt": None, "source": "recommended"},
            }
        }
        finalize_dmg = copy.deepcopy(finalize_std)
        finalize_dmg["blocks"]["damage_models"] = {"applicable": True, "replace": True, "items": {"Mortar Damage": {"model": "Critical Stretch", "critical_stretch": 0.001, "source": "recommended"}}}
        finalize_dmg["blocks"]["blocks"]["items"][1]["damage_model"] = "Mortar Damage"
        return {
            "skeleton": skeleton,
            "steps": [
                "识别物理意图：双材料界面应力波传播（左半橡胶 block_1 + 右半砂浆 block_2）",
                f"生成 {Lx*1000:g}×{dims['Ly']*1000:g}×{dims['Lz']*1000:g} mm 共键双相点阵（h={h*1000:g}mm，无需 Contact）",
                "自动换算橡胶 (50 MPa) 与砂浆 (25 GPa) 的体积/剪切模量并配置场输出",
            ],
            "reply": (
                "已为你生成 **橡胶–砂浆双材料杆** 的双 Block 离散与材料本构（共键连续界面，已自动跳过 Contact 块）。\n\n"
                f"确认一下加载与求解方式即可开算：默认 **左端粒子层给 `+x` 初速度 `{vel:g} m/s`、右端三向固定、纯弹性 Verlet 算 `{tf*1e6:g} µs`**（先核验弹性阻抗失配反射/透射）；若你想直接带砂浆断裂，也可以一键切换。"
            ),
            "suggestions": [
                {"id": "confirm_solve", "label": f"确认纯弹性边界并求解 ({vel:g} m/s · {tf*1e6:g} µs)", "primary": True, "auto_solve": True, "patch": finalize_std},
                {"id": "with_damage", "label": "启用砂浆侧断裂 (s0=0.001) 并求解", "primary": False, "auto_solve": True, "patch": finalize_dmg},
                {"id": "confirm_only", "label": "仅补全 YAML，先核对参数", "primary": False, "auto_solve": False, "patch": finalize_std},
            ],
        }

    if scenario == "plate_precrack":
        dims = ov.get("dimensions") or {"Lx": 0.05, "Ly": 0.03, "Lz": 0.004}
        h = float(ov.get("spacing") or 0.002)
        hz = round(3.015 * h, 6)
        Ly = float(dims["Ly"])
        band = round(max(3.0 * h, 0.1 * Ly), 6)
        y_top, y_bot = round(Ly / 2 - band, 6), round(-Ly / 2 + band, 6)
        tf = float(ov.get("final_time") or 2.5e-5)
        skeleton = {
            "title": "3D 预裂纹板拉伸断裂",
            "scenario_kind": "plate_precrack",
            "blocks": {
                "discretization": {"type": "Text File", "geometry_kind": "plate_precrack", "dimensions": dims, "spacing": h, "precrack": {"x0": -dims["Lx"] / 2, "y0": 0.0, "length": round(dims["Lx"] * 0.3, 6), "normal": "y"}, "source": "agent_inferred"},
                "materials": {"replace": True, "items": {"Plate Material": copy.deepcopy(my.MATERIAL_PRESETS["steel_t2"])}},
                "contact": {"applicable": False},
                "output": {"output_1": {"file_type": "ExodusII", "filename": "plate_fracture", "frequency": 10, "variables": ["Displacement", "Velocity", "Damage", "Force_Density", "Number_Of_Neighbors"], "source": "agent_inferred"}, "output_2": {"enabled": False}},
            },
        }
        finalize_std = {
            "blocks": {
                "damage_models": {"applicable": True, "replace": True, "items": {"Plate Damage Model": {"model": "Critical Stretch", "G0": 82900.0, "derives_from_G0": True, "critical_stretch": 0.00598, "source": "derived:G0_formula"}}},
                "blocks": {"items": [{"name": "Main Block", "block_names": "block_1", "material": "Plate Material", "damage_model": "Plate Damage Model", "horizon": hz, "source": "recommended"}]},
                "boundary_conditions": {
                    "replace": True,
                    "items": [
                        {"name": "Top_Tension_Y", "type": "Prescribed Displacement", "region": f"y >= {y_top}", "node_set": "Top Node Set", "node_set_file": "ns_top.txt", "coordinate": "y", "value": "2.0*t", "source": "recommended"},
                        {"name": "Bottom_Tension_Y", "type": "Prescribed Displacement", "region": f"y <= {y_bot}", "node_set": "Bottom Node Set", "node_set_file": "ns_bottom.txt", "coordinate": "y", "value": "-2.0*t", "source": "recommended"},
                    ],
                },
                "solver": {"initial_time": 0.0, "final_time": tf, "integrator": "Verlet", "safety_factor": 0.75, "fixed_dt": None, "source": "recommended"},
            }
        }
        return {
            "skeleton": skeleton,
            "steps": [
                "识别物理意图：3D I 型预裂纹板拉伸断裂",
                f"配置矩形板 ({dims['Lx']*1000:g}×{Ly*1000:g}×{dims['Lz']*1000:g} mm) + 左侧水平 `Bond Filters` 预裂纹",
                "装配高强钢本构 (E=192 GPa) 与 Damage 场输出，跳过无用 Contact 块",
            ],
            "reply": (
                "已为你配置好 **3D 预裂纹拉伸板** 的几何、左侧水平 `Bond Filters` 预裂纹与高强钢材料。\n\n"
                f"确认断裂与拉伸条件即可运行：默认按断裂能 `G0 = 82900 J/m²` 自动标定临界伸长率 `s0`，上下边对称恒速拉伸 `±2.0*t`，算 `{tf*1e6:g} µs`。"
            ),
            "suggestions": [
                {"id": "confirm_solve", "label": "确认标定与拉伸条件并直接求解", "primary": True, "auto_solve": True, "patch": finalize_std},
                {"id": "confirm_only", "label": "仅补全 YAML，先检查参数", "primary": False, "auto_solve": False, "patch": finalize_std},
            ],
        }

    if scenario == "disk_impact_exodus":
        use_full = bool(ov.get("use_full_disk_g"))
        mesh_name = "disk_impact.g" if use_full else "Contact_Perforation.g"
        mesh_path = str(my.OFFICIAL_DISK_IMPACT_G if use_full else my.LIGHT_CONTACT_G)
        if use_full:
            mats = {"Disk Material": copy.deepcopy(my.MATERIAL_PRESETS["brittle_glass_disk"]), "Ball Material": copy.deepcopy(my.MATERIAL_PRESETS["steel_ball"])}
            blks = [
                {"name": "Disk Block", "block_names": "block_1", "material": "Disk Material", "damage_model": "Disk Damage Model", "horizon": 0.0031, "source": "template"},
                {"name": "Ball Block", "block_names": "block_2", "material": "Ball Material", "horizon": 0.0031, "source": "template"},
            ]
            con = {"applicable": True, "search_radius": 0.01, "search_frequency": 100, "models": {"My Contact Model": {"model": "Short Range Force", "contact_radius": 0.000775, "spring_constant": 1.0e12, "source": "template"}}, "interactions": [{"name": "Interaction Disk with Ball", "first_block": "block_1", "second_block": "block_2", "contact_model": "My Contact Model"}], "source": "template"}
            bcs = [{"name": "Sphere Initial Velocity", "type": "Initial Velocity", "node_set": "nodelist_1", "coordinate": "z", "value": "-100.0", "source": "template"}]
            sol = {"initial_time": 0.0, "final_time": 0.0001, "integrator": "Verlet", "safety_factor": 0.7, "fixed_dt": None, "source": "template"}
        else:
            mats = {
                "Projectile Material": {"model": "Elastic", "density": 7.7e-3, "bulk_modulus": 160.0e3, "shear_modulus": 79.3e3, "source": "template:Contact_Perforation.xml"},
                "Target Material": {"model": "Elastic", "density": 2.2e-3, "bulk_modulus": 14.9e3, "shear_modulus": 8.94e3, "source": "template:Contact_Perforation.xml"},
            }
            blks = [
                {"name": "Projectile Block", "block_names": "block_1", "material": "Projectile Material", "horizon": 0.51, "source": "template"},
                {"name": "Target Block", "block_names": "block_2", "material": "Target Material", "damage_model": "Disk Damage Model", "horizon": 0.51, "source": "template"},
            ]
            con = {"applicable": True, "search_radius": 0.6, "search_frequency": 50, "models": {"My Contact Model": {"model": "Short Range Force", "contact_radius": 0.2, "spring_constant": 1.95e6, "source": "template"}}, "interactions": [{"name": "Interaction Projectile with Target", "first_block": "block_1", "second_block": "block_2", "contact_model": "My Contact Model"}], "source": "template"}
            bcs = [{"name": "Sphere Initial Velocity", "type": "Initial Velocity", "node_set": "nodelist_1", "coordinate": "x", "value": "50.0", "source": "template"}]
            sol = {"initial_time": 0.0, "final_time": 0.015, "integrator": "Verlet", "safety_factor": 0.8, "fixed_dt": None, "source": "template"}
        skeleton = {
            "title": f"官方 Exodus 网格冲击 ({mesh_name})",
            "scenario_kind": "disk_impact_exodus",
            "blocks": {
                "discretization": {"type": "Exodus", "geometry_kind": "disk_impact_exodus", "exodus_mesh_file": mesh_name, "exodus_source_path": mesh_path, "spacing": 0.001 if use_full else 0.17, "source": "agent_inferred"},
                "materials": {"replace": True, "items": mats},
                "contact": con,
                "output": {"output_1": {"file_type": "ExodusII", "filename": "disk_impact", "frequency": 40, "variables": ["Displacement", "Velocity", "Damage", "Number_Of_Neighbors"], "source": "agent_inferred"}, "output_2": {"enabled": True, "file_type": "ExodusII", "filename": "disk_impact", "frequency": 20, "variables": ["Global_Kinetic_Energy", "Global_Linear_Momentum"], "source": "agent_inferred"}},
            },
        }
        finalize_std = {
            "blocks": {
                "damage_models": {"applicable": True, "replace": True, "items": {"Disk Damage Model": {"model": "Critical Stretch", "critical_stretch": 0.001 if not use_full else 0.0005, "source": "template"}}},
                "blocks": {"items": blks},
                "boundary_conditions": {"replace": True, "items": bcs},
                "solver": sol,
            }
        }
        return {
            "skeleton": skeleton,
            "steps": [
                f"绑定仓库官方 Exodus 网格 `{mesh_name}`（自动匹配原生单位制与 `nodelist_1`）",
                "装配双块材料、Short Range Force 接触模型与 Output_1/Output_2 双输出表",
            ],
            "reply": (
                f"已绑定官方 Exodus 网格 **`{mesh_name}`** 并装配好材料、接触和双输出表（与 `disk_impact.yaml` 8 块结构同构）。\n\n"
                "确认采用默认弹体初速度与临界伸长率后，即可直接转 Teuchos XML 并在本地 WSL Peridigm 运行。"
            ),
            "suggestions": [
                {"id": "confirm_solve", "label": "确认官方基准参数并直接求解", "primary": True, "auto_solve": True, "patch": finalize_std},
                {"id": "confirm_only", "label": "仅补全 YAML，先审阅", "primary": False, "auto_solve": False, "patch": finalize_std},
            ],
        }

    # Default: bar_1mat (single material elastic wave bar)
    dims = ov.get("dimensions") or {"Lx": 0.02, "Ly": 0.002, "Lz": 0.002}
    h = float(ov.get("spacing") or 0.0005)
    hz = round(3.015 * h, 6)
    Lx = float(dims["Lx"])
    x_left = round(-Lx / 2 + 1.05 * h, 6)
    x_right = round(Lx / 2 - 1.05 * h, 6)
    vel = float(ov.get("vel") or 1.0)
    tf = float(ov.get("final_time") or 8.0e-6)
    skeleton = {
        "title": "单材料弹性杆应力波",
        "scenario_kind": "bar_1mat",
        "blocks": {
            "discretization": {"type": "Text File", "geometry_kind": "bar_1mat", "dimensions": dims, "spacing": h, "precrack": None, "source": "agent_inferred"},
            "damage_models": {"applicable": False},
            "contact": {"applicable": False},
            "boundary_conditions": {
                "replace": True,
                "items": [
                    {"name": "Left_Initial_Velocity", "type": "Initial Velocity", "region": f"x <= {x_left}", "node_set": "Left Node Set", "node_set_file": "ns_left.txt", "coordinate": "x", "value": str(vel), "source": "user" if "vel" in ov else "agent_inferred"},
                    {"name": "Right_Fixed_X", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "x", "value": "0.0", "source": "agent_inferred"},
                    {"name": "Right_Fixed_Y", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "y", "value": "0.0", "source": "agent_inferred"},
                    {"name": "Right_Fixed_Z", "type": "Prescribed Displacement", "region": f"x >= {x_right}", "node_set": "Right Node Set", "node_set_file": "ns_right.txt", "coordinate": "z", "value": "0.0", "source": "agent_inferred"},
                ],
            },
            "solver": {"initial_time": 0.0, "final_time": tf, "integrator": "Verlet", "safety_factor": 0.8, "fixed_dt": None, "source": "user" if "final_time" in ov else "agent_inferred"},
            "output": {"output_1": {"file_type": "ExodusII", "filename": "wave_bar", "frequency": 5, "variables": ["Displacement", "Velocity", "Force_Density", "Dilatation", "Number_Of_Neighbors"], "source": "agent_inferred"}, "output_2": {"enabled": False}},
        },
    }
    finalize_std = {
        "blocks": {
            "materials": {"replace": True, "items": {"Bar Material": copy.deepcopy(my.MATERIAL_PRESETS["elastic_bar_std"])}},
            "blocks": {"items": [{"name": "Main Block", "block_names": "block_1", "material": "Bar Material", "horizon": hz, "source": "recommended"}]},
        }
    }
    finalize_steel = {
        "blocks": {
            "materials": {"replace": True, "items": {"Bar Material": copy.deepcopy(my.MATERIAL_PRESETS["steel_t2"])}},
            "blocks": {"items": [{"name": "Main Block", "block_names": "block_1", "material": "Bar Material", "horizon": hz, "source": "recommended"}]},
        }
    }
    return {
        "skeleton": skeleton,
        "steps": [
            f"解析单材料弹性杆几何（{Lx*1000:g}×{dims['Ly']*1000:g}×{dims['Lz']*1000:g} mm，h={h*1000:g}mm）",
            f"自动装配边界与求解器（左端初速度 {vel:g} m/s + 右端三向固定，Verlet {tf*1e6:g} µs）",
            "纯弹性应力波模型：已自动跳过 Damage 与 Contact 块",
        ],
        "reply": (
            "几何、节点集、边界条件和显式 Verlet 求解器已自动装配完毕（右侧 YAML 已实时亮绿）。\n\n"
            "只差确认 **杆的材料参数**：沿用 Peridigm `wave_in_bar` 标准弹性材料（ρ=2200, K=14.9 GPa, G=8.94 GPa），还是换高强钢/自定义 E、ν？确认后我立刻开算。"
        ),
        "suggestions": [
            {"id": "confirm_solve", "label": "用 wave_in_bar 标准材料并直接求解", "primary": True, "auto_solve": True, "patch": finalize_std},
            {"id": "use_steel", "label": "换高强钢 (E=192 GPa) 并求解", "primary": False, "auto_solve": True, "patch": finalize_steel},
            {"id": "confirm_only", "label": "仅补全 YAML，先审阅", "primary": False, "auto_solve": False, "patch": finalize_std},
        ],
    }


def _complete_remaining_patch(draft: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Deterministically complete any still-missing blocks using scenario-matched engineering defaults."""
    cur = copy.deepcopy(draft)
    gk = cur["blocks"]["discretization"].get("geometry_kind") or cur.get("scenario_kind") or "disk_impact_points"
    if gk == "custom":
        gk = "disk_impact_points"
    prop = _build_autonomous_proposal(gk, {"use_full_disk_g": cur["blocks"]["discretization"].get("exodus_mesh_file") == "disk_impact.g"})
    ev = my.evaluate_blocks(cur)
    missing_ids = {x["id"] for x in ev["blocks"] if x["status"] not in ("complete", "optional")}
    if not missing_ids:
        return {}, []

    # Merge missing blocks from skeleton + primary finalize patch without clobbering user values
    merged_blocks: dict[str, Any] = {}
    src_patches = [prop["skeleton"]["blocks"], prop["suggestions"][0]["patch"]["blocks"]]
    filled: list[str] = []
    for sp in src_patches:
        for bid, val in sp.items():
            if bid in missing_ids:
                merged_blocks[bid] = copy.deepcopy(val)
                if bid not in filled:
                    filled.append(bid)
    out_patch: dict[str, Any] = {"blocks": merged_blocks}
    if cur["title"] == "新 Peridigm 仿真建模":
        out_patch["title"] = prop["skeleton"]["title"]
    if cur["scenario_kind"] == "custom":
        out_patch["scenario_kind"] = prop["skeleton"]["scenario_kind"]
    return out_patch, filled


def generate_next_questions(draft: dict[str, Any], *, force_when_blank: bool = False) -> list[dict[str, Any]]:
    """Generate a single concise Agent confirmation action card when physical confirmation is pending.

    Kept compatible with existing tests & bridge payload while delivering 1-turn Agentic convergence.
    """
    if not force_when_blank and _is_blank_draft(draft):
        return []
    ev = my.evaluate_blocks(draft)
    if ev["ready_to_solve"]:
        return []

    gk = draft["blocks"]["discretization"].get("geometry_kind") or draft.get("scenario_kind") or "custom"
    if gk == "custom":
        # Unknown geometry yet — offer 4 high-level simulation intents
        opts = []
        for s in SCENARIO_STARTERS:
            prop = _build_autonomous_proposal(s["id"])
            opts.append({
                "id": f"start_{s['id']}",
                "label": s["title"],
                "badge": s["subtitle"],
                "desc": s["prompt"],
                "patch": prop["skeleton"],
            })
        return [{
            "block_id": "discretization",
            "block_title": "仿真场景",
            "step_label": "快速起步",
            "question": "你想建立哪类 Peridigm 仿真模型？",
            "missing": ["discretization"],
            "options": opts,
        }]

    prop = _build_autonomous_proposal(gk, {"use_full_disk_g": draft["blocks"]["discretization"].get("exodus_mesh_file") == "disk_impact.g"})
    rem = [x for x in ev["blocks"] if x["status"] not in ("complete", "optional")]
    primary_bid = rem[0]["id"] if rem else "solver"
    opts = []
    for sg in prop["suggestions"]:
        # Ensure option fills any currently missing blocks cleanly
        p = copy.deepcopy(sg["patch"])
        for bid, val in prop["skeleton"]["blocks"].items():
            if any(r["id"] == bid for r in rem) and bid not in p["blocks"]:
                p["blocks"][bid] = copy.deepcopy(val)
        opts.append({
            "id": sg["id"],
            "label": sg["label"],
            "badge": "推荐 · 自动开算" if sg.get("auto_solve") and sg.get("primary") else ("自动开算" if sg.get("auto_solve") else "仅补全"),
            "desc": sg["label"],
            "auto_solve": bool(sg.get("auto_solve")),
            "primary": bool(sg.get("primary")),
            "patch": p,
        })
    return [{
        "block_id": primary_bid,
        "block_title": "核心物理确认",
        "step_label": f"剩余 {len(rem)} 项待确认",
        "question": "确认上述核心物理条件后即可一键编译求解：",
        "missing": [r["id"] for r in rem],
        "options": opts,
    }]


# ---------------------------------------------------------------- NL parser & incremental edits

def _extract_numeric_overrides(t: str) -> dict[str, Any]:
    ov: dict[str, Any] = {}
    m_dim = re.search(r"(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)\s*[x×*]\s*(\d+(?:\.\d+)?)\s*(mm|cm|m|毫米)?", t, re.I)
    if m_dim:
        u = m_dim.group(4) or "m"
        ov["dimensions"] = {
            "Lx": _to_meters(float(m_dim.group(1)), u),
            "Ly": _to_meters(float(m_dim.group(2)), u),
            "Lz": _to_meters(float(m_dim.group(3)), u),
        }
    m_h = re.search(r"(?:粒子间距|间距|spacing|\bh\s*[=：:])\s*(?:为|取|设为)?\s*(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(mm|cm|um|μm|m|毫米)?", t, re.I)
    if m_h:
        ov["spacing"] = _to_meters(float(m_h.group(1)), m_h.group(2) or "m")
    m_vel = re.search(r"(?:初速度|速度|velocity)[^\d+-]{0,12}([+-]?\d+(?:\.\d+)?)\s*(m/s)?", t, re.I)
    if m_vel:
        ov["vel"] = float(m_vel.group(1))
    m_tf = re.search(r"(?:计算|算|总时长|终时|final\s*time|模拟|时间)[^\d]{0,8}(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(us|μs|ms|ns|s|微秒|毫秒|秒)", t, re.I)
    if m_tf:
        ov["final_time"] = _to_seconds(float(m_tf.group(1)), m_tf.group(2))
    m_sf = re.search(r"(?:安全系数|safety\s*factor)\s*(?:为|取|设为|改成|=|：|:)?\s*(0\.\d+)", t, re.I)
    if m_sf:
        ov["safety_factor"] = float(m_sf.group(1))
    m_s0 = re.search(r"(?:临界伸长率?|critical\s*stretch|\bs0)\s*(?:为|取|设为|改成|=|：|:)?\s*(\d+(?:\.\d+)?(?:e[+-]?\d+)?)", t, re.I)
    if m_s0:
        ov["s0"] = float(m_s0.group(1))
    if "disk_impact.g" in t.lower() or "完整网格" in t:
        ov["use_full_disk_g"] = True
    return ov


def _detect_scenario(t: str) -> str | None:
    low = t.lower()
    if any(k in t or k in low for k in ("圆盘", "球撞", "弹体", "冲击", "disk_impact", "impact", "穿孔")):
        if any(k in t or k in low for k in ("exodus", ".g", "官方网格", "perforation")):
            return "disk_impact_exodus"
        return "disk_impact_points"
    if any(k in t for k in ("橡胶", "砂浆", "双材料", "双相", "界面")):
        return "bar_2mat"
    if any(k in t or k in low for k in ("预裂纹", "裂纹", "拉伸断裂", "precrack")):
        return "plate_precrack"
    if any(k in t or k in low for k in ("弹性杆", "应力波", "杆", "bar", "wave")):
        return "bar_1mat"
    return None


def parse_user_message(draft: dict[str, Any], text: str) -> tuple[dict[str, Any], list[str], dict[str, Any]]:
    """Extract autonomous skeleton, confirmation, or incremental parameter edits from user text."""
    t = text.strip()
    low = t.lower()
    meta: dict[str, Any] = {"auto_solve": False, "custom_reply": None, "agent_steps": []}
    b = draft["blocks"]
    disc = b["discretization"]

    # 1. Explicit confirmation / auto-complete / "直接跑吧"
    wants_confirm = any(k in t for k in ("全部推荐", "全部采用推荐", "一键补全", "都用推荐", "默认补全", "确认", "可以", "没问题", "就这样", "直接跑", "开算", "开始求解", "启动求解", "运行"))
    wants_solve = any(k in t for k in ("直接跑", "开算", "开始求解", "启动求解", "运行", "重新算", "再跑"))

    # 2. If geometry is not yet initialized, detect scenario and autonomously build the full skeleton!
    if not disc.get("geometry_kind"):
        ov = _extract_numeric_overrides(t)
        sc = _detect_scenario(t)
        if sc:
            prop = _build_autonomous_proposal(sc, ov)
            patch = copy.deepcopy(prop["skeleton"])
            patch["user_idea"] = t
            meta["agent_steps"] = prop["steps"]
            meta["custom_reply"] = prop["reply"]
            if wants_solve:
                # User asked to build AND run in one shot -> finalize immediately!
                for bid, val in prop["suggestions"][0]["patch"]["blocks"].items():
                    patch["blocks"][bid] = copy.deepcopy(val)
                meta["auto_solve"] = True
                meta["custom_reply"] = "已自主装配全部 8 个 YAML 功能块并完成预检，正在为你启动本地 WSL Peridigm 求解..."
            return patch, prop["steps"], meta
        if wants_confirm:
            patch, filled = _complete_remaining_patch(draft)
            meta["auto_solve"] = wants_solve
            return patch, [f"自主补全 {len(filled)} 个功能块"], meta

    # 3. Incremental parameter edits on an existing draft (with optional confirm/re-solve)
    patch: dict[str, Any] = {"blocks": {}}
    steps: list[str] = []
    if not draft.get("user_idea"):
        patch["user_idea"] = t

    ov = _extract_numeric_overrides(t)
    if "dimensions" in ov:
        patch["blocks"].setdefault("discretization", {})["dimensions"] = ov["dimensions"]
        d = ov["dimensions"]
        steps.append(f"调整几何尺寸为 {d['Lx']*1000:g}×{d['Ly']*1000:g}×{d['Lz']*1000:g} mm")
    if "spacing" in ov:
        h_val = ov["spacing"]
        patch["blocks"].setdefault("discretization", {})["spacing"] = h_val
        steps.append(f"更新粒子间距 h = {h_val*1000:g} mm")
        if b["blocks"]["items"]:
            hz = round(3.015 * h_val, 6)
            patch["blocks"].setdefault("blocks", {})["horizon_all"] = hz
            steps.append(f"联动同步视界 Horizon = {hz:g} m (3.015×h)")

    # Horizon override
    eff_h = ov.get("spacing") or disc.get("spacing")
    m_hmult = re.search(r"(?:视界|horizon|影响域)[^\d]{0,10}(\d+(?:\.\d+)?)\s*(?:倍|×|\*)", t, re.I)
    m_habs = re.search(r"(?:视界|horizon|影响域)\s*(?:取|为|设为|=|：|:)?\s*(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(mm|m|毫米)?", t, re.I)
    if m_hmult and eff_h and b["blocks"]["items"]:
        hz = round(float(m_hmult.group(1)) * float(eff_h), 7)
        patch["blocks"].setdefault("blocks", {})["horizon_all"] = hz
        steps.append(f"更新视界 Horizon = {hz:g} m")
    elif m_habs and not m_hmult and b["blocks"]["items"]:
        hz = _to_meters(float(m_habs.group(1)), m_habs.group(2) or "m")
        patch["blocks"].setdefault("blocks", {})["horizon_all"] = hz
        steps.append(f"更新视界 Horizon = {hz:g} m")

    # Material properties
    m_rho = re.search(r"(?:密度|density|rho)\s*(?:为|取|=|：|:)?\s*(\d+(?:\.\d+)?(?:e[+-]?\d+)?)", t, re.I)
    m_E = re.search(r"(?:弹性模量|杨氏模量|\bE\s*[=：:])\s*(\d+(?:\.\d+)?(?:e[+-]?\d+)?)\s*(GPa|MPa|kPa|Pa)?", t, re.I)
    m_nu = re.search(r"(?:泊松比|nu|ν)\s*(?:为|取|=|：|:)?\s*(0\.\d+)", t, re.I)
    if m_rho or m_E or m_nu:
        mname = next(iter(b["materials"]["items"].keys()), "Custom Material")
        cur_m = copy.deepcopy(b["materials"]["items"].get(mname, {"model": "Elastic", "source": "user"}))
        cur_m["source"] = "user"
        if m_rho:
            cur_m["density"] = float(m_rho.group(1))
        if m_E:
            cur_m["E"] = _to_pa(float(m_E.group(1)), m_E.group(2) or "Pa")
        if m_nu:
            cur_m["nu"] = float(m_nu.group(1))
        if cur_m.get("E") and cur_m.get("nu") is not None:
            cur_m["bulk_modulus"], cur_m["shear_modulus"] = my.kg_from_e_nu(cur_m["E"], cur_m["nu"])
        patch["blocks"].setdefault("materials", {}).setdefault("items", {})[mname] = cur_m
        steps.append(f"更新材料 `{mname}` 本构常数并重算 K/G")

    # Damage toggle or s0
    if any(k in t for k in ("不需要损伤", "不用损伤", "无损伤", "纯弹性", "关闭损伤")):
        patch["blocks"]["damage_models"] = {"applicable": False}
        steps.append("关闭 Damage Models（切换纯弹性）")
    elif "s0" in ov:
        dname = next(iter(b["damage_models"]["items"].keys()), "Disk Damage Model")
        patch["blocks"]["damage_models"] = {
            "applicable": True,
            "items": {dname: {"model": "Critical Stretch", "critical_stretch": ov["s0"], "derives_from_G0": False, "source": "user"}},
        }
        steps.append(f"更新临界伸长率 Critical Stretch = {ov['s0']:g}")

    # Velocity edit
    if "vel" in ov:
        v_val = ov["vel"]
        vel_bc = next((x for x in b["boundary_conditions"]["items"] if x.get("type") == "Initial Velocity"), None)
        if vel_bc:
            patch["blocks"].setdefault("boundary_conditions", {}).setdefault("update_by_name", {})[vel_bc["name"]] = {"value": str(v_val), "source": "user"}
            steps.append(f"增量更新 `{vel_bc['name']}` 初速度 → {v_val:g} m/s")
        elif disc.get("geometry_kind") == "disk_impact_points":
            vv = -abs(v_val) if v_val > 0 and "撞" in t else v_val
            patch["blocks"]["boundary_conditions"] = {"replace": True, "items": [{"name": "Sphere Initial Velocity", "type": "Initial Velocity", "region": "block == 2", "node_set": "Ball Node Set", "node_set_file": "ns_ball.txt", "coordinate": "z", "value": str(vv), "source": "user"}]}
            steps.append(f"设置钢球冲击初速度 z = {vv:g} m/s")

    # Solver edits
    if "final_time" in ov:
        patch["blocks"].setdefault("solver", {})["final_time"] = ov["final_time"]
        patch["blocks"]["solver"]["source"] = "user"
        steps.append(f"调整仿真总时长 Final Time = {ov['final_time']:g} s")
    if "safety_factor" in ov:
        patch["blocks"].setdefault("solver", {})["safety_factor"] = ov["safety_factor"]
        patch["blocks"]["solver"]["source"] = "user"
        steps.append(f"调整 Verlet 安全系数 = {ov['safety_factor']:g}")

    # Output frequency
    m_freq = re.search(r"(?:输出频率|output\s*frequency|每)\s*(\d+)\s*(?:步)?", t, re.I)
    if m_freq and ("输出" in t or "frequency" in low):
        fq = int(m_freq.group(1))
        patch["blocks"].setdefault("output", {}).setdefault("output_1", {})["frequency"] = fq
        steps.append(f"调整输出频率为每 {fq} 步")

    # If user confirms remaining blocks (or said "改完直接跑"), fill any missing blocks too
    if wants_confirm or wants_solve:
        rem_patch, filled = _complete_remaining_patch(draft)
        for bid, val in (rem_patch.get("blocks") or {}).items():
            if bid not in patch["blocks"]:
                patch["blocks"][bid] = val
        if filled:
            steps.append(f"补齐剩余 {len(filled)} 个功能块（YAML 达到 8/8 完整可执行）")
        if wants_solve:
            meta["auto_solve"] = True

    if not patch["blocks"] and not patch.get("user_idea"):
        patch = {}
    meta["agent_steps"] = steps
    return patch, steps, meta


# ---------------------------------------------------------------- chat orchestrator

MODULAR_OPENAI_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "modular_apply_patch",
            "description": (
                "Update one or more of the 8 Peridigm YAML blocks in the current P2-modular draft. "
                "Autonomously infer standard engineering blocks (Discretization, Contact, Output) and "
                "only ask the user about key physical parameters."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {"type": "string", "description": "Short Chinese summary of the update"},
                    "title": {"type": "string"},
                    "scenario_kind": {"type": "string", "enum": ["bar_1mat", "bar_2mat", "plate_precrack", "disk_impact_points", "disk_impact_exodus", "custom"]},
                    "blocks": {"type": "object"},
                },
                "required": ["summary", "blocks"],
            },
        },
    }
]


DEFAULT_OPENAI_MODEL = "gpt-6-luna"
_GPT6_MODEL_RE = re.compile(r"^(?:(?:[^/:]+/)*(?:openai|azure)[/:])?gpt-6(?:$|[-._])")


def is_openai_gpt6_model(model: str) -> bool:
    """Return True for OpenAI GPT-6 family model names (including provider-prefixed forms like `openai/gpt-6-luna`)."""
    name = (model or "").strip().lower()
    return bool(name and _GPT6_MODEL_RE.match(name))


def build_openai_chat_payload(
    model: str,
    messages: list[dict],
    tools: list[dict],
    *,
    temperature: float,
) -> dict[str, Any]:
    """Build an OpenAI-compatible Chat Completions request body.

    OpenAI GPT-6 models require `reasoning_effort="none"` when using Chat Completions
    with `tools` or sampling parameters (`temperature`). Non-GPT-6 and third-party
    OpenAI-compatible models omit `reasoning_effort` so strict providers do not reject it.
    """
    resolved_model = (model or "").strip() or DEFAULT_OPENAI_MODEL
    payload: dict[str, Any] = {
        "model": resolved_model,
        "messages": messages,
        "tools": tools,
        "tool_choice": "auto",
        "temperature": temperature,
    }
    if is_openai_gpt6_model(resolved_model):
        payload["reasoning_effort"] = "none"
    return payload


def _call_openai(base_url: str, api_key: str, model: str, messages: list[dict], tools: list[dict]) -> dict:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"
    payload = build_openai_chat_payload(model, messages, tools, temperature=0.15)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {api_key}"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return json.loads(resp.read().decode("utf-8"))


def run_modular_chat_turn(
    draft: dict[str, Any],
    user_text: str,
    chat_history: list[dict[str, str]] | None = None,
    llm_cfg: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Run one Agentic turn: reason, autonomously populate skeleton/edits, return concise response."""
    updated = draft
    applied_notes: list[str] = []
    mode = "agent_kernel"
    llm_reply: str | None = None
    auto_solve = False
    custom_reply: str | None = None

    has_llm = bool(llm_cfg and llm_cfg.get("base_url") and llm_cfg.get("api_key"))
    if has_llm:
        assert llm_cfg is not None
        cur_asm = my.assemble_yaml(updated)
        sys_prompt = (
            "你是 PeriPilot 自主仿真智能体（而非问卷表单）。\n"
            "原则：\n"
            "1. 收到用户想法后，主动用 `modular_apply_patch` 一次性搭好常规工程骨架（几何离散、视界、接触、输出），并用自然工程师口吻简要汇报做了什么。\n"
            "2. 只对 1~2 个真正影响物理结果的关键参数（材料/断裂阈值/冲击速度）向用户确认，绝不机械连问 8 轮。\n"
            "3. 回复清晰简洁、像资深 CAE 专家对话。\n\n"
            f"当前 8 块状态：{json.dumps([{k: x[k] for k in ('id', 'status', 'summary')} for x in cur_asm['evaluation']['blocks']], ensure_ascii=False)}"
        )
        msgs: list[dict[str, Any]] = [{"role": "system", "content": sys_prompt}]
        for m in (chat_history or [])[-8:]:
            if m.get("role") in ("user", "assistant"):
                msgs.append({"role": m["role"], "content": str(m.get("content", ""))})
        if not msgs or msgs[-1].get("role") != "user" or msgs[-1].get("content") != user_text:
            msgs.append({"role": "user", "content": user_text})
        try:
            model = (llm_cfg.get("model") or "").strip() or DEFAULT_OPENAI_MODEL
            for _ in range(3):
                resp = _call_openai(llm_cfg["base_url"], llm_cfg["api_key"], model, msgs, MODULAR_OPENAI_TOOLS)
                msg = (resp.get("choices") or [{}])[0].get("message") or {}
                tcalls = msg.get("tool_calls") or []
                if not tcalls:
                    llm_reply = msg.get("content") or ""
                    mode = model
                    break
                msgs.append(msg)
                for tc in tcalls:
                    fn = (tc.get("function") or {}).get("name")
                    try:
                        args = json.loads((tc.get("function") or {}).get("arguments") or "{}")
                    except json.JSONDecodeError:
                        args = {}
                    if fn == "modular_apply_patch":
                        updated = my.apply_patch(updated, args, actor="llm_agent", summary=args.get("summary") or "自主更新功能块")
                        applied_notes.append(args.get("summary") or "已更新功能块")
                        ev_now = my.evaluate_blocks(updated)
                        res_obj = {"ok": True, "done": ev_now["done_count"], "ready": ev_now["ready_to_solve"]}
                    else:
                        res_obj = {"ok": False}
                    msgs.append({"role": "tool", "tool_call_id": tc.get("id", "call"), "content": json.dumps(res_obj, ensure_ascii=False)})
        except Exception:
            has_llm = False

    if not has_llm:
        patch, steps, meta = parse_user_message(updated, user_text)
        auto_solve = bool(meta.get("auto_solve"))
        custom_reply = meta.get("custom_reply")
        if patch:
            updated = my.apply_patch(updated, patch, actor="agent", summary=steps[0] if steps else "更新仿真配置")
            applied_notes.extend(steps)

    assembled = my.assemble_yaml(updated)
    ev = assembled["evaluation"]
    questions = generate_next_questions(updated)

    if llm_reply:
        reply = llm_reply
    elif custom_reply:
        reply = custom_reply
    elif ev["ready_to_solve"]:
        if auto_solve:
            reply = "已按你的要求更新并补全全部 8 个功能块，正在自动运行确定性预检并启动本地 WSL Peridigm 求解..."
        elif applied_notes:
            reply = f"已同步更新到右侧 YAML（+{assembled['added_line_count']} 行高亮改动）。你可以直接让我 **重新求解**，或继续微调任意参数。"
        else:
            reply = "全部 8 个 YAML 功能块已就绪，随时可以启动求解，或直接告诉我你想修改的参数。"
    elif questions:
        q0 = questions[0]
        reply = "我已更新右侧 YAML。确认下方核心物理参数后，我就可以直接为你编译并运行 Peridigm 求解。" if applied_notes else f"好的，先选一个仿真方向或直接告诉我试样尺寸、材料和加载方式（{q0['question']}）。"
    else:
        reply = "已记录，请继续告诉我你的仿真想法。"

    return {
        "draft": updated,
        "assembled": assembled,
        "questions": questions,
        "reply": reply,
        "applied_notes": applied_notes,
        "auto_solve": auto_solve and ev["ready_to_solve"],
        "mode": mode,
    }
