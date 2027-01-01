"""Runs and verification of decks (described scenes and the user's own YAML): every run is kept, and a finished one can
be asked whether its answer holds.

    decks/NAME/input.yaml, contract.json      what the user accepted
    decks/NAME/runs/ID/                       one folder per distinct input, never overwritten; `run` points to the latest
    decks/NAME/checks/ACTION[-ACTION]/        a diagnostic: input, contract and run, one thing changed"""
from __future__ import annotations

import hashlib
import json
import math
import os
import shutil
import time
from pathlib import Path
from typing import Callable

from . import calibration, config, contract, executor, independent, intake, probe, questions, trust
from .errors import PeriError

REFINE = ("longer", "slower", "time_step", "spacing")       # a contradiction by these is mended by adopting the better run
ROUNDS = 2                                      # per kind of mending
HALVINGS = 2                                    # of the time step, for a run that diverged
MAX_MINUTES = 60.0
NAME = {"calibration": "换一种断裂标定", "nudge": "把飞来的物体横着挪不到一个点距", "time_step": "时间步减半", "longer": "时间延长一倍",
        "slower": "加载放慢一倍", "spacing": "网格加密", "spacing2": "网格再加密一次"}
KEEP = ("time_step", "longer", "slower")         # passed on one grid of a series, they are not repeated on the next: none of them is about the grid
LEVELS = 2                                      # refinements a number needs before it is accepted; a class needs one
MENDED = {"longer": "原来算得不够久，事情还没结束", "slower": "原来加载太快，惯性影响了结果", "time_step": "原来的时间步太粗", "spacing": "原来的网格太粗"}
WHY = {"nudge": "只把物体挪动不到一个点距，结论就变了。这个挪动在物理上没有意义，说明结果对微小变化敏感，不能只给一个答案。",
       "calibration": "两种都说得通的断裂标定，给出了不同的结局。原因是这个模型只有一个断裂参数：按强度定就保证不了断裂能，按断裂能定就保证不了强度；作用范围比材料的特征长度大得多时，两者差得最远。只补测材料数据不能消除这个分歧。请说明这个问题更看重强度还是断裂能。"}
PART = {"cracked_fraction": ("裂开的比例", lambda x: f"{100 * x:.1f}%"), "peak_force": ("最大的力", lambda x: f"{float(f'{x:.3g}'):.10g} 牛"),
        "first_damage": ("最早的损伤", lambda x: "没有损伤" if x is None else f"{x:.3g} 秒"), "speed_out": ("最后的速度", lambda x: f"{x:.3g} 米/秒"),
        "length": ("长度是原来的", lambda x: f"{x:.3f} 倍"), "middle_width": ("中段宽度是原来的", lambda x: f"{x:.3f} 倍"), "widest": ("最宽处是原来的", lambda x: f"{x:.3f} 倍")}


# ---------------------------------------------------------------- runs

def run_folder(deck: Path) -> Path:
    return Path(deck) / "runs" / contract.files_hash(Path(deck) / "input.yaml")[:16]


def _point(deck: Path, run: Path) -> None:
    """`run` always leads to the latest run. A folder of that name from an older version is kept among the runs."""
    link = deck / "run"
    if link.is_dir() and not link.is_symlink():
        old = deck / "runs" / f"before-{int(link.stat().st_mtime)}"
        old.parent.mkdir(exist_ok=True)
        link.rename(old)
    if link.is_symlink():
        link.unlink()
    link.symlink_to(os.path.relpath(run, deck), target_is_directory=True)


