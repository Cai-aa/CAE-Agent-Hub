"""The description entry: a paragraph -> a scene -> a Peridigm deck.

The agent reads the description and writes a *scene*: which bodies, of what material, what is held, moved or thrown, what
touches what. It writes no numerics. `build` turns the scene into points, node sets and YAML: spacing, horizon, critical
stretch, contact constants, time step, output. The deck then takes the same way as a deck from a user (intake.py).

    {"bodies":  [{"name": "bar", "shape": "box", "size": [0.1, 0.02, 0.02], "material": "steel",
                  "center": [0, 0, 0], "tilt": [0, 0], "breaks": false,
                  "crack": {"from": "left", "length": 0.02, "normal": "y", "at": 0.0}}],
     "actions": [{"body": "bar", "where": "left", "do": "hold"},
                 {"body": "bar", "where": "right", "do": "move", "dir": "x", "distance": 0.01},
                 {"body": "ball", "where": "all", "do": "throw", "dir": "z", "speed": -20.0}],
     "glued": [["a", "b"]], "duration": 0.001, "question": {"id": "breaks", "body": "bar"},
     "stated": {"bodies.0.size": "a bar 100 x 20 x 20 mm", ...}}

shape: box [Lx, Ly, Lz] | cylinder [diameter, length] with "axis" | sphere [diameter]. Lengths in metres.
where: all | left right (x) | front back (y) | bottom top (z) | rim (the edge band of the two larger sides) | middle_top,
       middle_bottom (a strip across, for bending) | an expression in x, y, z in metres, in the body's own axes.
do:    hold (all directions, or "dir") | move ("distance" by the end, smoothly) | pull ("speed", constant) | throw (initial
       "speed", whole body) | press ("pressure" on an end, ramped up over the first tenth of the time).

question: what the user wants to know, one of questions.QUESTIONS (cracks, breaks, peak_force, first_damage, perforates,
       final_size) about one body. Left out, one is recommended and shown to the user as chosen for them.

`stated` gives, for every value the user stated, the user's own words. The words must be in the description and must
contain the numbers. Every other value is shown to the user as chosen for them, whoever chose it."""
from __future__ import annotations

import hashlib
import json
import math
import re
from pathlib import Path

import numpy as np

from . import calibration, bonds, clarify, contract, deck as dk, geometry, impact, intake, profile, questions
from .errors import PeriError

SHAPES = {"box": 3, "cylinder": 2, "sphere": 1}
DO = {"hold": (), "move": ("dir", "distance"), "pull": ("dir", "speed"), "throw": ("dir", "speed"), "press": ("dir", "pressure")}
WHERE = {"left": (0, -1), "right": (0, 1), "front": (1, -1), "back": (1, 1), "bottom": (2, -1), "top": (2, 1)}
AX = {"x": 0, "y": 1, "z": 2}
LAYERS = 4                      # rows through the thinnest side
TARGET_POINTS, MAX_POINTS = 25_000, 80_000
BAND = 4                        # rows of a held or loaded band (>= horizon)
DT_SAFETY = 0.7
# Bodies that stretch or flow far (soft, or with a yield stress) need the correspondence form of the material law: at twice
# its length the LPS solid keeps 2 % of its volume. The bond-associated form is the accurate one (rubber bar at 2.3 times
# its length: volume 1.088, exact 1.088), but it stops when points lose too many bonds and cannot share a model with
# other forms. With a breaking body in the scene the nodal form is used, which mixes freely and is noisier.
FINE, NODAL = "Bond Associated Correspondence", "Correspondence"
HOURGLASS = 0.1
SOFT_E = 1e9                    # Pa; softer solids are taken to stretch far
LARGE_DT = 0.7                  # further reduction of the time step for these bodies: they get shorter while they deform
FINE_POINTS = 10_000            # the bond-associated form costs about eight times as much per point
NUMBER_POINTS = 2_500           # the same, when the answer is a number: it is computed on three grids, and the finest has to be affordable
FRAMES = 80


# ---------------------------------------------------------------- materials

def materials() -> dict:
    """One table for every entry: brittle solids (materials.json), other bodies (strikers.json), soft and ductile ones."""
    out = {}
    for k, m in json.loads((clarify.KB / "materials.json").read_text()).items():
        if not k.startswith("_"):
            out[k] = {**{p: m[p]["value"] for p in ("rho", "E", "nu", "G0", "ft") if p in m}, "aliases": [k, *m["aliases"]], "breaks": True,
                      "zh": "玻璃" if k == "soda_lime_glass" else m["aliases"][-1]}
    for f in ("strikers.json", "solids.json"):
        for k, m in json.loads((clarify.KB / f).read_text()).items():
            if not k.startswith("_"):
                out.setdefault(k, {"breaks": False, **m, "aliases": [k, *m["aliases"]]})
    return out


def material(x) -> tuple[dict, str]:
    """(constants, label). `x`: a name or alias of the table, or constants given in full."""
    t = materials()
    if isinstance(x, dict):
        base = dict(t[find(x["like"])]) if x.get("like") else {}
        m = {**base, **{k: v for k, v in x.items() if k != "like"}}
        miss = [k for k in ("rho", "E", "nu") if not isinstance(m.get(k), (int, float))]
        if miss:
            raise PeriError("SPEC_SCHEMA", f"material needs {miss}; name one of the table in 'like' to fill the rest")
        return m, m.get("zh", "自定义材料")
    k = find(x)
    return dict(t[k]), t[k]["zh"]


def find(name: str) -> str:
    n = str(name).strip().lower()
    for k, m in materials().items():
        if n in [a.lower() for a in m["aliases"]]:
            return k
    raise PeriError("SPEC_SCHEMA", f"unknown material {name!r}; known: {sorted(materials())}, or give rho, E, nu", known=sorted(materials()))


