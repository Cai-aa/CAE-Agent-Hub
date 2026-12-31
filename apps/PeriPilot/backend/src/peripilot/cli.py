"""`peri`: the PeriPilot command line. Every command prints one JSON object {ok, code, data} and exits 0 iff ok.

Workspace mode (`--ws DIR` or env PERI_WS) is the agent boundary: bare names resolve inside DIR, paths outside it
are refused, provenance gates apply to `spec set`, and `spec freeze` needs the confirmation token. Without a
workspace, arguments are paths (P1 spec scripts, replay). The MCP shell (mcp_server.py) maps one tool per command.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import card, casespec as cs, checker, diagnose, clarify, compiler, config, evidence, executor, kb, profile, repair, verifier
from .errors import PeriError
from .workspace import Workspace

OUTPUT_LIMIT = 12000        # characters of JSON before the output is written to a file and previewed
LOG_LINE_LIMIT = 300        # characters per log line returned
WS: Workspace = Workspace(None)


def _parse_value(s: str):
    try:
        return json.loads(s)
    except json.JSONDecodeError:
        return s


def _rel(p: Path) -> str:
    return str(p.relative_to(WS.root)) if WS.active and Path(p).is_relative_to(WS.root) else str(p)


# ---------------------------------------------------------------- env

def cmd_env_inspect(a):
    from .compiler import output_variables  # noqa: F401  (the compiled output list is spec-dependent)
    mpirun = shutil.which("mpirun") or "via source env"
    return {"exe": str(config.PERIDIGM_BIN), "exe_sha256": executor.exe_sha256(), "source_env": str(config.SOURCE_ENV),
            "mpirun": mpirun, "max_np": config.MAX_NP, "cpus": os.cpu_count(), "profiles": [profile.NAME],
            "constitutive": sorted(profile.CONSTITUTIVE), "influence": sorted(profile.INFLUENCE),
            "damage": sorted(profile.DAMAGE), "geometry": sorted(profile.GEOMETRY), "load_types": sorted(profile.LOAD_TYPES),
            "constraint_types": sorted(profile.CONSTRAINT_TYPES), "qoi": sorted(profile.QOI),
            "output_variables_by_qoi": {k: sorted(v) for k, v in profile.QOI_VARIABLES.items()},
            "s0_formula": profile.S0_FORMULA, "workspace": str(WS.root) if WS.active else None}


# ---------------------------------------------------------------- spec (M1, M2)

def cmd_spec_new(a):
    p = WS.spec(a.spec)
    if WS.active and p.exists():
        raise PeriError("USAGE", f"spec {a.spec} exists; use spec revise or another id")
    s = cs.new(a.id or p.stem)
    cs.save(s, p)
    return {"spec": _rel(p), "spec_id": s["spec_id"], "gaps": clarify.gaps(s)["ask_next"]}


def cmd_spec_set(a):
    p = WS.spec(a.spec)
    value = clarify._MISSING if a.value is None else _parse_value(a.value)
    note = a.note
    if WS.active:
        g = clarify.gate_set(a.path, value, a.source, a.quote, a.rec, WS.recs(p))
        value, status, rule, quote = g["value"], g["status"], g["rule"] or a.rule, g["quote"]
        if g.get("note_extra"):
            note = f"{note}; {g['note_extra']}" if note else g["note_extra"]
    else:
        if value is clarify._MISSING:
            raise PeriError("USAGE", "value required")
        status, rule, quote = a.status, a.rule, a.quote
    if isinstance(value, str) and clarify._shape(a.path) not in (str,):
        value = _parse_value(value)          # a JSON document passed as a string by an MCP client
    clarify.check_shape(a.path, value)
    s = cs.set_field(cs.load(p), a.path, value, a.source, status, rule, a.unit, note, quote)
    cs.save(s, p)
    return {"path": a.path, "leaf": cs.get(s, a.path) if not a.path.endswith("[+]") else s["protected"][a.path.split(".")[1].split("[")[0]][-1]}


def cmd_spec_show(a):
    s = _load_spec(a.spec)
    if a.summary:
        return clarify.summary(s, _parent(s))
    return s


def cmd_spec_gaps(a):
    return clarify.gaps(_load_spec(a.spec))


def cmd_spec_recommend(a):
    p = WS.spec(a.spec)
    return clarify.recommend(cs.load(p), a.path, a.hint, WS.recs(p) if WS.active else None)


def _parent(s: dict) -> dict | None:
    if not WS.active or not s.get("parent_revision"):
        return None
    p = WS.root / "specs" / f"{s['spec_id']}@r{s['parent_revision']}.json"
    return cs.load(p) if p.exists() else None


def cmd_spec_freeze(a):
    p = WS.spec(a.spec)
    s = cs.load(p)
    if WS.active and not a.confirm:
        summ = clarify.summary(s, _parent(s))
        summ["next"] = ("show this summary to the user; after the user confirms, call spec freeze with "
                        "--confirm <confirm_token>") if not summ["missing_protected"] else "fill the missing protected fields first"
        return {"frozen": False, "summary": summ}
    if a.confirm and a.confirm != cs.spec_hash(cs.derive(s))[:12]:
        raise PeriError("SPEC_CONFIRM_MISMATCH", "the spec changed since the summary was shown; show it again")
    s = cs.freeze(s)
    cs.save(s, p)
    if WS.active:
        cs.save(s, WS.archive(p, s["revision"]))
    return {"frozen": True, "revision": s["revision"], "frozen_hash": s["frozen_hash"], "assumed": cs.assumed(s)}


def cmd_spec_revise(a):
    p = WS.spec(a.spec)
    s = cs.revise(cs.load(p))
    cs.save(s, p)
    return {"revision": s["revision"], "parent_revision": s["parent_revision"]}


def cmd_spec_diff(a):
    def get(rev):
        p = WS.spec(a.spec)
        if str(rev) == "current":
            return cs.load(p)
        return cs.load(WS.archive(p, int(rev)) if WS.active else Path(f"{p.with_suffix('')}@r{rev}.json"))
    A, B = get(a.rev_a), get(a.rev_b)
    va = {p: leaf["value"] for p, leaf in cs._leaves(cs.derive(A) if A["status"] == "draft" else A)}
    vb = {p: leaf["value"] for p, leaf in cs._leaves(cs.derive(B) if B["status"] == "draft" else B)}
    diff = [{"path": p, "before": va.get(p), "after": vb.get(p)} for p in sorted(set(va) | set(vb)) if va.get(p) != vb.get(p)]
    return {"protected": [d for d in diff if d["path"].startswith("protected")],
            "numerics_env": [d for d in diff if not d["path"].startswith("protected")]}


# ---------------------------------------------------------------- card (one-sentence entry)

def _card_dir() -> Path:
    if not WS.active:
        raise PeriError("USAGE", "cards need a workspace (--ws)")
    return WS.root / "specs"


def _said(a) -> dict | None:
    if a.said is None:
        return None
    v = _parse_value(a.said)
    if not isinstance(v, dict):
        raise PeriError("SPEC_SCHEMA", 'said must be a JSON object {item: {"value": SI value, "quote": user words}}')
    return v


def cmd_card_new(a):
    p = WS.spec(a.spec)
    if p.exists() and cs.load(p)["status"] == "frozen":
        raise PeriError("USAGE", f"case {a.spec} is already confirmed; use another id")
    return card.new(_card_dir(), a.spec, a.request, _said(a), a.quality, a.family)


def cmd_card_edit(a):
    p = WS.spec(a.spec)
    if p.exists():
        raise PeriError("USAGE", f"case {a.spec} is already confirmed; make a new card under another id")
    return card.edit(_card_dir(), a.spec, a.change, _said(a))


def cmd_card_confirm(a):
    p = WS.spec(a.spec)
    if p.exists():
        raise PeriError("USAGE", f"case {a.spec} is already confirmed")
    s = cs.freeze(card.confirm(_card_dir(), a.spec, a.token, a.quote, WS.recs(p)))
    cs.save(s, p)
    cs.save(s, WS.archive(p, s["revision"]))
    out = {"frozen": True, "spec_id": s["spec_id"], "revision": s["revision"], "frozen_hash": s["frozen_hash"],
           "assumed": cs.assumed(s), "next": "card run"}
    if s["profile"] == profile.IMPACT_NAME:
        q = WS.spec(a.spec + card.BOUND)
        w = cs.freeze(card.confirm(_card_dir(), a.spec, a.token, a.quote, WS.recs(q), bound=True))
        cs.save(w, q)
        cs.save(w, WS.archive(q, w["revision"]))
        out["companion"] = {"spec_id": w["spec_id"], "frozen_hash": w["frozen_hash"]}
    return out


def cmd_card_run(a):
    """Confirmed card -> compile -> check -> run -> extract -> verify -> explanation. Every gate of the single commands
    applies; a failure stops here with the same code and diagnosis."""
    if card.load(_card_dir(), a.spec)["status"] != "confirmed":
        raise PeriError("SPEC_NOT_FROZEN", "the user has not confirmed this card")
    main = _run_case(a.spec, a.timeout)
    _card_contract(a.spec, main["run_id"])
    if cs.load(WS.spec(a.spec))["profile"] != profile.IMPACT_NAME:
        return {"run_id": main["run_id"], "wall_s": main["wall_s"], **cmd_card_explain(argparse.Namespace(run=main["run_id"]))}
    worst = _run_case(a.spec + card.BOUND, a.timeout)
    from . import explain
    runs = [WS.run(r["run_id"]) for r in (main, worst)]
    out = explain.explain_pair(*runs, runs[0] / "crack.png")
    return {"run_id": main["run_id"], "companion_run_id": worst["run_id"], "wall_s": main["wall_s"] + worst["wall_s"],
            **out, "picture": _rel(Path(out["picture"]))}


def _card_contract(spec_id: str, run_id: str) -> dict:
    """The contract of a card's run, read back from the files the solver used, in the form every entry shares."""
    from . import contract
    run, s, c = WS.run(run_id), cs.load(WS.spec(spec_id)), card.load(_card_dir(), spec_id)
    if (run / contract.FILE).exists():
        return contract.load(run)
    r = contract.read(run / "input.yaml")
    body = next(i for i, b in enumerate(r["physics"]["bodies"]) if b["breaks_at"])
    src = [{"what": p, "value": x["value"], "source": x["source"], **({"quote": x["quote"]} if x.get("quote") else {})}
           for p, x in cs._leaves(s) if p.startswith("protected.") and x["status"] != "unknown"]
    k = contract.make(run / "input.yaml", "card", {"id": card.QUESTION, "body": body, "source": "recommended"}, src, c["request"])
    contract.save(contract.freeze(k, c["confirmed_with"]), run)
    return k


