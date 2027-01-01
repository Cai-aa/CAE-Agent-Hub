"""The YAML entry: take a complete Peridigm deck written by a person or a language model, find what is wrong, repair
what is only form, and run it. No template and no case family: the deck is read as it is.

Findings have a level:
  error    it will not run, or it will run a different problem from the one intended
  warning  it runs, but the result is doubtful
  note     worth knowing
and may carry a fix. A fix is `form` when it cannot change the physics (a whole number that must be a decimal, the
parameter name of this Peridigm build, a missing separation of two bodies that are in contact) and is applied by `repair`.
It is `physics` otherwise: it is only proposed, and `repair` applies it when the user names it.
"""
from __future__ import annotations

import ast
import copy
import json
import math
import operator
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

import numpy as np

from . import bonds, config, deck as dk, executor, geometry, profile
from .errors import PeriError

MATERIALS = {"Elastic", "Elastic Plastic", "Elastic Plastic Hardening", "Viscoelastic", "Elastic Bond Based", "Pals",
             "Elastic Correspondence", "Elastic Plastic Correspondence", "Isotropic Hardening Correspondence",
             "Viscoplastic Needleman Correspondence", "Linear LPS Partial Volume", "Elastic Partial Volume",
             "Pressure Dependent Elastic Plastic", "Elastic Bond Associated Correspondence",
             "Elastic Plastic Bond Associated Correspondence", "Isotropic Hardening Bond Associated Correspondence",
             "Elastic Hypoelastic Correspondence", "Elastic Plastic Hypoelastic Correspondence", "Multiphysics Elastic"}
DAMAGE = {"Critical Stretch", "Interface Aware", "Time Dependent Critical Stretch", "Initial Damage", "Johnson Cook", "Von Mises Stress"}
SECTIONS = ("Discretization", "Materials", "Blocks", "Solver")
WHOLE = {"Search Frequency", "Output Frequency", "Number of Load Steps", "Maximum Solver Iterations", "Initial Output Step", "Final Output Step"}
TEXT = {"Value", "Block Names", "Node Set", "Coordinate", "Input Mesh File", "Output Filename"}
BC_TYPES = {"Prescribed Displacement", "Initial Displacement", "Initial Velocity", "Body Force", "Prescribed Temperature",
            "Initial Temperature", "Thermal Flux", "Prescribed Fluid Pressure U", "Initial Fluid Pressure U"}
VOLUME_RANGE = (0.8, 1.25)      # local volume change of unbroken material; solids change far less, so outside this the
                                # material law has left its range (a linear elastic bar at twice its length did)
LARGE_STRAIN = 0.2              # above this mean strain the LPS solids lose volume
LARGE_STEP = 0.6                # correspondence bodies deform far and get stiffer per spacing: a bar at twice its length diverged
                                # at 0.8 of the small-strain limit and ran at 0.5
MAX_PAIR_POINTS = 120_000       # above this the bond-level checks are skipped and say so


def _is_num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


