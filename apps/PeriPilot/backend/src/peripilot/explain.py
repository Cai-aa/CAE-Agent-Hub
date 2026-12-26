"""Plain-language result of an `edge_crack_tension` run, for a newcomer. Every number is read from qoi.json, run.json
and verify.json; nothing comes from the language model. Also draws one picture of the crack at four times."""
from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

from . import casespec as cs, profile
from .errors import PeriError


def facts(run: Path, spec: dict) -> dict:
    for f in ("qoi.json", "verify.json"):
        if not (run / f).exists():
            raise PeriError("VERIFY_NOT_READY", f"{f} is missing; extract and verify the run first")
    q = json.loads((run / "qoi.json").read_text())["qoi"]
    ver = json.loads((run / "verify.json").read_text())
    pc, w = cs.value(spec, "protected.precrack"), cs.value(spec, "protected.geometry.Lx")
    m = {k: cs.value(spec, f"protected.material.{k}") for k in ("rho", "E", "nu")}
    d = cs.value(spec, "protected.model.horizon")
    t, x = (np.array(q["crack_tip_history"][k], float) for k in ("t", "x_tip"))
    tip0 = pc["x0"] + pc["length"]
    grown = np.nonzero(x > tip0 + d)[0]                     # one horizon of growth: past the damage zone of the tip
    crossed = np.nonzero(x >= w - 1.5 * d)[0]
    out = {"verdict": ver["verdict"], "failed": ver["failed"], "first_break_s": q["crack_initiation_time"]["value"],
           "growth_start_s": float(t[grown[0]]) if len(grown) else None,
           "crossed_s": float(t[crossed[0]]) if len(crossed) else None, "t_end_s": float(t[-1]),
           "tip_end_m": float(x.max()), "width_m": w, "speed_m_s": None}
    if len(grown) and len(crossed) and crossed[0] > grown[0]:
        a, b = grown[0], crossed[0]
        out["speed_m_s"] = float((x[b] - x[a]) / (t[b] - t[a]))
        G = m["E"] / (2 * (1 + m["nu"]))
        out["rayleigh_m_s"] = (0.862 + 1.14 * m["nu"]) / (1 + m["nu"]) * math.sqrt(G / m["rho"])
    A = cs.value(spec, "protected.geometry.Lz") * w
    F = [np.array(v, float) for v in q["reaction_force"]["N"].values()]
    out["peak_stress_pa"] = float(np.abs(np.mean([f * np.sign(f[np.abs(f).argmax()]) for f in F], 0)).max() / A)
    pts = np.array(q["crack_path"]["points_xy"] or np.zeros((0, 2)))
    out["path_offset_m"] = float(np.abs(pts[:, 1] - pc["y0"]).max()) if len(pts) else None
    out["horizon_m"] = d
    return out


def text(f: dict) -> str:
    us = lambda s: f"{s * 1e6:.0f} 微秒"
    if f["verdict"] != "accepted":
        return (f"这次计算没有通过自检（{', '.join(f['failed']) or '证据不全'}），结果先不要用。")
    L = []
    if f["crossed_s"] is not None:
        L.append(f"**板裂成了两半。** 拉到大约 {us(f['growth_start_s'])}时裂纹开始往前跑，{us(f['crossed_s'])}时穿过整块板。")
    elif f["growth_start_s"] is not None:
        L.append(f"**裂纹往前长了，但没有穿过整块板。** 它在 {us(f['growth_start_s'])}开始扩展，计算结束时到达离左边 "
                 f"{f['tip_end_m'] * 1e3:.0f} 毫米处（板宽 {f['width_m'] * 1e3:.0f} 毫米）。")
    elif f["first_break_s"] is not None:
        L.append(f"**裂纹基本没动。** {us(f['t_end_s'])}内只有裂纹尖端附近有轻微损伤。")
    else:
        L.append(f"**没有裂。** {us(f['t_end_s'])}内没有任何损伤，说明拉得还不够。")
    if f["speed_m_s"]:
        L.append(f"- 裂纹跑得多快：平均每秒约 {f['speed_m_s']:.0f} 米，是理论上限的 {100 * f['speed_m_s'] / f['rayleigh_m_s']:.0f}%。")
    if f["path_offset_m"] is not None and f["growth_start_s"] is not None:
        straight = f["path_offset_m"] <= 2 * f["horizon_m"]
        L.append("- 裂纹走向：" + ("基本沿直线横穿，没有分叉。" if straight else
                               f"有偏转或分叉，最远偏离中线 {f['path_offset_m'] * 1e3:.0f} 毫米。"))
    L.append(f"- 板承受的最大平均拉应力：约 {f['peak_stress_pa'] / 1e6:.1f} 兆帕。")
    L += ["", "**哪些能信：** 会不会裂、大致往哪裂，可以参考。时间、速度和应力只是估计：材料用的是常用值，网格也只算了一种。",
          "“通过自检”只表示计算过程没有出错，不代表和真实试验一致。"]
    return "\n".join(L)