def cmd_card_trust(a):
    """Adaptive verification of a finished card: run diagnostics that change one thing each until the conclusion is
    contradicted, confirmed, or the budget is spent."""
    from . import explain
    s, _last = cs.load(WS.spec(a.spec)), {}
    settings = lambda x: {k: v["value"] for k, v in cs._leaves(x)}

    def facts(spec: dict) -> dict:
        p = WS.spec(spec["spec_id"])
        if p.exists() and settings(cs.load(p)) != settings(spec):                # a check of that name with other settings
            p.rename(p.with_name(f"{p.stem}@before-{int(time.time())}.json"))
        if not p.exists():
            cs.save(spec, p)
            cs.save(spec, WS.archive(p, spec["revision"]))
        _last[spec["spec_id"]] = rid = _run_case(spec["spec_id"], a.timeout)["run_id"]
        run = WS.run(rid)
        return (explain.impact_facts if spec["profile"] == profile.IMPACT_NAME else explain.facts)(run, spec)

    tell = lambda m: print(m, file=sys.stderr, flush=True)
    s, f = diagnose.solve(s, facts, tell)

    def minutes(child: dict, parent: dict) -> float | None:
        """Expected time, from the parent's run and the ratio of the work. None if this case is finished already."""
        p = WS.spec(child["spec_id"])
        if p.exists():
            snap = compiler.compile_case(child, WS.snap_root(None))
            if any(json.loads(q.read_text()).get("state") not in ("submitted", "running", "failed") and q.parent.joinpath("out.e").exists()
                   and json.loads((q.parent / "manifest.json").read_text()).get("input_hash") == json.loads((snap / "manifest.json").read_text())["input_hash"]
                   for q in WS.root.glob("runs/*/run.json")):
                return None
        wall = json.loads((WS.run(_last[parent["spec_id"]]) / "run.json").read_text()).get("wall_s") or 0
        return wall * diagnose.work(child) / diagnose.work(parent) / 60
    r = diagnose.verify(s, f, facts, a.budget, tell, minutes, a.max_minutes)
    (WS.root / "out" / f"{a.spec}.trust.json").write_text(json.dumps(r, indent=1) + "\n")
    return {"spec_id": a.spec, "confidence": r["verdict"], "text": diagnose.text(diagnose.quantity(f), r), **r}