class Audit:
    def __init__(self, path: Path):
        self.path, self.dir = Path(path), Path(path).parent
        self.findings: list[dict] = []
        self.X = self.blk = self.V = None
        self.info: dict = {}
        try:
            self.d = dk.load(path)
        except Exception as e:
            self.d = None
            self.add("error", "read", f"文件读不了：{str(e).splitlines()[0][:200]}")

    def add(self, level: str, code: str, text: str, fix: dict | None = None) -> None:
        self.findings.append({"level": level, "code": code, "text": text, **({"fix": fix} if fix else {})})

    # ---- helpers
    def sec(self, name: str) -> dict:
        v = (self.d or {}).get(name)
        return v if isinstance(v, dict) else {}

    def num(self, d: dict, key: str) -> float | None:
        return float(d[key]) if _is_num(d.get(key)) else None

    def blocks(self) -> dict[int, dict]:
        out = {}
        for name, b in self.sec("Blocks").items():
            if isinstance(b, dict):
                for t in str(b.get("Block Names", "")).split():
                    if m := re.fullmatch(r"block_(\d+)", t):
                        out[int(m[1])] = {**b, "_name": name}
        return out

    def moduli(self, m: dict) -> tuple[float, float] | None:
        K, G, E, nu = (self.num(m, k) for k in ("Bulk Modulus", "Shear Modulus", "Young's Modulus", "Poisson's Ratio"))
        if K and G:
            return K, G
        return profile.moduli(E, nu) if E and nu is not None and -1 < nu < .5 else None

    # ---- checks
    def run(self) -> "Audit":
        if self.d is None:
            return self
        for f in (self.form, self.references, self.points, self.materials, self.nonlocal_, self.boundary, self.cracks, self.large, self.contact, self.time, self.output):
            try:
                f()
            except Exception as e:          # a check that cannot decide says so; it never passes silently
                self.add("warning", f.__name__, f"“{f.__name__}”这一项没能检查：{type(e).__name__}: {str(e)[:150]}")
        return self

    def form(self) -> None:
        for s in SECTIONS:
            if not self.sec(s):
                self.add("error", "section", f"缺少 {s} 这一段")
        if not any(k.startswith("Output") for k in self.d):
            self.add("error", "section", "没有 Output 这一段，算完不会留下结果")
        for p, v in dk.walk(self.d):
            k = p[-1]
            if isinstance(v, int) and not isinstance(v, bool) and k not in WHOLE and k not in TEXT and p[0] in (
                    "Materials", "Damage Models", "Blocks", "Contact", "Solver", "Discretization"):
                self.add("error", "number", f"{' → '.join(p)} 写成了整数 {v}，Peridigm 要求小数", {"kind": "form", "path": list(p), "value": float(v)})
            elif isinstance(v, float) and k in WHOLE and v == int(v):
                self.add("error", "number", f"{' → '.join(p)} 要求整数，写成了 {v}", {"kind": "form", "path": list(p), "value": int(v)})
            elif k == "Value" and _is_num(v):
                self.add("error", "number", f"{' → '.join(p)} 要写成带引号的文字", {"kind": "form", "path": list(p), "value": str(float(v))})
        split = config.damage_param_style() == "split"
        for n, m in self.sec("Damage Models").items():
            if isinstance(m, dict) and m.get("Damage Model") == "Critical Stretch":
                s0 = profile.read_critical_stretch(m)
                ok = "Critical Stretch_tension" in m and "Critical Stretch_compression" in m if split else "Critical Stretch" in m
                if s0 is None:
                    self.add("error", "damage", f"损伤模型 {n} 没有给临界伸长率")
                elif not ok:
                    self.add("error", "damage", f"损伤模型 {n} 的参数名和这个 Peridigm 版本不符",
                             {"kind": "form", "path": ["Damage Models", n], "value": {"Damage Model": "Critical Stretch", **{
                                 k: v for k, v in m.items() if not k.startswith("Critical Stretch") and k != "Damage Model"}, **profile.critical_stretch_params(s0)}})

    def references(self) -> None:
        mats, dmgs = self.sec("Materials"), self.sec("Damage Models")
        for n, m in mats.items():
            if m.get("Material Model") not in MATERIALS:
                self.add("error", "model", f"材料 {n} 用了不认识的模型 {m.get('Material Model')!r}")
        for n, m in dmgs.items():
            if m.get("Damage Model") not in DAMAGE:
                self.add("error", "model", f"损伤 {n} 用了不认识的模型 {m.get('Damage Model')!r}")
        for n, b in self.sec("Blocks").items():
            if b.get("Material") not in mats:
                self.add("error", "reference", f"块 {n} 引用的材料 {b.get('Material')!r} 没有定义")
            if "Damage Model" in b and b["Damage Model"] not in dmgs:
                self.add("error", "reference", f"块 {n} 引用的损伤模型 {b['Damage Model']!r} 没有定义")
            if not self.num(b, "Horizon"):
                self.add("error", "horizon", f"块 {n} 没有给作用范围 Horizon")
        if dmgs and not any("Damage Model" in b for b in self.sec("Blocks").values()):
            self.add("error", "reference", "定义了损伤模型，但没有任何块使用它：材料永远不会断")

    def points(self) -> None:
        ds = self.sec("Discretization")
        try:
            f = dk.beside(self.dir, ds.get("Input Mesh File", ""))
        except PeriError as e:
            self.add("error", "file", f"点云或网格文件 {ds.get('Input Mesh File')!r} 不在输入文件所在的文件夹里：{e.message}")
            return
        if not f.is_file():
            self.add("error", "file", f"找不到点云或网格文件 {ds.get('Input Mesh File')!r}")
            return
        if ds.get("Type") == "Text File":
            try:
                raw = np.loadtxt(f, ndmin=2)
            except ValueError as e:
                self.add("error", "file", f"{f.name} 读不了：{str(e)[:120]}")
                return
            if raw.shape[1] != 5:
                self.add("error", "file", f"{f.name} 每行应有 5 列（x y z 块号 体积），实际 {raw.shape[1]} 列")
                return
            self.X, self.blk, self.V = raw[:, :3], raw[:, 3].astype(int), raw[:, 4]
        elif ds.get("Type") == "Exodus":
            self.add("note", "mesh", "用的是 Exodus 网格：点距、作用范围、粘连这几项暂时查不了")
            return
        else:
            self.add("error", "mesh", f"离散类型 {ds.get('Type')!r} 不认识（可用 Text File 或 Exodus）")
            return
        if (self.V <= 0).any():
            self.add("error", "volume", f"有 {int((self.V <= 0).sum())} 个点的体积不是正数")
            return
        have, want = set(self.blk.tolist()), set(self.blocks())
        for b in sorted(have - want):
            self.add("error", "block", f"点云里有块 {b}，但 Blocks 里没有定义 block_{b}")
        for b in sorted(want - have):
            self.add("error", "block", f"定义了 block_{b}，但点云里没有它的点")
        s = cKD(self.X)
        self.h = float(np.median(s))
        self.info.update(n_points=len(self.X), spacing=self.h)
        if s.min() < .5 * self.h:
            self.add("error", "points", f"有些点离得太近（最近 {s.min():.3g}，通常 {self.h:.3g}），可能重复了")
        r = float(np.median(self.V)) / self.h ** 3
        if not .5 < r < 2:
            self.add("error", "volume", f"每个点的体积是点距立方的 {r:.3g} 倍，应接近 1：总质量会不对",
                     {"kind": "physics", "id": "volume", "what": f"把每个点的体积改为 {self.h ** 3:.4g}"})

    def materials(self) -> None:
        for n, m in self.sec("Materials").items():
            rho, KG = self.num(m, "Density"), self.moduli(m)
            if not rho or rho <= 0:
                self.add("error", "material", f"材料 {n} 的密度缺失或不是正数")
            if m.get("Material Model") == "Elastic Bond Based" and any(k in m for k in ("Young's Modulus", "Poisson's Ratio", "Shear Modulus")):
                self.add("error", "material", f"材料 {n} 用键型模型时只能给体积模量（泊松比固定为 0.25）")
            if m.get("Material Model", "").startswith("Elastic Plastic") and not self.num(m, "Yield Stress"):
                self.add("error", "material", f"材料 {n} 是弹塑性材料，但没有给屈服应力 Yield Stress")
            if KG is None or min(KG) <= 0:
                self.add("error", "material", f"材料 {n} 的模量缺失或不是正数")
                continue
            K, G = KG
            E, nu = 9 * K * G / (3 * K + G), (3 * K - 2 * G) / (2 * (3 * K + G))
            self.info.setdefault("materials", {})[n] = {"rho": rho, "E": E, "nu": nu}
            if not -.5 < nu < .5:
                self.add("error", "material", f"材料 {n} 推算出的泊松比是 {nu:.2f}，不合理")
            elif nu < 0:
                self.add("warning", "material", f"材料 {n} 推算出的泊松比是负的（{nu:.2f}）")
            if rho and rho > 0:
                c = math.sqrt(E / rho)
                self.info["materials"][n]["wave_speed"] = c
                if not 10 < c < 15000 or not 50 < rho < 25000:
                    self.add("warning", "units", f"材料 {n} 的密度 {rho:g}、波速 {c:.3g} 不像国际单位制，请检查单位是否统一")

    def nonlocal_(self) -> None:
        if self.X is None or not hasattr(self, "h"):
            return
        for b, bk in self.blocks().items():
            d = self.num(bk, "Horizon")
            if not d or not (self.blk == b).any():
                continue
            m = d / self.h
            if m < 2:
                self.add("error", "horizon", f"block_{b} 的作用范围只有点距的 {m:.2f} 倍，邻居太少，结果没有意义",
                         {"kind": "physics", "id": f"horizon_{b}", "what": f"把 Horizon 改为 {3.015 * self.h:.4g}（点距的 3.015 倍）", "path": ["Blocks", bk["_name"], "Horizon"], "value": 3.015 * self.h})
            elif m < 2.9:
                self.add("warning", "horizon", f"block_{b} 的作用范围是点距的 {m:.2f} 倍，偏小（通常约 3 倍）")
            elif m > 6.5:
                self.add("warning", "horizon", f"block_{b} 的作用范围是点距的 {m:.1f} 倍：很慢，而且裂纹会变粗")
            elif float(np.abs(geometry.lattice_shells(d, self.h) - d).min()) < profile.SHELL_CLEARANCE * self.h:
                self.add("warning", "horizon", f"block_{b} 的作用范围（点距的 {m:.4g} 倍）正好等于某些邻居的距离：这些邻居算不算，取决于舍入误差")
            dm = self.sec("Damage Models").get(bk.get("Damage Model"))
            mt = self.info.get("materials", {}).get(bk.get("Material"))
            s0 = profile.read_critical_stretch(dm) if dm else None
            if s0 and mt and mt["nu"] > -.5:
                G0 = (s0 / profile.s0_from_G0(1.0, mt["E"], mt["nu"], d)) ** 2
                self.info.setdefault("damage", {})[f"block_{b}"] = {"s0": s0, "implied_strength": s0 * mt["E"], "implied_G0": G0}
                self.add("note", "damage", f"block_{b} 的临界伸长率 {s0:.3g} 相当于：强度约 {s0 * mt['E'] / 1e6:.3g} 兆帕，断裂能约 {G0:.3g} 焦/平方米。请核对是否符合你的材料")

    def _sets(self) -> dict[str, np.ndarray | None]:
        out = {}
        for k, v in self.sec("Boundary Conditions").items():
            if isinstance(v, dict):
                continue
            t = str(v)
            try:
                if re.fullmatch(r"[\d\s,]+", t):
                    out[k] = np.array(re.split(r"[\s,]+", t.strip()), int)
                else:
                    f = dk.beside(self.dir, t)
                    out[k] = np.loadtxt(f, dtype=int, ndmin=1) if f.is_file() and f.stat().st_size else np.array([], int) if f.is_file() else None
            except (ValueError, PeriError):
                out[k] = None
        return out

    def boundary(self) -> None:
        sets, used = self._sets(), []
        # Peridigm tells node sets from conditions by the name alone (Peridigm_BoundaryAndInitialConditionManager.cpp):
        # an entry whose name contains "node set" is a set, anything else must be a condition.
        named = lambda k: "NODE_SET" in re.sub(r"\s+", "_", k.strip().upper())
        for k, v in self.sec("Boundary Conditions").items():
            if isinstance(v, dict) and named(k):
                self.add("error", "name", f"边界条件 {k} 的名字里带有 “Node Set”，Peridigm 会不声不响地跳过它，这个条件不会生效",
                         {"kind": "form", "rename": k, "to": re.sub(r"(?i)node[\s_]*set", "Condition", k)})
            elif not isinstance(v, dict) and not named(k) and k != "Create Node Set For Rank Deficient Nodes":
                self.add("error", "name", f"点集 {k} 的名字里必须带有 “Node Set”，否则 Peridigm 报错", {"kind": "form", "rename": k, "to": f"{k} Node Set"})
        text = self.sec("Discretization").get("Type") == "Text File"
        for k, ids in sets.items():
            if ids is None:
                self.add("error", "file", f"点集 {k} 的文件找不到、读不了，或不在输入文件所在的文件夹里")
            elif not len(ids):
                self.add("error", "nodeset", f"点集 {k} 是空的：这个条件不会起作用")
            elif self.X is not None and (ids.min() < 1 or ids.max() > len(self.X)):
                self.add("error", "nodeset", f"点集 {k} 的编号超出范围（应为 1 到 {len(self.X)}，注意从 1 开始）")
        for n, bc in self.sec("Boundary Conditions").items():
            if not isinstance(bc, dict):
                continue
            ns = bc.get("Node Set")
            if text and ns not in sets and str(ns) != "All":
                self.add("error", "reference", f"边界条件 {n} 引用的点集 {ns!r} 没有定义")
                continue
            if str(bc.get("Type", "")).replace("_", " ").title() not in BC_TYPES:
                self.add("error", "boundary", f"边界条件 {n} 的类型 {bc.get('Type')!r} 不认识（没有“规定速度”，要写成位移 = 速度 × t）")
            if bc.get("Coordinate") not in ("x", "y", "z"):
                self.add("error", "boundary", f"边界条件 {n} 的方向应是 x、y 或 z")
            if bc.get("Type") == "Prescribed Displacement" and sets.get(ns) is not None:
                s = set(sets[ns].tolist())
                for n2, c2, s2 in used:
                    if c2 == bc.get("Coordinate") and s & s2:
                        self.add("error", "boundary", f"边界条件 {n} 和 {n2} 在同一方向上规定了同一批点（{len(s & s2)} 个），互相冲突")
                used.append((n, bc.get("Coordinate"), s))
                self._layer(n, bc, sets[ns])
        kinds = {b.get("Type") for b in self.sec("Boundary Conditions").values() if isinstance(b, dict)}
        if not kinds:
            self.add("error", "boundary", "没有任何载荷或初速度：什么都不会发生")

    def _layer(self, n: str, bc: dict, ids: np.ndarray) -> None:
        """A held or driven layer thinner than the horizon lets the bonds behind it act as a free surface."""
        if self.X is None or not hasattr(self, "h") or not len(ids) or ids.min() < 1 or ids.max() > len(self.X):
            return
        for b in sorted(set(self.blk[ids - 1].tolist())):
            q = ids[self.blk[ids - 1] == b] - 1
            d, (_, th) = self.num(self.blocks().get(b, {}), "Horizon"), geometry.layer_axis(self.X[q], self.X[self.blk == b], self.h)
            if d and th < d * (1 - 1e-6):
                self.add("warning", "layer", f"边界条件 {n} 只作用在 block_{b} 的 {th:.3g} 米厚的一层，比作用范围 {d:.3g} 米薄：边界附近的受力会不准")

    def cracks(self) -> None:
        """Initial cracks (bond filters inside a body): they cut bonds, do not run through points, end off a tie."""
        planes = {k: f for k, f in self.sec("Discretization").get("Bond Filters", {}).items() if isinstance(f, dict) and f.get("Type") == "Rectangular_Plane"}
        if not planes or self.X is None or not hasattr(self, "h"):
            return
        if len(self.X) > MAX_PAIR_POINTS:
            self.add("note", "crack", "点太多，没有检查初始裂纹")
            return
        done = {k: 0 for k in planes}
        P = {b: (np.nonzero(self.blk == b)[0], self.num(k, "Horizon")) for b, k in self.blocks().items()}
        for name, f in planes.items():
            n, ub = (np.array([float(f[f"{w}_{c}"]) for c in "XYZ"]) for w in ("Normal", "Bottom_Unit_Vector"))
            r0, ua, e = np.array([float(f[f"Lower_Left_Corner_{c}"]) for c in "XYZ"]), np.cross(ub, n), profile.PC_END_TIE_TOL * self.h
            for b, (ix, d) in P.items():
                Q = self.X[ix]
                if len(Q) < 2 or not d or np.abs((Q - r0) @ n).min() > d:
                    continue
                p = bonds.pairs_within(Q, d)
                cut = bonds.cut_by_rectangular_plane(Q, p, f)
                done[name] += int(cut.sum())
                if not cut.any():
                    continue
                on = (np.abs((Q - r0) @ n) < 1e-6 * self.h) & ((Q - r0) @ ub > -e) & ((Q - r0) @ ub < f["Bottom_Length"] + e) & ((Q - r0) @ ua > -e) & ((Q - r0) @ ua < f["Side_Length"] + e)
                if on.any():
                    self.add("error", "crack", f"初始裂纹 {name} 的平面正好穿过 {int(on.sum())} 个点：哪些连接被切断取决于舍入误差",
                             {"kind": "physics", "merge": True, "id": "crack_" + re.sub(r"\W+", "_", name), "what": "把裂纹平面沿法向移动半个点距", "path": ["Discretization", "Bond Filters", name],
                              "value": {f"Lower_Left_Corner_{c}": float(x) for c, x in zip("XYZ", r0 + n * self.h / 2)}})
                    continue
                grow = lambda s: f | {"Bottom_Length": f["Bottom_Length"] + 2 * s, "Side_Length": f["Side_Length"] + 2 * s,
                                      **{f"Lower_Left_Corner_{c}": float(x) for c, x in zip("XYZ", r0 - s * (ub + ua))}}
                tie = bonds.cut_by_rectangular_plane(Q, p, grow(e)) & ~bonds.cut_by_rectangular_plane(Q, p, grow(-e))
                if tie.any():
                    self.add("error", "crack", f"初始裂纹 {name} 的端点正好压在两排点的中线上：有 {int(tie.sum())} 个连接断不断取决于舍入误差",
                             {"kind": "physics", "merge": True, "id": "crack_" + re.sub(r"\W+", "_", name), "what": f"把裂纹向两端各延长 {.1 * self.h:.3g} 米（点距的十分之一）", "path": ["Discretization", "Bond Filters", name],
                              "value": {k: v for k, v in grow(.1 * self.h).items() if k != "Type"}})
        for name, k in done.items():
            if not k and len(P) < 2:
                self.add("error", "crack", f"初始裂纹 {name} 没有切断任何连接：它不在物体里，或者太短")

    def large(self) -> None:
        """Material laws that cannot follow the deformation the loads ask for, and the needs of those that can."""
        mats, blocks = self.sec("Materials"), self.blocks()
        used = {b.get("Material"): b for b in blocks.values()}
        model = {n: str(mats.get(n, {}).get("Material Model", "")) for n in used}
        fine = [n for n, x in model.items() if "Bond Associated" in x]
        for n, x in model.items():
            if x.endswith("Correspondence") and n not in fine and "Hypoelastic" not in x and self.num(mats[n], "Hourglass Coefficient") is None:
                self.add("error", "material", f"材料 {n}（{x}）缺少 Hourglass Coefficient，Peridigm 会报错退出",
                         {"kind": "form", "path": ["Materials", n, "Hourglass Coefficient"], "value": .1})
            if fine and n not in fine:
                self.add("error", "material", f"材料 {n}（{x}）不能和 {fine[0]}（{model[fine[0]]}）一起用：Peridigm 要求所有物体都用 Bond Associated 这一类模型，否则启动就崩溃",
                         {"kind": "physics", "id": f"model_{n}", "what": f"把 {n} 也改成 {x} Bond Associated Correspondence", "path": ["Materials", n, "Material Model"],
                          "value": f"{x} Bond Associated Correspondence"} if x in ("Elastic", "Elastic Plastic") else None)
            if n in fine and used[n].get("Damage Model"):
                self.add("warning", "material", f"材料 {n} 用 Bond Associated 模型又允许断裂：断键太多时 Peridigm 会中途退出")
        if self.X is None or fine:
            return
        sets, tf = self._sets(), self.num(self.sec("Solver"), "Final Time")
        best = len(blocks) == 1                                     # the accurate form must be shared by all bodies; alone, it is free to use
        form = "Bond Associated Correspondence" if best else "Correspondence"
        for b, bk in blocks.items():
            n, q = bk.get("Material"), self.blk == b
            if model.get(n) not in ("Elastic", "Elastic Plastic") or bk.get("Damage Model") or not q.any():
                continue
            ends = {}                                               # direction -> prescribed displacements at the end
            for bc in self.sec("Boundary Conditions").values():
                if isinstance(bc, dict) and bc.get("Type") == "Prescribed Displacement" and tf:
                    ids, u = sets.get(bc.get("Node Set")), at_time(bc.get("Value"), tf)
                    if ids is not None and len(ids) and u is not None and ids.max() <= len(q) and q[ids - 1].any():
                        ends.setdefault(bc.get("Coordinate"), []).append(u)
            strain = max((np.ptp(u) / np.ptp(self.X[q], axis=0).max() for u in ends.values() if len(u) > 1), default=0.0)
            Y, rho = self.num(mats[n], "Yield Stress"), self.num(mats[n], "Density")
            v = self._speed()
            flow = rho * v ** 2 / (2 * Y) if Y and rho and "Plastic" in model[n] else 0.0
            if max(strain, flow) > LARGE_STRAIN / (1 if strain > flow else 4):
                self.add("warning", "large", f"材料 {n} 预计会变形约 {100 * max(strain, flow):.0f}%，而 {model[n]} 模型只适合小变形：体积会明显算错",
                         {"kind": "physics", "id": f"large_{n}", "what": f"把 {n} 改成适合大变形的 {model[n]} {form}" + ("，约慢 8 倍" if best else ""), "path": ["Materials", n], "merge": True,
                          "value": {"Material Model": f"{model[n]} {form}", **({} if best else {"Hourglass Coefficient": .1})}})

    def _speed(self) -> float:
        v = [0.0]
        for b in self.sec("Boundary Conditions").values():
            if isinstance(b, dict) and b.get("Type") == "Initial Velocity":
                try:
                    v.append(abs(float(str(b.get("Value")).replace("value", "").replace("=", "").strip(" ;"))))
                except ValueError:
                    pass
        return max(v)

    def contact(self) -> None:
        con = self.sec("Contact")
        ids = sorted(set(self.blk.tolist())) if self.X is not None else []
        pairs = {frozenset((i.get("First Block"), i.get("Second Block"))) for i in con.get("Interactions", {}).values() if isinstance(i, dict)} if con else set()
        if not len(ids) > 1:
            return
        if len(self.X) > MAX_PAIR_POINTS:
            self.add("note", "contact", "点太多，没有检查两个物体是否被误连")
            return
        from scipy.spatial import cKDTree
        bk = self.blocks()
        for a in range(len(ids)):
            for b in range(a + 1, len(ids)):
                i, j = ids[a], ids[b]
                A, B = self.X[self.blk == i], self.X[self.blk == j]
                gap = float(cKDTree(A).query(B)[0].min())
                d = max(self.num(bk.get(k, {}), "Horizon") or 0.0 for k in (i, j))
                hit = frozenset((f"block_{i}", f"block_{j}")) in pairs or "General Contact" in con.get("Interactions", {})
                if hit and gap < d:
                    P = bonds.pairs_within(np.vstack([A, B]), d)
                    P = P[(P[:, 0] < len(A)) != (P[:, 1] < len(A))]
                    for f in self.sec("Discretization").get("Bond Filters", {}).values():
                        if f.get("Type") == "Rectangular_Plane":
                            P = P[~bonds.cut_by_rectangular_plane(np.vstack([A, B]), P, f)]
                    if len(P):
                        self.add("error", "glued", f"block_{i} 和 block_{j} 应该是互相碰撞的两个物体，但间隙 {gap:.3g} 小于作用范围 {d:.3g}，"
                                 f"Peridigm 会在它们之间建立 {len(P)} 个键，把它们粘在一起", self._separate(A, B))
                elif not hit and gap > 1.5 * self.h and self._speed() > 0:
                    self.add("error", "contact", f"block_{i} 和 block_{j} 是分开的，却没有定义接触：它们会互相穿过去")
        if con:
            mod = next((m for m in con.get("Models", {}).values() if isinstance(m, dict)), {})
            r = self.num(mod, "Contact Radius")
            if r and not .5 <= r / self.h <= 1.5:
                self.add("warning", "contact", f"接触半径是点距的 {r / self.h:.2f} 倍，通常取 0.8 到 1 倍：太小会穿透，太大会提前推开")
            sr, sf = self.num(con, "Search Radius"), self.num(con, "Search Frequency")
            dt = self.num(self.sec("Solver").get("Verlet", {}), "Fixed dt") or getattr(self, "dt_est", None)
            if r and sr and sr <= r:
                self.add("error", "contact", "接触搜索半径不大于接触半径：可能找不到接触")

    def _separate(self, A: np.ndarray, B: np.ndarray) -> dict | None:
        """A bond filter plane between the bodies, if an axis-aligned plane separates them."""
        for ax in range(3):
            for lo, hi in ((A, B), (B, A)):
                if lo[:, ax].max() < hi[:, ax].min():
                    z = float((lo[:, ax].max() + hi[:, ax].min()) / 2)
                    P = np.vstack([A, B])
                    m = float(np.ptp(P, axis=0).max())
                    lo3, L = P.min(0) - m, 3 * m
                    u, w = [(1, 2), (2, 0), (0, 1)][ax]
                    # side direction = bottom x normal (as Peridigm builds it): bottom along u gives side along -w
                    n, bt = np.eye(3)[ax], np.eye(3)[u]
                    side = np.cross(bt, n)
                    c = lo3.copy()
                    c[ax] = z
                    for k in range(3):
                        if side[k] < 0:
                            c[k] = lo3[k] + L
                    f = {"Type": "Rectangular_Plane", "Normal_X": n[0], "Normal_Y": n[1], "Normal_Z": n[2],
                         "Lower_Left_Corner_X": c[0], "Lower_Left_Corner_Y": c[1], "Lower_Left_Corner_Z": c[2],
                         "Bottom_Unit_Vector_X": bt[0], "Bottom_Unit_Vector_Y": bt[1], "Bottom_Unit_Vector_Z": bt[2],
                         "Bottom_Length": L, "Side_Length": L}
                    return {"kind": "form", "path": ["Discretization", "Bond Filters", "Separation"], "value": {k: float(v) if k != "Type" else v for k, v in f.items()}}
        return None

    def time(self) -> None:
        s = self.sec("Solver")
        tf, ver = self.num(s, "Final Time"), s.get("Verlet")
        if not tf or tf <= (self.num(s, "Initial Time") or 0):
            self.add("error", "time", "计算时长 Final Time 缺失或不合理")
            return
        if not isinstance(ver, dict):
            self.add("note", "time", "不是显式 Verlet 求解：时间步没有检查")
            return
        if self.X is None or len(self.X) > MAX_PAIR_POINTS or not self.info.get("materials"):
            return
        dts = []
        for b, bk in self.blocks().items():
            m, ix = self.sec("Materials").get(bk.get("Material"), {}), self.blk == b
            KG, rho, d = self.moduli(m), self.num(m, "Density"), self.num(bk, "Horizon")
            if KG and rho and d and ix.sum() > 1 and m.get("Material Model", "").startswith(("Elastic", "Pressure")):
                P = bonds.pairs_within(self.X[ix], d)
                if len(P):
                    far = "Correspondence" in m["Material Model"] and (self.num(m, "Yield Stress") or self.info["materials"][bk["Material"]]["E"] < 1e9)
                    big = LARGE_STEP if far else 1.0           # soft or yielding; a stiff partner in the same form hardly deforms
                    dts.append((big * bonds.critical_dt(self.X[ix], P, self.V[ix], rho, *KG)["dt_crit"],
                                bonds.peridigm_style_dt(self.X[ix], P, self.V[ix], rho, KG[0], d)))
        if not dts:
            return
        crit, est = float(min(x[0] for x in dts)), float(min(x[1] for x in dts))
        fixed, sf = self.num(ver, "Fixed dt"), self.num(ver, "Safety Factor") or 1.0
        dt = fixed or sf * est
        self.dt_est = dt
        self.info.update(dt=dt, dt_critical=crit, n_steps=int(tf / dt))
        if dt > crit:
            self.add("error", "time", f"时间步 {dt:.3g} 秒超过稳定上限 {crit:.3g} 秒，计算会发散",
                     {"kind": "form", "path": ["Solver", "Verlet"], "value": {"Fixed dt": float(f"{.8 * crit:.3g}")}})
        c = max(m.get("wave_speed", 0) for m in self.info["materials"].values())
        L = float(np.ptp(self.X, axis=0).max())
        if c and tf < 2 * L / c:
            self.add("warning", "time", f"总时长 {tf:.3g} 秒不够应力波来回一趟（{2 * L / c:.3g} 秒），多半看不到要看的现象")
        if int(tf / dt) > 500_000:
            self.add("warning", "time", f"要走 {int(tf / dt)} 步，会非常久")

    def output(self) -> None:
        for k, o in self.d.items():
            if k.startswith("Output") and isinstance(o, dict):
                v, n = o.get("Output Variables", {}), self.info.get("n_steps")
                if self.sec("Damage Models") and not v.get("Damage"):
                    self.add("warning", "output", "有损伤模型，但没有输出 Damage：看不到裂纹", {"kind": "form", "path": [k, "Output Variables", "Damage"], "value": True})
                for x in ("Displacement", "Velocity"):
                    if not v.get(x):
                        self.add("warning", "output", f"没有输出 {x}：结果解释会不完整", {"kind": "form", "path": [k, "Output Variables", x], "value": True})
                every = o.get("Output Frequency")
                if n and _is_num(every) and n // max(1, every) < 5:
                    self.add("warning", "output", f"整个过程只会输出 {n // max(1, int(every))} 次，看不清变化",
                             {"kind": "form", "path": [k, "Output Frequency"], "value": max(1, n // 60)})
                break

    def report(self) -> dict:
        c = {l: sum(f["level"] == l for f in self.findings) for l in ("error", "warning", "note")}
        return {"file": str(self.path), "ok": c["error"] == 0, "counts": c, "findings": self.findings, "info": self.info}


_SIGN = {ast.USub: operator.neg, ast.UAdd: operator.pos}
_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.Pow: operator.pow,
        ast.Lt: operator.lt, ast.Gt: operator.gt, ast.LtE: operator.le, ast.GtE: operator.ge}


def at_time(value, t: float) -> float | None:
    """A boundary value at time t if it depends on t alone, else None."""
    e = str(value).strip().rstrip(";")
    e = re.sub(r"^value\s*=", "", e).replace("^", "**").strip()
    if len(e) > 300:
        return None

    def ev(n) -> float:                                             # floats only: a huge power overflows at once
        if isinstance(n, ast.Constant) and type(n.value) in (int, float):
            return float(n.value)
        if isinstance(n, ast.Name) and n.id == "t":
            return float(t)
        if isinstance(n, ast.UnaryOp) and type(n.op) in _SIGN:
            return _SIGN[type(n.op)](ev(n.operand))
        if isinstance(n, ast.BinOp) and type(n.op) in _OPS:
            return _OPS[type(n.op)](ev(n.left), ev(n.right))
        if isinstance(n, ast.Compare) and len(n.ops) == 1 and type(n.ops[0]) in _OPS:
            return float(_OPS[type(n.ops[0])](ev(n.left), ev(n.comparators[0])))
        raise ValueError(e)
    try:
        x = float(ev(ast.parse(e, mode="eval").body))
    except (SyntaxError, ValueError, TypeError, ArithmeticError, RecursionError, MemoryError):
        return None
    return x if math.isfinite(x) else None


def cKD(X: np.ndarray) -> np.ndarray:
    from scipy.spatial import cKDTree
    return cKDTree(X).query(X, k=2)[0][:, 1]


def audit(path: str | Path) -> dict:
    return Audit(Path(path)).run().report()


def _put(d: dict, path: list, value) -> None:
    for k in path[:-1]:
        d = d.setdefault(k, {})
    d[path[-1]] = copy.deepcopy(value)


def _files(path: Path, d: dict) -> list[str]:
    names = [str(d.get("Discretization", {}).get("Input Mesh File", ""))]
    names += [str(v) for v in d.get("Boundary Conditions", {}).values() if not isinstance(v, dict) and not re.fullmatch(r"[\d\s,]+", str(v))]
    return [n for n in dict.fromkeys(names) if n and dk.beside(path.parent, n).is_file()]


def repair(path: str | Path, out: str | Path, accept: tuple = ()) -> dict:
    """Copy the deck and its files to `out`, apply every `form` fix and the `physics` fixes named in `accept`, audit
    again (a fix can reveal the next problem). The original is never changed."""
    path, out = Path(path), Path(out)
    d = dk.load(path)
    files = _files(path, d)                                         # refuses names outside the folder before anything is written
    out.mkdir(parents=True, exist_ok=True)
    new, applied = out / "input.yaml", []
    for n in files:
        (out / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path.parent / n, out / n)
    dk.save(d, new)
    for _ in range(6):
        rep = audit(new)
        todo = [f for f in rep["findings"] if f.get("fix") and (f["fix"]["kind"] == "form" or f["fix"].get("id") in accept)]
        todo = [f for f in todo if f["text"] not in [a["text"] for a in applied]]
        if not todo:
            break
        d = dk.load(new)
        for f in todo:
            x = f["fix"]
            if x.get("id") == "volume":
                a = Audit(new).run()
                raw = np.loadtxt(dk.beside(out, d["Discretization"]["Input Mesh File"]), ndmin=2)
                raw[:, 4] = a.h ** 3
                np.savetxt(dk.beside(out, d["Discretization"]["Input Mesh File"]), raw, fmt=["%.17g"] * 3 + ["%d", "%.17g"])
            elif "rename" in x:
                bcs = d["Boundary Conditions"]
                d["Boundary Conditions"] = {x["to"] if k == x["rename"] else k: v for k, v in bcs.items()}
                for v in d["Boundary Conditions"].values():
                    if isinstance(v, dict) and v.get("Node Set") == x["rename"]:
                        v["Node Set"] = x["to"]
            elif x.get("merge"):                                    # only these keys: other fixes to the same section stay
                for k, v in x["value"].items():
                    _put(d, [*x["path"], k], v)
            else:
                _put(d, x["path"], x["value"])
            applied.append({"text": f["text"], "kind": x["kind"]})
        dk.save(d, new)
    return {"deck": str(new), "applied": applied, "audit": audit(new)}


# ---------------------------------------------------------------- run and explain

def ranks(wanted: int) -> int:
    """MPI ranks for this moment. Peridigm's ranks wait for each other all the time: four on a full machine are slower than
    one. PERI_RANKS fixes the number."""
    if os.environ.get("PERI_RANKS"):
        return max(1, int(os.environ["PERI_RANKS"]))
    free = (os.cpu_count() or 1) - os.getloadavg()[0]
    return max(1, min(wanted, config.MAX_NP, int(free)))


def solve(deck: str | Path, run_dir: str | Path, np_ranks: int = 1, timeout_s: float = 3600) -> dict:
    """Run a deck that passed the audit. Same solver environment, log classes and merge as the case executor."""
    deck, run_dir = Path(deck), Path(run_dir)
    rep = audit(deck)
    if not rep["ok"]:
        raise PeriError("CHECK_FAILED:deck", "the deck still has errors", findings=[f for f in rep["findings"] if f["level"] == "error"])
    d = dk.load(deck)
    files = _files(deck, d)
    run_dir.mkdir(parents=True, exist_ok=False)
    for n in files:
        (run_dir / n).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(deck.parent / n, run_dir / n)
    key = next(k for k in d if k.startswith("Output"))
    d[key]["Output Filename"] = "out"
    dk.save(d, run_dir / "input.yaml")
    n = 1 if d["Discretization"]["Type"] == "Exodus" or rep["info"].get("n_points", 0) < 1000 else ranks(np_ranks)
    cmd = [*(["mpirun", "-np", str(n), "--oversubscribe", "-x", "OPENBLAS_NUM_THREADS"] if n > 1 else []), str(config.PERIDIGM_BIN), "input.yaml"]
    t0 = time.monotonic()
    with open(run_dir / "run.log", "w") as log:
        rc, execution_input = executor.solve_tool(cmd, run_dir, log, timeout_s)
    text = (run_dir / "run.log").read_text(errors="replace")
    err = executor.classify(text, rc, timed_out=rc is None)
    if err is None and n > 1:
        from . import merge_exodus
        parts = sorted(run_dir.glob(f"out.e.{n}.*"))
        merge_exodus.merge(parts, run_dir / "out.e")
        for p in parts:
            p.unlink()
    rec = {"state": "failed" if err or not (run_dir / "out.e").exists() else "solver_completed", "error": err, "np": n, "returncode": rc,
           "wall_s": round(time.monotonic() - t0, 1), "solver": executor.parse_log(text), "execution_input": execution_input, "audit": rep}
    (run_dir / "run.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
    return rec


def volume_change(X: np.ndarray, u: np.ndarray, ok: np.ndarray, r: float) -> np.ndarray:
    """det F at the points `ok`, F fitted to the neighbours within r by least squares."""
    ix = np.nonzero(ok)[0]
    P = bonds.pairs_within(X[ix], r)
    i, j = np.r_[P[:, 0], P[:, 1]], np.r_[P[:, 1], P[:, 0]]
    a, b = X[ix][j] - X[ix][i], (X + u)[ix][j] - (X + u)[ix][i]
    K, S = np.zeros((len(ix), 3, 3)), np.zeros((len(ix), 3, 3))
    np.add.at(K, i, a[:, :, None] * a[:, None, :])
    np.add.at(S, i, b[:, :, None] * a[:, None, :])
    good = np.linalg.det(K) > 1e-6 * (r ** 2) ** 3
    return np.linalg.det(S[good] @ np.linalg.inv(K[good]))


def examine(run_dir: str | Path, png: Path | None = None) -> dict:
    """What happened, for any deck: motion, damage, pieces, energy, plus the checks that apply to every run."""
    from netCDF4 import Dataset
    from .exodus import coords, element_by_point, nodal_vector_all, _names
    from . import selfcheck
    run = Path(run_dir)
    rec, d = json.loads((run / "run.json").read_text()), dk.load(run / "input.yaml")
    with Dataset(str(run / "out.e")) as ds:
        t, X, nv = ds.variables["time_whole"][:].data, coords(ds), _names(ds, "name_nod_var")
        U = nodal_vector_all(ds, "Displacement") if "DisplacementX" in nv else None
        W = nodal_vector_all(ds, "Velocity") if "VelocityX" in nv else None
        D, nn = element_by_point(ds, "Damage", len(X)), element_by_point(ds, "Number_Of_Neighbors", len(X))
    a = Audit(run / "input.yaml").run()
    f: dict = {"t_end": float(t[-1]), "outputs": len(t)}
    bad = []
    if any(x is not None and not np.isfinite(x).all() for x in (U, W, D)):
        bad.append("结果里有无效数字，计算已经发散")
    elif U is not None:
        L = float(np.linalg.norm(np.ptp(X, axis=0)))
        f["max_displacement"] = float(np.linalg.norm(U[-1], axis=1).max())
        ext = np.ptp(X + U[-1], axis=0) / np.maximum(np.ptp(X, axis=0), 1e-300)
        f["size_ratio"] = [round(float(x), 4) for x in ext]
        ids = sorted(set(a.blk.tolist())) if a.X is not None and len(a.X) == len(X) else []
        if len(ids) > 1:                                            # each body by itself, outer layer included
            f["bodies"] = {}
            for b in ids:
                q, w = a.blk == b, getattr(a, "h", 0.0)
                r = (np.ptp((X + U[-1])[q], axis=0) + w) / (np.ptp(X[q], axis=0) + w)
                f["bodies"][re.sub(r"^B ", "", a.blocks()[b]["_name"])] = [round(float(x), 3) for x in r]
        if f["max_displacement"] > 50 * L:
            bad.append("有的点飞出了物体尺寸的几十倍，多半不稳定")
        if D is not None:
            f.update(damage_max=float(D[-1].max()), cracked_fraction=float((D[-1] >= profile.DAMAGE_CRACK_THRESHOLD).mean()))
            k = np.nonzero(D.max(1) > 0)[0]
            f["first_damage_time"] = float(t[k[0]]) if len(k) else None
            if a.X is not None and np.abs(a.X - X).max() < 1e-9 * max(1.0, np.abs(X).max()):
                from .impact import pieces
                f["pieces"] = {}
                planes = tuple(x for x in d["Discretization"].get("Bond Filters", {}).values() if x.get("Type") == "Rectangular_Plane")
                for b in sorted(set(a.blk.tolist())):
                    dm = d.get("Damage Models", {}).get(a.blocks()[b].get("Damage Model"))
                    q = a.blk == b
                    s = pieces(X[q], D[-1][q], a.h, planes, U[:, q], profile.read_critical_stretch(dm) if dm else None) / max(1, (a.blk == b).sum())
                    f["pieces"][f"block_{b}"] = [round(float(x), 3) for x in s if x >= .02]
        if a.X is not None and len(X) <= MAX_PAIR_POINTS and hasattr(a, "h"):
            J = np.concatenate([volume_change(X, U[-1], (a.blk == b) & (D[-1] < .05 if D is not None else True), 1.8 * a.h)
                                for b in sorted(set(a.blk.tolist()))])
            if len(J) > 20:
                lo, mid, hi = (float(q) for q in np.percentile(J, [10, 50, 90]))
                f["volume_change"] = [round(q, 4) for q in (lo, mid, hi)]
                if lo < VOLUME_RANGE[0] or hi > VOLUME_RANGE[1]:
                    bad.append(f"没有断裂的材料，体积却变成了原来的 {lo:.2f} 到 {hi:.2f} 倍。真实固体不会这样：变形太大，这个材料模型已经不适用")
        if W is not None and a.X is not None:
            rho = np.zeros(len(X))
            for b, bk in a.blocks().items():
                rho[a.blk == b] = a.sec("Materials")[bk["Material"]]["Density"]
            E = .5 * ((W ** 2).sum(2) * rho * a.V).sum(1)
            f["kinetic_energy"] = [float(E[0]), float(E.max()), float(E[-1])]
            loads = {b.get("Type") for b in d.get("Boundary Conditions", {}).values() if isinstance(b, dict) and str(b.get("Value")).strip() not in ("0", "0.0")}
            if loads == {"Initial Velocity"} and E.max() > 1.02 * E[0] > 0:
                bad.append(f"没有外力做功，总动能却涨到开始时的 {E.max() / E[0]:.2f} 倍：接触或时间步有问题")
    if not bad:                                                     # diverged or scattered: the other checks would say nothing new
        f["checks"] = selfcheck.run(a, rec, t, X, U, D, None if nn is None else nn[0], at_time)
        bad += [c["text"] for c in f["checks"] if c["status"] == "FAIL"]
    f["problems"] = bad
    if png is not None and U is not None:
        f["picture"] = str(_picture(X, U, D, t, a, png))
    f["text"] = _text(f, rec)
    return f


def _picture(X, U, D, t, a, png: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    from matplotlib.colors import LinearSegmentedColormap
    zh = [x.name for x in fm.fontManager.ttflist if "CJK" in x.name or "WenQuan" in x.name]
    e = np.ptp(X, axis=0)
    i, j = np.sort(np.argsort(-e)[:2])
    k3 = 3 - i - j
    order = np.argsort(X[:, k3])
    dmg = D is not None and D.max() > 0
    C = D if dmg else np.linalg.norm(U, axis=2)
    cmap = LinearSegmentedColormap.from_list("d", ["#cfdceb", "#f2a07b", "#b3261e"] if dmg else ["#dfe8f2", "#2a78d6", "#0d2f5e"])
    ks = np.linspace(0, len(t) - 1, 4).astype(int)
    Y = X[None] + U[ks]
    lo, hi = np.percentile(Y.reshape(-1, 3), .5, 0), np.percentile(Y.reshape(-1, 3), 99.5, 0)
    pad = .06 * (hi - lo).max()
    with plt.rc_context({"font.family": (zh[:1] or []) + ["DejaVu Sans"]}):
        r = min(3.0, max(.25, (hi[j] - lo[j] + 2 * pad) / (hi[i] - lo[i] + 2 * pad)))
        fig, axs = plt.subplots(1, 4, figsize=(14, 14 / 4 * r + .9), constrained_layout=True)
        s = (14 / 4 * 72 * .85 * getattr(a, "h", e.max() / 50) / (hi[i] - lo[i] + 2 * pad)) ** 2
        for ax, k, y in zip(axs, ks, Y):
            sc = ax.scatter(y[order, i], y[order, j], c=C[k][order], s=max(.5, s), marker="s", lw=0, cmap=cmap, vmin=0, vmax=.6 if dmg else max(C.max(), 1e-300))
            ax.set(title=f"t = {t[k]:.3g} s", aspect="equal", xlim=(lo[i] - pad, hi[i] + pad), ylim=(lo[j] - pad, hi[j] + pad), xlabel=f"{'xyz'[i]} (m)")
            ax.spines[["top", "right"]].set_visible(False)
        axs[0].set_ylabel(f"{'xyz'[j]} (m)")
        fig.colorbar(sc, ax=axs, shrink=.8, label=("断键比例" if dmg else "位移 (m)") if zh else ("broken bonds" if dmg else "displacement (m)"))
        fig.savefig(png, dpi=130)
        plt.close(fig)
    return png


def _text(f: dict, rec: dict) -> str:
    L = ["**结果先不要用：** " + "；".join(f["problems"])] if f["problems"] else ["**计算正常结束。**"]
    if "damage_max" in f:
        many = [b for b, s in f.get("pieces", {}).items() if len(s) > 1]
        L.append("- 没有任何损伤。" if f["first_damage_time"] is None else
                 f"- 最早在 {f['first_damage_time']:.3g} 秒出现损伤；最后约 {100 * f['cracked_fraction']:.1f}% 的地方裂开或碎掉"
                 + (f"，{'、'.join(many)} 断成了几大块。" if many else "，没有断成几大块。"))
    if "size_ratio" in f:
        L.append(f"- 最大位移 {f['max_displacement']:.3g} 米。")
        for n, r in (f.get("bodies") or {"整体": f["size_ratio"]}).items():
            L.append(f"- {n}：x、y、z 三个方向的尺寸变为原来的 {'、'.join(f'{x:.3g}' for x in r)} 倍。" if max(abs(x - 1) for x in r) > .005 else f"- {n}：尺寸基本没变。")
    skip = [c["text"] for c in f.get("checks", []) if c["status"] == "UNKNOWN"]
    if skip:
        L += ["", "**没有检查的：** " + "；".join(dict.fromkeys(skip))]
    w = [x["text"] for x in rec["audit"]["findings"] if x["level"] == "warning"]
    if w:
        L += ["", "**要留意：**"] + [f"- {x}" for x in w]
    L += ["", "“正常结束”只表示计算没有出错，不代表结果准确。"]
    return "\n".join(L)


def text(rep: dict) -> str:
    """Audit in plain Chinese."""
    E, W, N = ([f for f in rep["findings"] if f["level"] == l] for l in ("error", "warning", "note"))
    L = [f"发现 {len(E)} 处错误，{len(W)} 处需要留意。" if E or W else "没有发现问题，可以运行。"]
    for name, F in (("必须改", E), ("要留意", W), ("供核对", N)):
        if F:
            L += ["", f"**{name}**"]
            for f in F:
                x = f.get("fix")
                L.append(f"- {f['text']}" + ("" if not x else "（我可以直接改，不影响物理条件）" if x["kind"] == "form" else f"（建议：{x['what']}，需要你同意）"))
    return "\n".join(L)