def large(m: dict, breaks: bool) -> bool:
    return not breaks and bool(m.get("yield") or m["E"] < SOFT_E)


def form(s: dict) -> str | None:
    """Which correspondence form the large-deformation bodies of the scene use; None if there are none."""
    if not any(large(material(b["material"])[0], b["breaks"]) for b in s["bodies"] if not _held(s, b["name"])):
        return None
    return NODAL if any(b["breaks"] for b in s["bodies"]) else FINE


# ---------------------------------------------------------------- schema

def _bad(msg: str):
    raise PeriError("SPEC_SCHEMA", msg)


def _nums(v, n: int, what: str) -> list[float]:
    v = v if isinstance(v, list) else [v]
    if len(v) != n or not all(isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) for x in v):
        _bad(f"{what} needs {n} number(s), got {v!r}")
    return [float(x) for x in v]


def check(s: dict) -> dict:
    """Validated copy with the optional fields filled by their neutral values."""
    if not isinstance(s, dict) or not s.get("bodies"):
        _bad("a scene needs 'bodies'")
    extra = set(s) - {"bodies", "actions", "glued", "duration", "stated", "note", "question"}
    if extra:
        _bad(f"unknown scene entries {sorted(extra)}")
    out = {"bodies": [], "actions": [], "glued": [], "duration": s.get("duration"), "stated": dict(s.get("stated") or {})}
    names = []
    for i, b in enumerate(s["bodies"]):
        x = set(b) - {"name", "shape", "size", "axis", "center", "tilt", "material", "breaks", "crack"}
        if x:
            _bad(f"body {i}: unknown entries {sorted(x)}")
        if b.get("shape") not in SHAPES:
            _bad(f"body {i}: shape {b.get('shape')!r} is not one of {sorted(SHAPES)}; other shapes cannot be built yet")
        size = _nums(b.get("size"), SHAPES[b["shape"]], f"body {i} size")
        if min(size) <= 0:
            _bad(f"body {i}: sizes must be positive")
        m, _ = material(b.get("material"))
        n = str(b.get("name") or f"body{i + 1}")
        if n in names:
            _bad(f"two bodies are named {n!r}")
        names.append(n)
        c = b.get("crack")
        if c is not None:
            if b["shape"] != "box" or c.get("from") not in ("left", "right") or c.get("normal", "y") not in ("y", "z"):
                _bad("a crack needs a box, 'from' left or right, 'normal' y or z")
            c = {"from": c["from"], "length": _nums(c.get("length"), 1, "crack length")[0], "normal": c.get("normal", "y"), "at": float(c.get("at", 0.0))}
            if not 0 < c["length"] < size[0]:
                _bad("the crack is longer than the body")
        out["bodies"].append({"name": n, "shape": b["shape"], "size": size, "axis": b.get("axis", "z"), "material": b["material"],
                              "center": _nums(b.get("center", [0, 0, 0]), 3, f"{n} center"), "tilt": _nums(b.get("tilt", [0, 0]), 2, f"{n} tilt"),
                              "breaks": bool(b.get("breaks", m.get("breaks", False))), "crack": c})
        if b.get("axis", "z") not in AX:
            _bad("axis must be x, y or z")
    for i, a in enumerate(s.get("actions") or []):
        if a.get("body") not in names or a.get("do") not in DO:
            _bad(f"action {i}: unknown body {a.get('body')!r} or 'do' {a.get('do')!r} (one of {sorted(DO)})")
        for k in DO[a["do"]]:
            if a.get(k) is None:
                _bad(f"action {i} ({a['do']}) needs {k!r}")
            if k != "dir":
                _nums(a[k], 1, f"action {i} {k}")
        if a.get("dir") is not None and a["dir"] not in AX:
            _bad(f"action {i}: dir must be x, y or z")
        if a["do"] == "throw" and a.get("where", "all") != "all":
            _bad("throw acts on a whole body")
        out["actions"].append({"where": "all", **a})
    if not any(a["do"] != "hold" for a in out["actions"]):
        _bad("nothing moves: add an action that moves, pulls, throws or presses")
    for g in s.get("glued") or []:
        if len(g) != 2 or not set(g) <= set(names):
            _bad(f"glued pair {g!r} names unknown bodies")
        out["glued"].append(list(g))
    q = s.get("question")
    if q is not None:
        if q.get("id") not in questions.QUESTIONS or q.get("body") not in names:
            _bad(f"question needs 'id' (one of {sorted(questions.QUESTIONS)}) and 'body' (one of {names})")
        out["question"] = {"id": q["id"], "body": q["body"]}
    if out["duration"] is not None and _nums(out["duration"], 1, "duration")[0] <= 0:
        _bad("duration must be positive")
    return out


# ---------------------------------------------------------------- what the user stated

