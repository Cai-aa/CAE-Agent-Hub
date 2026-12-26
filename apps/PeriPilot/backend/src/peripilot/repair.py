"""M6 constrained recovery: rule-first classification, a closed action catalog per class, protected-field guard,
budget along the parent chain. Actions change only numerics/env (or a run option); M4 recompiles.

The LLM may only (a) pick an action id from the catalog of the diagnosed class, and (b) when the rules cannot
classify a failure, name the class by choosing an action and passing its log reading as --diagnosis.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from . import casespec as cs, checker, compiler, config, executor, profile
from .errors import PeriError
from .workspace import Workspace

BUDGET_PER_CLASS = 2        # initial; freeze on the development set
BUDGET_TOTAL = 5
DT_CRIT_FRACTION = 0.5      # E3.dt_below_crit: fixed dt as a fraction of the independent limit (R-TI-01)
TIMEOUT_FACTOR = 2.0
REPAIR_RULE = "R-REP-01"

# failed pre-run rule -> class (DESIGN §6). Anything not listed is not repairable inside M6.
CHECK_CLASS = {
    "R-TI-01": "E3", "R-ENV-01": "E1",
    "R-GEO-01": "E2", "R-PC-02": "E2", "R-OUT-01": "E2",
    **{r: "E5" for r in ("R-BC-01", "R-BC-02", "R-BC-03", "R-PC-01", "R-PC-03", "R-NL-01", "R-NL-02", "R-NL-03",
                         "R-UNIT-01", "R-CAL-01", "R-OUT-02")},
}
CLASS_PRIORITY = ("NOT_REPAIRABLE", "E5", "E2", "E1", "E3", "E4")


@dataclass(frozen=True)
class Ctx:
    spec: dict
    diag: dict
    run: dict | None


@dataclass(frozen=True)
class Action:
    id: str
    cls: str
    paths: tuple[str, ...]
    doc: str
    apply: Callable[[Ctx], dict]
    applies: Callable[[Ctx], bool] = lambda c: True
    run_option: str | None = None


def _num(c: Ctx, path):
    return cs.value(c.spec, path)


def _dt_crit(c: Ctx) -> float | None:
    for r in c.diag.get("check_results", []):
        if r["id"] == "R-TI-01":
            return r["detail"].get("dt_crit")
    return None


def _deterministic_abort(c: Ctx) -> bool:
    return any(re.search(executor.DECOMPOSITION_ABORT, ln) for ln in c.diag.get("signals", []))


def _halve_dt(c: Ctx) -> dict:
    if _num(c, "numerics.dt_fixed") is not None:
        return {"numerics.dt_fixed": _num(c, "numerics.dt_fixed") / 2}
    return {"numerics.dt_safety": _num(c, "numerics.dt_safety") / 2}


def _dt_below_crit(c: Ctx) -> dict:
    """Stable (R-TI-01), enough outputs (R-OUT-02) and no coarser than the step clarification would recommend for
    this spec (two_point: period / DT_PER_PERIOD), so a repair does not trade accuracy for stability."""
    from . import clarify
    t_final, every = _num(c, "numerics.t_final"), _num(c, "numerics.output_every")
    cands = [DT_CRIT_FRACTION * _dt_crit(c), t_final / ((profile.MIN_OUTPUTS + 1) * every)]
    try:
        rec = clarify.rec_dt_fixed(c.spec, None)[0]["value"]
    except clarify.Need:
        rec = None
    if rec is not None:
        cands.append(rec)
    return {"numerics.dt_fixed": min(cands)}


CATALOG = {a.id: a for a in (
    Action("E1.reduce_ranks", "E1", ("env.mpi_ranks",), "halve the MPI ranks (decomposition/MPI failure)",
           lambda c: {"env.mpi_ranks": max(1, _num(c, "env.mpi_ranks") // 2)},
           applies=lambda c: _num(c, "env.mpi_ranks") > 1),
    Action("E1.repin_build", "E1", ("env.peridigm_build",), "pin the configured Peridigm binary (after R-ENV-01)",
           lambda c: {"env.peridigm_build": executor.exe_sha256()},
           applies=lambda c: "R-ENV-01" in c.diag.get("failed_rules", [])),
    Action("E1.resubmit", "E1", (), "resubmit unchanged (transient environment failure)", lambda c: {},
           applies=lambda c: c.diag["kind"] == "run" and not _deterministic_abort(c)),
    Action("E2.recompile", "E2", (), "recompile the frozen spec into a fresh snapshot; stop if it reproduces the "
           "same input", lambda c: {}),
    Action("E3.halve_dt", "E3", ("numerics.dt_fixed", "numerics.dt_safety"), "halve dt_fixed, or dt_safety when "
           "dt is Peridigm's estimate", _halve_dt),
    Action("E3.dt_below_crit", "E3", ("numerics.dt_fixed",), "fixed dt = DT_CRIT_FRACTION x independent limit "
           "(R-TI-01), smaller if R-OUT-02 needs more outputs or the clarification recommendation is smaller", _dt_below_crit,
           applies=lambda c: _dt_crit(c) is not None),
    Action("E4.extend_timeout", "E4", (), "double the run time limit (run option)", lambda c: {},
           applies=lambda c: c.diag["kind"] == "run", run_option="timeout_s"),
    Action("E4.add_ranks", "E4", ("env.mpi_ranks",), "double the MPI ranks up to the box limit",
           lambda c: {"env.mpi_ranks": min(config.MAX_NP, 2 * _num(c, "env.mpi_ranks"))},
           applies=lambda c: _num(c, "env.mpi_ranks") < config.MAX_NP),
)}


# ---------------------------------------------------------------- targets, ledger, budget

def _target(ws: Workspace, arg: str) -> tuple[str, Path]:
    r = ws.run(arg)
    if (r / "run.json").exists():
        return "run", r
    s = ws.snapshot(arg)
    if (s / "manifest.json").exists():
        return "snapshot", s
    raise PeriError("RUN_NOT_FOUND", f"{arg} is neither a run nor a snapshot in the workspace")


def _ident(kind: str, d: Path) -> str:
    return f"{kind}:{d.name}"


def ledger(ws: Workspace) -> list[dict]:
    p = ws.ledger()
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()] if p.exists() else []


def _root_of(ws: Workspace, ident: str) -> str:
    for e in ledger(ws):
        if ident in (e.get("child_run"), e.get("child_snapshot")):
            return e["root"]
    return ident


def budget(ws: Workspace, root: str) -> dict:
    used = [e for e in ledger(ws) if e["root"] == root and e["cls"] in ("E1", "E2", "E3", "E4")]
    per = {k: BUDGET_PER_CLASS - sum(e["cls"] == k for e in used) for k in ("E1", "E2", "E3", "E4")}
    return {"per_class_left": per, "total_left": BUDGET_TOTAL - len(used), "used": len(used),
            "limits": {"per_class": BUDGET_PER_CLASS, "total": BUDGET_TOTAL}}


# ---------------------------------------------------------------- diagnosis

def diagnose(ws: Workspace, arg: str) -> dict:
    kind, d = _target(ws, arg)
    spec = json.loads((d / "spec.json").read_text())
    out = {"target": d.name, "kind": kind, "cls": None, "source": "rule", "signals": [], "failed_rules": [],
           "check_results": [], "unclassified": False}
    if kind == "run":
        rec = executor.status(d)
        out["state"] = rec["state"]
        err = rec.get("error")
        if rec["state"] == "failed" and err:
            if err["class"] in ("E1", "E2", "E3", "E4"):
                out["cls"] = err["class"]
            else:
                out["unclassified"] = True
            out["signals"] = err.get("lines", [])[:8]
        elif (d / "verify.json").exists():
            ver = json.loads((d / "verify.json").read_text())
            if "R-RUN-02" in ver.get("failed", []):
                out.update(cls="E3", failed_rules=["R-RUN-02"], signals=["NaN/Inf in the output (R-RUN-02)"])
        out["check_results"] = json.loads((d / "checks.json").read_text())["results"] if (d / "checks.json").exists() else []
    else:
        cp = d / "checks.json"
        rep = json.loads(cp.read_text()) if cp.exists() else checker.check(spec, d)
        failed = rep["failed"] + rep["unknown"]
        out["failed_rules"], out["check_results"] = failed, rep["results"]
        # R-OUT-02 counts outputs with the same dt that R-TI-01 rejects; it is re-evaluated after the dt repair
        considered = [r for r in failed if not (r == "R-OUT-02" and "R-TI-01" in failed)]
        classes = {CHECK_CLASS.get(r, "NOT_REPAIRABLE") for r in considered}
        out["cls"] = next((c for c in CLASS_PRIORITY if c in classes), None)
        out["signals"] = [f"{r} FAIL" for r in rep["failed"]] + [f"{r} UNKNOWN" for r in rep["unknown"]]
    ctx = Ctx(spec, out, None)
    if out["cls"] in ("E1", "E2", "E3", "E4"):
        out["actions"] = [{"id": a.id, "doc": a.doc} for a in CATALOG.values() if a.cls == out["cls"] and a.applies(ctx)]
    elif out["unclassified"]:
        out["actions"] = [{"id": a.id, "doc": a.doc} for a in CATALOG.values() if a.applies(ctx)]
        out["next"] = "rules could not classify: read the log, then call repair with --diagnosis and one action id"
    elif out["cls"] == "E5":
        out["actions"] = []
        out["next"] = "spec conflict (E5): go back to the user (clarification, new revision); no automatic repair"
    elif out["cls"] == "NOT_REPAIRABLE":
        out["actions"] = []
        out["next"] = "outside the profile or not repairable by numerics/env; report to the user"
    else:
        out["actions"] = []
        out["next"] = "nothing failed"
    out["budget"] = budget(ws, _root_of(ws, _ident(kind, d)))
    out["check_results"] = [r for r in out["check_results"] if r["status"] in ("FAIL", "UNKNOWN")]
    return out


# ---------------------------------------------------------------- guard

PROTECTED_MANIFEST_KEYS = ("n_points", "points_bbox", "block_ids", "volume_sum", "horizon", "material", "damage",
                           "precrack", "horizon_other", "material_other", "damage_other", "contact", "filters", "block_counts")


def _protected_values(spec: dict) -> dict:
    s = cs.derive(spec) if spec["status"] == "draft" else spec
    return {p: leaf["value"] for p, leaf in cs._leaves(s) if p.startswith("protected")}


def _manifest_semantics(man: dict) -> dict:
    sem = {k: man.get(k) for k in PROTECTED_MANIFEST_KEYS}
    sem["regions"] = {n: {k: r[k] for k in ("count", "ids_sha256", "bbox")} for n, r in man["regions"].items()}
    sem["loads"] = sorted((l["name"], l["peridigm_type"], l["coordinate"], l["function"]) for l in man["loads"])
    sem["output_variables"] = man["output"]["variables"]
    return sem


def _flat(d, prefix=""):
    if isinstance(d, dict):
        out = {}
        for k, v in d.items():
            out |= _flat(v, f"{prefix}.{k}" if prefix else str(k))
        return out
    return {prefix: d}


def protected_diff(spec_a: dict, man_a: dict, spec_b: dict, man_b: dict) -> list[dict]:
    """Semantic difference of the protected intent: spec leaves (s0 included) and the compiled read-back."""
    out = []
    a, b = _protected_values(spec_a), _protected_values(spec_b)
    for p in sorted(set(a) | set(b)):
        if a.get(p) != b.get(p):
            out.append({"where": "spec", "path": p, "before": a.get(p), "after": b.get(p)})
    fa, fb = _flat(_manifest_semantics(man_a)), _flat(_manifest_semantics(man_b))
    for p in sorted(set(fa) | set(fb)):
        if fa.get(p) != fb.get(p):
            out.append({"where": "compiled", "path": p, "before": fa.get(p), "after": fb.get(p)})
    return out


def scope_diff(spec_a: dict, spec_b: dict, allowed: tuple[str, ...]) -> list[dict]:
    def nv(s):
        return {p: leaf["value"] for p, leaf in cs._leaves(s) if not p.startswith("protected")}
    a, b = nv(spec_a), nv(spec_b)
    return [{"path": p, "before": a.get(p), "after": b.get(p)} for p in sorted(set(a) | set(b))
            if a.get(p) != b.get(p) and p not in allowed]


# ---------------------------------------------------------------- repair

def _child_spec(ws: Workspace, parent: dict, changes: dict, note: str) -> dict:
    if not changes:
        return parent
    s = cs.revise(parent)
    archives = list((ws.root / "specs").glob(f"{parent['spec_id']}@r*.json"))
    s["revision"] = max([parent["revision"]] + [int(p.stem.rsplit("@r", 1)[1]) for p in archives]) + 1
    for path, v in changes.items():
        s = cs.set_field(s, path, v, "derived", "confirmed", rule=REPAIR_RULE, note=note)
    return cs.freeze(s)


def _save_spec(ws: Workspace, spec: dict) -> None:
    cs.save(spec, ws.root / "specs" / f"{spec['spec_id']}@r{spec['revision']}.json")
    cur = ws.spec(spec["spec_id"])
    if not cur.exists() or cs.load(cur)["revision"] < spec["revision"]:
        cs.save(spec, cur)


def _append(ws: Workspace, entry: dict) -> None:
    with open(ws.ledger(), "a") as f:
        f.write(json.dumps(entry, default=str) + "\n")


def repair(ws: Workspace, arg: str, action_id: str, diagnosis: str | None = None, timeout_s: float | None = None,
           wait: bool = True, _catalog: dict | None = None) -> dict:
    """_catalog is for tests only (forged actions to exercise the guard); the CLI never passes it."""
    catalog = _catalog or CATALOG
    diag = diagnose(ws, arg)
    kind, d = _target(ws, arg)
    parent_ident = _ident(kind, d)
    root = _root_of(ws, parent_ident)
    action = catalog.get(action_id)
    cls, source = diag["cls"], "rule"
    if diag["unclassified"]:
        if not diagnosis:
            raise PeriError("REPAIR_NOT_ALLOWED", "unclassified failure: pass --diagnosis with your reading of the log",
                            diagnosis=diag)
        if action is None:
            raise PeriError("REPAIR_NOT_ALLOWED", f"unknown action {action_id!r}", allowed=[a["id"] for a in diag["actions"]])
        cls, source = action.cls, "llm"
    if cls == "E5":
        raise PeriError("REPAIR_ASK_USER", "spec conflict: clarify with the user and revise the spec",
                        failed_rules=diag["failed_rules"])
    if cls in (None, "NOT_REPAIRABLE"):
        raise PeriError("REPAIR_NOT_ALLOWED", diag.get("next", "nothing to repair"), diagnosis=diag)
    spec = json.loads((d / "spec.json").read_text())
    ctx = Ctx(spec, diag, None)
    if action is None or action.cls != cls or not action.applies(ctx):
        raise PeriError("REPAIR_NOT_ALLOWED", f"{action_id!r} is not an applicable {cls} action",
                        allowed=[a.id for a in catalog.values() if a.cls == cls and a.applies(ctx)])
    b = budget(ws, root)
    if b["per_class_left"][cls] <= 0 or b["total_left"] <= 0:
        _append(ws, {"repair_id": None, "root": root, "parent": parent_ident, "cls": "BUDGET", "action": action_id,
                     "verdict": "unresolved"})
        raise PeriError("REPAIR_BUDGET_EXHAUSTED", f"budget exhausted for {cls}; verdict unresolved", budget=b)

    changes = action.apply(ctx)
    rid = hashlib.sha256(f"{parent_ident}|{action_id}|{len(ledger(ws))}".encode()).hexdigest()[:10]
    entry = {"repair_id": rid, "root": root, "parent": parent_ident, "parent_kind": kind, "action": action_id,
             "cls": cls, "diagnosis_source": source, "diagnosis": diagnosis, "signals": diag["signals"],
             "changes": changes, "attempt": {"class_count": BUDGET_PER_CLASS - b["per_class_left"][cls] + 1,
                                             "total": b["used"] + 1}}
    child = _child_spec(ws, spec, changes, f"repair {action_id} of {parent_ident} ({rid})")
    root_dir = ws.root / "snapshots" / f"r-{rid}" if action_id == "E2.recompile" else ws.root / "snapshots"
    snap = compiler.compile_case(child, root_dir)
    child_man = json.loads((snap / "manifest.json").read_text())
    parent_man = json.loads((d / "manifest.json").read_text())
    entry["protected_diff"] = protected_diff(spec, parent_man, child, child_man)
    entry["scope_diff"] = scope_diff(spec, child, action.paths)
    entry["child_spec_revision"] = child["revision"]
    entry["child_snapshot"] = f"snapshot:{snap.name}" if root_dir == ws.root / "snapshots" else f"snapshot:{snap.relative_to(ws.root / 'snapshots')}"
    if entry["protected_diff"]:
        entry["verdict"] = "rejected"
        _append(ws, entry)
        raise PeriError("REPAIR_PROTECTED_DIFF", "the repair changed protected intent; nothing submitted", repair=entry)
    if entry["scope_diff"]:
        entry["verdict"] = "rejected"
        _append(ws, entry)
        raise PeriError("REPAIR_OUT_OF_SCOPE", "the repair changed numerics/env outside its declared paths", repair=entry)
    if child is not spec:
        _save_spec(ws, child)
    if action_id == "E2.recompile" and child_man["input_hash"] == parent_man["input_hash"] and \
            compiler.input_hash(compiler.snapshot_files(d)) == child_man["input_hash"]:
        entry["verdict"] = "unresolved"
        entry["reason"] = "recompilation reproduces the same input files: compiler defect, stop"
        _append(ws, entry)
        return entry
    rep = checker.check(child, snap)
    (snap / "checks.json").write_text(json.dumps(rep, indent=1) + "\n")
    entry["checks"] = {"all_required_pass": rep["all_required_pass"], "failed": rep["failed"], "unknown": rep["unknown"]}
    if not rep["all_required_pass"]:
        entry["verdict"] = "checks_failed"
        _append(ws, entry)
        return entry
    timeout = timeout_s or 3600.0
    if action.run_option == "timeout_s" and kind == "run":
        timeout = executor.read(d).get("timeout_s", 3600.0) * TIMEOUT_FACTOR
    np_ = cs.value(child, "env.mpi_ranks")
    run_id = executor.make_run_id(rep["snapshot_hash"], executor.exe_sha256(), np_)
    store = ws.store()
    parent_run = d.name if kind == "run" else None
    existing = store / run_id
    if (existing / "run.json").exists() and executor.read(existing)["state"] == "failed":
        k = 1 + len(list(store.glob(f"{run_id}.a*")))
        moved = store / f"{run_id}.a{k}"
        shutil.move(str(existing), moved)
        if parent_run == run_id:
            parent_run = moved.name
            entry["parent"] = f"run:{moved.name}"
    meta = {"parent_run_id": parent_run, "parent": entry["parent"], "repair": {k: entry[k] for k in
            ("repair_id", "action", "cls", "diagnosis_source", "changes", "protected_diff", "scope_diff")}}
    rec = executor.submit(snap, rep, store, np=np_, wait=wait, timeout_s=timeout, meta=meta, spec=child)
    entry |= {"child_run": f"run:{rec['run_id']}", "child_state": rec["state"], "child_error": rec.get("error"),
              "timeout_s": timeout, "verdict": "submitted"}
    _append(ws, entry)
    return entry