def _deck(name: str) -> Path:
    if not WS.active:
        raise PeriError("USAGE", "deck commands need a workspace (--ws)")
    if not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise PeriError("USAGE", f"deck name {name!r} may use letters, digits, _ and - only")
    return WS.root / "decks" / name


def cmd_deck_audit(a):
    """Read a complete Peridigm input someone else wrote and say what is wrong with it. The file is not changed."""
    from . import intake
    named = _deck(a.path) / "input.yaml" if re.fullmatch(r"[A-Za-z0-9_-]+", a.path) else None
    p = named if named and named.is_file() else WS.file(a.path)
    if not p.is_file():
        raise PeriError("USAGE", f"no input file {a.path!r}")
    rep = intake.audit(p)
    return {"ok": rep["ok"], "counts": rep["counts"], "text": intake.text(rep), "info": rep["info"], "findings": rep["findings"]}


def cmd_deck_repair(a):
    from . import intake
    p, out = WS.file(a.path), _deck(a.name)
    if not p.is_file():
        raise PeriError("USAGE", f"no input file {a.path!r}")
    if out.exists():
        raise PeriError("USAGE", f"deck {a.name} exists; choose another name")
    r = intake.repair(p, out, tuple(a.accept or ()))
    return {"deck": a.name, "applied": r["applied"], "ok": r["audit"]["ok"], "text": intake.text(r["audit"]), "findings": r["audit"]["findings"]}


