"""Card families of profile P3: `ball_on_plate` (a ball hits a brittle plate) and `drop` (a brittle box falls on hard
ground). Extraction, recommendations and card text; the shared mechanics (quotes, token, confirm) are in card.py."""
from __future__ import annotations

import json
import math
import re

import numpy as np

from . import bonds, casespec as cs, clarify, config, impact, profile
from .errors import PeriError

FAMILIES = ("ball_on_plate", "drop")
KEYS = {"ball_on_plate": ("material", "width", "height", "thickness", "striker_material", "ball_diameter", "speed", "drop_height"),
        "drop": ("material", "width", "height", "thickness", "drop_height", "speed", "posture")}
G = 9.81
PHONE = (0.150, 0.070, 0.008)
POSTURE = {"corner": ("角先着地", "角最容易先裂"), "edge": ("长边先着地", "边着地"), "flat": ("整面平着落地", "平着落地")}
LAYERS = {"quick": 4, "fine": 6}
MAX_POINTS = 60_000
POINTS_DEFAULT = 40_000             # sizes that are recommended (not stated) keep the plate below this
BALL_ACROSS = 5                    # points across the ball diameter, at least
RIM_ROWS = 4
DROP_TRAVEL = 8.0                  # corner or edge landing: time to fall this many spacings (the tip crushes first)
T_DROP_MAX = 3e-3                  # s
DT_SAFETY = 0.8                    # of the stability limit (bonds and contact together)
TARGET_FRAMES = 100

BALL = r"球|珠|石头|石子|\bball\b|\bmarble\b|\bstone\b|\brock\b"
DROP = r"掉|摔|跌|落地|坠|\bdrop|\bfall"
HIT = r"撞|砸|击|打|冲|\bhit|\bstrik|\bimpact"
PHONE_WORD = r"手机|屏幕|平板|\bphone|\bscreen"
SHAPELESS = r"杯|瓶|碗|盘|碟|灯泡|鸡蛋|茶壶|花瓶|汽车|车|(?<!石)头(?!部)|\bcup|\bbottle|\bbowl|\bdish|\bvase|\begg|\bcar\b"
FAST = r"子弹|弹丸|炮弹|枪|\bbullet|\bprojectile"


def strikers() -> dict:
    return {k: v for k, v in json.loads((clarify.KB / "strikers.json").read_text()).items() if not k.startswith("_")}


def _striker(text: str):
    """The word just before 球 / ball, or a stone: (key, quote)."""
    if m := re.search(r"石头|石子|\bstone\b|\brock\b", text, re.I):
        return "stone", m[0]
    for k, s in strikers().items():
        for a in s["aliases"]:
            if m := re.search(re.escape(a) + r"(?:质|制|的)?\s*(?:小|大)?\s*(?:球|珠|ball\b|marble\b)", text, re.I):
                return k, m[0]
    return None


def detect(text: str) -> dict | None:
    """None: not an impact request. {"family"} or {"refuse", "trigger"}."""
    ball, drop, hit = (re.search(p, text, re.I) for p in (BALL, DROP, HIT))
    if m := re.search(FAST, text, re.I):
        return {"refuse": f"你说的是子弹一类的高速冲击。超过 {impact.MAX_SPEED:.0f} 米/秒时材料会被压碎，我现在的模型只会拉断、不会压碎，"
                          "算出来不可信，所以先不算。", "trigger": m[0], "veto": True}
    if not (drop or hit or (ball and re.search(r"穿|破|碎", text))):
        return None
    if m := re.search(SHAPELESS, text, re.I):
        return {"refuse": f"“{m[0]}”的形状我还不会建。目前会算的是：球撞平板，或者方块、平板、手机掉在硬地上。", "trigger": m[0], "veto": True}
    if ball:
        return {"family": "ball_on_plate"}
    if drop:
        return {"family": "drop"}
    return {"refuse": "你说的是撞击，但我没看出是什么在撞。目前会算的是：球撞平板，或者方块、平板、手机掉在硬地上。", "trigger": hit[0]}