def run(deck: str | Path, np_ranks: int = 4, timeout_s: float = 3600) -> tuple[Path, dict]:
    """(folder, record). A deck with a contract runs only as it was accepted. The same input is not computed twice."""
    deck = Path(deck)
    c = contract.verify_frozen(deck, deck / "input.yaml") if (deck / contract.FILE).is_file() else None
    out = run_folder(deck)
    if (out / "run.json").is_file():
        rec = json.loads((out / "run.json").read_text())
        if rec["state"] == "solver_completed":
            _point(deck, out)
            return out, rec | {"reused": True}
    if out.exists():                                            # a failed or interrupted attempt is kept as well
        out.rename(out.with_name(f"{out.name}-failed-{int(time.time())}"))
    rec = intake.solve(deck / "input.yaml", out, np_ranks, timeout_s)
    if c is not None:
        shutil.copy2(deck / contract.FILE, out / contract.FILE)
    digest = lambda p: hashlib.sha256(p.read_bytes()).hexdigest()
    rec["evidence"] = {"input_files": contract.files_hash(deck / "input.yaml"), "contract": c["hash"] if c else None, "solver": executor.exe_sha256(),
                       "output": digest(out / "out.e") if (out / "out.e").is_file() else None, "finished_at": time.strftime("%Y-%m-%dT%H:%M:%S%z")}
    (out / "run.json").write_text(json.dumps(rec, indent=1, ensure_ascii=False) + "\n")
    _point(deck, out)
    return out, rec


def spent_core_minutes(deck: Path) -> float:
    """Of every calculation of this request, failed ones included."""
    recs = [json.loads(p.read_text()) for d in (deck, *(deck / "checks").glob("*"), *deck.glob("**/half-step")) for p in (d / "runs").glob("*/run.json")]
    return sum((r.get("wall_s") or 0) * (r.get("np") or 1) for r in recs) / 60


def _done(deck: Path, np_ranks: int, timeout_s: float) -> tuple[Path, dict]:
    out, rec = run(deck, np_ranks, timeout_s)
    if rec["state"] != "solver_completed":
        raise PeriError(f"RUN_FAILED:{(rec['error'] or {}).get('class', 'UNCLASSIFIED')}", "solver run failed", error=rec["error"])
    return out, rec


def _solve(deck: Path, np_ranks: int, timeout_s: float, tell: Callable[[str], None]) -> tuple[Path, Path, dict]:
    """(deck that ran, run folder, record). Bounded recovery that cannot touch the physics: half the time step after a
    divergence, fewer ranks after a decomposition or MPI failure, twice the time after a timeout."""
    halved, extended = 0, False
    while True:
        try:
            return (deck, *_done(deck, np_ranks, timeout_s))
        except PeriError as e:
            if e.code == "RUN_FAILED:E1" and np_ranks > 1:
                np_ranks //= 2
                tell(f"the run did not start properly: repeated on {np_ranks} rank(s)")
                continue
            if e.code == "RUN_FAILED:E4" and ((e.data or {}).get("error") or {}).get("signal") == "timeout" and not extended:
                extended, timeout_s = True, 2 * timeout_s
                tell("the run took too long: repeated once with twice the time")
                continue
            if e.code != "RUN_FAILED:E3" or halved == HALVINGS:
                raise
            halved += 1
            child = deck / "half-step"
            if not (child / contract.FILE).is_file():
                probe.derive(deck, child, "time_step")
            deck = child
            tell("the run diverged: repeated with half the time step")


# ---------------------------------------------------------------- the question for a user's own deck

def ask(deck: str | Path, text: str = "", question: str | None = None, body: str | None = None, quote: str = "") -> dict:
    """Draft contract of a repaired deck. The user's file states the physics; only the question is open."""
    from . import deck as dk
    deck = Path(deck)
    rep = intake.audit(deck / "input.yaml")
    if not rep["ok"]:
        raise PeriError("CHECK_FAILED:deck", "the deck still has errors", findings=[f for f in rep["findings"] if f["level"] == "error"])
    r = contract.read(deck / "input.yaml")
    if question:
        if body is not None and body not in r["names"]:
            raise PeriError("QUESTION_UNKNOWN", f"no body {body!r}; the deck has {r['names']}")
        cand = [r["names"].index(body)] if body is not None else range(len(r["names"]))
        err = None
        for i in cand:
            try:
                questions.check({"id": question, "body": i}, r)
            except PeriError as e:
                err = err or e
                continue
            q = {"id": question, "body": i, "source": "user" if quote else "recommended", **({"quote": quote} if quote else {})}
            break
        else:
            raise err
    else:
        q = questions.recommend(r, text)
    d = dk.load(deck / "input.yaml")
    o = probe._out(d).setdefault("Output Variables", {})
    more = [v for v in dict.fromkeys((*questions.outputs(q, r), "Displacement", "Number_Of_Neighbors", *(["Damage"] if d.get("Damage Models") else []))) if not o.get(v)]
    if more:                                                    # an extra output changes no physics
        o.update({v: True for v in more})
        dk.save(d, deck / "input.yaml")
    c = contract.make(deck / "input.yaml", "deck", q, [{"what": "input.yaml", "source": "user"}], text)
    contract.save(c, deck)
    return c