def _scene(arg: str) -> dict:
    """A scene as JSON text or as the path of a JSON file."""
    if arg.lstrip().startswith("{"):
        return json.loads(arg)
    p = WS.file(arg)
    if not p.is_file():
        raise PeriError("USAGE", f"no scene file {arg!r}")
    return json.loads(p.read_text())


def cmd_ask_new(a):
    """The one way in: a sentence, a scene written from a description, or a user's own input file."""
    from . import ask, scene
    root = _deck(a.name).parent
    root.mkdir(parents=True, exist_ok=True)
    if a.deck:
        p = WS.file(a.deck)
        if not p.is_file():
            raise PeriError("USAGE", f"no input file {a.deck!r}")
        return ask.own_file(root, a.name, p, tuple(a.accept or ()), a.text or "", a.question, a.body, a.quote or "")
    if not a.text:
        raise PeriError("USAGE", "--text must carry the user's own words")
    if a.scene:
        s = _scene(a.scene)
        return scene.new(root, a.name, a.text, s) | {"deck": a.name}
    return ask.sentence(root, _card_dir(), a.name, a.text, _said(a), a.family)


def cmd_ask_edit(a):
    from . import ask
    return ask.change(_deck(a.name).parent, _card_dir(), a.name, a.change, _said(a))


def cmd_ask_confirm(a):
    from . import ask
    return ask.confirm(_deck(a.name).parent, a.name, a.token, a.quote)


def cmd_ask_run(a):
    from . import ask
    return ask.run(_deck(a.name).parent, a.name, a.budget, a.max_minutes, a.np, a.timeout, lambda m: print(m, file=sys.stderr, flush=True),
                   a.order, not a.no_mend, not a.no_trust, a.core_minutes)


def cmd_ask_object(a):
    from . import ask
    return ask.dissent(_deck(a.name).parent, a.name, a.verdict, a.reason, json.loads(a.value) if a.value else None)


def cmd_ask_result(a):
    from . import ask
    return ask.result(_deck(a.name).parent, a.name)


def cmd_scene_new(a):
    """A paragraph, read by the agent into a scene, becomes a deck and a card for the user."""
    from . import scene
    s = _scene(a.scene)
    _deck(a.name).parent.mkdir(parents=True, exist_ok=True)
    return scene.new(_deck(a.name).parent, a.name, a.text, s)


def cmd_scene_confirm(a):
    from . import scene
    return scene.confirm(_deck(a.name).parent, a.name, a.token, a.quote)


def _deck_ready(name: str) -> Path:
    d = _deck(name)
    sc = d / "scene.json"
    if sc.exists() and json.loads(sc.read_text())["status"] != "confirmed":
        raise PeriError("SPEC_NOT_FROZEN", "the user has not confirmed this scene")
    if not (d / "input.yaml").is_file():
        raise PeriError("USAGE", f"no deck {name}; make it with deck repair")
    return d


def cmd_deck_ask(a):
    """What the user wants to know about their own deck, and what the files say will be computed. Needs `deck confirm`."""
    from . import decks
    d = _deck_ready(a.name)
    if (d / "scene.json").exists():
        raise PeriError("USAGE", "a described scene already carries its question")
    c = decks.ask(d, a.text or "", a.question, a.body, a.quote or "")
    return {"token": c["hash"][:12], "question": c["question"], "bodies": c["names"], "text": decks.describe(c)}


def cmd_deck_confirm(a):
    from . import contract
    d = _deck_ready(a.name)
    c = contract.load(d)
    if a.token != c["hash"][:12]:
        raise PeriError("SPEC_CONFIRM_MISMATCH", "the set-up changed since it was shown; show it again")
    contract.save(contract.freeze(c, a.quote), d)
    contract.verify_frozen(d, d / "input.yaml")
    return {"deck": a.name, "confirmed": True}


def cmd_deck_run(a):
    """Run a deck. Every distinct input keeps its own folder; the same input is not computed twice."""
    from . import contract, decks, intake, questions
    d = _deck_ready(a.name)
    run, rec = decks.run(d, a.np, a.timeout)
    if rec["state"] == "failed":
        cls = (rec["error"] or {}).get("class", "UNCLASSIFIED")
        raise PeriError(f"RUN_FAILED:{cls}", "solver run failed", error=rec["error"])
    f = intake.examine(run, run / "result.png")
    out, text = {}, f["text"]
    if (d / contract.FILE).is_file():
        c = contract.load(d)
        out["answer"] = questions.answer(run, c)
        if not f["problems"]:
            text = f"**{c['names'][c['question']['body']]}：{decks._say(c, out['answer']['value'])}。**（还没检查能不能信）\n\n" + text
    return {"deck": a.name, "run": run.name, "wall_s": rec["wall_s"], "reused": rec.get("reused", False), "problems": f["problems"], "text": text, **out,
            "picture": _rel(Path(f["picture"])) if "picture" in f else None, "facts": {k: v for k, v in f.items() if k not in ("text", "picture")}}