def parse(text: str, family: str) -> dict:
    from . import card
    said: dict = {}

    def put(slot, value, quote):
        said.setdefault(slot, {"value": value, "quote": quote.strip()})

    body = text
    if family == "ball_on_plate" and (s := _striker(text)):
        put("striker_material", *s)
        body = text.replace(s[1], " " * len(s[1]), 1)
    if m := card._find_material(body):
        put("material", *m)
    for m in card.SPEED.finditer(text):
        put("speed", card.speed_value(m), m[0])
    if family == "drop":
        for k, pat in (("corner", r"角|\bcorner"), ("edge", r"侧边|长边|边着地|边先|\bedge"), ("flat", r"平着|正面|朝下|\bflat|\bface")):
            if m := re.search(pat, text, re.I):
                put("posture", k, m[0])
                break
    spans = [m.span() for m in card.SPEED.finditer(text)]
    if box := card.BOX.search(text):
        u = card.UNIT[(box[6] or box[4] or box[2] or "mm").lower()]
        if box[6] or box[4] or box[2]:
            put("width", card.number(box[1]) * u, box[0]), put("height", card.number(box[3]) * u, box[0])
            if box[5]:
                put("thickness", card.number(box[5]) * u, box[0])
            spans.append(box.span())
    for m in card.LENGTH.finditer(text):
        if any(a <= m.start() < b for a, b in spans):
            continue
        v, (pre, post) = card.number(m[1]) * card.UNIT[m[2].lower()], card._clause(text, *m.span())
        near = pre[-10:]
        if re.search(r"厚|thick", pre[-4:] + post[:6], re.I):
            put("thickness", v, m[0])
        elif re.search(r"从$|高度(?:是|为)?$|离地$|from(?: a height of)?$", pre.strip(), re.I) or re.match(r"\s*(高|high|height|above)", post, re.I):
            put("drop_height", v, m[0])
        elif re.search(r"半径|radius", pre[-8:], re.I):
            i = max(text.rfind("半径", 0, m.start()), text.lower().rfind("radius", 0, m.start()))
            put("ball_diameter", 2 * v, text[i:m.end()])
        elif family == "ball_on_plate" and (re.search(r"直径|diameter", near + post[:9], re.I) or re.match(r"\s*(?:大|的)?\s*(?:小)?\s*" + r"(?:钢|铁|铝|玻璃|石|steel|iron|glass|alumin\w+)?\s*(?:球|珠|头|ball|marble)", post, re.I)):
            put("ball_diameter", v, m[0])
        elif re.search(r"宽|wide|width", near + post[:2], re.I):
            put("height", v, m[0])
        elif re.search(r"长|long|length", near + post[:2], re.I):
            put("width", v, m[0])
        else:
            put("width", v, m[0]), put("height", v, m[0])
    if "speed" in said:
        said.pop("drop_height", None)
    return {k: v for k, v in said.items() if k in KEYS[family]}


def check_special(slot: str, value, quote: str) -> bool | None:
    """Slots whose quote is not a number: True / False, or None when card.check_said should decide."""
    if slot == "striker_material":
        s = _striker(quote)
        if s is None:                           # the material word alone ("steel" out of "a 12 mm steel ball")
            s = next(((k,) for k, x in strikers().items() if quote.strip().lower() in (a.lower() for a in x["aliases"])), None)
        return bool(s) and s[0] == value
    if slot == "posture":
        got = parse(quote, "drop").get("posture")
        return bool(got) and got["value"] == value
    return None


# ---------------------------------------------------------------- recommendations

def _mm(x: float) -> str:
    return f"{round(x * 1e3, 3):g} 毫米"


def _fit(dims: tuple, layers: int, atleast_h: float | None) -> tuple[float, list[float], int]:
    """Spacing from the thickness, and the in-plane sides rounded to whole rows (within half a spacing)."""
    T = dims[2]
    n = layers if atleast_h is None else max(layers, math.ceil(T / atleast_h - 1e-9))
    h = T / n
    N = [max(1, round(d / h)) for d in dims[:2]]
    return h, [N[0] * h, N[1] * h, T], N[0] * N[1] * n