def describe(c: dict) -> str:
    """What the solver will compute, read back from the files."""
    p, n, q = c["physics"], c["numerics"], c["question"]
    mm = lambda v: " × ".join(f"{x * 1e3:.4g}" for x in v)
    L = [f"**要回答的问题：{c['names'][q['body']]} {questions.QUESTIONS[q['id']]['zh']}？**" + ("" if q["source"] == "user" else "（推荐的，想知道别的请告诉我）"),
         f"（{questions.QUESTIONS[q['id']]['definition']}）", "", "**从输入文件读回来的内容，请核对：**"]
    for i, b in enumerate(p["bodies"]):
        m = b["material"]
        L.append(f"- {c['names'][i]}：外形 {mm(b['size'])} 毫米，质量 {b['mass']:.4g} 千克，弹性模量 {m['E'] / 1e9:.4g} GPa，泊松比 {m['nu']:.3g}"
                 + (f"，屈服应力 {m['yield'] / 1e6:.4g} 兆帕" if m.get("yield") else "") + (f"，键伸长 {b['breaks_at']:.3g} 就断" if b["breaks_at"] else "，不会断裂"))
    say = {"Prescribed Displacement": lambda v: "固定" if not any(v) else f"移动 {v[-1] * 1e3:.4g} 毫米", "Initial Velocity": lambda v: f"初速度 {v[0]:.4g} 米/秒", "Body Force": lambda v: f"受力，最后 {v[-1]:.4g} 牛"}
    for l in p["loads"]:
        v = l["value"]
        L.append(f"- {c['names'][l['body']]} 的{'整体' if l['whole'] else '一部分（' + mm(l['size']) + ' 毫米）'}：沿 {l['dir']} 方向" + (f"按 {v} 变化" if isinstance(v, str) else say.get(l["kind"], lambda v: f"{l['kind']} {v}")(v)))
    L += [f"- {c['names'][k['body']]} 开始就有一条裂纹" for k in p["cracks"]] + [f"- {c['names'][a]} 和 {c['names'][b]} 粘成一体" for a, b in p["glued"]]
    L += ["", f"{n['points']} 个点，间距 {n['h'] * 1e3:.4g} 毫米，模拟 {n['t_final']:.3g} 秒。", "", "可以吗？"]
    return "\n".join(L)


# ---------------------------------------------------------------- can the answer be trusted

def _name(action: str) -> str:
    return NAME.get(action) or NAME[trust.kind(action)]


def _refined(chain: str) -> int:
    """How many refinements led to the present run without another change in between: their answers form one series."""
    n = 0
    for x in reversed(chain.split("-")[:-1]):
        if x != "spacing":
            break
        n += 1
    return n