def cmd_deck_trust(a):
    """Does the answer of a confirmed deck or scene hold? Diagnostics change one thing each."""
    from . import decks, scene
    d = _deck_ready(a.name)
    sc = json.loads((d / "scene.json").read_text())["scene"] if (d / "scene.json").exists() else None
    return decks.verify(d, a.budget, a.max_minutes, a.np, a.timeout, (lambda c: scene.rebuild(sc, c)) if sc else None,
                        lambda m: print(m, file=sys.stderr, flush=True)) | {"deck": a.name}


def _run_case(spec_id: str, timeout: float) -> dict:
    ns = argparse.Namespace
    snap = cmd_case_compile(ns(spec=spec_id, root=None))["snapshot"]
    cmd_case_check(ns(spec=spec_id, snapshot=snap))
    rec = cmd_run_submit(ns(snapshot=snap, checks=None, store=None, np=None, wait=True, timeout=timeout))
    run = ns(run=rec["run_id"])
    cmd_result_extract(run)
    cmd_result_verify(run)
    return rec


def cmd_card_explain(a):
    from . import explain
    run = WS.run(a.run)
    out = explain.explain(run, json.loads((run / "spec.json").read_text()), run / "crack.png")
    return out | {"picture": _rel(Path(out["picture"]))}


# ---------------------------------------------------------------- case (M4, M3)

def cmd_case_compile(a):
    d = compiler.compile_case(_load_spec(a.spec), WS.snap_root(a.root))
    m = json.loads((d / "manifest.json").read_text())
    return {"snapshot": _rel(d) if not WS.active else d.name, "input_hash": m["input_hash"], "n_points": m["n_points"],
            "regions": {k: v["count"] for k, v in m["regions"].items()}, "horizon": m["horizon"],
            "damage": m["damage"], "solver": m["solver"], "output_every": m["output"]["every"]}


def _compact(rep: dict) -> dict:
    res = []
    for r in rep["results"]:
        row = {"id": r["id"], "status": r["status"]}
        if r["status"] in ("FAIL", "UNKNOWN"):
            row["detail"] = r["detail"]
            row["error_class"] = r.get("error_class") or repair.CHECK_CLASS.get(r["id"], "NOT_REPAIRABLE")
        res.append(row)
    return {k: v for k, v in rep.items() if k != "results"} | {"results": res}


def _load_spec(arg) -> dict:
    p = WS.spec(arg)
    if not Path(p).exists():
        raise PeriError("SPEC_BAD_PATH", f"no spec {arg!r} (spec ids are names under specs/, not snapshot ids)")
    return cs.load(p)


def cmd_case_check(a):
    spec = _load_spec(a.spec)
    snap = WS.snapshot(a.snapshot) if a.snapshot else None
    rep = checker.check(spec, snap)
    if snap:
        (Path(snap) / "checks.json").write_text(json.dumps(rep, indent=1) + "\n")
    out = _compact(rep)
    if not rep["all_required_pass"]:
        bad = (rep["failed"] or rep["unknown"])[0]
        code = "PROFILE_UNSUPPORTED" if bad == "R-PROF-01" else f"CHECK_FAILED:{bad}"
        if WS.active and snap:
            out["diagnosis"] = {k: v for k, v in repair.diagnose(WS, Path(snap).name).items() if k != "check_results"}
        raise PeriError(code, "required checks did not all PASS", report=out)
    return out


# ---------------------------------------------------------------- run (M5, M6)

def cmd_run_submit(a):
    snap = WS.snapshot(a.snapshot)
    checks = json.loads(Path(a.checks or Path(snap) / "checks.json").read_text())
    spec = _checked_spec(checks) or json.loads((Path(snap) / "spec.json").read_text())
    np_ = a.np or cs.value(spec, "env.mpi_ranks") or 1
    rec = executor.submit(snap, checks, WS.store(a.store), np=np_, wait=a.wait, timeout_s=a.timeout,
                          spec=spec if WS.active else None)
    rec["run_dir"] = _rel(Path(WS.store(a.store)).resolve() / rec["run_id"])
    if rec["state"] == "failed":
        extra = {}
        if WS.active:
            extra["diagnosis"] = {k: v for k, v in repair.diagnose(WS, rec["run_id"]).items() if k != "check_results"}
        raise PeriError(f"RUN_FAILED:{rec['error']['class']}", "solver run failed", run=_run_view(rec), **extra)
    return _run_view(rec)


def _checked_spec(checks: dict) -> dict | None:
    """The frozen revision the check report was made for (several revisions can share one snapshot when they
    differ only in env, e.g. mpi_ranks)."""
    if not WS.active:
        return None
    for p in sorted((WS.root / "specs").glob("*@r*.json")):
        s = json.loads(p.read_text())
        if s.get("frozen_hash") == checks.get("spec_hash"):
            return s
    return None


