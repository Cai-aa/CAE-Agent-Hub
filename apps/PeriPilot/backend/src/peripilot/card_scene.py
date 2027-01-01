"""A confirmed card as a scene: the one-sentence entry on the main line (scene -> deck -> contract -> run -> trust).

The card keeps what it is good at, reading a sentence and recommending what is missing. Everything after the confirmation
is shared with descriptions. `grid` reproduces the card's own points, so that both routes can be compared case by case."""
from __future__ import annotations

import numpy as np

from . import casespec as cs, impact, scene
from .errors import PeriError

GROUND_MARGIN, GROUND_REACH = 4, 6      # rows around and below the points that can reach the ground (as impact.ground_size)


def from_card(c: dict) -> tuple[dict, list[dict], str | None]:
    """(scene, sources, who set the loading speed) of a card, on the grid rule every entry shares.

    Sizes are those on the card, not rounded to the card's own grid."""
    p, said = c["plan"], c["said"]
    v = p["values"]
    size = [v["width"], v["height"], v["thickness"]]
    const = lambda m: {k: m[k] for k in ("rho", "E", "nu", "G0", "ft") if m.get(k) is not None}
    body = {"name": "main", "shape": "box", "size": size, "material": const(p["material"]), "breaks": True}
    q = {"duration": p["numerics"]["t_final"]}
    slots = {"bodies.0.size.0": "width", "bodies.0.size.1": "height", "bodies.0.size.2": "thickness", "bodies.0.material": "material"}
    rate = None
    if c["family"] == "edge_crack_tension":
        half = v["pull_speed"] / 2
        s = {"bodies": [body | {"crack": {"from": "left", "length": v["crack_length"], "normal": "y", "at": 0.0}}],
             "actions": [{"body": "main", "where": w, "do": "pull", "dir": "y", "speed": x} for w, x in (("back", half), ("front", -half))]}
        slots |= {"bodies.0.crack.length": "crack_length", "actions.0.speed": "pull_speed", "actions.1.speed": "pull_speed"}
        rate = "stated" if "pull_speed" in said else "chosen"
    elif c["family"] == "ball_on_plate":
        D = v["ball_diameter"]
        s = {"bodies": [body, {"name": "ball", "shape": "sphere", "size": [D], "material": const(p["other"]) | {"breaks": False}, "center": [0, 0, size[2] + D]}],
             "actions": [{"body": "main", "where": "rim", "do": "hold"}, {"body": "ball", "do": "throw", "dir": "z", "speed": -p["speed"]}]}
        slots |= {"bodies.1.size.0": "ball_diameter", "bodies.1.material": "striker_material", "actions.1.speed": "speed" if "speed" in v else "drop_height"}
    else:
        s = _drop(body | {"tilt": _tilt(size, v["posture"])}, const(p["other"]) | {"breaks": False}, p["speed"], p["numerics"]["t_final"])
        slots |= {"bodies.0.tilt": "posture", "actions.0.speed": "speed" if "speed" in v else "drop_height"}
    src = [{"what": k, "value": v.get(x), "source": "user", "quote": said[x]["quote"]} if x in said else {"what": k, "value": v.get(x), "source": "recommended"} for k, x in slots.items()]
    return s | q, src, rate


def _tilt(size, posture):
    from .card_impact import tilt
    return tilt(size, posture)


def _drop(body: dict, ground: dict, speed: float, duration: float) -> dict:
    """The body above a slab that is just large enough. The slab depends on the spacing and the spacing, through the number of
    points, on the slab: a few rounds settle both."""
    size = body["size"]
    make = lambda w, t: {"bodies": [body | {"center": [0, 0, sum(size)]}, {"name": "ground", "shape": "box", "size": [*w, t], "material": ground, "center": [0, 0, 0]}],
                         "actions": [{"body": "main", "do": "throw", "dir": "z", "speed": -speed}, {"body": "ground", "do": "hold"}]}
    s = make([size[0], size[1]], size[2])
    for _ in range(4):
        h = scene.spacing(scene.check(s))
        P = scene.lattice(body | {"crack": None}, h)[0] @ impact.rotation(body.get("tilt", [0, 0])).T
        low = P[P[:, 2] <= P[:, 2].min() + speed * duration + GROUND_REACH * h]
        lo, hi = low[:, :2].min(0) - GROUND_MARGIN * h, low[:, :2].max(0) + GROUND_MARGIN * h
        n = np.maximum(1, np.round((hi - lo) / h))
        t = make([float(x) for x in n * h], impact.GROUND_LAYERS * h)
        t["bodies"][1]["center"] = [float(x) for x in (lo + hi) / 2] + [0.0]
        if scene.spacing(scene.check(t)) == h:
            return t
        s = t
    return t