def verify(deck: str | Path, budget: int = 18, max_minutes: float = MAX_MINUTES, np_ranks: int = 4, timeout_s: float = 20000,
           rebuild: Callable | None = None, tell: Callable[[str], None] = lambda s: None, order: Callable | None = None, mend: bool = True,
           max_core_minutes: float | None = None) -> dict:
    """Run diagnostics that change one thing each until the answer is contradicted, confirmed or the budget is spent.
    `rebuild(contract)` gives probe.derive its finer deck. A run expected to exceed `max_minutes` is not started.
    `max_core_minutes` limits the whole request: a check that is not expected to fit into what is left is not started.
    `order` and `mend` exist for ablations: another order of checks, and no replacement of a contradicted run."""
    base = Path(deck)
    folder, chain, past, spent, passed = base, "", [], 0, set()
    while True:
        skipped: dict[str, str] = {}
        contract.verify_frozen(folder, folder / "input.yaml")
        folder, run_dir, rec = _solve(folder, np_ranks, timeout_s, tell)
        c = contract.verify_frozen(folder, folder / "input.yaml")
        facts = questions.answer(run_dir, c)
        ex = intake.examine(run_dir)
        can = probe.available(folder, c)
        number = questions.QUESTIONS[c["question"]["id"]]["kind"] != "class"
        need = [a for a in can if a != "longer" or not facts["finished"] or questions.moving(c) is None]
        if all(b["breaks_at"] is None for b in c["physics"]["bodies"]):
            need = [a for a in need if a != "nudge"]            # it is there for fracture, which can turn over; plain deformation cannot, and its contact is covered by the grids
        if not facts["finished"] and not {"longer", "slower"} & set(need):
            skipped["longer"] = "载荷还在变化，延长时间会改变问题本身"
            need.append("longer")
        blocked = {a: w for a, w in can.items() if w}
        if number and _refined(chain) < LEVELS - 1:
            need.append("spacing2")
            if "spacing" in blocked:
                blocked["spacing2"] = blocked["spacing"]
        done: dict[str, tuple] = {}

        def child_deck(action: str) -> Path:
            """The deck of a check, made if it is not there yet. The second refinement starts from the first."""
            first = action == "spacing2"
            if first and "spacing" not in done:
                raise PeriError("USAGE", "要先完成第一次网格加密")
            child, parent = base / "checks" / f"{chain}{'spacing-spacing' if first else action}", done["spacing"] if first else folder
            if not (child / contract.FILE).is_file():
                k = trust.kind(action) == "spacing"
                probe.derive(parent, child, "spacing" if first else action, rebuild(contract.load(parent)) if rebuild else None, room(action, parent) if k else None)
            return child

        def room(action: str, parent: Path) -> float:
            """How many times the cost of its parent a finer grid may take. A first refinement leaves room for the second, and
            both for the cheaper checks that are still open."""
            one = max(rec["wall_s"] * probe.cost(contract.load(parent)) / probe.cost(c) / 60, 1e-9)
            most = max_minutes / one
            both = action == "spacing" and "spacing2" in need
            if both:
                most = math.sqrt(most)
            if max_core_minutes is not None:
                price = probe.costs(c)
                rest = sum(price[trust.kind(a)] for a in need if trust.kind(a) != "spacing" for a in trust.repeats(a) if a not in done and a not in passed and a not in skipped)
                np_ = rec.get("np") or 1
                left = (max_core_minutes - spent_core_minutes(base) - rest * rec["wall_s"] / 60 * np_) / (one * np_)
                most = min(most, (math.sqrt(1 + 4 * max(left, 0)) - 1) / 2 if both else left)
            return max(most, 0.0)

        def expected(k: dict) -> float:
            return rec["wall_s"] * probe.cost(k) / probe.cost(c) / 60

        def probe_run(action: str):
            try:
                child = child_deck(action)
                k = contract.load(child)
                minutes = expected(k)
                ready = (run_folder(child) / "run.json").is_file()
                tell(f"check: {_name(action)}, {k['numerics']['points']} points, about {minutes:.0f} min" + (" (already computed)" if ready else ""))
                if minutes > max_minutes and not ready:
                    skipped[action] = f"预计要 {minutes:.0f} 分钟，超过上限 {max_minutes:.0f} 分钟"
                    return None
                if max_core_minutes is not None and not ready:
                    left = max_core_minutes - spent_core_minutes(base)
                    need_ = minutes * (rec.get("np") or 1)
                    if need_ > left:
                        skipped[action] = f"预计要 {need_:.0f} 核分钟，总预算只剩 {max(left, 0):.0f}"
                        return None
                child, out, _ = _solve(child, np_ranks, timeout_s, tell)
                k = contract.load(child)
                bad = intake.examine(out)["problems"]
                if bad:
                    skipped[action] = "这次计算没有通过自检：" + "；".join(bad)
                    return None
                done[action] = child
                return questions.answer(out, k)["value"]
            except PeriError as e:
                skipped[action] = e.message or e.code
                return None
            except Exception as e:                                  # one broken check must not lose the others; it stays open
                skipped[action] = f"检查程序出错（{type(e).__name__}: {str(e)[:120]}）"
                return None

        skipped.update(blocked)
        claim = trust.Claim("answer", facts["value"], not ex["problems"], ex["problems"], facts["finished"], need=tuple(need), done=tuple(passed))
        r = trust.assess(claim, probe_run, budget - spent, set(need) - set(blocked), probe.costs(c), order) | {"value": facts["value"], "case": folder.name if chain else "base", "finished": facts["finished"]}
        spent += len(r["actions"])
        main = next(iter(facts["value"]))
        best = folder
        if "finest" in r and not r["parts"][main].get("by"):    # the answer of a series is the one of its finest grid
            f = r.pop("finest")
            r["coarsest"], r["value"], best = facts["value"], f["value"], done[f["action"]]
        by = r["parts"][main].get("by")
        final = not mend or r["verdict"] != "rejected" or trust.kind(by or "") not in REFINE or sum(e["replaced_with"] == trust.kind(by) for e in past) >= ROUNDS or spent >= budget
        if final:
            o = independent.opinion(folder, c, r["value"]) if number and not ex["problems"] else None
            if o:
                r["independent"] = o
                if not o["agrees"] and r["verdict"] == "accepted":
                    r |= {"verdict": "unresolved", "cause": "independent", "reason": f"{o['what']}: {o['value']:.4g}, the run: {o['answer']:.4g}"}
                    r["parts"][main] = {"verdict": "unresolved", "reason": r["reason"]}
            for m in set(r["missing"]) - set(skipped):          # say what the open checks would take
                try:
                    skipped[m] = f"检查次数用完了，这一项约要 {expected(contract.load(child_deck(m))):.0f} 分钟"
                except PeriError as e:
                    skipped[m] = e.message or e.code
            r |= {"earlier": past, "skipped": {k: v for k, v in skipped.items() if k in r["missing"]}, "question": c["question"], "case_folder": str(best),
                  "unchecked": list(dict.fromkeys(x["text"] for x in ex.get("checks", []) if x["status"] == "UNKNOWN"))}
            if b := calibration.of(c):
                a = next((a for a in r["actions"] if a["action"] == "calibration" and a["value"] is not None), None)
                r["calibration_band"] = b | {"agrees": None if a is None else main not in a.get("changed", [])}
            r["text"] = text(c, r)
            (base / "trust.json").write_text(json.dumps(r, indent=1, ensure_ascii=False) + "\n")
            return r
        passed = {a["action"] for a in r["actions"] if a.get("agrees") and a["action"] in KEEP} | passed if number and trust.kind(by) == "spacing" else set()
        past.append({k: r[k] for k in ("case", "value", "actions", "reason")} | {"replaced_with": trust.kind(by)})
        folder, chain = done[by], f"{chain}{'spacing-spacing' if by == 'spacing2' else by}-"
        tell(f"the answer changes with {by}: that run replaces the first one and is checked again")