def _run_view(rec: dict) -> dict:
    return {k: rec.get(k) for k in ("run_id", "run_dir", "state", "spec_id", "revision", "np", "returncode", "wall_s",
                                    "solver", "error", "parent_run_id", "repair", "history", "verdict") if k in rec}


def cmd_run_status(a):
    return _run_view(executor.status(WS.run(a.run)))


def cmd_run_logs(a):
    out = executor.logs(WS.run(a.run), a.tail)
    out["tail"] = [ln[:LOG_LINE_LIMIT] for ln in out["tail"]]
    out["log"] = _rel(Path(out["log"]))
    if WS.active:
        out["diagnosis"] = {k: v for k, v in repair.diagnose(WS, a.run).items() if k != "check_results"}
    return out


def cmd_run_repair(a):
    if not WS.active:
        raise PeriError("USAGE", "run repair needs a workspace (--ws)")
    return repair.repair(WS, a.target, a.action, a.diagnosis, a.timeout)


# ---------------------------------------------------------------- result (M8), report (M7), kb

def cmd_result_extract(a):
    q = verifier.extract(WS.run(a.run))
    return {k: v for k, v in q.items() if k != "qoi"} | {"qoi": sorted(q["qoi"]), "file": _rel(WS.run(a.run) / "qoi.json")}


def cmd_result_verify(a):
    rep = verifier.verify(WS.run(a.run))
    rep["results"] = [{"id": r["id"], "status": r["status"], **({"detail": r["detail"]} if r["status"] != "PASS" else {})}
                      for r in rep["results"]]
    rep["file"] = _rel(WS.run(a.run) / "verify.json")
    return rep


def cmd_report(a):
    run = WS.run(a.run)
    rec = executor.read(run)
    missing = [f for f in ("qoi.json", "verify.json") if not (run / f).exists()]
    if missing:
        raise PeriError("VERIFY_NOT_READY", f"report needs {', '.join(missing)} (result extract / result verify on a "
                        f"completed run); run state is {rec.get('state')}", state=rec.get("state"), missing=missing)
    out = WS.evidence(rec["run_id"], a.out)
    figs = [Path(f) for f in (a.figure or [])]
    if not a.no_figures and not figs and WS.active:
        from . import figures
        figs = figures.make(run, run / "figures")
    c = evidence.build_pack(run, out, figs)
    return {"pack": _rel(out), "report": _rel(out / "report.md"), "replay": _rel(out / "replay.sh"),
            "figures": [_rel(out / "figures" / f.name) for f in figs], "verdict": c["verdict"],
            "failed": c["failed"], "unknown": c["unknown"], "run_id": c["run_id"], "spec_hash": c["spec_hash"]}


def cmd_kb_search(a):
    hits = kb.search(a.query, a.k)
    if not hits:
        raise PeriError("KB_EMPTY", f"no knowledge-base entry matches {a.query!r}")
    return {"hits": hits}


SKILLS = config.REPO / "skills"


def cmd_skill_show(a):
    """Read-only access to the skills for agents without a shell (Codex loads only SKILL.md bodies itself)."""
    if a.name is None:
        return {"skills": sorted(p.name for p in SKILLS.iterdir() if (p / "SKILL.md").exists())}
    d = (SKILLS / a.name).resolve()
    f = (d / (a.file or "SKILL.md")).resolve()
    if not d.is_relative_to(SKILLS.resolve()) or not f.is_relative_to(d) or not f.is_file():
        raise PeriError("USAGE", f"no skill file {a.name}/{a.file or 'SKILL.md'}")
    return {"skill": a.name, "file": str(f.relative_to(d)), "text": f.read_text(),
            "files": sorted(str(p.relative_to(d)) for p in d.rglob("*.md"))}


# ---------------------------------------------------------------- replay (CLI only)

def _numeric_maxrel(x, y) -> float:
    if isinstance(x, dict):
        return max([_numeric_maxrel(x[k], y.get(k)) for k in x] or [0.0])
    if isinstance(x, list):
        if not isinstance(y, list) or len(x) != len(y):
            return float("inf")
        return max([_numeric_maxrel(a, b) for a, b in zip(x, y)] or [0.0])
    if isinstance(x, (int, float)) and not isinstance(x, bool):
        if not isinstance(y, (int, float)):
            return float("inf")
        return 0.0 if x == y else abs(x - y) / max(abs(x), abs(y), 1e-300)
    return 0.0 if x == y else float("inf")