def from_spec(s: dict) -> tuple[dict, dict]:
    """(scene, grid) of a frozen card spec: edge-cracked plate, ball on plate, or drop."""
    P = s["protected"]
    g = lambda group, k: P[group][k]["value"]
    h = cs.value(s, "numerics.h")
    grid = {"h": h, "horizon": cs.value(s, "protected.model.horizon"), "band": h, "duration": cs.value(s, "numerics.t_final")}
    size = [g("geometry", k) for k in ("Lx", "Ly", "Lz")]
    const = lambda group: {k: P[group][k]["value"] for k in ("rho", "E", "nu", "G0", "ft") if k in P[group] and P[group][k]["value"] is not None}
    body = {"name": "main", "shape": "box", "size": size, "material": const("material"), "breaks": True}
    loads = [x["value"] for x in P["loading"]]
    if not impact.is_impact(s):
        crack = cs.value(s, "protected.precrack")
        if not crack or crack["x0"] != 0 or crack["normal"] != "y":
            raise PeriError("PROFILE_UNSUPPORTED", "only a crack from the left edge can be moved to a scene")
        shift = {"x": size[0] / 2, "y": size[1] / 2, "z": size[2] / 2}          # the card measures from a corner, the scene from the centre
        out = []
        for a in loads:
            if a["type"] != "velocity":
                raise PeriError("PROFILE_UNSUPPORTED", f"loading {a['type']!r} of a card")
            where = " and ".join(_moved(part, shift) for part in a["region"].split(" and "))
            out.append({"body": "main", "where": where, "do": "pull", "dir": a["dir"], "speed": a["value"]})
        body["crack"] = {"from": "left", "length": crack["length"], "normal": "y", "at": crack["y0"] - size[1] / 2}
        return {"bodies": [body], "actions": out, "question": {"id": "breaks", "body": "main"}}, grid
    speed, other = loads[0]["value"], const("striker") | {"breaks": False}
    body["tilt"] = g("geometry", "tilt")
    w = g("striker", "size")
    if g("striker", "shape") == "sphere":
        bodies = [body, {"name": "ball", "shape": "sphere", "size": [w], "material": other, "center": [0, 0, size[2] + w]}]
        actions = [{"body": "main", "where": "rim", "do": "hold"}, {"body": "ball", "do": "throw", "dir": "z", "speed": speed}]
    else:
        (x0, x1), (y0, y1) = w
        bodies = [body | {"center": [0, 0, sum(size)]}, {"name": "ground", "shape": "box", "size": [max(1, round(x / h)) * h for x in (x1 - x0, y1 - y0)] + [impact.GROUND_LAYERS * h],
                                                         "material": other, "center": [(x0 + x1) / 2, (y0 + y1) / 2, 0]}]
        actions = [{"body": "main", "do": "throw", "dir": "z", "speed": speed}, {"body": "ground", "do": "hold"}]
    return {"bodies": bodies, "actions": actions, "question": {"id": "breaks", "body": "main"}}, grid


def _moved(part: str, shift: dict) -> str:
    """"y >= 0.095" measured from the corner -> the same line measured from the centre."""
    var, op, x = part.split()
    if var not in shift or op not in (">=", "<=", ">", "<"):
        raise PeriError("PROFILE_UNSUPPORTED", f"region {part!r} of a card")
    return f"{var} {op} {float(x) - shift[var]!r}"