def picture(run: Path, spec: dict, f: dict, out: Path) -> Path:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    from matplotlib.colors import LinearSegmentedColormap
    from netCDF4 import Dataset
    from .exodus import coords, element_all
    zh = [x.name for x in fm.fontManager.ttflist if "CJK" in x.name or "WenQuan" in x.name]
    with Dataset(str(run / "out.e")) as ds:
        t, X, D = ds.variables["time_whole"][:].data, coords(ds), element_all(ds, "Damage")
    a, b = f["growth_start_s"] or t[-1] / 2, f["crossed_s"] or t[-1]
    ks = [int(np.abs(t - s).argmin()) for s in (0, a, (a + b) / 2, b)]
    top = X[:, 2] > X[:, 2].max() - 1e-9
    cmap = LinearSegmentedColormap.from_list("d", ["#dfe8f2", "#f2a07b", "#b3261e"])
    pc, W, H = cs.value(spec, "protected.precrack"), f["width_m"], cs.value(spec, "protected.geometry.Ly")
    with plt.rc_context({"font.family": (zh[:1] or []) + ["DejaVu Sans"]}):
        fig, axs = plt.subplots(1, 4, figsize=(14, 14 / 4 * H / W + .9), constrained_layout=True)
        size = (14 / 4 * 72 * .88 * cs.value(spec, "numerics.h") / W) ** 2
        for ax, k, name in zip(axs, ks, ("开始", "裂纹启动", "扩展中", "最后" if f["crossed_s"] is None else "裂穿")
                               if zh else ("start", "growth", "running", "end")):
            sc = ax.scatter(X[top, 0] * 1e3, X[top, 1] * 1e3, c=D[k, top], s=size, marker="s", lw=0, cmap=cmap, vmin=0, vmax=.6)
            ax.plot([pc["x0"] * 1e3, (pc["x0"] + pc["length"]) * 1e3], [pc["y0"] * 1e3] * 2, color="#0b0b0b", lw=2)
            ax.set(title=f"{name}  {t[k] * 1e6:.0f} µs", aspect="equal", xlim=(0, W * 1e3), ylim=(0, H * 1e3), xlabel="mm")
            ax.spines[["top", "right"]].set_visible(False)
        fig.colorbar(sc, ax=axs, shrink=.8, label="断键比例" if zh else "broken bonds")
        fig.savefig(out, dpi=130)
        plt.close(fig)
    return out


def impact_facts(run: Path, spec: dict) -> dict:
    for f in ("qoi.json", "verify.json"):
        if not (run / f).exists():
            raise PeriError("VERIFY_NOT_READY", f"{f} is missing; extract and verify the run first")
    q = json.loads((run / "qoi.json").read_text())["qoi"]
    ver = json.loads((run / "verify.json").read_text())
    ball = cs.value(spec, "protected.striker.shape") == "sphere"
    mv = q["other_body"] if ball else q["main_body_vz"]
    v = np.array(mv["vz"], float)
    t = np.array(q["damage_history"]["t"], float)
    big = [x for x in q["pieces"]["sizes_fraction"] if x >= .02]
    return {"scene": "ball_on_plate" if ball else "drop", "verdict": ver["verdict"], "failed": ver["failed"], "t_end_s": float(t[-1]),
            "speed_in_m_s": abs(cs.value(spec, "protected.loading[0]")["value"]), "speed_out_m_s": float(v[-1]),
            "first_damage_s": q["first_damage_time"]["value"], "cracked_fraction": q["damage_history"]["fraction_above_threshold"][-1],
            "large_pieces": len(big), "largest_piece": q["pieces"]["sizes_fraction"][0] if q["pieces"]["sizes_fraction"] else 0.0,
            "small_fraction": max(0.0, 1 - sum(big)), "passed_through": bool(ball and q["other_body"]["passed_through"])}


