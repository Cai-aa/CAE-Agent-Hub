"""One way through for every kind of input: a sentence, a description read into a scene, or a complete input file.

    new      make the set-up and show it              (nothing runs)
    confirm  the user accepts it: contract frozen
    run      compute, check, judge, mend within limits; can be interrupted and called again
    result   one file for every entry: question, answer, verdict, reasons, cost, evidence

All of it happens in decks/NAME. The user is needed twice at most: to accept the set-up, and to accept a change of physics
(--accept, for a user's own file). result.json is what an evaluation reads; nobody has to parse the text."""
from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path
from typing import Callable

from . import __version__, calibration, card, card_scene, contract, deck as dk, decks, executor, intake, probe, questions, scene, trust
from .errors import PeriError

FILE = "result.json"
FORMAT = "peripilot-result/1"


# ---------------------------------------------------------------- set up

def sentence(folder: Path, cards: Path, name: str, text: str, said: dict | None = None, family: str | None = None) -> dict:
    """The card reads the sentence; the model is built like any described scene, with the same grid rule."""
    _free(folder / name)
    r = card.new(cards, name, text, said, "quick", family)
    if r["status"] != "waiting_for_confirmation":
        return r | {"next": "outside the three sentence families: write the user's words as a scene and call ask new with --scene, or tell the user it is not supported"}
    return _build(folder, name, card.load(cards, name))


def change(folder: Path, cards: Path, name: str, words: str, said: dict | None = None) -> dict:
    """"只把厚度改成 10 毫米": only what the user names changes."""
    _free(folder / name)
    r = card.edit(cards, name, words, said)
    if r["status"] != "waiting_for_confirmation":
        return r
    return _build(folder, name, card.load(cards, name)) | {"changed": r["changed"]}


def _free(d: Path) -> None:
    p = d / "scene.json"
    if d.exists() and (not p.exists() or json.loads(p.read_text())["status"] == "confirmed"):
        raise PeriError("USAGE", f"{d.name} is already confirmed; use another name")