def cmd_replay(a):
    pack, work = Path(a.pack), Path(a.work)
    chain = json.loads((pack / "chain.json").read_text())
    spec = cs.load(pack / "spec.json")
    cs.require_frozen(spec)
    snap = compiler.compile_case(spec, work / "snaps")
    rep = checker.check(spec, snap)
    (snap / "checks.json").write_text(json.dumps(rep, indent=1) + "\n")
    m = json.loads((snap / "manifest.json").read_text())
    res = {"work": str(work), "input_hash_equal": m["input_hash"] == chain["input_hash"],
           "checks_all_pass": rep["all_required_pass"]}
    if not rep["all_required_pass"]:
        raise PeriError(f"CHECK_FAILED:{(rep['failed'] or rep['unknown'])[0]}", "replay checks failed", replay=res)
    rec = executor.submit(snap, rep, work / "runs", np=a.np, wait=True, spec=spec)
    run = work / "runs" / rec["run_id"]
    if rec["state"] == "failed":
        raise PeriError(f"RUN_FAILED:{rec['error']['class']}", "replay run failed", replay=res)
    verifier.extract(run)
    ver = verifier.verify(run)
    new = evidence.chain(run)
    q_old = json.loads((pack / "qoi.json").read_text())
    q_new = json.loads((run / "qoi.json").read_text())
    res |= {"run_id_equal": new["run_id"] == chain["run_id"], "exe_sha256_equal": new["exe_sha256"] == chain["exe_sha256"],
            "env_equal": new.get("env") == chain.get("env"),   # informational: not part of run_id or the replay verdict
            "output_data_hash_equal": new["output_data_sha256"] == chain["output_data_sha256"],
            "output_file_hash_equal": new["output_sha256"] == chain["output_sha256"],
            "qoi_hash_equal": new["qoi_sha256"] == chain["qoi_sha256"],
            "qoi_max_rel_diff": _numeric_maxrel(q_old["qoi"], q_new["qoi"]),
            "verdict": ver["verdict"], "verdict_equal": ver["verdict"] == chain["verdict"], "replay_run": str(run),
            "wall_s": new["wall_s"]}
    ok = res["input_hash_equal"] and res["verdict_equal"] and res["qoi_max_rel_diff"] <= 1e-12 and res["exe_sha256_equal"]
    (work / "replay.json").write_text(json.dumps(res, indent=1) + "\n")
    if not ok:
        raise PeriError("OUTPUT_HASH_MISMATCH", "replay did not reproduce the evidence pack", replay=res)
    return res


# ---------------------------------------------------------------- parser

