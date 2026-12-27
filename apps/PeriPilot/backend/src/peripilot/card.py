"""One-sentence entry: a request in everyday words -> a complete case card -> one confirmation -> a frozen CaseSpec.

The clarification rules (clarify.py) ask up to three questions per turn, which a newcomer cannot answer. The card asks
for one decision instead. It splits every physical value into two lists:

- said:        what the user's own words state. Each value carries the quoted words, and `check_said` refuses a quote
               that is not in the request or a number that the quote does not state, whoever extracted it.
- recommended: what the rules propose for the rest, with the reason and other options to choose from.

Nothing recommended enters the CaseSpec before the user confirms the card (`confirm`). On confirmation the values pass
the same provenance gate as `spec set`: said -> source=user, recommended -> source=recommended_confirmed with a ledger
entry. A request outside the supported family is reported as such; it is never mapped to the nearest template.

Families: `edge_crack_tension`, a brittle plate with one edge crack pulled apart (profile P1, here); `ball_on_plate` and
`drop` (profile P3, card_impact.py).
"""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

from . import card_impact as ci, casespec as cs, clarify, config, impact, profile, questions
from .errors import PeriError

FAMILY = "edge_crack_tension"
CARD_KEYS = ("material", "width", "height", "thickness", "crack_length", "pull_speed")

# Recommendation constants of this family
THICKNESS_DEFAULT = 5e-3
WIDTH_DEFAULT = 0.1
CRACK_FRACTION = 0.2                 # of the width
ROUNDED = 1e-3                         # a converted unit may be rounded (100 km/h -> 27.78 m/s); the exact value is kept
LAYERS = {"quick": 3, "fine": 5}     # points through the thickness
MIN_ACROSS = 30                      # points across the shorter in-plane side
MAX_POINTS = 60_000
LOAD_TRANSITS = 12                   # reach the estimated failure load after this many wave transits over the height
GRIP_ROWS = 4                        # loaded rows at each end (>= horizon, R-BC-03)
TARGET_FRAMES = 120
CRACK_SPEED_FRACTION = 0.3           # of the shear wave speed, for the time the crack needs to cross the plate

UNIT = {"mm": 1e-3, "毫米": 1e-3, "cm": 1e-2, "厘米": 1e-2, "公分": 1e-2, "dm": .1, "分米": .1, "m": 1., "米": 1.,
        "um": 1e-6, "μm": 1e-6, "µm": 1e-6, "微米": 1e-6}