def _build(folder: Path, name: str, c: dict) -> dict:
    """Deck, contract and text of a card. What the text says about grid and horizon is read from the deck."""
    s, sources, rate = card_scene.from_card(c)
    s = scene.check(s)
    tmp, out = folder / f".{name}.new", folder / name
    shutil.rmtree(tmp, ignore_errors=True)
    try:
        chosen = scene.build(s, tmp)
        rep = intake.audit(tmp / "input.yaml")
        if not rep["ok"]:
            raise PeriError("CHECK_FAILED:deck", "the built deck has errors", findings=[f for f in rep["findings"] if f["level"] == "error"])
        r = contract.read(tmp / "input.yaml")
        q = questions.recommend(r, re.sub(r"裂纹|裂口|裂缝|\b(?:edge |initial |pre)?-?crack(?:ed)? (?:of|in|on|from|on)\b", "", c["request"], flags=re.I))      # a crack that is there is not a question
        if q["body"] != r["names"].index("main"):               # a card is about the plate or the dropped body
            q = {"id": "breaks", "body": r["names"].index("main"), "source": "recommended", "from_words": False}
        d = dk.load(tmp / "input.yaml")
        o = probe._out(d)["Output Variables"]
        o.update({v: True for v in questions.outputs(q, r) if not o.get(v)})
        dk.save(d, tmp / "input.yaml")
        k = contract.make(tmp / "input.yaml", "card", q, sources, c["request"])
        if rate:
            k["rate"] = rate
        if chosen["other_calibration"]:
            k["other_calibration"] = chosen["other_calibration"]
        contract.save(k, tmp)
        rec = {"status": "waiting_for_confirmation", "text": c["request"], "question": q | {"body": "main"}, "scene": s, "stated": {}, "chosen": chosen, "card": c["spec_id"]}
        rec["token"] = scene.token(rec["text"], s, k)
        (tmp / "scene.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
        shutil.rmtree(out, ignore_errors=True)
        tmp.rename(out)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    n, b = k["numerics"], k["physics"]["bodies"][q["body"]]
    p = c["plan"]
    p["numerics"].update(h=n["h"], horizon=b["horizon"], n_points=n["points"], t_final=n["t_final"], contact_radius=n["contact_radius"])
    if k["physics"]["cracks"]:
        L = k["physics"]["cracks"][0]["size"][0]
        want = p["values"]["crack_length"]
        real = next(x["crack"]["length"] for x in s["bodies"] if x["crack"])
        p["crack_shift"] = chosen.get("crack_length", real) - want
    if "dims" in p:
        p["dims"] = [p["values"]["width"], p["values"]["height"], p["values"]["thickness"]]
    body = card.render(c, questions.QUESTIONS[q["id"]]["zh"])
    extra = [x.replace("main", "它") for x in chosen["notes"] if "尺寸" in x] + [calibration.before(b["load_factor"]) for b in chosen["bodies"].values() if "load_factor" in b]
    return {"status": rec["status"], "deck": name, "token": rec["token"], "question": rec["question"], "text": body + ("\n\n" + "；".join(extra) if extra else "")}


def own_file(folder: Path, name: str, path: Path, accept: tuple = (), text: str = "", question: str | None = None, body: str | None = None, quote: str = "") -> dict:
    """A user's own input file: repaired in form, read back, and asked about. The original is not touched."""
    d = folder / name
    if (d / contract.FILE).is_file() and contract.load(d)["status"] == "frozen":
        raise PeriError("USAGE", f"{name} is already confirmed; use another name")
    if Path(path).resolve().is_relative_to(d.resolve()):
        raise PeriError("USAGE", f"{path} is the working copy of {name} itself; use another name")
    shutil.rmtree(d, ignore_errors=True)
    r = intake.repair(path, d, accept)
    a = r["audit"]
    out = {"deck": name, "applied": r["applied"], "audit": intake.text(a)}
    if not a["ok"]:
        offers = [{"id": f["fix"]["id"], "what": f["fix"]["what"], "why": f["text"]} for f in a["findings"] if f["level"] == "error" and f.get("fix", {}).get("kind") == "physics"]
        return out | {"status": "needs_decision", "text": intake.text(a), "offers": offers,
                      "next": "each offer changes the physics: ask the user, then call again with --accept ID; what has no offer the user must correct"}
    c = decks.ask(d, text, question, body, quote)
    done = [x["text"] for x in r["applied"]]
    return out | {"status": "waiting_for_confirmation", "token": c["hash"][:12], "question": c["question"],
                  "text": (("**我改正了：**\n" + "\n".join(f"- {x}" for x in done) + "\n\n") if done else "") + decks.describe(c)}


def confirm(folder: Path, name: str, token: str, quote: str) -> dict:
    d = folder / name
    if (d / "scene.json").exists():
        scene.confirm(folder, name, token, quote)
    else:
        c = contract.load(d)
        if token != c["hash"][:12]:
            raise PeriError("SPEC_CONFIRM_MISMATCH", "the set-up changed since it was shown; show it again")
        contract.save(contract.freeze(c, quote), d)
    return {"deck": name, "confirmed": True, "contract": contract.verify_frozen(d, d / "input.yaml")["hash"], "next": "ask run"}


# ---------------------------------------------------------------- run to a verdict

def run(folder: Path, name: str, budget: int = 18, max_minutes: float = decks.MAX_MINUTES, np_ranks: int = 4, timeout_s: float = 20000,
        tell: Callable[[str], None] = lambda s: None, order: str = "chance", mend: bool = True, trust_check: bool = True,
        max_core_minutes: float | None = None) -> dict:
    """Every finished calculation is kept, so a call after an interruption goes on where the last one stopped.

    Ablations: order "fixed" or "random:SEED" instead of chance per cost; mend=False keeps the first run; trust_check=False
    accepts whatever passes the self-check, as somebody does who trusts a run that finished."""
    d = folder / name
    c = contract.verify_frozen(d, d / "input.yaml")
    sc = json.loads((d / "scene.json").read_text())["scene"] if (d / "scene.json").exists() else None
    try:
        r = decks.verify(d, budget, max_minutes, np_ranks, timeout_s, (lambda k: scene.rebuild(sc, k)) if sc else None, tell, _order(order), mend, max_core_minutes) if trust_check else _first(d, np_ranks, timeout_s, tell)
    except PeriError as e:
        if not e.code.startswith("RUN_FAILED"):
            raise
        return save(d, {"status": "failed", "verdict": "rejected", "cause": "run_failed", "answer": None, "reason": f"{e.code}: {e.message}",
                        "text": "**没有算成。** 自动修复也没有解决，原因见日志。"} | _common(d, c, []))
    folder_ = Path(r["case_folder"])
    k = contract.load(folder_)
    checks = [x for e in r["earlier"] for x in e["actions"]] + r["actions"]
    return save(d, {"status": "answered", "answer": r["value"], "verdict": r["verdict"], "cause": r.get("cause"), "shares": r.get("shares"),
                    "reason": r["reason"], "parts": r["parts"], "missing": {m: r["skipped"].get(m, "") for m in r["missing"]}, "unchecked": r["unchecked"],
                    "independent": r.get("independent"), "calibration_band": r.get("calibration_band"), "left": r.get("left"), "text": r["text"], "replaced": [e["replaced_with"] for e in r["earlier"]], "checks": checks,
                    "physics_changed": contract.compare(c, k, ("t_final",)), "numerics": k["numerics"]} | _common(d, c, checks))


FIXED = ("time_step", "longer", "slower", "calibration", "nudge", "spacing")        # cheap and customary first


def _order(name: str) -> Callable | None:
    if name == "chance":
        return None
    if name == "fixed":
        return lambda can: min(can, key=lambda k: (FIXED.index(trust.kind(k)), k))
    if name.startswith("random:"):
        import random
        rng = random.Random(int(name[7:]))
        return lambda can: rng.choice(sorted(can))
    raise PeriError("USAGE", "order is chance, fixed or random:SEED")


def _first(d: Path, np_ranks: int, timeout_s: float, tell: Callable) -> dict:
    folder, out, _ = decks._solve(d, np_ranks, timeout_s, tell)
    c = contract.load(folder)
    ex, v = intake.examine(out), questions.answer(out, c)["value"]
    ok = not ex["problems"]
    return {"verdict": "accepted" if ok else "rejected", "value": v, "reason": "self-check only" if ok else "; ".join(ex["problems"]), "actions": [], "earlier": [], "missing": [],
            "skipped": {}, "parts": {}, "unchecked": [], "case_folder": str(folder), "cause": None if ok else "failed_checks", "text": decks._say(c, v) + ("" if ok else "（自检没有通过）")}


def _common(d: Path, c: dict, checks: list) -> dict:
    runs = [json.loads(p.read_text()) for p in sorted(d.rglob("run.json")) if not p.parent.is_symlink() and "run" not in [x.name for x in p.parents if x.is_symlink()]]
    q = questions.QUESTIONS[c["question"]["id"]]
    return {"format": FORMAT, "name": d.name, "entry": c["entry"], "request": c["text"],
            "question": {"id": c["question"]["id"], "body": c["names"][c["question"]["body"]], "text": q["zh"], "definition": q["definition"], "unit": q.get("unit")},
            "cost": {"solver_runs": len(runs), "wall_s": round(sum(x.get("wall_s") or 0 for x in runs), 1),
                     "core_hours": round(sum((x.get("wall_s") or 0) * (x.get("np") or 1) for x in runs) / 3600, 4)},
            "evidence": {"contract": c["hash"], "input_files": c["files"], "solver": executor.exe_sha256(), "peripilot": __version__,
                         "folder": str(d), "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}}


def _with_objections(r: dict) -> str:
    """The text of the result with the objections to this very answer below it."""
    zh = {"accepted": "可信", "rejected": "不可信", "unresolved": "不能确定"}
    now = [o for o in r["objections"] if o["about"] == {"answer": r["answer"], "verdict": r["verdict"]}]
    base = r["text"].split(MARK)[0]
    return base + "".join(f"{MARK if not i else ''}- 固定程序：{zh[r['verdict']]}；大模型：{zh[o['verdict']]}" + (f"，它的答案是 {json.dumps(o['value'], ensure_ascii=False)}" if o["value"] is not None else "")
                          + f"。理由：{o['reason']}\n" for i, o in enumerate(now))


MARK = "\n\n**大模型有不同意见**（上面的结论没有改）：\n"
REASON = 10             # characters a reason needs at least


def dissent(folder: Path, name: str, verdict: str, reason: str, value: dict | None = None) -> dict:
    """The language model disagrees: written beside the result, with its reason. The verdict and the answer stay."""
    r = result(folder, name)
    if r.get("status") != "answered":
        raise PeriError("USAGE", f"{name} has no answer yet")
    if verdict not in ("accepted", "rejected", "unresolved"):
        raise PeriError("USAGE", "verdict is accepted, rejected or unresolved")
    if len(reason.strip()) < REASON:
        raise PeriError("USAGE", "an objection needs a reason")
    if verdict == r["verdict"] and value in (None, r["answer"]):
        raise PeriError("USAGE", "this is what the result already says")
    r.setdefault("objections", []).append({"verdict": verdict, "value": value, "reason": reason.strip(), "at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                                           "about": {"answer": r["answer"], "verdict": r["verdict"]}})
    r["text"] = _with_objections(r)
    return save(folder / name, r)


def save(d: Path, r: dict) -> dict:
    old = json.loads((d / FILE).read_text()) if (d / FILE).is_file() else {}
    if old.get("objections") and "objections" not in r:         # computed again: the record stays
        r["objections"] = old["objections"]
        if r["status"] == "answered":
            r["text"] = _with_objections(r)
    (d / FILE).write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n")
    return r


def result(folder: Path, name: str) -> dict:
    p = folder / name / FILE
    if not p.is_file():
        d = folder / name
        if not d.exists():
            raise PeriError("USAGE", f"no request {name!r}")
        n = len(list(d.rglob("runs/*/run.json")))
        frozen = (d / contract.FILE).is_file() and contract.load(d)["status"] == "frozen"
        return {"status": "running_or_interrupted" if frozen and n else "confirmed" if frozen else "waiting_for_confirmation", "finished_runs": n}
    return json.loads(p.read_text())
