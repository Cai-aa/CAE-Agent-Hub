"""What a change of the fracture calibration means in terms of the load. A note for the user; it never changes a verdict.

In a brittle bond law with one limit s0, the stretches of a linear body scale with the load. A run with the other limit s1 is
therefore the run with the first limit at s0 / s1 times the load. Exact for prescribed motion of a linear body; with contact only
approximate (six impact runs: five classes as predicted, shares of cracked points up to 16 percentage points off).

Which of the two is nearer to the truth was compared with cohesive finite elements for slowly bent beams only (2D, 2026-12-27). Without a
crack, calibration by strength met the failure load within 25 % if the height is at least SIZE characteristic lengths E G0 / ft^2
and the horizon REACH heights. For smaller bodies, down to SMALL characteristic lengths, strength gave too low and fracture energy
too high a load. Nothing is said outside this range."""
from __future__ import annotations

from . import profile

SAME = 0.10                 # limits closer than this: the second calibration is nearly the first one again and tests nothing
SIZE = 2.0
SMALL = 0.3
REACH = (0.04, 0.4)


def factor(s0: float, other: float) -> float:
    """The other calibration acts like the load times this."""
    return s0 / other


def words(k: float) -> str:
    return f"放大到约 {k:.2g} 倍" if k > 1 else f"缩小到约 1/{1 / k:.2g}"


def before(k: float) -> str:
    """One line for the set-up the user confirms."""
    if abs(k - 1) <= SAME:
        return "断裂还可以按断裂能标定，但在这个网格上两种标定几乎相同"
    return f"断裂还可以按断裂能标定，效果大致相当于把荷载（或速度）{words(k)}；两种都会算，看结论变不变"


def of(c: dict) -> dict | None:
    """From a contract with both calibrations; None if there is only one or the body is not linear."""
    found = [(i, c["other_calibration"][f"D {n}"]) for i, n in enumerate(c["names"]) if f"D {n}" in c.get("other_calibration", {})]
    if not found:
        return None
    i, other = next((x for x in found if x[0] == c["question"]["body"]), found[0])
    b, p = c["physics"]["bodies"][i], c["physics"]
    m, d = b["material"], b["horizon"]
    if m["law"] != "Elastic" or not b["breaks_at"]:
        return None
    k = factor(b["breaks_at"], other)
    # (s_G / s_S)^2 = kappa l_ch / horizon, kappa from the same formula with G0 = 1
    lch = d / (k * k * profile.s0_from_G0(1.0, m["E"], m["nu"], d) ** 2 * m["E"] * d)
    H = min(b["size"])
    cracked = any(x["body"] == i for x in p["cracks"])
    slow = not p["touching"] and all(x["kind"] == "Prescribed Displacement" for x in p["loads"])
    sideways = [x for x in p["loads"] if x["body"] == i and not x["whole"] and x["dir"] in "xyz" and b["size"]["xyz".index(x["dir"])] < .5 * max(b["size"])]
    known = slow and not cracked and len(sideways) >= 2 and H / lch >= SMALL and REACH[0] <= d / H <= REACH[1]
    return {"body": c["names"][i], "load_factor": float(f"{k:.4g}"), "characteristic_length": float(f"{lch:.4g}"), "size_over_length": float(f"{H / lch:.3g}"),
            "contact": p["touching"], "prefer": None if not known else "strength" if H / lch >= SIZE else "neither"}


def after(x: dict, agrees: bool | None) -> str:
    """The note under the result. `agrees`: did the run with the other calibration give the same answer; None: it was not made."""
    k = x["load_factor"]
    if abs(k - 1) <= SAME:
        return "两种断裂标定在这个网格上几乎相同，所以“换一种断裂标定”这项检查说明不了什么。" if agrees is not None else ""
    if agrees is None:
        return ""
    same = f"换成按断裂能标定，效果{'大致' if x['contact'] else ''}相当于把{'撞击速度' if x['contact'] else '荷载'}{words(k)}。"
    if agrees:
        return same + "这样变化后结论仍然一样，所以这个结论不取决于选哪种标定。"
    out = same + "结论因此变了：现在的荷载落在“答案取决于标定”的范围里。"
    if x["prefer"] == "neither":
        return out + "这个物体受弯，尺寸和材料的特征长度差不多或更小；在同类的梁上，按强度标定的断裂荷载偏低，按断裂能标定的偏高，两种都不够准。"
    if x["prefer"]:
        return out + "这个物体没有裂纹、受弯，尺寸又比材料的特征长度大；在同类的、加载足够慢的梁上，按强度标定的断裂荷载更接近参照计算（相差不超过 25%）。这只是提醒，判定仍是“无法确定”。"
    return out + "哪种标定更接近真实，只在缓慢弯曲的梁上核对过，这个情况没有依据可以推荐。"