SCALES = (1, 1e-3, 1e-2, 1e-6, 1e-9, 1e3, 1e6, 1e9, 1 / 3.6)
NUMBER = re.compile(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?")


def _flat(v) -> list:
    if isinstance(v, dict):
        return [y for x in v.values() for y in _flat(x)]
    if isinstance(v, list):
        return [y for x in v for y in _flat(x)]
    return [v]


def _get(s: dict, path: str):
    v = s
    for p in path.split("."):
        try:
            v = v[int(p)] if isinstance(v, list) else v[p]
        except (KeyError, IndexError, ValueError, TypeError):
            _bad(f"stated: no value at {path!r}")
    return v


def _spoken(quote: str) -> list[float]:
    from . import card
    out = [float(x) for x in NUMBER.findall(quote)]
    for m in re.finditer(card._NUM, quote):
        if not m[0][0].isdigit():
            out.append(card.number(m[0]))
    if re.search(r"两倍|二倍|twice|double", quote, re.I):
        out += [2.0]
    if re.search(r"一半|half", quote, re.I):
        out += [0.5]
    return out


def check_stated(text: str, s: dict) -> dict:
    """{path: quote} after the check that the words are the user's and carry the numbers."""
    low, ok = re.sub(r"\s+", " ", text).lower(), {}
    for path, quote in s["stated"].items():
        v, q = _get(s, path), str(quote).strip()
        if not q or re.sub(r"\s+", " ", q).lower() not in low:
            raise PeriError("SPEC_PROVENANCE", f"{path}: {q!r} is not in the description", path=path)
        said = _spoken(q)
        for x in (x for x in _flat(v) if isinstance(x, (int, float)) and not isinstance(x, bool) and x != 0):
            near = lambda a, b: math.isclose(a, b, rel_tol=2e-3)
            direct = any(near(abs(x), n * k) for n in said for k in SCALES)
            half = any(near(abs(x), n * k * f) for n in said for k in SCALES for f in (2, .5))      # radius <-> diameter
            stretch = path.endswith("distance") and any(near(abs(x), L * abs(n - 1)) or near(abs(x), L * n / 100) for n in said for b in s["bodies"] for L in b["size"])
            if not (direct or stretch or (half and re.search(r"半径|radius", q, re.I))):
                raise PeriError("SPEC_PROVENANCE", f"{path} = {x} is not stated by {q!r}", path=path)
        ok[path] = q
    return ok


UNIT = {"mm": 1e-3, "cm": 1e-2, "m": 1.0, "毫米": 1e-3, "厘米": 1e-2, "米": 1.0, "s": 1.0, "ms": 1e-3, "us": 1e-6, "µs": 1e-6, "秒": 1.0, "毫秒": 1e-3,
        "微秒": 1e-6, "m/s": 1.0, "mpa": 1e6, "gpa": 1e9, "兆帕": 1e6}
LENGTHS, TIMES = {"mm", "cm", "m", "毫米", "厘米", "米"}, {"s", "ms", "us", "µs", "秒", "毫秒", "微秒"}


def _used(s: dict) -> dict:
    """The values of the scene by kind. A number of the text that is one of them was used, even if the quote names another place."""
    L = [x for b in s["bodies"] for x in b["size"] + ([b["crack"]["length"]] if b.get("crack") else [])]
    L += [abs(a["distance"]) for a in s["actions"] if a.get("distance")] + [float(x) for a in s["actions"] for x in NUMBER.findall(str(a["where"]))]
    v = [abs(a["speed"]) for a in s["actions"] if a.get("speed")]
    fall = [abs(a["speed"]) ** 2 / (2 * 9.81) for a in s["actions"] if a["do"] == "throw" and a.get("speed")]
    P = [abs(a["pressure"]) for a in s["actions"] if a.get("pressure")] + [x for b in s["bodies"] if isinstance(b["material"], dict) for k, x in b["material"].items() if k in ("E", "ft", "yield")]
    return {"length": L + fall, "time": [s["duration"]] if s.get("duration") else [], "speed": v, "stress": P}


def unused(text: str, quotes: list[str], s: dict | None = None) -> list[str]:
    """Numbers with a unit that no quote covers and that are not a value of the scene `s`."""
    have = _used(s) if s else {}

    def used(m) -> bool:
        x = re.fullmatch(r"([\d.]+)\s*(\D.*)", m[0])
        u = x[2].lower()
        kind = "length" if u in LENGTHS else "time" if u in TIMES else "speed" if u == "m/s" else "stress" if u in ("mpa", "gpa", "兆帕") else ""
        return any(math.isclose(float(x[1]) * UNIT[u], y, rel_tol=.01) for y in have.get(kind, ()))
    low, cover = text.lower(), []
    for q in quotes:
        i = low.find(q.lower())
        while i >= 0:
            cover.append((i, i + len(q)))
            i = low.find(q.lower(), i + 1)
    pat = re.compile(r"\d+(?:\.\d+)?\s*(?:mm|cm|km|m/s|m|ms|us|µs|s|gpa|mpa|kg|kn|n|%|度|°|毫米|厘米|米|微秒|毫秒|秒|兆帕|公里|倍)", re.I)
    return list(dict.fromkeys(m[0] for m in pat.finditer(text) if not any(a <= m.start() and m.end() <= b for a, b in cover) and not used(m)))


# ---------------------------------------------------------------- build

def _count(b: dict, h: float) -> float:
    s = b["size"]
    V = {"box": lambda: math.prod(s), "cylinder": lambda: math.pi / 4 * s[0] ** 2 * s[1], "sphere": lambda: math.pi / 6 * s[0] ** 3}[b["shape"]]()
    return V / h ** 3


def _held(s: dict, name: str) -> bool:
    return any(a["body"] == name and a["do"] == "hold" and a["where"] == "all" and not a.get("dir") for a in s["actions"])


def spacing(s: dict) -> float:
    """Rows through the thinnest side of the deforming bodies, coarser only if the point count demands it."""
    free = [b for b in s["bodies"] if not _held(s, b["name"])] or s["bodies"]
    thin = min(min(b["size"]) for b in free)
    number = questions.QUESTIONS.get((s.get("question") or {}).get("id"), {}).get("kind") == "number"
    n, target = LAYERS, (min(FINE_POINTS, NUMBER_POINTS) if number else FINE_POINTS) if form(s) == FINE else TARGET_POINTS
    while _total(s, thin / (n + 1)) <= target and n < 12:
        n += 1
    h = thin / n
    flat = min((min(b["size"]) for b in free if b["shape"] == "box" and b["breaks"]), default=thin)
    if flat > thin:                                             # a ball sets the grid: the plate keeps its thickness, which its bending depends on
        h = flat / math.ceil(flat / h - 1e-9)
    N = _total(s, h)
    if N > MAX_POINTS:
        raise PeriError("USAGE", f"about {N:.0f} points are needed to resolve the thinnest part ({thin:g} m), over the limit {MAX_POINTS}. "
                        "Model a smaller piece or a thicker part", n_points=int(N))
    return h


def _total(s: dict, h: float) -> float:
    return sum(_count(b, h) for b in s["bodies"])


def lattice(b: dict, h: float) -> tuple[np.ndarray, np.ndarray]:
    """(points in the body's own axes, half sizes). Counts are even, so symmetry planes lie between rows, unless an uncracked
    side is a whole number of rows already: its size is then kept."""
    size = b["size"]
    if b["shape"] == "box":
        fits = lambda x: b.get("crack") is None and abs(x - round(x)) < 1e-6 * x
        n = [max(2, 2 * round(L / h / 2)) if L / h > 7 and not fits(L / h) else max(1, round(L / h)) for L in size]
    else:
        ax = AX[b["axis"]]
        D = size[0]
        n = [2 * math.ceil(D / h / 2)] * 3
        if b["shape"] == "cylinder":
            n[ax] = max(2, round(size[1] / h))
    P = np.stack(np.meshgrid(*[h * (np.arange(k) - (k - 1) / 2) for k in n], indexing="ij"), -1).reshape(-1, 3)
    if b["shape"] == "sphere":
        P = P[(P ** 2).sum(1) <= (size[0] / 2) ** 2]
    elif b["shape"] == "cylinder":
        o = [k for k in range(3) if k != AX[b["axis"]]]
        P = P[(P[:, o] ** 2).sum(1) <= (size[0] / 2) ** 2]
    if not len(P):
        _bad(f"{b['name']} is smaller than one spacing")
    return P, np.abs(P).max(0) + h / 2


def _off_ties(f: float, m: float) -> float:
    """Smallest extension (in spacings) that keeps the end of a crack, `f` spacings from the face, away from every place
    where a bond can cross the crack plane midway between two rows."""
    k = np.arange(-int(m), int(m) + 1)
    x = np.unique(np.concatenate([.5 + k * (a + .5) / n for n in range(1, int(m) + 1) for a in range(n)]) % 1)
    gap = lambda e: float(np.abs((f + e - x + .5) % 1 - .5).min())
    return next((float(e) for e in np.arange(0, .3, .01) if gap(e) > 2 * profile.PC_END_TIE_TOL), 0.0)


def where(expr: str, P: np.ndarray, half: np.ndarray, h: float) -> np.ndarray:
    if expr == "all":
        return np.ones(len(P), bool)
    if expr in WHERE:
        a, sg = WHERE[expr]
        return sg * P[:, a] > half[a] - BAND * h
    if expr == "rim":
        a = np.argsort(half)[1:]
        return (np.abs(P[:, a]) > half[a] - BAND * h).any(1)
    if expr in ("middle_top", "middle_bottom"):
        sg = 1 if expr == "middle_top" else -1
        return (np.abs(P[:, 0]) < BAND / 2 * h) & (sg * P[:, 2] > half[2] - 1.01 * h)
    return geometry.eval_region(expr, P)


def build(s: dict, out: Path, grid: dict | None = None) -> dict:
    """Write the deck of a checked scene into `out`. Returns what was chosen, for the card. `grid` {"h", "horizon", "band",
    "duration"} rebuilds the same scene with other points: horizon, held bands and duration stay as they were."""
    out.mkdir(parents=True, exist_ok=True)
    h = grid["h"] if grid else spacing(s)
    d = grid["horizon"] if grid else float(clarify.M_TARGET * h)
    band = grid["band"] if grid else h                          # the spacing that sets the width of held bands
    r = h                                                       # contact radius
    parts, mats, chosen = [], [], {"spacing": h, "horizon": d, "bodies": {}, "notes": [], "other_calibration": {}}
    for b in s["bodies"]:
        P, half = lattice(b, h)
        m, zh = material(b["material"])
        parts.append({"b": b, "P": P, "half": half, "X": P @ impact.rotation(b["tilt"]).T + b["center"]})
        mats.append(m)
        ideal = _count(b, h) * h ** 3
        m["rho_used"] = m["rho"] * ideal / (len(P) * h ** 3)      # exact mass on the lattice
        chosen["bodies"][b["name"]] = {"zh": zh, "points": len(P), **{k: m[k] for k in ("rho", "E", "nu") if k in m}}
        real = 2 * half if b["shape"] == "box" else None
        if real is not None and any(abs(x - y) > 1e-9 * y for x, y in zip(real, b["size"])):
            chosen["notes"].append(f"{b['name']} 的尺寸取 {' × '.join(f'{x * 1e3:.4g}' for x in real)} 毫米：凑成整数个网格")
    names = [b["name"] for b in s["bodies"]]
    glued = {frozenset(g) for g in s["glued"]}
    thrown = {a["body"]: a for a in s["actions"] if a["do"] == "throw"}
    filters, pairs = {}, []
    from scipy.spatial import cKDTree
    aud = intake.Audit.__new__(intake.Audit)
    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            if frozenset((names[i], names[j])) in glued:
                continue
            pairs.append((i, j))
            gap = lambda: float(cKDTree(parts[i]["X"]).query(parts[j]["X"])[0].min())
            g = gap()
            mover = j if names[j] in thrown else i if names[i] in thrown else None
            if mover is not None and (g < 1.02 * r or g > 1.5 * h):          # place the moving body just before contact
                a = thrown[names[mover]]
                ax, sg = AX[a["dir"]], math.copysign(1, a["speed"])
                A, B = parts[mover]["X"], parts[i + j - mover]["X"]
                parts[mover]["X"] = A = A + np.eye(3)[ax] * ((B[:, ax].min() - A[:, ax].max()) if sg > 0 else (B[:, ax].max() - A[:, ax].min())) - np.eye(3)[ax] * sg * 1.02 * r
                chosen["notes"].append(f"{names[mover]} 从刚要碰到的位置开始算，省去飞行时间")
                g = gap()
            if g < 1.02 * r * (1 - 1e-9):
                raise PeriError("COMPILE_FAILED", f"{names[i]} and {names[j]} overlap or touch ({g:.3g} m apart, {1.02 * r:.3g} needed). Move their centres, or list them in 'glued'")
            if g < d:
                f = aud._separate(parts[i]["X"], parts[j]["X"])
                if f is None:
                    raise PeriError("COMPILE_FAILED", f"no axis-aligned plane separates {names[i]} and {names[j]}; this arrangement cannot be built yet")
                filters[f"Separation {names[i]} {names[j]}"] = f["value"]
    # deck
    X, blk = np.vstack([p["X"] for p in parts]), np.concatenate([np.full(len(p["X"]), k + 1) for k, p in enumerate(parts)])
    start = np.cumsum([0] + [len(p["X"]) for p in parts])
    V = h ** 3
    (out / "points.txt").write_text("".join(f"{x!r} {y!r} {z!r} {b} {V!r}\n" for (x, y, z), b in zip(X.tolist(), blk.tolist())))
    how_large = form(s)
    D: dict = {"Discretization": {"Type": "Text File", "Input Mesh File": "points.txt"}, "Materials": {}, "Damage Models": {}, "Blocks": {}}
    for k, (p, m) in enumerate(zip(parts, mats)):
        b, K, G = p["b"], *profile.moduli(m["E"], m["nu"])
        e = {"Material Model": "Elastic", "Density": m["rho_used"], "Bulk Modulus": K, "Shear Modulus": G}
        big = how_large is not None and large(m, b["breaks"])
        if m.get("yield"):
            e.update({"Material Model": "Elastic Plastic", "Yield Stress": float(m["yield"])})
            chosen["bodies"][b["name"]]["yield"] = m["yield"]
        if how_large == FINE or big:                               # the fine form must be shared by every body
            e["Material Model"] += f" {how_large}"
            if how_large == NODAL:
                e["Hourglass Coefficient"] = HOURGLASS
        if big:
            chosen["bodies"][b["name"]]["large"] = how_large
        D["Materials"][f"M {b['name']}"] = e
        bd = {"Block Names": f"block_{k + 1}", "Material": f"M {b['name']}", "Horizon": d}
        if b["breaks"]:
            if b["crack"] and m.get("G0"):
                s0, how = profile.s0_from_G0(m["G0"], m["E"], m["nu"], d), f"断裂能 {m['G0']:g} 焦/平方米"
            elif m.get("ft"):
                s0, how = profile.s0_from_strength(m["ft"], m["E"]), f"强度 {m['ft'] / 1e6:g} 兆帕"
            else:
                raise PeriError("SPEC_SCHEMA", f"{b['name']} may break, but its material has no strength (ft) or fracture energy (G0)")
            if not b["crack"] and m.get("G0") and m.get("ft"):          # both can be defended for a body without a crack
                chosen["other_calibration"][f"D {b['name']}"] = other = profile.s0_from_G0(m["G0"], m["E"], m["nu"], d)
                chosen["bodies"][b["name"]]["load_factor"] = calibration.factor(s0, other)
            D["Damage Models"][f"D {b['name']}"] = {"Damage Model": "Critical Stretch", **profile.critical_stretch_params(s0)}
            bd["Damage Model"] = f"D {b['name']}"
            chosen["bodies"][b["name"]]["breaks_at"] = how
        D["Blocks"][f"B {b['name']}"] = bd
        if b["crack"]:
            c = b["crack"]
            if any(b["tilt"]):
                raise PeriError("COMPILE_FAILED", "a cracked body cannot be tilted yet")
            L = c["length"]
            f = L / h - .5 + .5
            if abs(f - round(f)) < .1:                          # off the lattice tie (R-PC-03)
                L += .1 * h
            L += _off_ties(L / h, d / h) * h
            chosen["crack_length"] = L
            x0, x1 = (-p["half"][0] - h, -p["half"][0] + L) if c["from"] == "left" else (p["half"][0] - L, p["half"][0] + h)
            n, o = AX[c["normal"]], 3 - AX[c["normal"]]        # crack plane normal y or z; o is the other of the two
            at = round(c["at"] / h) * h if round(2 * p["half"][n] / h) % 2 == 0 else (round(c["at"] / h - .5) + .5) * h
            lo = np.array([x0, 0.0, 0.0]) + b["center"]
            lo[n] = b["center"][n] + at
            side = np.cross([1, 0, 0], np.eye(3)[n])           # +z for normal y, -y for normal z
            lo[o] = b["center"][o] - np.sign(side[o]) * (p["half"][o] + h)
            filters[f"Crack {b['name']}"] = {"Type": "Rectangular_Plane", **{f"Normal_{q}": float(np.eye(3)[n][w]) for w, q in enumerate("XYZ")},
                                              **{f"Lower_Left_Corner_{q}": float(lo[w]) for w, q in enumerate("XYZ")},
                                              "Bottom_Unit_Vector_X": 1.0, "Bottom_Unit_Vector_Y": 0.0, "Bottom_Unit_Vector_Z": 0.0,
                                              "Bottom_Length": float(x1 - x0), "Side_Length": float(2 * p["half"][o] + 2 * h)}
    if not D["Damage Models"]:
        del D["Damage Models"]
    if filters:
        D["Discretization"]["Bond Filters"] = filters
    # time step
    w2 = 0.0
    Kb = [profile.moduli(m["E"], m["nu"]) for m in mats]
    touching = [(i, j) for i, j in pairs]
    ks = max((impact.spring(Kb[i][0], Kb[j][0]) for i, j in touching), default=0.0)
    if grid:
        ks = impact.finer_spring(ks, d / clarify.M_TARGET, h)
    for k, (p, m) in enumerate(zip(parts, mats)):
        if _held(s, p["b"]["name"]):
            continue
        P = bonds.pairs_within(p["X"], d)
        w = (2 / bonds.critical_dt(p["X"], P, np.full(len(p["X"]), V), m["rho_used"], *Kb[k])["dt_crit"]) ** 2
        w = w / LARGE_DT ** 2 if how_large and large(m, p["b"]["breaks"]) else w
        w2 = max(w2, w + (impact.contact_omega2(ks, d, V, m["rho_used"]) if any(k in q for q in touching) else 0))
    dt = float(f"{DT_SAFETY * 2 / math.sqrt(w2):.3g}")
    # duration
    c = [math.sqrt(m["E"] / m["rho"]) for m in mats]
    travel = max(max(p["b"]["size"]) / ck for p, ck in zip(parts, c) if not _held(s, p["b"]["name"]))
    T = s["duration"]
    if grid:                                                    # also if the scene names a duration: the parent may have been lengthened
        T = grid["duration"]
    if T is None:
        v = max((abs(a["speed"]) for a in s["actions"] if a["do"] == "throw"), default=0.0)
        if v:
            small = min(max(p["b"]["size"]) for p in parts if p["b"]["name"] in thrown)
            T, why = max(8 * travel, min(1.5 * small / v, 40 * travel)), "够撞击和应力波来回几趟"
        else:
            T, why = 25 * travel, "慢到应力波能传匀"
        T = float(f"{T:.2g}")
        chosen["duration"] = {"value": T, "why": why}
    # conditions
    bc: dict = {}
    for q, a in enumerate(s["actions"]):
        k = names.index(a["body"])
        ids = np.nonzero(where(a["where"], parts[k]["P"], parts[k]["half"], band))[0] + 1 + start[k]
        if not len(ids):
            _bad(f"action {q}: {a['where']!r} selects no point of {a['body']}")
        ns = f"A{q + 1} Node Set"
        np.savetxt(out / f"set{q + 1}.txt", ids, fmt="%d")
        bc[ns] = f"set{q + 1}.txt"
        put = lambda t, dr, v, tag: bc.__setitem__(f"A{q + 1} {a['do']} {tag}", {"Type": t, "Node Set": ns, "Coordinate": dr, "Value": v})
        if a["do"] == "hold":
            for dr in ([a["dir"]] if a.get("dir") else "xyz"):
                put("Prescribed Displacement", dr, "0.0", dr)
        elif a["do"] == "move":
            put("Prescribed Displacement", a["dir"], f"{float(a['distance'])!r}*(t/{T!r})*(t/{T!r})*(3.0-2.0*(t/{T!r}))", a["dir"])
            if a.get("grip"):
                for dr in set("xyz") - {a["dir"]}:
                    put("Prescribed Displacement", dr, "0.0", dr)
        elif a["do"] == "pull":
            put("Prescribed Displacement", a["dir"], f"{float(a['speed'])!r}*t", a["dir"])
        elif a["do"] == "throw":
            put("Initial Velocity", a["dir"], repr(float(a["speed"])), a["dir"])
        else:
            depth = len(np.unique(np.round(parts[k]["P"][ids - 1 - start[k]][:, AX[a["dir"]]] / h, 3))) * h
            put("Body Force", a["dir"], f"{float(a['pressure']) / depth!r}*(t*(t<{T / 10!r})/{T / 10!r}+1-(t<{T / 10!r}))", a["dir"])
    D["Boundary Conditions"] = bc
    if touching:
        v = max((abs(a.get("speed") or 0) for a in s["actions"]), default=0.0)
        fast = max(2 * v, impact.DEBRIS_SPEED if any(p["b"]["breaks"] for p in parts) else 0, 1.0)
        D["Contact"] = {"Search Radius": 3 * r, "Search Frequency": int(min(100, max(1, 2 * r / 4 / (fast * dt)))),
                        "Models": {"Contact": {"Contact Model": "Short Range Force", "Contact Radius": r, "Spring Constant": ks}},
                        "Interactions": {f"{names[i]} with {names[j]}": {"First Block": f"block_{i + 1}", "Second Block": f"block_{j + 1}", "Contact Model": "Contact"} for i, j in touching}}
    D["Solver"] = {"Initial Time": 0.0, "Final Time": T, "Verlet": {"Fixed dt": dt}}
    D["Output"] = {"Output File Type": "ExodusII", "Output Filename": "out", "Output Frequency": max(1, int(T / dt / FRAMES)),
                   "Output Variables": {k: True for k in ("Displacement", "Velocity", "Damage", "Number_Of_Neighbors")}}
    if "Damage Models" not in D:
        D["Output"]["Output Variables"].pop("Damage")
    if (s.get("question") or {}).get("id") == "peak_force":
        D["Output"]["Output Variables"]["Force_Density"] = True
    dk.save(D, out / "input.yaml")
    chosen.update(points=len(X), steps=int(T / dt), final_time=T)
    return chosen


# ---------------------------------------------------------------- card

DOZH = {"hold": "固定不动", "move": "慢慢移动", "pull": "匀速拉动", "throw": "整体以初速度运动", "press": "加压力"}
WHEREZH = {"all": "整体", "left": "左端", "right": "右端", "front": "前端", "back": "后端", "bottom": "底部", "top": "顶部", "rim": "四周边缘",
           "middle_top": "顶面中间", "middle_bottom": "底面中间"}


def _mm(x: float) -> str:
    return f"{x * 1e3:.4g}"


def describe(s: dict, ok: dict) -> tuple[list[str], list[str]]:
    """(lines the user stated, lines chosen for the user). A line is stated only if every number and choice in it is."""
    yes, no = [], []

    def line(text: str, *paths: str):
        if all(any(p == q or p.startswith(q + ".") for q in ok) for p in paths):
            return yes.append(text)
        words = list(dict.fromkeys(w for q, w in ok.items() if any(q == p or q.startswith(p.rsplit(".", 1)[0] + ".") for p in paths)))
        no.append(text + (f"（你说的是“{'”“'.join(words)}”，其余是我定的）" if words and paths[0].startswith("actions.") else ""))

    for i, b in enumerate(s["bodies"]):
        n = b["name"]
        L = [_mm(x) for x in b["size"]]
        line(f"{n}：{ {'box': '方块 ' + ' × '.join(L), 'cylinder': f'圆柱，直径 {L[0]}、长 ' + L[-1], 'sphere': '球，直径 ' + L[0]}[b['shape']]} 毫米", f"bodies.{i}.size")
        own = b["material"] if isinstance(b["material"], dict) else {}
        line(f"{n} 的材料：{material(b['material'])[1]}", *([f"bodies.{i}.material.{k}" for k in own if k != "like"] or [f"bodies.{i}.material"]))
        if b["crack"]:
            line(f"{n} 有一条从{WHEREZH[b['crack']['from']]}开始、长 {_mm(b['crack']['length'])} 毫米的裂纹", f"bodies.{i}.crack")
        if any(b["tilt"]):
            line(f"{n} 倾斜 {b['tilt'][0]:g}° 和 {b['tilt'][1]:g}°", f"bodies.{i}.tilt")
        if not b["breaks"]:
            no.append(f"{n} 不会断裂（只变形）")
    for i, a in enumerate(s["actions"]):
        v = {"move": lambda: f"沿 {a['dir']} 方向移动 {_mm(a['distance'])} 毫米", "pull": lambda: f"沿 {a['dir']} 方向以 {a['speed']:g} 米/秒拉",
             "throw": lambda: f"沿 {a['dir']} 方向以 {a['speed']:g} 米/秒运动", "press": lambda: f"沿 {a['dir']} 方向加 {a['pressure'] / 1e6:g} 兆帕",
             "hold": lambda: "固定不动" + (f"（只限 {a['dir']} 方向）" if a.get("dir") else "")}[a["do"]]()
        key = {"move": "distance", "pull": "speed", "throw": "speed", "press": "pressure"}.get(a["do"])
        w = a["where"]
        line(f"{a['body']} 的{WHEREZH.get(w, f'指定位置（{w}，单位米）')}：{v}", f"actions.{i}.{key}" if key else f"actions.{i}.do",
             *(() if w in WHEREZH else (f"actions.{i}.where",)))
    if s["duration"] is not None:
        line(f"计算时长 {s['duration']:.3g} 秒", "duration")
    return yes, no


CONSTANT = {"rho": "密度", "E": "弹性模量", "nu": "泊松比", "yield": "屈服应力", "G0": "断裂能", "ft": "强度"}


def _source(card: dict, name: str) -> str:
    """Who gave the constants of a body: the user, by their own words, the scene, or the table."""
    i = next(k for k, b in enumerate(card["scene"]["bodies"]) if b["name"] == name)
    m, shown = card["scene"]["bodies"][i]["material"], card["chosen"]["bodies"][name]
    given = [k for k in CONSTANT if isinstance(m, dict) and k in m]
    whole = f"bodies.{i}.material" in card["stated"]
    said = [k for k in given if whole or f"bodies.{i}.material.{k}" in card["stated"]]
    rest = [k for k in given if k not in said]
    left = [k for k in ("rho", "E", "nu", "yield") if k in shown and k not in given]
    out = ([f"你给的：{'、'.join(CONSTANT[k] for k in said)}"] if said else []) + ([f"我定的：{'、'.join(CONSTANT[k] for k in rest)}"] if rest else [])
    if left or not given:
        out.append(("其余是" if out else "") + "手册常用值，未标定")
    return "；".join(out)


def render(card: dict) -> str:
    c, (yes, no) = card["chosen"], card["lines"]
    q = card["question"]
    ask = f"**要回答的问题：{q['body']} {questions.QUESTIONS[q['id']]['zh']}？**" + ("" if q["source"] == "user" else "（按你的描述推荐的，想知道别的请告诉我）")
    L = ["我准备这样算：", "", ask, "", "**你说的**"] + [f"- {x}" for x in yes or ["（没有给出具体数值）"]]
    L += ["", "**我替你定的**（不合适请告诉我）"] + [f"- {x}" for x in no]
    for n, b in c["bodies"].items():
        L.append(f"- {n} 的材料常数：密度 {b['rho']:g}，弹性模量 {b['E'] / 1e9:.4g} GPa，泊松比 {b['nu']:g}"
                 + (f"，屈服应力 {b['yield'] / 1e6:g} 兆帕" if "yield" in b else "") + (f"；断裂按{b['breaks_at']}" if "breaks_at" in b else "") + f"（{_source(card, n)}）")
        if "load_factor" in b:
            L.append(f"- {n} 的{calibration.before(b['load_factor'])}")
    big = {n: b for n, b in c["bodies"].items() if b.get("large")}
    if big:
        L.append(f"- {'、'.join(big)} 按大变形计算（{'精细算法，较慢' if FINE in [b['large'] for b in big.values()] else '普通算法：场景里有会断裂的物体，不能用精细算法'}）")
        if any("yield" not in b for b in big.values()):
            L.append("- 软材料用一条简单的应力应变关系：形状变化可信；拉到两倍长时，拉力比常用的橡胶公式低约四成")
    if "duration" in c:
        L.append(f"- 计算时长 {c['duration']['value']:.3g} 秒：{c['duration']['why']}")
    L += [f"- {x}" for x in c["notes"]]
    if card["unused"]:
        L += ["", f"**我没用上的**：{'、'.join(card['unused'])}。如果它重要，请告诉我指的是什么。"]
    L += ["", f"计算规模：{c['points']} 个点，间距 {_mm(c['spacing'])} 毫米，作用范围 {_mm(c['horizon'])} 毫米，约 {c['steps']} 步。", "", "可以吗？"]
    return "\n".join(L)


def _contract(s: dict, ok: dict, chosen: dict, deck: Path, text: str) -> dict:
    """The contract of the built deck. Every scene value is listed with the user's words or as chosen."""
    r = contract.read(deck)
    if s.get("question"):
        i = r["names"].index(s["question"]["body"])
        q = {"id": s["question"]["id"], "body": i, "source": "user" if "question.id" in ok else "recommended", **({"quote": ok["question.id"]} if "question.id" in ok else {})}
    else:
        q = questions.recommend(r, text)
    src = []
    for g in ("bodies", "actions"):
        for i, x in enumerate(s[g]):
            for k, v in x.items():
                p = f"{g}.{i}.{k}"
                hit = next((o for o in ok if p == o or o.startswith(p + ".")), None)
                if v is not None and k != "name":
                    src.append({"what": p, "value": v, "source": "user", "quote": ok[hit]} if hit else {"what": p, "value": v, "source": "recommended"})
    c = contract.make(deck, "scene", q, src, text)
    timed = [(i, a) for i, a in enumerate(s["actions"]) if a["do"] in ("move", "pull")]
    if timed:                                                   # who set the loading speed: only a chosen one may be varied
        said = "duration" in ok or any(f"actions.{i}.speed" in ok for i, a in timed)
        c["rate"] = "stated" if said else "chosen"
    if chosen["other_calibration"]:
        c["other_calibration"] = chosen["other_calibration"]
    return c


def rebuild(s: dict, parent: dict):
    """For probe.derive: the same scene on another grid."""
    n, d = parent["numerics"], max(b["horizon"] for b in parent["physics"]["bodies"])
    band = parent.get("band", n["h"])
    return lambda out, h: build(s, out, {"h": h, "horizon": d, "band": band, "duration": n["t_final"]})


def new(decks: Path, name: str, text: str, scene: dict) -> dict:
    """Build the deck of a described scene and return the card. Running it needs `confirm`."""
    import shutil
    s = check(scene)
    ok = check_stated(text, s)
    tmp, out = decks / f".{name}.new", decks / name
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        chosen = build(s, tmp)
        rep = intake.audit(tmp / "input.yaml")
        if not rep["ok"]:
            raise PeriError("CHECK_FAILED:deck", "the built deck has errors", findings=[f for f in rep["findings"] if f["level"] == "error"])
        c = _contract(s, ok, chosen, tmp / "input.yaml", text)
        contract.save(c, tmp)
        need = questions.outputs(c["question"], c)
        have = dk.load(tmp / "input.yaml")["Output"]["Output Variables"]
        if any(v not in have for v in need):                    # the recommended question may need one more output
            d = dk.load(tmp / "input.yaml")
            d["Output"]["Output Variables"].update({v: True for v in need})
            dk.save(d, tmp / "input.yaml")
            contract.save(_contract(s | {"question": {"id": c["question"]["id"], "body": c["names"][c["question"]["body"]]}}, ok, chosen, tmp / "input.yaml", text), tmp)
        card = {"status": "waiting_for_confirmation", "text": text, "question": c["question"] | {"body": c["names"][c["question"]["body"]]}, "scene": s, "stated": ok, "chosen": chosen,
                "lines": describe(s, ok), "unused": unused(text, list(ok.values()), s)}
        card["token"] = token(text, s, contract.load(tmp))
        (tmp / "scene.json").write_text(json.dumps(card, indent=1, ensure_ascii=False) + "\n")
        old = out / "scene.json"
        if out.exists() and (not old.exists() or json.loads(old.read_text())["status"] == "confirmed"):
            raise PeriError("USAGE", f"{name} is already confirmed or is a deck of another kind; use another name")
        shutil.rmtree(out, ignore_errors=True)
        tmp.rename(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    warn = [f["text"] for f in rep["findings"] if f["level"] == "warning"]
    return {"status": card["status"], "token": card["token"], "text": render(card) + ("\n\n要留意：" + "；".join(warn) if warn else ""), "chosen": chosen}


def token(text: str, s: dict, c: dict) -> str:
    return hashlib.sha256(json.dumps([text, s, c["hash"]], sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:12]


def confirm(decks: Path, name: str, given: str, quote: str) -> dict:
    p = decks / name / "scene.json"
    if not p.exists():
        raise PeriError("SPEC_BAD_PATH", f"no described scene {name!r}")
    c = json.loads(p.read_text())
    if given != c["token"] or given != token(c["text"], c["scene"], contract.load(p.parent)):
        raise PeriError("SPEC_CONFIRM_MISMATCH", "the scene changed since it was shown; show it again")
    if not (quote or "").strip():
        raise PeriError("SPEC_PROVENANCE", "confirmation needs the user's own words")
    k = contract.load(p.parent)
    contract.save(contract.freeze(k, quote), p.parent)
    contract.verify_frozen(p.parent, p.parent / "input.yaml")   # nothing changed between showing and accepting
    c.update(status="confirmed", confirmed_with=quote)
    p.write_text(json.dumps(c, indent=1, ensure_ascii=False) + "\n")
    return {"deck": name, "confirmed": True, "next": "deck run"}