_CN = {"零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_NUM = r"(\d+(?:\.\d+)?(?:e[+-]?\d+)?|半|[一二两三四五六七八九]?十[一二三四五六七八九]?|[一二两三四五六七八九])"
_UNIT = r"(mm|cm|dm|um|μm|µm|毫米|厘米|公分|分米|微米|米|m)(?![a-z/])"
LENGTH = re.compile(_NUM + r"\s*" + _UNIT, re.I)
# "20 m/s", "20米每秒", "每秒20米", "时速100公里", "60 km/h", "60 kph"
_LEN = r"(?:mm|cm|km|毫米|厘米|公里|千米|m|米)"
SPEED = re.compile(rf"(?P<per>每\s*秒|每\s*小时|时速|秒速)[^\d，,。；]{{0,6}}?{_NUM}\s*(?P<u1>{_LEN})(?![a-z/每])"
                   rf"|{_NUM.replace('(', '(?P<n2>', 1)}\s*(?P<u2>k(?=ph)|{_LEN})\s*(?:/|每|p)\s*(?P<t2>s|秒|h|小时|时)", re.I)
_W = r"(mm|cm|厘米|毫米|米|m)?"
BOX = re.compile(_NUM + r"\s*" + _W + r"\s*[x×*乘]\s*" + _NUM + r"\s*" + _W + r"(?:\s*[x×*乘]\s*" + _NUM + r")?\s*" + _W, re.I)


def number(s: str) -> float:
    s = s.strip()
    if s == "半":
        return 0.5
    if s[0].isdigit():
        return float(s)
    if "十" in s:
        a, b = s.split("十")
        return (_CN[a] if a else 1) * 10 + (_CN[b] if b else 0)
    return float(_CN[s])


def speed_value(m) -> float:
    """SI value of a SPEED match, including km/h."""
    front = m["per"] is not None
    n, u, t = (m[2], m["u1"], m["per"]) if front else (m["n2"], m["u2"], m["t2"])
    if re.search(r"\dmph|\smph", m[0], re.I):                     # miles, not metres, per hour
        return number(n) * 0.44704
    x = number(n) * {"km": 1e3, "k": 1e3, "公里": 1e3, "千米": 1e3}.get(u.lower(), UNIT.get(u.lower(), 1.0))
    return x / 3600 if re.search(r"h|时", t, re.I) else x


# ---------------------------------------------------------------- what the user said

# Requests that belong to other families. Checked before anything is recommended.
OTHER = [
    ("large_deformation", r"橡胶|硅胶|果冻|压扁|扭|揉|折叠|拉长|rubber|squash|twist"),
    ("bending", r"弯曲|掰弯|压弯|三点弯|四点弯|\bbend"),
    ("heat", r"加热|温度|热冲击|烧|thermal|heat"),
]
FAMILY_NAME = {"large_deformation": "大变形", "bending": "弯曲", "heat": "温度"}
DESCRIBED = ("large_deformation", "bending")       # the description entry (scene.py) can build these
FRACTURE = re.compile(r"裂|断|拉|扯|crack|fractur|tension|pull|notch|break", re.I)


def _materials() -> dict:
    t = json.loads((clarify.KB / "materials.json").read_text())
    return {k: v for k, v in t.items() if not k.startswith("_")}


def zh(name: str) -> str:
    return "玻璃" if name == "soda_lime_glass" else _materials()[name]["aliases"][-1]


def unused(text: str, said: dict) -> list[str]:
    """Lengths and speeds in the request that no card item quotes. They are shown, never dropped silently."""
    low, spans = text.lower(), []
    for d in said.values():
        i = low.find(d["quote"].lower())
        while i >= 0:
            spans.append((i, i + len(d["quote"])))
            i = low.find(d["quote"].lower(), i + 1)
    hits = [m for p in (SPEED, LENGTH) for m in p.finditer(text)]
    return list(dict.fromkeys(m[0].strip() for m in hits if not any(a <= m.start() and m.end() <= b for a, b in spans)
                              and not any(o is not m and o.start() <= m.start() and m.end() < o.end() for o in hits)))


def _find_material(text: str) -> tuple[str, str] | None:
    low, hits = text.lower(), []
    for name, m in _materials().items():
        for a in [name, *m.get("aliases", [])]:
            i = low.find(a.lower())
            if i >= 0:
                hits.append((i, -len(a), name, text[i:i + len(a)]))
    return (min(hits)[2], min(hits)[3]) if hits else None


UNSUPPORTED_MATERIAL = re.compile(r"钢|铁|铝|铜|木|塑料|金属|冰|石头|岩石|steel|alumin|copper|wood|ice\b|rock", re.I)


def _clause(text: str, i: int, j: int) -> tuple[str, str]:
    """Text before and after a match, cut at punctuation."""
    a = re.split(r"[，,。；;、：:\n]", text[:i])[-1]
    return a, re.split(r"[，,。；;、：:\n]", text[j:])[0]


def parse(text: str) -> dict:
    """Rule-based extraction (no language model): {slot: {"value": SI value, "quote": words from the text}}."""
    said: dict = {}

    def put(slot, value, quote):
        said.setdefault(slot, {"value": value, "quote": quote.strip()})

    m = _find_material(text)
    if m:
        put("material", *m)
    used = []
    for s in SPEED.finditer(text):
        put("pull_speed", speed_value(s), s[0])
        used.append(s.span())
    box = BOX.search(text)
    if box and (box[4] or box[6] or box[2]):
        u = UNIT[(box[6] or box[4] or box[2]).lower()]
        put("width", number(box[1]) * u, box[0]), put("height", number(box[3]) * u, box[0])
        if box[5]:
            put("thickness", number(box[5]) * u, box[0])
        used.append(box.span())
    for s in LENGTH.finditer(text):
        if any(a <= s.start() < b for a, b in used):
            continue
        v, (pre, post) = number(s[1]) * UNIT[s[2].lower()], _clause(text, *s.span())
        near = pre[-10:]
        if re.search(r"厚|thick", near + post[:6], re.I):
            put("thickness", v, s[0])
        elif re.search(r"裂|缺口|切口|crack|notch", pre[-12:] + post[:14], re.I):
            put("crack_length", v, s[0])
        elif re.search(r"宽|wide|width", near + post[:2], re.I) or re.search(r"wide", post[:6], re.I):
            put("width", v, s[0])
        elif re.search(r"高|长|tall|high|long", near + post[:2], re.I):
            put("height", v, s[0])
        elif not re.search(r"上下|左右|两端|两头|两边|各|夹|\bgrip|\bclamp|\beach|\bends?\b", near + post[:8], re.I):      # "a 10 cm plate", "10 厘米见方": a square plate
            put("width", v, s[0]), put("height", v, s[0])
    return said


def check_said(text: str, said: dict, keys: tuple = CARD_KEYS) -> dict:
    """Accept extracted values only if the user's words support them. Applies to the language model and to `parse`."""
    out = {}
    for slot, d in said.items():
        if slot not in keys:
            raise PeriError("SPEC_SCHEMA", f"unknown card item {slot!r}; one of {keys}")
        value, quote = (d or {}).get("value"), str((d or {}).get("quote") or "").strip()
        if not quote or quote.lower() not in text.lower():
            raise PeriError("SPEC_PROVENANCE", f"{slot}: the quote is not in the user's request", slot=slot, quote=quote)
        if slot == "material":
            hit, known = _find_material(quote), _find_material(str(value))
            if not known:
                raise PeriError("SPEC_PROVENANCE", f"this entry knows {sorted(_materials())}, not {value!r}; describe the case as a scene", slot=slot)
            value = known[0] if value not in _materials() else value
            if value not in _materials() or not hit or hit[0] != value:
                raise PeriError("SPEC_PROVENANCE", f"material {value!r} is not what {quote!r} says", slot=slot)
        elif (special := ci.check_special(slot, value, quote)) is not None:
            if not special:
                raise PeriError("SPEC_PROVENANCE", f"{slot} = {value!r} is not what {quote!r} says", slot=slot)
        else:
            fast = slot in ("pull_speed", "speed")
            stated = [speed_value(m) if fast else number(m[1]) * UNIT[m[2].lower()] for m in (SPEED if fast else LENGTH).finditer(quote)]
            if slot == "ball_diameter" and re.search(r"半径|radius", quote, re.I):
                stated = [2 * x for x in stated]
            if not fast and re.search(r"\d\s*[x×*乘]\s*\d", quote, re.I):       # the unit is written once
                u = re.findall(_UNIT, quote, re.I)
                stated += [number(n) * UNIT[u[-1].lower()] for n in re.findall(_NUM, quote)] if u else []
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0 \
                    or not any(math.isclose(value, s, rel_tol=ROUNDED) for s in stated):
                raise PeriError("SPEC_PROVENANCE", f"{slot} = {value} is not stated by {quote!r}", slot=slot, stated=stated)
            if not any(math.isclose(value, s, rel_tol=1e-9) for s in stated):
                value = min(stated, key=lambda s: abs(s - value))
        out[slot] = {"value": value, "quote": quote}
    return out


# ---------------------------------------------------------------- recommendations of the family

def _mm(x: float) -> str:
    return f"{round(x * 1e3, 3):g} 毫米"


def _lattice(w: float, hgt: float, t: float, layers: int) -> tuple[float, int]:
    """Largest spacing with `layers` points through the thickness, an even row count (the crack plane lies between two
    rows) and an exact lattice in every direction."""
    for n in range(layers, 60):
        h = t / n
        nx, ny = round(w / h), round(hgt / h)
        if abs(nx * h - w) > 1e-9 * w or abs(ny * h - hgt) > 1e-9 * hgt or ny % 2 or min(nx, ny) < MIN_ACROSS:
            continue
        return h, nx * ny * n
    raise PeriError("USAGE", f"no exact lattice for {_mm(w)} x {_mm(hgt)} x {_mm(t)}; choose rounder dimensions")


def plan(said: dict, quality: str = "quick", keep: dict | None = None) -> dict:
    """Fill the card. Returns values, the recommended list (with reasons and options), and the numerics.
    `keep`: recommended values already shown to the user, which an edit must not move."""
    v, rec, keep = {k: d["value"] for k, d in said.items()}, [], keep or {}

    def need(slot, value, label, why, options=()):
        if slot not in v:
            v[slot] = value
            rec.append({"item": slot, "label": label, "why": why, "options": list(options)})

    names = _materials()
    if "material" not in v:
        x = keep.get("material", "soda_lime_glass")
        need("material", x, zh(x), "你没说材料；玻璃最常用来看裂纹扩展",
             [zh(k) for k in names if k != x])
    mat = {k: names[v["material"]][k]["value"] for k in ("rho", "E", "nu", "G0")}
    x = keep.get("width", v.get("height", WIDTH_DEFAULT))
    need("width", x, f"宽 {_mm(x)}", "取方形，便于观察", ["自己给尺寸"])
    x = keep.get("height", v["width"])
    need("height", x, f"高 {_mm(x)}", "取方形，便于观察", ["自己给尺寸"])
    x = keep.get("thickness", THICKNESS_DEFAULT)
    need("thickness", x, f"厚 {_mm(x)}", "常见板厚，厚度对裂纹走向影响较小", ["3 毫米", "10 毫米"])
    a = keep.get("crack_length", CRACK_FRACTION * v["width"])
    need("crack_length", a, f"左边中间一条 {_mm(a)}的裂纹", "取板宽的五分之一；没有初始裂纹就说不准从哪裂", ["10 毫米", "30 毫米"])
    w, hgt, a = v["width"], v["height"], v["crack_length"]
    if a >= 0.7 * w:
        raise PeriError("USAGE", f"the crack ({_mm(a)}) must be shorter than 70 % of the plate width ({_mm(w)})")
    c = math.sqrt(mat["E"] / mat["rho"])
    cs_ = math.sqrt(mat["E"] / (2 * (1 + mat["nu"])) / mat["rho"])
    strain = math.sqrt(mat["E"] * mat["G0"]) / math.sqrt(math.pi * a) / mat["E"]        # K_Ic = sigma sqrt(pi a), F ~ 1
    t_fail = LOAD_TRANSITS * hgt / c
    speed = keep.get("pull_speed", float(f"{strain * hgt / t_fail:.2g}"))
    need("pull_speed", speed, f"上下各以 {speed / 2:.3g} 米/秒慢慢拉开",
         "慢到应力波来得及传匀，又不至于算太久", ["快 10 倍（更容易分叉）"])
    speed = v["pull_speed"]
    h, n = _lattice(w, hgt, v["thickness"], LAYERS[quality])
    delta = clarify.M_TARGET * h
    if n > MAX_POINTS:
        raise PeriError("USAGE", f"{n} points exceed the limit {MAX_POINTS}: the plate is too thin for its size; "
                        "choose a thicker or smaller plate", n_points=n)
    if not delta < min(a, w - a):
        raise PeriError("USAGE", f"the crack ({_mm(a)}) is too short for this resolution (horizon {_mm(delta)})")
    t_load = strain * hgt / speed
    t_final = float(f"{2.0 * t_load + 2 * hgt / c + (w - a) / (CRACK_SPEED_FRACTION * cs_):.3g}")
    return {"values": v, "recommended": rec, "material": mat,
            "numerics": {"h": h, "horizon": delta, "n_points": n, "t_final": t_final, "quality": quality}}


def _spec_values(p: dict) -> tuple[list, list]:
    """(protected leaves as (path, value, slots it depends on), numerics leaves)."""
    v, num, mat = p["values"], p["numerics"], p["material"]
    w, hgt, h = v["width"], v["height"], num["h"]
    band = GRIP_ROWS * h
    crack = {"x0": 0.0, "y0": hgt / 2, "length": v["crack_length"], "normal": "y"}
    s = cs.new("tmp")
    for k, x in (("type", "box"), ("Lx", w), ("Ly", hgt), ("Lz", v["thickness"])):
        s = cs.set_field(s, f"protected.geometry.{k}", x, "user", quote="-")
    s = cs.set_field(s, "protected.precrack", crack, "user", quote="-")
    s = cs.set_field(s, "numerics.h", h, "derived", rule="R-NL-01")
    tie = clarify.rec_precrack(s, None)            # R-PC-03: move the end off a lattice tie by 0.1 h
    if tie:
        crack = tie[0]["value"]
        p["crack_shift"] = crack["length"] - v["crack_length"]
    prot = [("protected.geometry.type", "box", ()), ("protected.geometry.Lx", w, ("width",)),
            ("protected.geometry.Ly", hgt, ("height",)), ("protected.geometry.Lz", v["thickness"], ("thickness",)),
            ("protected.precrack", crack, ("crack_length", "tie") if tie else ("crack_length",))]
    prot += [(f"protected.material.{k}", mat[k], ("constants",)) for k in ("rho", "E", "nu", "G0")]
    prot += [("protected.model.constitutive", "lps_elastic", ()), ("protected.model.influence", "one", ()),
             ("protected.model.damage", "critical_stretch", ()), ("protected.model.horizon", num["horizon"], ())]
    prot += [("protected.loading[+]", {"name": name, "region": reg, "type": "velocity", "dir": "y", "value": sg * v["pull_speed"] / 2},
              ("pull_speed",))
             for name, reg, sg in (("top", f"y >= {hgt - band:.9g}", 1), ("bottom", f"y <= {band:.9g}", -1))]
    prot += [("protected.qoi", ["reaction_force", "crack_initiation_time", "crack_tip_history", "crack_path", "damage_field"], ()),
             ("protected.acceptance", {"damage_reconstruction": False}, ())]
    return prot, [("numerics.h", h), ("numerics.dt_fixed", None), ("numerics.dt_safety", clarify.DT_SAFETY_DEFAULT),
                  ("numerics.t_final", num["t_final"])]


# ---------------------------------------------------------------- card

def _path(specs: Path, spec_id: str) -> Path:
    return specs / f"{spec_id}.card.json"


def load(specs: Path, spec_id: str) -> dict:
    p = _path(specs, spec_id)
    if not p.exists():
        raise PeriError("SPEC_BAD_PATH", f"no card {spec_id!r}; make one with `card new`")
    return json.loads(p.read_text())


SAID_LABEL = {"material": "材料", "width": "宽", "height": "高", "thickness": "厚", "crack_length": "裂纹长", "pull_speed": "拉开速度"}


def _said_text(said: dict) -> list[str]:
    out, square = [], said.get("width", {}).get("value") == said.get("height", {}).get("value") and "width" in said
    for k in CARD_KEYS:
        if k not in said or (square and k == "height"):
            continue
        x = said[k]["value"]
        if k == "material":
            out.append(f"材料是{said[k]['quote']}")
        elif k == "pull_speed":
            out.append(f"拉开速度 {x:g} 米/秒（上下各一半）")
        else:
            out.append(f"{'板宽和板高都是' if square and k == 'width' else SAID_LABEL[k]} {_mm(x)}")
    return out


def render(card: dict, question: str | None = None) -> str:
    """The card in plain Chinese, as shown to the user."""
    p, n = card["plan"], card["plan"]["numerics"]
    two = card["family"] in ci.FAMILIES
    words = ci.said_text(card["said"], card["family"]) if two else _said_text(card["said"])
    L = ["我准备这样算：", "", f"**要回答的问题：它{question or questions.QUESTIONS[QUESTION]['zh']}？**", "", "**你说的**"] + [f"- {x}" for x in words or ["（没有给出具体数值）"]]
    L += ["", "**我推荐的**（不合适可以改）"]
    for r in p["recommended"]:
        L.append(f"- {r['label']}：{r['why']}" + (f"。也可以选：{'、'.join(r['options'])}" if r["options"] else ""))
    m = p["material"]
    L.append(f"- 材料常数：密度 {m['rho']:g} 千克/立方米，弹性模量 {m['E'] / 1e9:g} GPa，泊松比 {m['nu']:g}，"
             f"断裂能 {m['G0']:g} 焦/平方米（{card['constants_note']}）")
    if p.get("crack_shift"):
        L.append(f"- 裂纹实际取 {_mm(p['values']['crack_length'] + p['crack_shift'])}：避开网格线，免得裂纹尖端判断不清")
    if two:
        L += [f"- {x}" for x in ci.notes(card["family"], p)]
    elif "left" not in card["placement"]:
        L.append("- 裂纹放在左边正中：你没说在哪一侧")
    if not two:
        L.append(f"- 计算方法：线弹性材料，键拉得过长就断；近场作用范围 {_mm(n['horizon'])}（约 3 倍点间距）")
    left = unused(card["request"], card["said"])
    if left and "\n" not in card["request"]:
        L += ["", f"**我没用上的**：{'、'.join(left)}。如果它重要，请告诉我指的是什么。"]
    L += ["", f"计算规模：{n['n_points']} 个点，间距 {_mm(n['h'])}，模拟 {n['t_final'] * 1e6:.0f} 微秒。", "", "可以吗？"]
    return "\n".join(L)


QUESTION = "breaks"           # every card answers this one; other questions go through the description entry
BOUND = "-energy"             # suffix of the companion case of an impact card


def _token(card: dict) -> str:
    body = {k: card[k] for k in ("spec_id", "family", "request", "said", "placement", "plan")}
    return hashlib.sha256(json.dumps(body, sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


CAN = "目前能算的是：带裂纹的脆性板被拉开，球撞脆性平板，以及方块、平板或手机掉在硬地上。"


def unsupported(text: str) -> dict | None:
    for fam, pat in OTHER:
        m = re.search(pat, text, re.I)
        if m and fam in DESCRIBED:
            return {"status": "unsupported", "family": fam, "trigger": m[0], "use": "peri_scene_new",
                    "text": f"这是“{FAMILY_NAME[fam]}”问题（因为提到了“{m[0]}”），快捷卡片不包含它，要用描述的方式来建：把物体的形状、尺寸、材料，以及哪里固定、哪里受力说清楚就行。"}
        if m:
            return {"status": "unsupported", "family": fam, "trigger": m[0],
                    "text": f"你说的像是“{FAMILY_NAME[fam]}”问题（因为提到了“{m[0]}”）。这一类我现在还不会算，所以没有硬套别的模型。" + CAN}
    if not FRACTURE.search(text):
        return {"status": "unclear", "family": None,
                "text": "我没看懂你想算什么。" + CAN + "例如：一块 10 厘米的玻璃板，左边有 2 厘米裂纹，上下拉开会怎样？"}
    m = re.search(r"中心|中央|正中|右|两条|两道|多条|孔|洞|\bcent(?:er|re|ral)|\bright|\bhole|\btwo cracks", text, re.I)
    if m:
        return {"status": "unsupported", "family": "crack_layout", "trigger": m[0],
                "text": f"你提到了“{m[0]}”。目前我只会算左边缘的一条水平裂纹，别的位置、多条裂纹和带孔的板还不会。"
                        "要不要先按左边一条裂纹来算？"}
    return _material_gap(text)


def _material_gap(text: str) -> dict | None:
    """The body that should break is of a material without fracture constants."""
    if s := ci._striker(text):
        text = text.replace(s[1], "", 1)
    m = UNSUPPORTED_MATERIAL.search(text)
    if m and not _find_material(text):
        return {"status": "unsupported", "family": "material", "trigger": m[0],
                "text": f"“{m[0]}”还不在我的材料表里。现在有：{'、'.join(zh(k) for k in _materials())}。"}
    return None


def new(specs: Path, spec_id: str, request: str, said: dict | None = None, quality: str = "quick",
        family: str | None = None) -> dict:
    """Make (or remake) the card for a request. `said` and `family` are the agent's reading of it; without them the rule
    parser is used. The rules keep their veto: shapes, speeds and materials the models cannot represent are refused
    whatever the agent says."""
    if quality not in LAYERS:
        raise PeriError("USAGE", f"quality must be one of {sorted(LAYERS)}")
    if family is not None and family not in (FAMILY, *ci.FAMILIES):
        raise PeriError("USAGE", f"family must be one of {(FAMILY, *ci.FAMILIES)}; anything else is unsupported: tell the user")
    hit = ci.detect(request)
    if family is not None and not (hit and hit.get("veto")):
        hit = {"family": family} if family in ci.FAMILIES else None
    if hit and "refuse" in hit:
        return {"status": "unsupported", "family": "impact", "trigger": hit["trigger"], "text": hit["refuse"]}
    no = (_material_gap(request) if family is not None else unsupported(request)) if not hit or re.search(r"橡胶|硅胶|果冻|rubber", request, re.I) else _material_gap(request)
    if no:
        return no
    fam = (hit or {}).get("family", FAMILY)
    if fam in ci.FAMILIES:
        said = check_said(request, ci.parse(request, fam) if said is None else said, ci.KEYS[fam])
        p = ci.plan(fam, said, request, quality)
    else:
        said = check_said(request, parse(request) if said is None else said)
        p = plan(said, quality)
        _spec_values(p)                                 # fills crack_shift; fails here rather than after confirmation
    table = _materials()[p["values"]["material"]]
    card = {"status": "waiting_for_confirmation", "family": fam, "spec_id": spec_id, "request": request, "said": said,
            "placement": "left" if re.search(r"左|\bleft|\bedge|边缘|边上", request, re.I) else "", "plan": p, "constants_note": table.get("note_zh", "文献或手册常用值，没有针对你的材料做标定")}
    card["token"] = _token(card)
    _path(specs, spec_id).write_text(json.dumps(card, indent=1, ensure_ascii=False) + "\n")
    return {"status": card["status"], "token": card["token"], "text": render(card), "said": said,
            "recommended": p["recommended"], "numerics": p["numerics"]}


def edit(specs: Path, spec_id: str, change: str, said: dict | None = None) -> dict:
    """Change only what the user names ("只把厚度改成 10 毫米"); everything else on the card stays."""
    card = load(specs, spec_id)
    fam = card["family"]
    two = fam in ci.FAMILIES
    keys = ci.KEYS[fam] if two else CARD_KEYS
    got = check_said(change, (ci.parse(change, fam) if two else parse(change)) if said is None else said, keys)
    if not got:
        return {"status": "unclear", "text": "我没看懂要改哪一项。可以说：只把厚度改成 10 毫米。"}
    old = dict(card["plan"]["values"])
    merged = {**card["said"], **got}
    # Recommended values the user has already seen stay as they are; only the pull speed follows a new material.
    for a, b in (("speed", "drop_height"), ("drop_height", "speed")):       # the newer of the two counts
        if two and a in got:
            merged.pop(b, None), old.pop(b, None)
    keep = {k: x for k, x in old.items() if k not in merged and not (k == "pull_speed" and "material" in got)}
    q = card["plan"]["numerics"]["quality"]
    p = ci.plan(fam, merged, card["request"], q, keep) if two else plan(merged, q, keep)
    diff = {k: {"before": old.get(k), "after": p["values"].get(k)} for k in keys if old.get(k) != p["values"].get(k)}
    if not two:
        _spec_values(p)
    card.update(said=merged, plan=p, request=card["request"] + "\n" + change, status="waiting_for_confirmation")
    card["token"] = _token(card)
    _path(specs, spec_id).write_text(json.dumps(card, indent=1, ensure_ascii=False) + "\n")
    return {"status": card["status"], "token": card["token"], "changed": diff, "text": render(card)}


def confirm(specs: Path, spec_id: str, token: str, quote: str, ledger: Path, bound: bool = False) -> dict:
    """The user accepted the card: write every leaf through the provenance gate and return the draft spec."""
    card = load(specs, spec_id)
    if token != card["token"] or token != _token(card):
        raise PeriError("SPEC_CONFIRM_MISMATCH", "the card changed since it was shown; show it again")
    if not (quote or "").strip():
        raise PeriError("SPEC_PROVENANCE", "confirmation needs the user's own words")
    p, said, two = card["plan"], card["said"], card["family"] in ci.FAMILIES
    if bound:                    # the companion run the card announces: only the calibration differs
        p = {**p, "calibration": "energy"}
        spec_id += BOUND
    s = cs.new(spec_id, impact.NAME) if two else cs.new(spec_id)
    prot, num = ci.spec_values(card["family"], p) if two else _spec_values(p)
    book = clarify._load(ledger)

    def put(s, path, value, source, basis, words=None):
        rec_id = None
        if source != "user":
            r = clarify._rec(path, value, source, basis, "card", rule="R-NL-01" if source == "derived" else None)
            r["rec_id"] = rec_id = "rec-" + hashlib.sha256(json.dumps([path, value, len(book)]).encode()).hexdigest()[:8]
            book.append(r)
            ledger.write_text(json.dumps(book, indent=1, default=str) + "\n")
        g = clarify.gate_set(path, value, source, words, rec_id, ledger)
        clarify.check_shape(path, value)
        return cs.set_field(s, path, value, source, g["status"], g["rule"], None, g.get("note_extra"), words)

    for path, value, slots in prot:
        if slots and all(k in said for k in slots):
            s = put(s, path, value, "user", None, "; ".join(dict.fromkeys(said[k]["quote"] for k in slots)))
        elif path in clarify.SINGLE_OPTION:
            s = put(s, path, value, "profile_default", ["R-PROF-01"])
        else:
            s = put(s, path, value, "recommended_confirmed", [f"card:{card['family']}", *(slots or ("rule",))], quote)
    for path, value in num:
        s = put(s, path, value, "profile_default" if path.endswith("dt_safety") else "derived", ["card"])
    s = put(s, "numerics.output_every", ci.output_every(p) if two else _output_every(s), "derived", ["R-OUT-02"])
    for path in ("env.mpi_ranks", "env.peridigm_build"):
        c = clarify.recommend(s, path, None, ledger)["candidates"][0] if not (two and path == "env.mpi_ranks") else None
        if c is None:
            s = put(s, path, min(4, config.MAX_NP), "profile_default", ["wall time only"])
            continue
        book = clarify._load(ledger)
        g = clarify.gate_set(path, c["value"], c["set_source"], None, c["rec_id"], ledger)
        s = cs.set_field(s, path, c["value"], c["set_source"], g["status"], g["rule"], None, g.get("note_extra"))
    card["status"], card["confirmed_with"] = "confirmed", quote
    _path(specs, card["spec_id"]).write_text(json.dumps(card, indent=1, ensure_ascii=False) + "\n")
    return s


def _output_every(s: dict) -> int:
    """About TARGET_FRAMES frames, from Peridigm's bond-based stable step (K, delta, full neighbourhood)."""
    from . import bonds, compiler
    import numpy as np
    P, V = compiler.points_of(s)
    d, m = cs.value(s, "protected.model.horizon"), s["protected"]["material"]
    K, _ = profile.moduli(m["E"]["value"], m["nu"]["value"])
    dt = clarify.DT_SAFETY_DEFAULT * bonds.peridigm_style_dt(P, bonds.pairs_within(P, d), np.full(len(P), V), m["rho"]["value"], K, d)
    return max(1, int(cs.value(s, "numerics.t_final") / dt / TARGET_FRAMES))