def impact_text(f: dict) -> str:
    if f["verdict"] != "accepted":
        return f"这次计算没有通过自检（{', '.join(f['failed']) or '证据不全'}），结果先不要用。"
    ball, us = f["scene"] == "ball_on_plate", lambda s: f"{s * 1e6:.0f} 微秒"
    what = "板" if ball else "它"
    if f["first_damage_s"] is None:
        L = [f"**没有裂。** 撞击后 {us(f['t_end_s'])}内没有任何损伤。"]
    elif f["large_pieces"] >= 2:
        L = [f"**碎了，裂成 {f['large_pieces']} 大块**，最大的一块占 {100 * f['largest_piece']:.0f}%，"
             f"裂缝和碎屑约占 {100 * f['small_fraction']:.0f}%。"]
    elif f["cracked_fraction"] >= CRUSHED:
        L = [f"**大片碎掉。** {what}上约 {100 * f['cracked_fraction']:.0f}% 的地方碎了，剩下的部分还连在一起。"]
    elif f["cracked_fraction"] > .005:
        L = [f"**裂了，但没有断开。** {what}上约 {100 * f['cracked_fraction']:.1f}% 的地方裂开或碎掉。"]
    else:
        L = ["**只有轻微损伤**，集中在撞击点附近，没有形成明显裂纹。"]
    if f["first_damage_s"] is not None:
        L.append(f"- 最早的损伤出现在约 {us(f['first_damage_s'])}时。")
    v = f["speed_out_m_s"]
    if ball:
        L.append(f"- 球：以 {f['speed_in_m_s']:.1f} 米/秒撞上，" + (
            f"穿过了板，还剩 {abs(v):.1f} 米/秒。" if f["passed_through"] else
            f"被弹回，速度 {v:.1f} 米/秒。" if v > 0 else f"计算结束时还在以 {abs(v):.1f} 米/秒往下走，还没分出是停住还是穿过。"))
    else:
        L.append(f"- 落地速度 {f['speed_in_m_s']:.1f} 米/秒；计算结束时" + (f"整体正以 {v:.1f} 米/秒弹起。" if v > 0 else f"仍以 {abs(v):.1f} 米/秒往下压，撞击还没结束。"))
    L += ["", "**哪些能信：** 会不会裂、裂在哪一带，可以参考。碎块数量和大小只是估计：它们对网格很敏感，材料用的也是常用值，"
          "而且模型里碎块之间不会互相碰撞。", "“通过自检”只表示计算过程没有出错，不代表和真实试验一致。"]
    return "\n".join(L)


GRADE = {"none": "不裂", "slight": "只有轻微损伤", "cracked": "开裂或局部碎，但整体不断开", "crushed": "大片碎掉", "broken": "断成几大块"}


# A plate with half of its area crushed is in one piece only on paper. The limit was set on 2026-12-23 after one such case
# (9-13 % in four runs, 48 % in the fifth); it is a judgement, to be checked on the development cases.
CRUSHED = 0.25


def grade(f: dict) -> str:
    if f["first_damage_s"] is None:
        return "none"
    if f["large_pieces"] >= 2:
        return "broken"
    if f["cracked_fraction"] >= CRUSHED:
        return "crushed"
    return "cracked" if f["cracked_fraction"] > .005 else "slight"