def plan(family: str, said: dict, request: str, quality: str, keep: dict | None = None) -> dict:
    from . import card
    v, rec, keep = {k: d["value"] for k, d in said.items()}, [], keep or {}
    mats, st = card._materials(), strikers()

    def need(slot, value, label, why, options=()):
        if slot not in v:
            v[slot] = keep.get(slot, value)
            rec.append({"item": slot, "label": label(v[slot]), "why": why, "options": list(options)})

    ball, phone = family == "ball_on_plate", bool(re.search(PHONE_WORD, request, re.I))
    need("material", "soda_lime_glass", card.zh,
         "手机最容易碎的是玻璃屏" if phone else "你没说材料；玻璃最常用来看碎裂", [card.zh(k) for k in mats if k != "soda_lime_glass"])
    W, H, T = PHONE if phone else (0.1, 0.1, 0.005)
    if not phone:                               # n = W H layers^3 / T^2 points; a stated size may need another default
        slender = math.sqrt(POINTS_DEFAULT / LAYERS[quality] ** 3)
        a, b = v.get("width", v.get("height")), v.get("height", v.get("width"))
        if "thickness" in v and a is None:
            W = min(W, max(math.floor(slender * v["thickness"] * 100) / 100, 0.02))
        elif a is not None:
            T = max(T, math.ceil(math.sqrt(a * b) / slender * 1e3 - 1e-9) / 1e3)
    need("width", v.get("height", W) if not phone else W, lambda x: f"长 {_mm(x)}", "常见手机尺寸" if phone else "取方形，便于观察", ["自己给尺寸"])
    need("height", v["width"] if not phone else H, lambda x: f"宽 {_mm(x)}", "常见手机尺寸" if phone else "取方形，便于观察", ["自己给尺寸"])
    need("thickness", T, lambda x: f"厚 {_mm(x)}", "常见手机厚度" if phone else "常见板厚" if T == 0.005 else "板比较大，太薄的话现在算不动", ["3 毫米", "10 毫米"])
    if ball:
        need("striker_material", "steel", lambda x: f"{st[x]['zh']}球", "最常见的撞击物", [f"{s['zh']}球" for k, s in st.items() if k != "steel"])
        D = 0.03 if v["striker_material"] == "stone" else 0.01
        need("ball_diameter", D, lambda x: f"球直径 {_mm(x)}", "石头按 30 毫米的圆球算" if D > .01 else "一颗普通钢珠大小", ["5 毫米", "20 毫米"])
        if "speed" not in v and "drop_height" not in v:
            need("speed", 20.0, lambda x: f"撞击速度 {x:g} 米/秒", "相当于用力扔出去", ["5 米/秒", "50 米/秒"])
    else:
        if "speed" not in v:
            need("drop_height", 1.5, lambda x: f"从 {x:g} 米高掉下来", "打电话时手机的高度" if phone else "桌子到人手的高度", ["1 米", "2 米"])
        need("posture", "corner", lambda x: POSTURE[x][0], "这种姿势受力最集中，通常最危险", [POSTURE["edge"][0], POSTURE["flat"][0]])
    speed = v["speed"] if "speed" in v else math.sqrt(2 * G * v["drop_height"])
    if not 0 < speed <= impact.MAX_SPEED:
        raise PeriError("USAGE", f"speed {speed:.0f} m/s is outside (0, {impact.MAX_SPEED:.0f}]: crushing is not in the model")

    h, dims, n = _fit((v["width"], v["height"], v["thickness"]), LAYERS[quality], v["ball_diameter"] / BALL_ACROSS if ball else None)
    if n > MAX_POINTS:
        raise PeriError("USAGE", f"{n} points exceed the limit {MAX_POINTS}: the plate is too thin (or the ball too small) for its "
                        "size; choose a thicker or smaller plate, or a larger ball", n_points=n)
    delta = clarify.M_TARGET * h
    if min(dims[:2]) < 10 * h:
        raise PeriError("USAGE", f"the body is less than ten points ({_mm(10 * h)}) across")
    if ball and v["ball_diameter"] > 0.6 * min(dims[:2]):
        raise PeriError("USAGE", "the ball is too large for the plate")
    m = {k: mats[v["material"]][k]["value"] for k in ("rho", "E", "nu", "G0", "ft")}
    other = {k: st[v["striker_material"] if ball else "steel"][k] for k in ("rho", "E", "nu")}
    cb, cs_ = math.sqrt(m["E"] / m["rho"]), math.sqrt(m["E"] / (2 * (1 + m["nu"])) / m["rho"])
    ks = impact.spring(profile.moduli(m["E"], m["nu"])[0], profile.moduli(other["E"], other["nu"])[0])
    if ball:
        t = max(4 * max(dims[:2]) / cs_, min(2.5 * (dims[2] + v["ball_diameter"]) / speed, 6e-4))
    else:
        # half a bounce on the contact spring of the points that land first, then time for cracks to run
        A = impact_low_points(dims, h, v["posture"])
        k = A * 18 * ks * h ** 6 / (math.pi * delta ** 5) * impact.CONTACT_NEIGHBOURS
        t = min(8 * max(dims) / cb + math.pi * math.sqrt(m["rho"] * math.prod(dims) / k), 8e-4)
        t = max(t, min(DROP_TRAVEL * h / speed, T_DROP_MAX)) if v["posture"] != "flat" else t
    p = {"values": v, "recommended": rec, "material": m, "other": other, "speed": speed, "dims": dims, "phone": phone,
         "tilt": tilt(dims, v.get("posture")),
         "numerics": {"h": h, "horizon": delta, "n_points": n, "t_final": float(f"{t:.3g}"), "quality": quality,
                      "contact_radius": h, "spring_constant": ks}}
    s = draft(family, p)                                   # time step and size from the points that will be written
    X, blk, z = impact.points(s)
    P = bonds.pairs_within(X, delta)
    P = P[blk[P[:, 0]] == blk[P[:, 1]]]
    K1, G1 = profile.moduli(m["E"], m["nu"])
    K2, G2 = profile.moduli(other["E"], other["nu"])
    rho2 = other["rho"]
    if ball:
        rho2 *= math.pi / 6 * v["ball_diameter"] ** 3 / ((blk == 2).sum() * h ** 3)
    crit = impact.critical_dt(X, blk, np.full(len(X), h ** 3),
                              {"material": {"rho": m["rho"], "K": K1, "mu": G1}, "material_other": {"rho": rho2, "K": K2, "mu": G2},
                               "contact": {"spring_constant": ks}, "horizon": delta}, P)
    p["numerics"].update(dt=float(f"{DT_SAFETY * min(crit.values()):.3g}"), n_points=len(X))
    return p