def _say(c: dict, v: dict) -> str:
    names = questions.QUESTIONS[c["question"]["id"]].get("answers", {})
    return "，".join(names.get(x, x) if k == "outcome" else f"{PART[k][0]} {PART[k][1](x)}" for k, x in v.items())


def text(c: dict, r: dict) -> str:
    """The finding in plain Chinese."""
    v, q = r["value"], questions.QUESTIONS[c["question"]["id"]]
    main, body = next(iter(v)), c["names"][c["question"]["body"]]
    now = q.get("answers", {}).get(v[main], "") if main == "outcome" else f"{PART[main][0]} {PART[main][1](v[main])}"
    if r["verdict"] == "accepted":
        head = f"**{body}：{now}。该查的都查过，这个结论没有变。** 它和真实试验是否一致，仍要靠实验。"
    elif r["verdict"] == "rejected":
        head = "**这个结论不可靠。**" if r["actions"] else f"**结果不能用：计算自检没有通过。** {r['reason']}"
    elif r.get("cause") == "independent":
        head = f"**还说不准：另一种方法算出的数差得太多。** 目前的结果是“{now}”。"
    elif r.get("unstable"):
        head = f"**{body} {q['zh']}，无法确定。** " + WHY[r["unstable"]] + (f"目前 {trust.shares_text(r['shares'], q.get('answers', {}))}。" if "shares" in r else "")
    elif any(e["replaced_with"] == "spacing" for e in r["earlier"]):
        head = f"**第一次的结论不可靠：网格加密后就变了。** 更细的网格算出“{now}”，但这个新结果还没查完。"
    else:
        head = f"**还说不准。** 目前的结果是“{now}”，但还没查完。"
    if r["verdict"] == "rejected" and trust.kind(r["parts"][main].get("by") or "") == "spacing" and (r["earlier"] or r["parts"][main]["by"] == "spacing2"):
        head += " 网格一再加密，结论还在变。"
    L = [head]
    if r["verdict"] == "accepted" and len(v) > 1:
        L.append("")
        for k in list(v)[1:]:
            seen = [x for x in [v[k]] + [a["value"][k] for a in r["actions"] if a["value"]] if x is not None]
            n, f = PART[k]
            L.append(f"- **{n} {f(v[k])}**，检查后变化不大。" if r["parts"][k]["verdict"] == "accepted" or not seen else
                     f"- **{n}：不能给出一个数。** 各次计算在 {f(min(seen))} 到 {f(max(seen))} 之间。")
    if r.get("left", {}).get(main) is not None and r["verdict"] == "accepted":
        L += ["", f"网格再加密下去，这个数估计还会变 {PART[main][1](r['left'][main])}左右。" if main == "peak_force" else f"网格再加密下去，这个数估计还会变 {r['left'][main]:.2g} 左右。"]
    if o := r.get("independent"):
        L += ["", f"**另一种方法核对**：{o['what']}给出 {PART[main][1](o['value'])}，" + ("和上面的结果相差不大。" if o["agrees"] else "和上面的结果相差太大。")]
    if (b := r.get("calibration_band")) and (note := calibration.after(b, b["agrees"])):
        L += ["", f"**断裂标定**：{note}"]
    if r.get("unchecked"):
        L += ["", "**自检里没能检查的：** " + "；".join(r["unchecked"])]
    L += ["", "**查了什么**"]

    def line(a):
        if a["value"] is None:
            return f"- {_name(a['action'])}：没能算成"
        ch = a.get("changed", [])
        if trust.kind(a["action"]) == "spacing" and "left" in r and a in r["actions"]:
            return f"- {_name(a['action'])}：{_say(c, a['value'])}"
        return f"- {_name(a['action'])}：{_say(c, a['value'])}（{'一致' if not ch else '**结论变了**' if main in ch else '结论一致，数值变了'}）"
    for i, e in enumerate(r["earlier"]):
        L += [f"- {'新的结果' if i else '第一次的结果'}：{_say(c, e['value'])}"] + [line(a) for a in e["actions"]] + [f"- {MENDED[e['replaced_with']]}，所以改用新的计算，重新检查："]
    L += [f"- {'新的结果' if r['earlier'] else '第一次的结果'}：{_say(c, r.get('coarsest', v))}"] + [line(a) for a in r["actions"] if a["value"] is not None]
    if r["missing"]:
        L += ["", "**还没查的**"] + list(dict.fromkeys(f"- {_name(m)}" + (f"：{r['skipped'][m]}" if m in r["skipped"] else "：检查次数用完了") for m in r["missing"]))
    return "\n".join(L)