COMMANDS: list[tuple[str, str | None]] = []     # (group, name) in declaration order; the MCP test compares against it


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="peri", description=__doc__)
    p.add_argument("--ws", default=os.environ.get("PERI_WS"), help="workspace directory (agent mode)")
    sub = p.add_subparsers(dest="group", required=True)
    groups: dict = {}

    def add(group, name, fn, *args):
        if name and group not in groups:
            groups[group] = sub.add_parser(group).add_subparsers(dest="cmd", required=True)
        sp = groups[group].add_parser(name) if name else sub.add_parser(group)
        for a_args, a_kw in args:
            sp.add_argument(*a_args, **a_kw)
        sp.set_defaults(fn=fn, cmdname=f"{group} {name}" if name else group)
        COMMANDS.append((group, name))

    COMMANDS.clear()
    A = lambda *a, **k: (a, k)
    add("env", "inspect", cmd_env_inspect)
    add("ask", "new", cmd_ask_new, A("name"), A("--text"), A("--said"), A("--family"), A("--scene"), A("--deck"), A("--accept", action="append"),
        A("--question"), A("--body"), A("--quote"))
    add("ask", "edit", cmd_ask_edit, A("name"), A("change"), A("--said"))
    add("ask", "confirm", cmd_ask_confirm, A("name"), A("token"), A("--quote", required=True))
    add("ask", "run", cmd_ask_run, A("name"), A("--budget", type=int, default=18), A("--max-minutes", type=float, default=60.0),
        A("--np", type=int, default=4), A("--timeout", type=float, default=20000), A("--order", default="chance"), A("--no-mend", action="store_true"),
        A("--no-trust", action="store_true"), A("--core-minutes", type=float))
    add("ask", "result", cmd_ask_result, A("name"))
    add("ask", "object", cmd_ask_object, A("name"), A("verdict"), A("--reason", required=True), A("--value"))
    add("spec", "new", cmd_spec_new, A("spec"), A("--id"))
    add("spec", "set", cmd_spec_set, A("spec"), A("path"), A("value", nargs="?"), A("--source", required=True),
        A("--status", default="confirmed"), A("--rule"), A("--unit"), A("--note"), A("--quote"), A("--rec"))
    add("spec", "show", cmd_spec_show, A("spec"), A("--summary", action="store_true"))
    add("spec", "gaps", cmd_spec_gaps, A("spec"))
    add("spec", "recommend", cmd_spec_recommend, A("spec"), A("path"), A("--hint"))
    add("spec", "freeze", cmd_spec_freeze, A("spec"), A("--confirm"))
    add("spec", "revise", cmd_spec_revise, A("spec"))
    add("spec", "diff", cmd_spec_diff, A("spec"), A("rev_a"), A("rev_b"))
    add("card", "new", cmd_card_new, A("spec"), A("request"), A("--said"), A("--family"), A("--quality", default="quick"))
    add("card", "edit", cmd_card_edit, A("spec"), A("change"), A("--said"))
    add("card", "confirm", cmd_card_confirm, A("spec"), A("token"), A("--quote", required=True))
    add("card", "run", cmd_card_run, A("spec"), A("--timeout", type=float, default=3600))
    add("card", "trust", cmd_card_trust, A("spec"), A("--budget", type=int, default=18), A("--max-minutes", type=float, default=60.0), A("--timeout", type=float, default=20000))
    add("card", "explain", cmd_card_explain, A("run"))
    add("scene", "new", cmd_scene_new, A("name"), A("text"), A("scene"))
    add("scene", "confirm", cmd_scene_confirm, A("name"), A("token"), A("--quote", required=True))
    add("deck", "audit", cmd_deck_audit, A("path"))
    add("deck", "repair", cmd_deck_repair, A("path"), A("name"), A("--accept", action="append"))
    add("deck", "run", cmd_deck_run, A("name"), A("--np", type=int, default=4), A("--timeout", type=float, default=3600))
    add("deck", "ask", cmd_deck_ask, A("name"), A("--question"), A("--body"), A("--text"), A("--quote"))
    add("deck", "confirm", cmd_deck_confirm, A("name"), A("token"), A("--quote", required=True))
    add("deck", "trust", cmd_deck_trust, A("name"), A("--budget", type=int, default=18), A("--max-minutes", type=float, default=60.0),
        A("--np", type=int, default=4), A("--timeout", type=float, default=20000))
    add("case", "compile", cmd_case_compile, A("spec"), A("--root"))
    add("case", "check", cmd_case_check, A("spec"), A("snapshot", nargs="?"))
    add("run", "submit", cmd_run_submit, A("snapshot"), A("--store"), A("--checks"),
        A("--np", type=int), A("--wait", action="store_true"), A("--timeout", type=float, default=3600))
    add("run", "status", cmd_run_status, A("run"))
    add("run", "logs", cmd_run_logs, A("run"), A("--tail", type=int, default=30))
    add("run", "repair", cmd_run_repair, A("target"), A("--action", required=True), A("--diagnosis"),
        A("--timeout", type=float))
    add("result", "extract", cmd_result_extract, A("run"))
    add("result", "verify", cmd_result_verify, A("run"))
    add("report", None, cmd_report, A("run"), A("--out"), A("--figure", action="append"),
        A("--no-figures", action="store_true"))
    add("kb", "search", cmd_kb_search, A("query"), A("--k", type=int, default=5))
    add("skill", "show", cmd_skill_show, A("name", nargs="?"), A("file", nargs="?"))
    add("replay", None, cmd_replay, A("pack"), A("--work", required=True), A("--np", type=int, default=1))
    return p


def _emit(obj: dict, cmd: str) -> None:
    text = json.dumps(obj, indent=1, default=str)
    if len(text) > OUTPUT_LIMIT:
        full = WS.dump(cmd, obj)
        data = obj.get("data")
        preview = {k: (v if len(json.dumps(v, default=str)) < 600 else "<truncated>") for k, v in data.items()} \
            if isinstance(data, dict) else "<truncated>"
        obj = {k: v for k, v in obj.items() if k != "data"} | {"data": {"truncated": True, "full": _rel(full),
                                                                          "chars": len(text), "preview": preview}}
        text = json.dumps(obj, indent=1, default=str)
    print(text)


@contextlib.contextmanager
def _spec_lock(cmdname: str):
    """Serialize `spec *` commands in one workspace. The agent may issue parallel tool calls, each a separate process
    doing load -> change -> save on specs/*.json and *.recs.json; without the lock updates are lost or the ledger is
    left holding two JSON documents (07 b1 t0-x r2)."""
    if not (WS.active and cmdname.startswith("spec ")):
        yield
        return
    with open(WS.root / ".spec.lock", "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def main(argv=None) -> int:
    global WS
    a = build_parser().parse_args(argv)
    try:
        WS = Workspace(a.ws)
        with _spec_lock(a.cmdname):
            data = a.fn(a)
        _emit({"ok": True, "code": "OK", "data": data}, a.cmdname)
        return 0
    except PeriError as e:
        _emit({"ok": False, "code": e.code, "message": e.message, "data": e.data}, a.cmdname)
        return 2
    except Exception as e:  # unexpected: still JSON, never a bare traceback on stdout
        print(json.dumps({"ok": False, "code": "INTERNAL", "message": f"{type(e).__name__}: {e}"}, indent=1))
        return 3


if __name__ == "__main__":
    sys.exit(main())