def tilt(dims, posture) -> list[float]:
    """[about x, about y] in degrees: the body diagonal, or the plane of a long edge, points straight down."""
    a, b, c = dims
    if posture == "corner":
        # turn about x so that the y-z diagonal is vertical, then about y with that diagonal and x
        d = math.hypot(b, c)
        return [math.degrees(math.atan2(b, c)), math.degrees(math.atan2(a, d))]
    if posture == "edge":
        return [math.degrees(math.atan2(b, c)), 0.0]
    return [0.0, 0.0]


def impact_low_points(dims, h, posture) -> int:
    return {"corner": 1, "edge": round(dims[0] / h), "flat": round(dims[0] / h) * round(dims[1] / h)}[posture]


def spec_values(family: str, p: dict) -> tuple[list, list]:
    v, n, m, o = p["values"], p["numerics"], p["material"], p["other"]
    ball, D = family == "ball_on_plate", p["dims"]
    rounded = lambda i, slot: (slot,) if math.isclose(D[i], v[slot], rel_tol=1e-9) else (slot, "rounding")
    out = [("protected.geometry.type", "impact", ()), ("protected.geometry.Lx", D[0], rounded(0, "width")),
           ("protected.geometry.Ly", D[1], rounded(1, "height")), ("protected.geometry.Lz", D[2], ("thickness",)),
           ("protected.geometry.tilt", p["tilt"], ("posture",) if not ball else ()), ("protected.precrack", None, ())]
    out += [(f"protected.material.{k}", m[k], ("constants",)) for k in ("rho", "E", "nu", "G0", "ft")]
    out += [("protected.model.calibration", p.get("calibration", "strength"), ())]
    out += [("protected.model.constitutive", "lps_elastic", ()), ("protected.model.influence", "one", ()),
            ("protected.model.damage", "critical_stretch", ()), ("protected.model.horizon", n["horizon"], ())]
    out += [("protected.striker.shape", "sphere" if ball else "ground", ()),
            ("protected.striker.size", v["ball_diameter"] if ball else p.get("ground"), ("ball_diameter",) if ball else ())]
    out += [(f"protected.striker.{k}", o[k], ("constants",)) for k in ("rho", "E", "nu")]
    out += [("protected.contact.radius", n["contact_radius"], ()), ("protected.contact.spring_constant", n["spring_constant"], ()),
            ("protected.contact.friction", 0.0, ())]
    out.append(("protected.loading[+]", {"name": "motion", "region": "other" if ball else "main", "type": "initial_velocity", "dir": "z",
                                         "value": -p["speed"]}, ("speed",) if "speed" in v else ("drop_height",)))
    if ball:
        x, y = D[0] / 2 - RIM_ROWS * n["h"], D[1] / 2 - RIM_ROWS * n["h"]
        held = ("rim", f"main: abs(x) >= {x:.9g} or abs(y) >= {y:.9g}")
    else:
        held = ("ground", "other")
    out += [("protected.constraints[+]", {"name": f"{held[0]}_{d}", "region": held[1], "type": "fixed", "dir": d}, ()) for d in "xyz"]
    out += [("protected.qoi", ["damage_history", "pieces", "other_body", "kinetic_energy"], ()),
            ("protected.acceptance", {"damage_reconstruction": False}, ())]
    return out, [("numerics.h", n["h"]), ("numerics.dt_fixed", n.get("dt", 1e-9)), ("numerics.dt_safety", 1.0),
                 ("numerics.t_final", n["t_final"])]