def explain_pair(main: Path, worst: Path, png: Path) -> dict:
    """Main run (strength calibration) with its companion (energy calibration). Neither is right for both crack start and crack growth at this
    spacing, and neither is always the severer one (a corner that crumbles can spare the rest). Firm only where they agree."""
    f, w = ({**impact_facts(r, json.loads((r / "spec.json").read_text()))} for r in (main, worst))
    spec = json.loads((main / "spec.json").read_text())
    body = impact_text(f)
    if f["verdict"] == "accepted":
        a, b = grade(f), grade(w)
        if w["verdict"] != "accepted":
            sure, note = "unknown", f"对照的那次计算没有通过自检（{', '.join(w['failed'])}），所以这个结论只有一次计算支持。"
        elif a == b:
            sure, note = "agree", f"换一种断裂标定（按断裂能）再算一次，结论也是“{GRADE[b]}”。但还没查过：网格加密、时间步减半、微小改动会不会让结论翻转，所以只能算初步结论。"
        else:
            sure, note = "disagree", f"两次计算结论不同。按材料强度算是“{GRADE[a]}”，按断裂能算是“{GRADE[b]}”。两种标定都有道理，但各有偏差，所以目前不能下肯定结论。"
        head, rest = body.split("\n", 1) if "\n" in body else (body, "")
        if sure == "disagree":                  # lead with what both runs support, then the open point
            order = list(GRADE)
            lo, hi = sorted((a, b), key=order.index)
            head = {"none": "**会不会裂，说不准。**", "slight": "**会有损伤，但裂得多厉害说不准。**",
                    "cracked": "**会裂；会不会大片碎掉或断开，说不准。**", "crushed": "**会碎；会不会断成几大块，说不准。**"}[lo]
            rest = "- 按材料强度算：" + body.split("\n", 1)[0].replace("**", "") + "\n" + rest
        body = f"{head}\n\n**有多大把握：** {note}\n\n{rest}"
    else:
        sure = "rejected"
    return {"text": body, "confidence": sure, "facts": f, "companion_facts": w, "picture": str(impact_picture(main, spec, f, png, (worst, w)))}


def impact_picture(run: Path, spec: dict, f: dict, out: Path, other: tuple | None = None) -> Path:
    """Damage on the large face of the body (largest value through the thickness), in the body's own axes."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib import font_manager as fm
    from matplotlib.colors import LinearSegmentedColormap
    from . import impact
    zh = [x.name for x in fm.fontManager.ttflist if "CJK" in x.name or "WenQuan" in x.name]
    cmap = LinearSegmentedColormap.from_list("d", ["#dfe8f2", "#f2a07b", "#b3261e"])
    rows = [(run, f, "按材料强度算" if zh else "strength")] + ([(*other, "按断裂能算" if zh else "energy")] if other else [])
    B, h = impact.body_frame(spec), cs.value(spec, "numerics.h")
    ij = np.round((B[:, :2] - B[:, :2].min(0)) / h).astype(int)
    n = ij.max(0) + 1
    Lx, Ly = n * h * 1e3
    with plt.rc_context({"font.family": (zh[:1] or []) + ["DejaVu Sans"]}):
        fig, axs = plt.subplots(len(rows), 4, figsize=(14, len(rows) * (14 / 4 * Ly / Lx * .95 + .7)), constrained_layout=True, squeeze=False)
        for (r, g, name), line in zip(rows, axs):
            t, X, blk, U, W, D = impact.fields(r, json.loads((r / "manifest.json").read_text()))
            a = f["first_damage_s"] or 0.0
            ks = [int(np.abs(t - s).argmin()) for s in (a + .06 * (t[-1] - a), a + .2 * (t[-1] - a), a + .5 * (t[-1] - a), t[-1])]
            for ax, k in zip(line, ks):
                M = np.zeros(n)
                np.maximum.at(M, (ij[:, 0], ij[:, 1]), D[k][blk == 1])
                im = ax.imshow(M.T, origin="lower", extent=(0, Lx, 0, Ly), cmap=cmap, vmin=0, vmax=.6, interpolation="nearest")
                if f["scene"] == "ball_on_plate":
                    R = cs.value(spec, "protected.striker.size") / 2 * 1e3
                    ax.add_patch(plt.Circle((Lx / 2, Ly / 2), R, fill=False, color="#0b0b0b", lw=1.2, ls="--"))
                ax.set(title=f"{t[k] * 1e6:.0f} µs")
                ax.spines[["top", "right"]].set_visible(False)
            line[0].set_ylabel(f"{name}\nmm")
        for ax in axs[-1]:
            ax.set_xlabel("mm")
        fig.colorbar(im, ax=axs, shrink=.8, label="断键比例" if zh else "broken bonds")
        fig.savefig(out, dpi=130)
        plt.close(fig)
    return out


def explain(run: Path, spec: dict, png: Path) -> dict:
    from . import impact
    if impact.is_impact(spec):
        f = impact_facts(run, spec)
        return {"text": impact_text(f), "facts": f, "picture": str(impact_picture(run, spec, f, png))}
    f = facts(run, spec)
    return {"text": text(f), "facts": f, "picture": str(picture(run, spec, f, png))}