def draft(family: str, p: dict) -> dict:
    """Unconfirmed spec used only to count points and find the time step. Also sizes the ground."""
    s = cs.new("draft", impact.NAME)
    if family == "drop":
        p["ground"] = [[-1.0, 1.0], [-1.0, 1.0]]
    for _ in range(2 if family == "drop" else 1):
        s = cs.new("draft", impact.NAME)
        for path, value, _s in spec_values(family, p)[0]:
            s = cs.set_field(s, path, value, "user", quote="-")
        s = cs.set_field(s, "numerics.h", p["numerics"]["h"], "derived", rule="R-NL-01")
        if family == "drop":
            p["ground"] = impact.ground_size(s, p["speed"] * p["numerics"]["t_final"])
    return s


def output_every(p: dict) -> int:
    return max(1, int(p["numerics"]["t_final"] / p["numerics"]["dt"] / TARGET_FRAMES))


# ---------------------------------------------------------------- text

def said_text(said: dict, family: str) -> list[str]:
    out, L = [], {"width": "长", "height": "宽", "thickness": "厚", "ball_diameter": "球直径"}
    sq = "width" in said and "height" in said and said["width"]["value"] == said["height"]["value"]
    for k in KEYS[family]:
        if k not in said or (sq and k == "height"):
            continue
        x = said[k]["value"]
        out.append({"material": lambda: f"材料是{said[k]['quote']}", "striker_material": lambda: f"用{said[k]['quote']}去撞",
                    "speed": lambda: f"速度 {x:g} 米/秒", "drop_height": lambda: f"从 {x:g} 米高落下",
                    "posture": lambda: POSTURE[x][0]}.get(k, lambda: f"{'长和宽都是' if sq and k == 'width' else L[k]} {_mm(x)}")())
    return out


def notes(family: str, p: dict) -> list[str]:
    v, n, out = p["values"], p["numerics"], []
    if any(not math.isclose(a, v[k], rel_tol=1e-9) for a, k in zip(p["dims"], ("width", "height"))):
        out.append(f"板的长宽取 {_mm(p['dims'][0])} × {_mm(p['dims'][1])}：凑成整数个网格")
    if "drop_height" in v:
        out.append(f"撞击速度 {p['speed']:.2f} 米/秒：由高度算出，忽略空气阻力")
    if family == "ball_on_plate":
        out += ["板的四边夹紧，球垂直打在正中间"]
    else:
        out += ["地面当成完全不动的硬地：真实地板会让一让，所以这里偏严重"]
        if p["phone"]:
            out.append("**手机简化成一整块玻璃**：没有边框、电池和缓冲，所以会比真手机更容易碎")
    out.append(f"怎样算断：拉应力到 {p['material']['ft'] / 1e6:g} 兆帕（材料强度）就断。另外自动换一种标定（按断裂能）再算一次，两次结论不同就会告诉你“说不准”")
    out.append(f"计算方法：线弹性材料，不会被压碎；近场作用范围 {_mm(n['horizon'])}；两物体靠近到 {_mm(n['contact_radius'])} 时互相推开，不计摩擦")
    return out
