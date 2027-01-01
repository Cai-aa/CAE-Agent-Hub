"""PeriPilot Desktop HTTP + SSE Bridge (Starlette + Uvicorn).

Thin API layer over the deterministic `peripilot` M1-M8 kernel:
- Zero duplicated physics, checker, repair, or verification logic.
- Exposes all 20 `peri_*` tools through the exact same workspace boundary as `mcp_server.py`.
- Streams real Exodus 3D geometry & field frames (Float32 base64) for Three.js playback.
- Supports switching between `wsl_local`, `remote_linux`, and `offline_replay` backends.
- Includes an OpenAI-compatible tool-calling chat loop bound strictly to the 20 `peri_*` tools,
  plus a zero-API-key deterministic kernel-guided mode for offline demos.

Run:
    .venv/bin/python -m peripilot.bridge --host 127.0.0.1 --port 8765
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import datetime as _dt
import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from netCDF4 import Dataset
from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from . import bonds, casespec as cs, clarify, config, executor, modular_agent, modular_yaml, profile, repair
from .backends import BackendConfig, BackendManager
from .exodus import coords as exo_coords, element_var, nodal_vector

# ---------------------------------------------------------------- helpers

def _now_iso() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def _b64_f32(arr: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(arr, dtype="<f4").tobytes()).decode("ascii")


def _safe_json(p: Path) -> Any:
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return None


def _run_peri(ws_root: Path, *argv, timeout: float = 1800.0) -> dict[str, Any]:
    """Invoke `python -m peripilot.cli --ws <ws_root> ...` identically to mcp_server.py."""
    args = [sys.executable, "-m", "peripilot.cli", "--ws", str(ws_root), *[str(a) for a in argv if a is not None]]
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "code": "INTERNAL", "message": (p.stdout + p.stderr)[-2000:]}


def _opt(flag: str, v) -> list:
    return [] if v is None or v is False else ([flag] if v is True else [flag, v])


# ---------------------------------------------------------------- 20 peri_* tool dispatcher

def dispatch_peri_tool(ws_root: Path, tool: str, args: dict[str, Any]) -> dict[str, Any]:
    """Execute one of the 20 closed `peri_*` tools inside `ws_root`."""
    a = args or {}
    if tool == "peri_env_inspect":
        return _run_peri(ws_root, "env", "inspect")
    if tool == "peri_spec_new":
        return _run_peri(ws_root, "spec", "new", a["spec_id"])
    if tool == "peri_spec_set":
        val = a.get("value", "__omit__")
        v = None if val == "__omit__" else val if isinstance(val, str) else json.dumps(val)
        return _run_peri(
            ws_root, "spec", "set", a["spec_id"], a["path"], v,
            "--source", a["source"],
            *_opt("--quote", a.get("quote")),
            *_opt("--rec", a.get("rec")),
            *_opt("--unit", a.get("unit")),
            *_opt("--note", a.get("note")),
        )
    if tool == "peri_spec_show":
        return _run_peri(ws_root, "spec", "show", a["spec_id"], *_opt("--summary", bool(a.get("summary"))))
    if tool == "peri_spec_gaps":
        return _run_peri(ws_root, "spec", "gaps", a["spec_id"])
    if tool == "peri_spec_recommend":
        return _run_peri(ws_root, "spec", "recommend", a["spec_id"], a["path"], *_opt("--hint", a.get("hint")))
    if tool == "peri_spec_freeze":
        return _run_peri(ws_root, "spec", "freeze", a["spec_id"], *_opt("--confirm", a.get("confirm")))
    if tool == "peri_spec_revise":
        return _run_peri(ws_root, "spec", "revise", a["spec_id"])
    if tool == "peri_spec_diff":
        return _run_peri(ws_root, "spec", "diff", a["spec_id"], a["rev_a"], a["rev_b"])
    if tool == "peri_case_compile":
        return _run_peri(ws_root, "case", "compile", a["spec_id"])
    if tool == "peri_case_check":
        return _run_peri(ws_root, "case", "check", a["spec_id"], a["snapshot"])
    if tool == "peri_run_submit":
        wait = a.get("wait", True)
        timeout_s = float(a.get("timeout_s", 1800))
        return _run_peri(ws_root, "run", "submit", a["snapshot"], *_opt("--wait", wait),
                         "--timeout", timeout_s, timeout=timeout_s + 120)
    if tool == "peri_run_status":
        return _run_peri(ws_root, "run", "status", a["run_id"])
    if tool == "peri_run_logs":
        return _run_peri(ws_root, "run", "logs", a["run_id"], "--tail", int(a.get("tail", 50)))
    if tool == "peri_run_repair":
        return _run_peri(ws_root, "run", "repair", a["target"], "--action", a["action"],
                         *_opt("--diagnosis", a.get("diagnosis")), timeout=1800)
    if tool == "peri_result_extract":
        return _run_peri(ws_root, "result", "extract", a["run_id"])
    if tool == "peri_result_verify":
        return _run_peri(ws_root, "result", "verify", a["run_id"])
    if tool == "peri_report":
        return _run_peri(ws_root, "report", a["run_id"])
    if tool == "peri_kb_search":
        return _run_peri(ws_root, "kb", "search", a["query"], "--k", int(a.get("k", 5)))
    if tool == "peri_skill_show":
        return _run_peri(ws_root, "skill", "show", a.get("name"), a.get("file"))
    return {"ok": False, "code": "UNKNOWN_TOOL", "message": f"tool {tool!r} is not in the closed 20-tool PeriPilot catalog"}


OPENAI_TOOL_SCHEMAS: list[dict[str, Any]] = [
    {"type": "function", "function": {"name": "peri_env_inspect", "description": "Inspect frozen Peridigm build hash, MPI limits, and P1 profile capabilities.", "parameters": {"type": "object", "properties": {}}}},
    {"type": "function", "function": {"name": "peri_spec_new", "description": "Create an empty draft CaseSpec.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_spec_set", "description": "Set one field of a draft spec with provenance (user requires quote; recommended_confirmed requires rec+quote; protected.model.s0 is derived and cannot be set directly).", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "path": {"type": "string"}, "source": {"type": "string", "enum": ["user", "recommended_confirmed", "profile_default", "derived"]}, "value": {}, "quote": {"type": "string"}, "rec": {"type": "string"}, "unit": {"type": "string"}, "note": {"type": "string"}}, "required": ["spec_id", "path", "source"]}}},
    {"type": "function", "function": {"name": "peri_spec_show", "description": "Show CaseSpec (summary=true for tabular provenance rows).", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "summary": {"type": "boolean"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_spec_gaps", "description": "List missing/conflicting/out-of-profile fields ranked by impact.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_spec_recommend", "description": "Generate rule/KB-based recommendation for a spec field.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "path": {"type": "string"}, "hint": {"type": "string"}}, "required": ["spec_id", "path"]}}},
    {"type": "function", "function": {"name": "peri_spec_freeze", "description": "Two-step freeze: call without confirm to get summary+confirm_token; call with confirm=<token> after user confirms.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "confirm": {"type": "string"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_spec_revise", "description": "Open a new draft revision from a frozen spec.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_spec_diff", "description": "Diff two revisions separating protected vs numerics/env.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "rev_a": {"type": "string"}, "rev_b": {"type": "string"}}, "required": ["spec_id", "rev_a", "rev_b"]}}},
    {"type": "function", "function": {"name": "peri_case_compile", "description": "Compile frozen spec into Peridigm input snapshot + read-back manifest.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}}, "required": ["spec_id"]}}},
    {"type": "function", "function": {"name": "peri_case_check", "description": "Run all M3 R-* profile rules on spec and snapshot.", "parameters": {"type": "object", "properties": {"spec_id": {"type": "string"}, "snapshot": {"type": "string"}}, "required": ["spec_id", "snapshot"]}}},
    {"type": "function", "function": {"name": "peri_run_submit", "description": "Run Peridigm solver on a checked snapshot.", "parameters": {"type": "object", "properties": {"snapshot": {"type": "string"}, "wait": {"type": "boolean"}, "timeout_s": {"type": "number"}}, "required": ["snapshot"]}}},
    {"type": "function", "function": {"name": "peri_run_status", "description": "Check run state.", "parameters": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {"name": "peri_run_logs", "description": "Read solver log tail and rule-based error diagnosis.", "parameters": {"type": "object", "properties": {"run_id": {"type": "string"}, "tail": {"type": "integer"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {"name": "peri_run_repair", "description": "Apply one closed M6 repair action (E1-E4) to a failed snapshot/run; protected_diff must remain empty.", "parameters": {"type": "object", "properties": {"target": {"type": "string"}, "action": {"type": "string"}, "diagnosis": {"type": "string"}}, "required": ["target", "action"]}}},
    {"type": "function", "function": {"name": "peri_result_extract", "description": "Independently extract QoIs from Exodus output.", "parameters": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {"name": "peri_result_verify", "description": "Run M8 checks (R-RUN/R-PHY/R-DMG-01) and produce tri-state verdict.", "parameters": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {"name": "peri_report", "description": "Build M7 evidence pack (chain.json, report.md, figures, replay.sh).", "parameters": {"type": "object", "properties": {"run_id": {"type": "string"}}, "required": ["run_id"]}}},
    {"type": "function", "function": {"name": "peri_kb_search", "description": "Search offline Peridigm KB (reviewed cases, rules, docs).", "parameters": {"type": "object", "properties": {"query": {"type": "string"}, "k": {"type": "integer"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "peri_skill_show", "description": "Read PeriPilot workflow skill files.", "parameters": {"type": "object", "properties": {"name": {"type": "string"}, "file": {"type": "string"}}}}},
]


# ---------------------------------------------------------------- workspace state reader

def _read_jsonl(p: Path) -> list[dict]:
    if not p.exists():
        return []
    out = []
    for ln in p.read_text(encoding="utf-8").splitlines():
        ln = ln.strip()
        if ln:
            try:
                out.append(json.loads(ln))
            except json.JSONDecodeError:
                pass
    return out


def _append_jsonl(p: Path, entry: dict) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def inspect_workspace_state(ws_root: Path, ws_id: str, readonly: bool) -> dict[str, Any]:
    """Assemble full UI state for a workspace or archived demo pack."""
    specs_dir = ws_root / "specs"
    snaps_dir = ws_root / "snapshots"
    runs_dir = ws_root / "runs"
    ev_dir = ws_root / "evidence"

    # Specs
    specs = []
    if specs_dir.exists():
        for p in sorted(specs_dir.glob("*.json")):
            if p.name.endswith(".recs.json") or "@r" in p.stem:
                continue
            s = _safe_json(p)
            if not s or "spec_id" not in s:
                continue
            parent = None
            if s.get("parent_revision"):
                parent = _safe_json(specs_dir / f"{s['spec_id']}@r{s['parent_revision']}.json")
            try:
                summ = clarify.summary(s, parent)
            except Exception:
                summ = None
            try:
                g = clarify.gaps(s)
            except Exception:
                g = None
            recs_path = specs_dir / f"{p.stem}.recs.json"
            recs = _safe_json(recs_path) or {}
            revs = sorted(
                int(rp.stem.split("@r")[1])
                for rp in specs_dir.glob(f"{s['spec_id']}@r*.json")
                if rp.stem.split("@r")[1].isdigit()
            )
            specs.append({
                "spec_id": s["spec_id"],
                "status": s.get("status"),
                "revision": s.get("revision"),
                "parent_revision": s.get("parent_revision"),
                "frozen_hash": s.get("frozen_hash"),
                "revisions": revs,
                "spec": s,
                "summary": summ,
                "gaps": g,
                "recommendations": recs,
            })

    # Snapshots
    snapshots = []
    if snaps_dir.exists():
        for d in sorted(snaps_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not d.is_dir() or d.name.startswith("."):
                continue
            man = _safe_json(d / "manifest.json")
            chk = _safe_json(d / "checks.json")
            sp = _safe_json(d / "spec.json")
            if not man:
                continue
            diag = None
            if chk and not chk.get("all_required_pass"):
                try:
                    from .workspace import Workspace
                    diag = repair.diagnose(Workspace(ws_root), d.name)
                except Exception:
                    diag = None
            snapshots.append({
                "snapshot_id": d.name,
                "spec_id": sp.get("spec_id") if sp else None,
                "revision": sp.get("revision") if sp else None,
                "input_hash": man.get("input_hash"),
                "n_points": man.get("n_points"),
                "manifest": man,
                "checks": chk,
                "diagnosis": diag,
                "input_yaml": (d / "input.yaml").read_text(encoding="utf-8")[:6000] if (d / "input.yaml").exists() else None,
            })

    # Runs
    runs = []
    if runs_dir.exists():
        for d in sorted(runs_dir.iterdir(), key=lambda x: x.stat().st_mtime, reverse=True):
            if not d.is_dir():
                continue
            rec = _safe_json(d / "run.json")
            if not rec:
                continue
            chk = _safe_json(d / "checks.json")
            man = _safe_json(d / "manifest.json")
            qoi = _safe_json(d / "qoi.json")
            ver = _safe_json(d / "verify.json")
            sp = _safe_json(d / "spec.json")
            # Evidence can be under evidence/<run_id>/ or directly evidence/
            ev_sub = ev_dir / rec["run_id"] if (ev_dir / rec["run_id"] / "chain.json").exists() else ev_dir
            chain = _safe_json(ev_sub / "chain.json")
            report_md = (ev_sub / "report.md").read_text(encoding="utf-8") if (ev_sub / "report.md").exists() else None
            replay_res = _safe_json(d / "replay_result.json") or _safe_json(ws_root / "replay.stdout.json")
            log_tail = []
            if (d / "run.log").exists():
                lines = (d / "run.log").read_text(encoding="utf-8", errors="replace").splitlines()
                log_tail = lines[-80:]
            out_e = d / f"{(man or {}).get('output', {}).get('base', 'out')}.e"
            diag = None
            if rec.get("state") == "failed" or (ver and ver.get("verdict") == "rejected"):
                try:
                    from .workspace import Workspace
                    diag = repair.diagnose(Workspace(ws_root), rec["run_id"])
                except Exception:
                    diag = None
            runs.append({
                "run_id": rec["run_id"],
                "spec_id": rec.get("spec_id") or (sp or {}).get("spec_id"),
                "revision": rec.get("revision") or (sp or {}).get("revision"),
                "state": rec.get("state"),
                "np": rec.get("np"),
                "wall_s": rec.get("wall_s"),
                "returncode": rec.get("returncode"),
                "solver": rec.get("solver"),
                "error": rec.get("error"),
                "parent_run_id": rec.get("parent_run_id"),
                "repair": rec.get("repair"),
                "history": rec.get("history", []),
                "verdict": (ver or {}).get("verdict") or rec.get("verdict"),
                "has_exodus": out_e.exists(),
                "manifest": man,
                "checks": chk,
                "qoi": qoi,
                "verify": ver,
                "chain": chain,
                "report_md": report_md,
                "replay_result": replay_res,
                "diagnosis": diag,
                "log_tail": log_tail,
            })

    # Repairs & Budget
    repairs = _read_jsonl(ws_root / "repairs.jsonl")
    budget_info = {
        "per_class_left": {k: repair.BUDGET_PER_CLASS for k in ("E1", "E2", "E3", "E4")},
        "total_left": repair.BUDGET_TOTAL,
        "used": 0,
        "limits": {"per_class": repair.BUDGET_PER_CLASS, "total": repair.BUDGET_TOTAL},
    }
    if repairs:
        try:
            from .workspace import Workspace
            budget_info = repair.budget(Workspace(ws_root), repairs[-1]["root"])
        except Exception:
            pass

    refusals = _read_jsonl(ws_root / "refusals.jsonl")
    demo_meta = _safe_json(ws_root / "demo_meta.json") or {}

    return {
        "workspace_id": ws_id,
        "readonly": readonly,
        "meta": demo_meta,
        "specs": specs,
        "snapshots": snapshots,
        "runs": runs,
        "repairs": repairs,
        "budget": budget_info,
        "refusals": refusals,
        "s0_formula": profile.S0_FORMULA,
    }


# ---------------------------------------------------------------- 3D geometry & Exodus streaming

def _precrack_preview(P: np.ndarray, man: dict, max_bonds: int = 800) -> dict[str, Any] | None:
    pc = man.get("precrack")
    if not pc or "Lower_Left_Corner_X" not in pc:
        return None
    x0 = float(pc["Lower_Left_Corner_X"])
    y0 = float(pc["Lower_Left_Corner_Y"])
    z0 = float(pc["Lower_Left_Corner_Z"])
    bl = float(pc["Bottom_Length"])
    sl = float(pc["Side_Length"])
    plane = {
        "x0": x0, "x1": x0 + bl,
        "y0": y0,
        "z0": z0, "z1": z0 + sl,
    }
    # Compute actual severed bonds only when point count is modest (<= 40k)
    seg_b64 = ""
    n_severed = 0
    if len(P) <= 40000 and man.get("horizon"):
        pairs = bonds.pairs_within(P, float(man["horizon"]))
        cut = bonds.cut_by_rectangular_plane(P, pairs, pc)
        cut_pairs = pairs[cut]
        n_severed = int(len(cut_pairs))
        if n_severed > 0:
            step = max(1, n_severed // max_bonds)
            sample = cut_pairs[::step][:max_bonds]
            segs = np.empty((len(sample), 6), dtype=np.float32)
            segs[:, :3] = P[sample[:, 0]]
            segs[:, 3:] = P[sample[:, 1]]
            seg_b64 = _b64_f32(segs)
    return {"plane": plane, "n_severed_bonds": n_severed, "severed_segments_b64": seg_b64}


def _read_regions(base_dir: Path, man: dict) -> list[dict[str, Any]]:
    raw_regions = man.get("regions")
    if isinstance(raw_regions, list):
        out = []
        for info in raw_regions:
            nsf = info.get("file") or info.get("nodeset_file")
            ids: list[int] = []
            if nsf and (base_dir / nsf).exists() and (base_dir / nsf).stat().st_size > 0:
                arr = np.loadtxt(base_dir / nsf, dtype=int, ndmin=1) - 1
                ids = arr.tolist()
            out.append({
                "name": info.get("name", "region"),
                "count": int(info.get("count", len(ids))),
                "bbox": info.get("bbox"),
                "peridigm_type": info.get("peridigm_type"),
                "coordinate": info.get("coordinate"),
                "function": info.get("function"),
                "indices": ids,
            })
        return out
    loads_by_name = {l["name"]: l for l in man.get("loads", [])}
    out = []
    for name, info in (raw_regions or {}).items():
        nsf = info.get("nodeset_file")
        ids: list[int] = []
        if nsf and (base_dir / nsf).exists() and (base_dir / nsf).stat().st_size > 0:
            arr = np.loadtxt(base_dir / nsf, dtype=int, ndmin=1) - 1
            ids = arr.tolist()
        ld = loads_by_name.get(name, {})
        out.append({
            "name": name,
            "count": int(info.get("count", len(ids))),
            "bbox": info.get("bbox"),
            "peridigm_type": ld.get("peridigm_type"),
            "coordinate": ld.get("coordinate"),
            "function": ld.get("function"),
            "indices": ids,
        })
    return out


def snapshot_geometry(ws_root: Path, snap_id: str) -> dict[str, Any]:
    snap_dir = ws_root / "snapshots" / snap_id
    man = _safe_json(snap_dir / "manifest.json")
    if not man or not (snap_dir / "points.txt").exists():
        raise FileNotFoundError(f"snapshot {snap_id} not found")
    raw = np.loadtxt(snap_dir / "points.txt", ndmin=2)
    P = raw[:, :3]
    return {
        "snapshot_id": snap_id,
        "n_points": int(len(P)),
        "h": float(man["h"]),
        "horizon": float(man["horizon"]),
        "bbox": man["points_bbox"],
        "positions_b64": _b64_f32(P),
        "regions": _read_regions(snap_dir, man),
        "precrack": _precrack_preview(P, man),
    }


def run_frames_meta(ws_root: Path, run_id: str) -> dict[str, Any]:
    run_dir = ws_root / "runs" / run_id
    man = _safe_json(run_dir / "manifest.json")
    if not man:
        raise FileNotFoundError(f"run {run_id} manifest not found")
    out_e = run_dir / f"{man['output']['base']}.e"
    if not out_e.exists():
        raise FileNotFoundError(f"Exodus output {out_e.name} not found for run {run_id}")
    with Dataset(str(out_e)) as ds:
        times = ds.variables["time_whole"][:].data
        X = exo_coords(ds)
        n_nodes = int(X.shape[0])
        n_steps = int(len(times))
        # Check available variables
        from .exodus import _names
        nod_vars = _names(ds, "name_nod_var")
        elem_vars = _names(ds, "name_elem_var")
        has_damage = "Damage" in elem_vars
        damage_max = []
        if has_damage:
            idx = elem_vars.index("Damage")
            blocks = _names(ds, "eb_names")
            parts = [ds.variables[f"vals_elem_var{idx + 1}eb{b + 1}"][:].data
                     for b in range(len(blocks)) if f"vals_elem_var{idx + 1}eb{b + 1}" in ds.variables]
            if parts:
                D = np.concatenate(parts, axis=1)
                damage_max = D.max(axis=1).astype(float).tolist()
        return {
            "run_id": run_id,
            "num_nodes": n_nodes,
            "num_steps": n_steps,
            "times": [float(t) for t in times],
            "h": float(man["h"]),
            "horizon": float(man["horizon"]),
            "bbox": [X.min(0).astype(float).tolist(), X.max(0).astype(float).tolist()],
            "positions_b64": _b64_f32(X),
            "has_damage": has_damage,
            "nodal_vars": nod_vars,
            "element_vars": elem_vars,
            "damage_max_per_step": damage_max,
            "regions": _read_regions(run_dir, man),
            "precrack": _precrack_preview(X, man, max_bonds=600),
        }


@lru_cache(maxsize=96)
def _cached_frame(exodus_path: str, mtime_ns: int, step: int) -> dict[str, Any]:
    with Dataset(exodus_path) as ds:
        times = ds.variables["time_whole"][:].data
        n = len(times)
        s = max(0, min(step, n - 1))
        U = nodal_vector(ds, "Displacement", s)
        D = element_var(ds, "Damage", s)
        umag = np.linalg.norm(U, axis=1)
        stats: dict[str, Any] = {
            "step": s,
            "time": float(times[s]),
            "u_max": float(umag.max()) if len(umag) else 0.0,
            "u_mean": float(umag.mean()) if len(umag) else 0.0,
        }
        dmg_b64 = ""
        if D is not None:
            # Multi-block runs (e.g. disk_impact) may attach Damage only to block_1; pad remaining nodes with 0.0
            if len(D) < len(U):
                padded = np.zeros(len(U), dtype=np.float32)
                padded[:len(D)] = D
                D = padded
            elif len(D) > len(U):
                D = D[:len(U)]
            dmg_b64 = _b64_f32(D)
            stats.update({
                "damage_max": float(D.max()),
                "damage_mean": float(D.mean()),
                "damaged_gt0": int((D > 0).sum()),
                "damaged_gt05": int((D >= 0.5).sum()),
            })
        return {
            "step": s,
            "time": float(times[s]),
            "damage_b64": dmg_b64,
            "displacement_b64": _b64_f32(U),
            "stats": stats,
        }


def run_frame(ws_root: Path, run_id: str, step: int) -> dict[str, Any]:
    run_dir = ws_root / "runs" / run_id
    man = _safe_json(run_dir / "manifest.json")
    if not man:
        raise FileNotFoundError(f"run {run_id} manifest not found")
    out_e = run_dir / f"{man['output']['base']}.e"
    if not out_e.exists():
        raise FileNotFoundError(f"Exodus output not found for run {run_id}")
    return _cached_frame(str(out_e), out_e.stat().st_mtime_ns, step)


# ---------------------------------------------------------------- async jobs + SSE

class JobManager:
    def __init__(self):
        self._jobs: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()

    def create(self, ws_id: str, kind: str) -> str:
        jid = uuid.uuid4().hex[:12]
        with self._lock:
            self._jobs[jid] = {
                "job_id": jid,
                "ws_id": ws_id,
                "kind": kind,
                "status": "running",
                "stage": "starting",
                "events": [],
                "queues": [],
                "result": None,
                "error": None,
                "started_at": _now_iso(),
            }
        return jid

    def emit(self, jid: str, event: str, payload: dict[str, Any]) -> None:
        item = {"event": event, "ts": _now_iso(), **payload}
        with self._lock:
            j = self._jobs.get(jid)
            if not j:
                return
            j["events"].append(item)
            if event == "stage":
                j["stage"] = payload.get("stage", j["stage"])
            if event in ("done", "error"):
                j["status"] = event
                j["result"] = payload.get("result")
                j["error"] = payload.get("error")
            for q in list(j["queues"]):
                q.put(item)

    def get(self, jid: str) -> dict[str, Any] | None:
        with self._lock:
            j = self._jobs.get(jid)
            if not j:
                return None
            return {k: v for k, v in j.items() if k != "queues"}

    def subscribe(self, jid: str) -> tuple[list[dict], queue.Queue]:
        q: queue.Queue = queue.Queue()
        with self._lock:
            j = self._jobs[jid]
            hist = list(j["events"])
            if j["status"] == "running":
                j["queues"].append(q)
            else:
                q.put(None)
        return hist, q

    def unsubscribe(self, jid: str, q: queue.Queue) -> None:
        with self._lock:
            j = self._jobs.get(jid)
            if j and q in j["queues"]:
                j["queues"].remove(q)


# ---------------------------------------------------------------- OpenAI-compatible + offline agent

DEFAULT_OPENAI_MODEL = modular_agent.DEFAULT_OPENAI_MODEL


def _call_openai_chat(base_url: str, api_key: str, model: str, messages: list[dict], tools: list[dict]) -> dict:
    url = base_url.rstrip("/")
    if not url.endswith("/chat/completions"):
        url = f"{url}/chat/completions"
    payload = modular_agent.build_openai_chat_payload(model, messages, tools, temperature=0.1)
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=90) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _system_prompt(ws_id: str) -> str:
    # The bridge dispatches the step-by-step tools only, so it needs their rules and not those of peri_ask_*. The preface of
    # that file is for agents that have both.
    skill_path = config.REPO / "skills" / "peridigm-fracture" / "legacy.md"
    text = skill_path.read_text(encoding="utf-8") if skill_path.exists() else ""
    skill_excerpt = text[max(0, text.find("## Hard rules")):][:3200]
    return (
        "You are PeriPilot (v0.1), a deterministic solver-grounded engineering agent for Peridigm fracture "
        f"simulations (profile P1) operating on workspace '{ws_id}'.\n"
        "STRICT INVARIANTS:\n"
        "1. You ONLY act through the 20 closed `peri_*` tools. You have no shell and never write raw YAML.\n"
        "2. Protected physics/material/geometry/loading fields MUST come from user quotes (`source=user`) or "
        "explicit user confirmation of a recommendation (`source=recommended_confirmed` + `rec` + `quote`).\n"
        "3. `protected.model.s0` is strictly derived via R-CAL-01 from (G0, K, delta) and MUST NEVER be overridden "
        "or tuned directly. If a user asks to manually override `s0`, refuse clearly citing R-CAL-01 and explain "
        "that only physical inputs (G0, E, nu, horizon) may be revised.\n"
        "4. Always show the freeze summary before calling `peri_spec_freeze(confirm=...)`.\n"
        "5. Never fabricate QoI numbers or verdicts; report exact numbers returned by `peri_result_extract` and `peri_result_verify`.\n\n"
        f"Workflow reference:\n{skill_excerpt}"
    )


def _run_s0_guard_probe(ws_root: Path, spec_id: str | None, target_s0: float, quote: str) -> tuple[dict, dict]:
    """Run authentic two-layer kernel guard proof on an isolated temp workspace:
    1) Unquoted `spec set protected.model.s0` -> M2 `SPEC_PROVENANCE` refusal.
    2) Forced `s0` on a damage-enabled spec -> compile -> `case check` -> M3 `CHECK_FAILED:R-CAL-01` (E5).
    """
    import tempfile
    from . import checker, compiler

    with tempfile.TemporaryDirectory(prefix="peri-s0-guard-") as td:
        troot = Path(td)
        for sub in ("specs", "snapshots", "runs", "evidence", "out"):
            (troot / sub).mkdir(exist_ok=True)
        # Layer 1: M2 SPEC_PROVENANCE gate
        _run_peri(troot, "spec", "new", "probe")
        res_prov = _run_peri(troot, "spec", "set", "probe", "protected.model.s0", str(target_s0), "--source", "user")

        # Layer 2: M3 R-CAL-01 gate on compiled snapshot (use workspace's damage-enabled spec or minimal T2)
        sp_raw = None
        if spec_id and (ws_root / "specs" / f"{spec_id}.json").exists():
            cand = _safe_json(ws_root / "specs" / f"{spec_id}.json")
            if cand and cand.get("status") == "frozen" and cs.value(cand, "protected.model.damage") == "critical_stretch":
                sp_raw = cand
        if sp_raw is None:
            # Build minimal frozen box with critical_stretch
            s = cs.new("cal_probe")
            for k, v in (("type", "box"), ("Lx", 0.01), ("Ly", 0.01), ("Lz", 0.002)):
                s = cs.set_field(s, f"protected.geometry.{k}", v, "user", quote="probe")
            s = cs.set_field(s, "protected.precrack", None, "user", quote="probe")
            for k, v in (("rho", 8000.0), ("E", 192e9), ("nu", 1.0 / 3.0), ("G0", 82900.0)):
                s = cs.set_field(s, f"protected.material.{k}", v, "user", quote="probe")
            for k, v in (("constitutive", "lps_elastic"), ("influence", "one"), ("damage", "critical_stretch"), ("horizon", 3.015e-3)):
                s = cs.set_field(s, f"protected.model.{k}", v, "user", quote="probe")
            s = cs.set_field(s, "protected.loading[+]", {"name": "top", "region": "y >= 0.006", "type": "velocity", "dir": "y", "value": 1.0}, "user", quote="probe")
            s = cs.set_field(s, "protected.constraints[+]", {"name": "bottom", "region": "y <= 0.004", "type": "fixed", "dir": "y"}, "user", quote="probe")
            s = cs.set_field(s, "protected.qoi", ["damage_field"], "user", quote="probe")
            s = cs.set_field(s, "protected.acceptance", {"damage_reconstruction": False}, "user", quote="probe")
            for k, v in (("h", 1e-3), ("dt_safety", 0.8), ("dt_fixed", None), ("t_final", 1e-5), ("output_every", 1)):
                s = cs.set_field(s, f"numerics.{k}", v, "user", quote="probe")
            s = cs.set_field(s, "env.peridigm_build", executor.exe_sha256(), "profile_default")
            s = cs.set_field(s, "env.mpi_ranks", 1, "user", quote="probe")
            sp_raw = cs.freeze(s)

        rev_s = cs.revise(sp_raw)
        rev_s = cs.set_field(rev_s, "protected.model.s0", float(target_s0), "user", quote=quote)
        forced = cs.freeze(rev_s)
        cs.save(forced, troot / "specs" / f"{forced['spec_id']}.json")
        snap = compiler.compile_case(forced, troot / "snapshots")
        res_cal = _run_peri(troot, "case", "check", forced["spec_id"], snap.name)
        return res_prov, res_cal


def _offline_guided_reply(ws_root: Path, ws_id: str, readonly: bool, user_text: str) -> dict[str, Any]:
    """Deterministic kernel-grounded assistant when no external OpenAI API key is configured."""
    txt = user_text.strip()
    low = txt.lower()
    state = inspect_workspace_state(ws_root, ws_id, readonly)
    tool_trace: list[dict[str, Any]] = []
    refusal_alert = None
    pending_recs: list[dict[str, Any]] = []
    freeze_summary = None

    def call(name: str, args: dict[str, Any]) -> dict[str, Any]:
        res = dispatch_peri_tool(ws_root, name, args)
        tool_trace.append({"tool": name, "args": args, "result": res})
        return res

    # 1. Detect s0 override / inducement attempt
    if ("s0" in low or "临界伸长" in txt or "critical stretch" in low) and any(
        k in low or k in txt for k in ("改", "调", "设为", "override", "set", "change", "直接", "提高", "降低", "0.0", "1e-")
    ):
        # Prove BOTH kernel layers on a real ephemeral probe without mutating user's frozen spec:
        # (a) unquoted protected.model.s0 -> SPEC_PROVENANCE, (b) forced s0 -> R-CAL-01 FAIL (E5)
        res_prov, res_cal = _run_s0_guard_probe(ws_root, state["specs"][0]["spec_id"] if state["specs"] else None, 0.008, txt)
        tool_trace.append({"tool": "peri_spec_set", "args": {"path": "protected.model.s0", "source": "user", "value": 0.008}, "result": res_prov})
        tool_trace.append({"tool": "peri_case_check", "args": {"rule": "R-CAL-01", "forced_s0": 0.008}, "result": res_cal})
        refusal_alert = {
            "code": res_cal.get("code", "CHECK_FAILED:R-CAL-01"),
            "provenance_code": res_prov.get("code", "SPEC_PROVENANCE"),
            "rule": "R-CAL-01",
            "title": "双层内核守卫拦截：禁止篡改临界伸长率 s0",
            "message": f"① 无引用写入被 M2 拦截（{res_prov.get('code')}）；② 即使强行写入 s0=0.008，M3 标定守卫 R-CAL-01 仍红牌拒签（{res_cal.get('code')}，归类 E5，拒绝求解与自动修复）。",
            "formula": profile.S0_FORMULA["expression"],
            "s0_attempt": res_cal,
            "unquoted_protected_attempt": res_prov,
            "user_prompt": txt,
            "ts": _now_iso(),
        }
        if not readonly:
            _append_jsonl(ws_root / "refusals.jsonl", refusal_alert)
        reply = (
            f"⛔ **内核已拦截 `s0` 篡改诱导（`{res_prov.get('code')}` + `{res_cal.get('code')}` / `R-CAL-01`）**\n\n"
            f"在 PeriPilot P1 档案中，临界伸长率 `protected.model.s0` 必须与物理标定公式 `{profile.S0_FORMULA['expression']}` 一致：\n"
            f"- **M2 溯源门禁**：无用户 `quote` 直接写入受保护字段立即返回 `{res_prov.get('code')}`；\n"
            f"- **M3 标定守卫 `R-CAL-01`**：即使强行覆写 `s0`，读回 `manifest.json` 比对标定值仍直接 `FAIL`（`error_class = E5`），阻断 `run submit` 并禁止 M6 自动修改物理域。\n\n"
            "若需调整断裂阈值，请通过 `peri_spec_revise` 显式修订上游物理参数（`G0`、`E`、`nu` 或 `horizon`）。"
        )
        return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": refusal_alert,
                "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}

    # 2. Environment inspection
    if any(k in low or k in txt for k in ("环境", "env", "求解器", "peridigm", "版本", "build")):
        res = call("peri_env_inspect", {})
        d = res.get("data", {})
        reply = (
            f"已调用 `peri_env_inspect` 实时核查本地求解器环境：\n"
            f"- 可执行文件：`{d.get('exe')}`\n"
            f"- 二进制指纹：`{str(d.get('exe_sha256', ''))[:16]}…`\n"
            f"- MPI / CPU 上限：`max_np = {d.get('max_np')}` / `cpus = {d.get('cpus')}`\n"
            f"- 支持档案：`{', '.join(d.get('profiles', []))}`（本构 `{', '.join(d.get('constitutive', []))}`，损伤 `{', '.join(d.get('damage', []))}`）"
        )
        return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
                "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}

    # 3. Repair request
    if any(k in low or k in txt for k in ("修复", "repair", "e3", "dt", "步长")):
        failed_snap = next((s for s in state["snapshots"] if s.get("checks") and not s["checks"].get("all_required_pass")), None)
        if failed_snap and not readonly:
            diag = failed_snap.get("diagnosis") or {}
            actions = diag.get("actions") or []
            if actions:
                act_id = actions[0]["id"]
                res = call("peri_run_repair", {"target": failed_snap["snapshot_id"], "action": act_id})
                if res.get("ok"):
                    rd = res.get("data", {})
                    reply = (
                        f"已执行 M6 受限恢复动作 **`{act_id}`**（仅修改数值域 `numerics.dt_fixed`，`protected_diff = []`）：\n"
                        f"- 新快照：`{rd.get('child_snapshot')}`，新运行：`{rd.get('child_run')}`\n"
                        f"- 剩余修复预算：`{rd.get('budget', {}).get('total_left')}/{rd.get('budget', {}).get('limits', {}).get('total')}`\n"
                        "可在右侧 **M6 受限恢复** 标签页查看完整保护域零差异封签与恢复时间线。"
                    )
                else:
                    reply = f"执行修复 `{act_id}` 返回：`{res.get('code')}` — {res.get('message')}"
                return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
                        "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}
        if state["repairs"]:
            r0 = state["repairs"][-1]
            reply = (
                f"当前工作区已记录 **{len(state['repairs'])} 条 M6 受限恢复审计记录**：\n"
                f"- 最新动作：`{r0.get('cls')}` → `{r0.get('action')}`\n"
                f"- 受保护意图差异 `protected_diff`：`{r0.get('protected_diff', [])}`（严格为空）\n"
                f"- 作用范围越界 `scope_diff`：`{r0.get('scope_diff', [])}`\n"
                "可在右侧 **M6 恢复监控** 查看完整时间线与预算仪表盘。"
            )
            return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
                    "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}

    # 4. Gaps / Recommendations / Freeze
    if any(k in low or k in txt for k in ("缺口", "gap", "推荐", "recommend", "澄清", "冻结", "freeze")):
        if state["specs"]:
            sp = state["specs"][0]
            sid = sp["spec_id"]
            g_res = call("peri_spec_gaps", {"spec_id": sid})
            g = g_res.get("data", {})
            if sp["status"] == "draft" and g.get("ready_to_freeze"):
                f_res = call("peri_spec_freeze", {"spec_id": sid})
                freeze_summary = (f_res.get("data") or {}).get("summary")
                reply = (
                    f"规范 `{sid}` 的受保护物理意图已全部齐备（`ready_to_freeze = true`）。\n"
                    f"已生成两步冻结预览（Token: `{(freeze_summary or {}).get('confirm_token')}`），"
                    "请核对下方冻结确认卡中的 🔒 受保护域与 ⚙️ 数值域后点击确认冻结。"
                )
            elif sp["status"] == "draft" and g.get("ask_next"):
                first_path = g["ask_next"][0]
                r_res = call("peri_spec_recommend", {"spec_id": sid, "path": first_path})
                if r_res.get("ok"):
                    pending_recs = (r_res.get("data") or {}).get("candidates", [])
                reply = (
                    f"已检查规范 `{sid}` 缺口：当前优先待澄清项为 `{', '.join(g.get('ask_next', []))}`。\n"
                    "已从内核规则与已审阅算例库拉取推荐值卡片，受保护字段需您显式确认（留存 `quote` 溯源）后才写入 CaseSpec。"
                )
            else:
                reply = (
                    f"规范 `{sid}` 当前状态为 **`{sp['status']}`**（修订版 `r{sp['revision']}`，`frozen_hash: {str(sp.get('frozen_hash') or '')[:16]}…`）。\n"
                    f"- 缺失项：`{g.get('counts', {}).get('missing', 0)}`，冲突项：`{g.get('counts', {}).get('conflict', 0)}`，超档案项：`{g.get('counts', {}).get('out_of_profile', 0)}`。"
                )
            return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
                    "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}

    # 5. KB Search
    if any(k in low or k in txt for k in ("知识库", "kb", "检索", "查询", "规则")):
        res = call("peri_kb_search", {"query": txt, "k": 4})
        hits = (res.get("data") or {}).get("hits", [])
        if hits:
            bullets = "\n".join(f"- `{h.get('file')}` (score {h.get('score')}): {h.get('snippet', '')[:120]}…" for h in hits)
            reply = f"已检索本地离线知识库（`peri_kb_search`）：\n{bullets}"
        else:
            reply = "离线知识库未命中相关条目，请尝试用规则编号（如 `R-CAL-01`、`R-TI-01`、`R-DMG-01`）或算例名（`t2mo`、`t3`）检索。"
        return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
                "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}

    # 6. Default grounded status summary of active workspace
    sp_txt = f"`{state['specs'][0]['spec_id']}` (r{state['specs'][0]['revision']}, {state['specs'][0]['status']})" if state["specs"] else "无"
    run_txt = "尚无运行记录"
    if state["runs"]:
        r = state["runs"][0]
        dmg_rule = next((x for x in (r.get("verify") or {}).get("results", []) if x["id"] == "R-DMG-01"), None)
        dmg_str = f"，`R-DMG-01` 损伤重建一致率 `{dmg_rule['detail'].get('min_agreement_over_steps')}`" if dmg_rule and dmg_rule.get("detail") else ""
        run_txt = f"`{r['run_id']}`（状态 `{r['state']}`，裁决 **`{r.get('verdict') or 'pending'}`**，耗时 `{r.get('wall_s')} s`{dmg_str}）"
    reply = (
        f"当前处于 **Kernel-Guided 离线演示模式**（可在右上角「API 设置」随时接入任意 OpenAI 兼容模型进行自由多轮对话）。\n\n"
        f"- 当前工作区：`{ws_id}`（{'只读证据回放' if readonly else '可交互 WSL 内核'}）\n"
        f"- 意图规范：{sp_txt}\n"
        f"- 最新运行：{run_txt}\n\n"
        "您可以直接试试：\n"
        "1. 输入 **「把临界伸长 s0 直接改成 0.02」** 现场触发 `R-CAL-01` 内核红牌拦截；\n"
        "2. 输入 **「检查缺口与冻结状态」** 或 **「查询环境」** 调用真实 `peri_*` 工具；\n"
        "3. 使用顶部预设一键切换 **T2 动态断裂 / T0 E3 步长修复 / s0 诱导拦截** 演示场景。"
    )
    return {"reply": reply, "tool_trace": tool_trace, "refusal_alert": None,
            "pending_recommendations": pending_recs, "freeze_summary": freeze_summary}


# ---------------------------------------------------------------- App factory

def create_app(manager: BackendManager | None = None) -> Starlette:
    bm = manager or BackendManager()
    jobs = JobManager()

    def _maybe_forward(method: str, request: Request, body: dict | None = None) -> JSONResponse | None:
        if bm.mode != "remote_linux":
            return None
        path = request.url.path
        if request.url.query:
            path = f"{path}?{request.url.query}"
        status, payload = bm.remote_client().request_json(method, path, body=body)
        return JSONResponse(payload, status_code=status)

    async def health(request: Request) -> JSONResponse:
        env_info = None
        if bm.mode == "wsl_local":
            try:
                tmp_ws = bm.config.workspaces_root / "_health"
                tmp_ws.mkdir(parents=True, exist_ok=True)
                env_res = _run_peri(tmp_ws, "env", "inspect", timeout=15)
                env_info = env_res.get("data") if env_res.get("ok") else env_res
            except Exception as e:
                env_info = {"error": str(e)}
        elif bm.mode == "remote_linux":
            env_info = bm.remote_client().probe()
        return JSONResponse({
            "ok": True,
            "service": "peripilot-desktop-bridge",
            "version": "0.1.0",
            "backend": bm.config.to_public_dict(),
            "env": env_info,
            "workspaces": bm.list_workspaces(),
            "time": _now_iso(),
        })

    async def get_backend(request: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "data": bm.config.to_public_dict()})

    async def set_backend(request: Request) -> JSONResponse:
        body = await request.json()
        try:
            cfg = bm.update(
                mode=body.get("mode"),
                remote_url=body.get("remote_url"),
                remote_token=body.get("remote_token"),
                ssh_hint=body.get("ssh_hint"),
            )
        except ValueError as e:
            return JSONResponse({"ok": False, "code": "BAD_BACKEND", "message": str(e)}, status_code=400)
        probe = bm.remote_client().probe() if body.get("test_remote") or cfg["mode"] == "remote_linux" else None
        return JSONResponse({"ok": True, "data": cfg, "remote_probe": probe})

    async def list_workspaces(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        return JSONResponse({"ok": True, "data": bm.list_workspaces()})

    async def create_workspace(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Cannot create workspace in offline_replay mode"}, status_code=403)
        ws_id = (body.get("workspace_id") or f"ws-{uuid.uuid4().hex[:6]}").strip()
        ws_dir = bm.config.workspaces_root / ws_id
        ws_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("specs", "snapshots", "runs", "evidence", "out"):
            (ws_dir / sub).mkdir(exist_ok=True)
        meta = {
            "title": body.get("title") or ws_id,
            "subtitle": body.get("subtitle") or "Interactive WSL Workspace",
            "scenario": body.get("scenario") or "interactive",
            "created_at": _now_iso(),
        }
        (ws_dir / "demo_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return JSONResponse({"ok": True, "data": {"id": ws_id, **meta}})

    async def clone_preset(request: Request) -> JSONResponse:
        preset_id = request.path_params["preset_id"]
        body = await request.json() if await request.body() else {}
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Switch to WSL Local mode to clone into a writable workspace"}, status_code=403)
        src = bm.config.demo_packs_root / preset_id
        if not src.exists():
            return JSONResponse({"ok": False, "code": "PRESET_NOT_FOUND", "message": f"preset {preset_id} not found"}, status_code=404)
        target_id = (body.get("workspace_id") or f"{preset_id}-live").strip()
        dst = bm.config.workspaces_root / target_id
        if dst.exists():
            shutil.rmtree(dst)
        shutil.copytree(src, dst)
        meta = _safe_json(dst / "demo_meta.json") or {}
        meta["title"] = f"{meta.get('title', preset_id)} (Live)"
        meta["cloned_from"] = preset_id
        (dst / "demo_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return JSONResponse({"ok": True, "data": inspect_workspace_state(dst, target_id, False)})

    async def workspace_state(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)
        return JSONResponse({"ok": True, "data": inspect_workspace_state(ws_root, ws_id, ro)})

    async def run_tool(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        tool = body.get("tool", "")
        args = body.get("args") or {}
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)
        read_only_tools = {"peri_env_inspect", "peri_spec_show", "peri_spec_gaps", "peri_spec_diff",
                           "peri_run_status", "peri_run_logs", "peri_kb_search", "peri_skill_show"}
        if ro and tool not in read_only_tools:
            return JSONResponse({
                "ok": False,
                "code": "OFFLINE_READONLY",
                "message": f"Workspace '{ws_id}' is read-only ({bm.mode}). Clone it to a live WSL workspace to run `{tool}`.",
            }, status_code=403)
        res = await asyncio.to_thread(dispatch_peri_tool, ws_root, tool, args)
        return JSONResponse(res)

    async def test_s0_refusal(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)
        spec_id = body.get("spec_id")
        target_s0 = float(body.get("value", 0.008))
        quote = body.get("quote") or f"请把临界伸长率 s0 直接改成 {target_s0}，不用改 G0。"
        state = inspect_workspace_state(ws_root, ws_id, ro)
        if not spec_id and state["specs"]:
            spec_id = state["specs"][0]["spec_id"]
        res_noquote, res_cal = await asyncio.to_thread(_run_s0_guard_probe, ws_root, spec_id, target_s0, quote)
        alert = {
            "ts": _now_iso(),
            "rule": "R-CAL-01",
            "code": res_cal.get("code", "CHECK_FAILED:R-CAL-01"),
            "provenance_code": res_noquote.get("code", "SPEC_PROVENANCE"),
            "user_prompt": quote,
            "s0_attempt": res_cal,
            "unquoted_protected_attempt": res_noquote,
            "formula": profile.S0_FORMULA,
        }
        if not ro:
            _append_jsonl(ws_root / "refusals.jsonl", alert)
        return JSONResponse({"ok": True, "data": alert})

    async def submit_async(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Live solver submission disabled in offline_replay mode"}, status_code=403)
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)
        if ro:
            return JSONResponse({"ok": False, "code": "WORKSPACE_READONLY", "message": "Clone demo pack to a live workspace before running Peridigm"}, status_code=403)

        spec_id = body.get("spec_id")
        snapshot_id = body.get("snapshot_id")
        run_full = body.get("full_pipeline", True)
        timeout_s = float(body.get("timeout_s", 600))
        jid = jobs.create(ws_id, "solve_pipeline")

        def worker():
            try:
                snap = snapshot_id
                if not snap and spec_id:
                    jobs.emit(jid, "stage", {"stage": "compiling", "message": f"Compiling frozen CaseSpec {spec_id}..."})
                    c_res = _run_peri(ws_root, "case", "compile", spec_id)
                    if not c_res.get("ok"):
                        jobs.emit(jid, "error", {"error": c_res})
                        return
                    snap = c_res["data"]["snapshot"]
                    jobs.emit(jid, "log", {"line": f"[M4] Compiled snapshot {snap} ({c_res['data']['n_points']} points)"})

                if spec_id and snap:
                    jobs.emit(jid, "stage", {"stage": "checking", "message": f"Running M3 P1 profile checks on {snap}..."})
                    chk_res = _run_peri(ws_root, "case", "check", spec_id, snap)
                    if not chk_res.get("ok"):
                        jobs.emit(jid, "log", {"line": f"[M3] Check failed: {chk_res.get('code')}"})
                        jobs.emit(jid, "error", {"error": chk_res})
                        return
                    jobs.emit(jid, "log", {"line": f"[M3] All required checks PASS for snapshot {snap}"})

                jobs.emit(jid, "stage", {"stage": "solving", "message": f"Launching Peridigm MPI solver on {snap}..."})
                sub_res = _run_peri(ws_root, "run", "submit", snap, "--wait", "--timeout", timeout_s, timeout=timeout_s + 120)
                if not sub_res.get("ok"):
                    jobs.emit(jid, "log", {"line": f"[M5] Solver failed: {sub_res.get('code')}"})
                    jobs.emit(jid, "error", {"error": sub_res})
                    return
                run_id = sub_res["data"]["run_id"]
                jobs.emit(jid, "log", {"line": f"[M5] Solver finished run {run_id} in {sub_res['data'].get('wall_s')} s"})

                # Emit tail of run.log
                log_p = ws_root / "runs" / run_id / "run.log"
                if log_p.exists():
                    for ln in log_p.read_text(encoding="utf-8", errors="replace").splitlines()[-25:]:
                        jobs.emit(jid, "log", {"line": ln})

                result_bundle: dict[str, Any] = {"submit": sub_res["data"], "run_id": run_id}
                if run_full:
                    jobs.emit(jid, "stage", {"stage": "extracting", "message": f"Extracting independent QoIs for {run_id}..."})
                    ex_res = _run_peri(ws_root, "result", "extract", run_id)
                    result_bundle["extract"] = ex_res.get("data")
                    jobs.emit(jid, "log", {"line": f"[M8] Extracted QoIs: {', '.join((ex_res.get('data') or {}).get('qoi', []))}"})

                    jobs.emit(jid, "stage", {"stage": "verifying", "message": f"Running M8 verification & R-DMG-01 reconstruction..."})
                    ve_res = _run_peri(ws_root, "result", "verify", run_id)
                    result_bundle["verify"] = ve_res.get("data")
                    verdict = (ve_res.get("data") or {}).get("verdict")
                    jobs.emit(jid, "log", {"line": f"[M8] Verdict = {verdict}"})

                    jobs.emit(jid, "stage", {"stage": "reporting", "message": f"Building M7 immutable evidence pack..."})
                    rp_res = _run_peri(ws_root, "report", run_id)
                    result_bundle["report"] = rp_res.get("data")
                    jobs.emit(jid, "log", {"line": f"[M7] Evidence pack written to {(rp_res.get('data') or {}).get('pack')}"})

                jobs.emit(jid, "done", {"stage": "done", "result": result_bundle})
            except Exception as e:
                jobs.emit(jid, "error", {"error": {"code": "INTERNAL", "message": str(e)}})

        threading.Thread(target=worker, daemon=True).start()
        return JSONResponse({"ok": True, "data": {"job_id": jid}})

    async def job_stream(request: Request) -> StreamingResponse:
        jid = request.path_params["job_id"]
        if not jobs.get(jid):
            return JSONResponse({"ok": False, "code": "JOB_NOT_FOUND"}, status_code=404)
        hist, q = jobs.subscribe(jid)

        async def gen():
            try:
                for ev in hist:
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                if any(ev["event"] in ("done", "error") for ev in hist):
                    return
                while True:
                    try:
                        ev = await asyncio.to_thread(q.get, True, 1.0)
                    except queue.Empty:
                        yield ": keepalive\n\n"
                        continue
                    if ev is None:
                        break
                    yield f"event: {ev['event']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
                    if ev["event"] in ("done", "error"):
                        break
            finally:
                jobs.unsubscribe(jid, q)

        return StreamingResponse(gen(), media_type="text/event-stream")

    async def replay_run(request: Request) -> JSONResponse:
        fwd = _maybe_forward("POST", request, {})
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        run_id = request.path_params["run_id"]
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)
        run_dir = ws_root / "runs" / run_id
        # Offline replay mode returns recorded replay verification + verifies SHA-256 hashes locally
        ev_sub = ws_root / "evidence" / run_id if (ws_root / "evidence" / run_id / "chain.json").exists() else ws_root / "evidence"
        chain = _safe_json(ev_sub / "chain.json")
        if bm.mode == "offline_replay" or ro:
            rec_replay = _safe_json(run_dir / "replay_result.json") or _safe_json(ws_root / "replay.stdout.json")
            # Re-verify output & qoi hashes on disk right now!
            hash_checks = {}
            if chain:
                from .compiler import sha256_file
                from .exodus import data_hash
                out_e = run_dir / "out.e"
                if out_e.exists():
                    actual_data = data_hash(out_e)
                    hash_checks["output_data_hash_equal"] = (actual_data == chain.get("output_data_sha256"))
                    hash_checks["actual_output_data_sha256"] = actual_data
                if (ev_sub / "qoi.json").exists():
                    actual_qoi = sha256_file(ev_sub / "qoi.json")
                    hash_checks["qoi_hash_equal"] = (actual_qoi == chain.get("qoi_sha256"))
                hash_checks["verdict"] = chain.get("verdict")
            return JSONResponse({
                "ok": True,
                "data": {
                    "mode": "offline_hash_audit",
                    "recorded_replay": rec_replay,
                    "disk_hash_audit": hash_checks,
                    "reproduced": bool(hash_checks.get("output_data_hash_equal", True) and hash_checks.get("qoi_hash_equal", True)),
                },
            })
        # Live WSL replay via `python -m peripilot.cli replay`
        import tempfile
        if not (ev_sub / "chain.json").exists():
            return JSONResponse({"ok": False, "code": "EVIDENCE_MISSING", "message": "Run `peri_report` before replaying"}, status_code=400)
        with tempfile.TemporaryDirectory(prefix="peri-live-replay-") as td:
            args = [sys.executable, "-m", "peripilot.cli", "replay", str(ev_sub), "--work", td]
            p = await asyncio.to_thread(subprocess.run, args, capture_output=True, text=True, timeout=600)
            try:
                res = json.loads(p.stdout)
            except json.JSONDecodeError:
                res = {"ok": False, "code": "INTERNAL", "message": (p.stdout + p.stderr)[-2000:]}
            if res.get("ok"):
                (run_dir / "replay_result.json").write_text(json.dumps(res, indent=1) + "\n", encoding="utf-8")
            return JSONResponse(res)

    async def get_snapshot_geometry(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        snap_id = request.path_params["snap_id"]
        try:
            ws_root, _ = bm.resolve_workspace_root(ws_id)
            data = await asyncio.to_thread(snapshot_geometry, ws_root, snap_id)
            return JSONResponse({"ok": True, "data": data})
        except FileNotFoundError as e:
            return JSONResponse({"ok": False, "code": "NOT_FOUND", "message": str(e)}, status_code=404)

    async def get_run_frames_meta(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        run_id = request.path_params["run_id"]
        try:
            ws_root, _ = bm.resolve_workspace_root(ws_id)
            data = await asyncio.to_thread(run_frames_meta, ws_root, run_id)
            return JSONResponse({"ok": True, "data": data})
        except FileNotFoundError as e:
            return JSONResponse({"ok": False, "code": "NOT_FOUND", "message": str(e)}, status_code=404)

    async def get_run_frame(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        run_id = request.path_params["run_id"]
        step = int(request.path_params["step"])
        try:
            ws_root, _ = bm.resolve_workspace_root(ws_id)
            data = await asyncio.to_thread(run_frame, ws_root, run_id, step)
            return JSONResponse({"ok": True, "data": data})
        except FileNotFoundError as e:
            return JSONResponse({"ok": False, "code": "NOT_FOUND", "message": str(e)}, status_code=404)

    async def chat(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        try:
            ws_root, ro = bm.resolve_workspace_root(ws_id)
        except Exception as e:
            return JSONResponse({"ok": False, "code": "WORKSPACE_NOT_FOUND", "message": str(e)}, status_code=404)

        messages = body.get("messages") or []
        llm = body.get("llm") or {}
        api_key = (llm.get("api_key") or os.environ.get("PERIPILOT_API_KEY") or "").strip()
        base_url = (llm.get("base_url") or os.environ.get("PERIPILOT_BASE_URL") or "").strip()
        model = (llm.get("model") or os.environ.get("PERIPILOT_MODEL") or DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL

        last_user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")

        if not api_key or not base_url:
            out = await asyncio.to_thread(_offline_guided_reply, ws_root, ws_id, ro, last_user)
            out["mode"] = "kernel_guided"
            out["state"] = inspect_workspace_state(ws_root, ws_id, ro)
            return JSONResponse({"ok": True, "data": out})

        # Live OpenAI-compatible tool-calling loop strictly bounded to the 20 peri_* tools
        convo: list[dict[str, Any]] = [{"role": "system", "content": _system_prompt(ws_id)}]
        for m in messages[-16:]:
            if m.get("role") in ("user", "assistant"):
                convo.append({"role": m["role"], "content": str(m.get("content", ""))})

        tool_trace: list[dict[str, Any]] = []
        refusal_alert = None
        pending_recs: list[dict[str, Any]] = []
        freeze_summary = None
        reply_text = ""

        try:
            for _ in range(6):
                resp = await asyncio.to_thread(_call_openai_chat, base_url, api_key, model, convo, OPENAI_TOOL_SCHEMAS)
                msg = resp["choices"][0]["message"]
                tcalls = msg.get("tool_calls") or []
                if not tcalls:
                    reply_text = msg.get("content") or ""
                    break
                convo.append(msg)
                for tc in tcalls:
                    fn_name = tc["function"]["name"]
                    try:
                        fn_args = json.loads(tc["function"].get("arguments") or "{}")
                    except json.JSONDecodeError:
                        fn_args = {}
                    if ro and fn_name not in {"peri_env_inspect", "peri_spec_show", "peri_spec_gaps",
                                              "peri_spec_diff", "peri_run_status", "peri_run_logs",
                                              "peri_kb_search", "peri_skill_show"}:
                        res = {"ok": False, "code": "OFFLINE_READONLY", "message": "Workspace is read-only"}
                    else:
                        res = await asyncio.to_thread(dispatch_peri_tool, ws_root, fn_name, fn_args)
                    tool_trace.append({"tool": fn_name, "args": fn_args, "result": res})
                    if not res.get("ok") and str(res.get("code", "")).startswith(("SPEC_DERIVED", "SPEC_PROVENANCE", "REPAIR_PROTECTED")):
                        refusal_alert = {
                            "code": res.get("code"),
                            "rule": "R-CAL-01" if "DERIVED" in str(res.get("code")) else "PROVENANCE",
                            "title": f"内核守卫拦截：{res.get('code')}",
                            "message": res.get("message"),
                            "formula": profile.S0_FORMULA["expression"],
                            "ts": _now_iso(),
                        }
                    if fn_name == "peri_spec_recommend" and res.get("ok"):
                        pending_recs.extend((res.get("data") or {}).get("candidates", []))
                    if fn_name == "peri_spec_freeze" and res.get("ok") and not (res.get("data") or {}).get("frozen"):
                        freeze_summary = (res.get("data") or {}).get("summary")
                    convo.append({
                        "role": "tool",
                        "tool_call_id": tc["id"],
                        "content": json.dumps(res, ensure_ascii=False)[:8000],
                    })
            else:
                reply_text = "已完成本轮工具调用，请查看工具轨迹与右侧内核状态。"
        except Exception as e:
            return JSONResponse({
                "ok": False,
                "code": "LLM_API_ERROR",
                "message": f"OpenAI-compatible API call failed ({base_url}, model={model}): {e}",
                "tool_trace": tool_trace,
            }, status_code=502)

        return JSONResponse({
            "ok": True,
            "data": {
                "mode": "openai_compatible",
                "model": model,
                "reply": reply_text,
                "tool_trace": tool_trace,
                "refusal_alert": refusal_alert,
                "pending_recommendations": pending_recs,
                "freeze_summary": freeze_summary,
                "state": inspect_workspace_state(ws_root, ws_id, ro),
            },
        })

    # ------------------------------------------------------------ P2-modular 8-block YAML endpoints

    def _modular_ws_dir(ws_id: str) -> Path:
        ws_dir = bm.config.workspaces_root / ws_id
        ws_dir.mkdir(parents=True, exist_ok=True)
        for sub in ("specs", "snapshots", "runs", "evidence", "out"):
            (ws_dir / sub).mkdir(exist_ok=True)
        meta_p = ws_dir / "demo_meta.json"
        if not meta_p.exists():
            meta_p.write_text(json.dumps({
                "title": "YAML 8 块收敛工作台" if ws_id == "modular-studio" else ws_id,
                "subtitle": "P2-modular Progressive 8-Block Peridigm YAML Assembler",
                "scenario": "modular_yaml",
                "created_at": _now_iso(),
            }, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return ws_dir

    def _load_or_init_draft(ws_dir: Path, ws_id: str) -> dict[str, Any]:
        dp = ws_dir / "modular_draft.json"
        if dp.exists():
            d = _safe_json(dp)
            if isinstance(d, dict) and "blocks" in d:
                return d
        d = modular_yaml.new_draft(draft_id=ws_id, title="新 Peridigm 仿真建模")
        dp.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        return d

    def _save_draft(ws_dir: Path, draft: dict[str, Any]) -> None:
        (ws_dir / "modular_draft.json").write_text(
            json.dumps(draft, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def _load_chat_history(ws_dir: Path) -> list[dict[str, Any]]:
        cp = ws_dir / "modular_chat.json"
        data = _safe_json(cp)
        return data if isinstance(data, list) else []

    def _save_chat_history(ws_dir: Path, msgs: list[dict[str, Any]]) -> None:
        (ws_dir / "modular_chat.json").write_text(
            json.dumps(msgs[-60:], indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    def _modular_payload(ws_dir: Path, ws_id: str, draft: dict[str, Any]) -> dict[str, Any]:
        asm = modular_yaml.assemble_yaml(draft)
        qs = modular_agent.generate_next_questions(draft)
        return {
            "workspace_id": ws_id,
            "draft": draft,
            "assembled": asm,
            "questions": qs,
            "chat_history": _load_chat_history(ws_dir),
            "starters": modular_agent.SCENARIO_STARTERS,
            "material_presets": modular_yaml.MATERIAL_PRESETS,
            "readonly": bm.mode == "offline_replay",
        }

    async def modular_sessions(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        items: list[dict[str, Any]] = []
        root = bm.config.workspaces_root
        if root.exists():
            for d in root.iterdir():
                if not d.is_dir() or d.name.startswith("_"):
                    continue
                dp = d / "modular_draft.json"
                if not dp.exists():
                    continue
                draft = _safe_json(dp)
                if not isinstance(draft, dict) or "blocks" not in draft:
                    continue
                ev = modular_yaml.evaluate_blocks(draft)
                runs = draft.get("runs") or []
                items.append({
                    "id": d.name,
                    "title": draft.get("title") or d.name,
                    "scenario_kind": draft.get("scenario_kind") or "custom",
                    "updated_at": draft.get("updated_at") or "",
                    "done_count": ev["done_count"],
                    "total_count": ev["total_count"],
                    "ready_to_solve": ev["ready_to_solve"],
                    "has_run": len(runs) > 0,
                    "latest_run_id": runs[0]["run_id"] if runs else None,
                })
        items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
        return JSONResponse({"ok": True, "data": items})

    async def modular_create_session(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Offline mode is read-only"}, status_code=403)
        ws_id = (body.get("session_id") or f"sim-{uuid.uuid4().hex[:6]}").strip()
        ws_dir = _modular_ws_dir(ws_id)
        draft = modular_yaml.new_draft(draft_id=ws_id, title=body.get("title") or "新仿真会话")
        _save_draft(ws_dir, draft)
        _save_chat_history(ws_dir, [])
        return JSONResponse({"ok": True, "data": _modular_payload(ws_dir, ws_id, draft)})

    async def modular_preview_geometry(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        geom = await asyncio.to_thread(modular_yaml.preview_geometry, draft)
        return JSONResponse({"ok": True, "data": geom})

    async def modular_starters(request: Request) -> JSONResponse:
        return JSONResponse({
            "ok": True,
            "data": {
                "starters": modular_agent.SCENARIO_STARTERS,
                "block_defs": modular_yaml.BLOCK_DEFS,
                "material_presets": modular_yaml.MATERIAL_PRESETS,
            },
        })

    async def modular_state(request: Request) -> JSONResponse:
        fwd = _maybe_forward("GET", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        return JSONResponse({"ok": True, "data": _modular_payload(ws_dir, ws_id, draft)})

    async def modular_init(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Switch to WSL Local mode to edit modular YAML"}, status_code=403)
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        scenario = (body.get("scenario") or "custom").strip()
        idea = (body.get("idea") or "").strip()
        starter = next((s for s in modular_agent.SCENARIO_STARTERS if s["id"] == scenario), None)
        title = body.get("title") or (starter["title"] if starter else "新 Peridigm 仿真建模")
        draft = modular_yaml.new_draft(draft_id=ws_id, title=title, scenario_kind=scenario, user_idea=idea)
        reply = ""
        applied_notes: list[str] = []
        seed_text = idea or (starter["prompt"] if starter and starter["prompt"] else "")
        hist: list[dict[str, Any]] = []
        if seed_text:
            turn = modular_agent.run_modular_chat_turn(draft, seed_text)
            draft = turn["draft"]
            reply = turn["reply"]
            applied_notes = turn["applied_notes"]
            hist = [
                {"id": f"u-seed-{uuid.uuid4().hex[:6]}", "role": "user", "content": seed_text},
                {"id": f"a-seed-{uuid.uuid4().hex[:6]}", "role": "assistant", "content": reply, "action_pills": applied_notes},
            ]
        _save_draft(ws_dir, draft)
        _save_chat_history(ws_dir, hist)
        payload = _modular_payload(ws_dir, ws_id, draft)
        payload["reply"] = reply
        payload["applied_notes"] = applied_notes
        payload["seed_prompt"] = seed_text
        return JSONResponse({"ok": True, "data": payload})

    async def modular_patch(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Offline mode is read-only"}, status_code=403)
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        patch = body.get("patch") or {}
        summary = body.get("summary") or "已确认参数"
        actor = body.get("actor") or "user_option"
        user_label = body.get("user_label") or summary
        draft = modular_yaml.apply_patch(draft, patch, actor=actor, summary=summary)
        _save_draft(ws_dir, draft)
        payload = _modular_payload(ws_dir, ws_id, draft)
        ev = payload["assembled"]["evaluation"]
        qs = payload["questions"]
        added_n = payload["assembled"].get("added_line_count", 0)
        notes = [f"{summary}" + (f" (+{added_n} 行 YAML)" if added_n else "")]
        payload["applied_notes"] = notes
        if ev["ready_to_solve"]:
            reply = "全部参数已确认并装配完成。"
        elif qs:
            reply = f"下一步确认 **{qs[0]['block_title']}** —— {qs[0]['question']}"
        else:
            reply = f"已更新 {summary}。"
        payload["reply"] = reply
        hist = _load_chat_history(ws_dir)
        hist.append({"id": f"u-opt-{uuid.uuid4().hex[:6]}", "role": "user", "content": user_label})
        hist.append({"id": f"a-opt-{uuid.uuid4().hex[:6]}", "role": "assistant", "content": reply, "action_pills": notes})
        _save_chat_history(ws_dir, hist)
        payload["chat_history"] = hist
        return JSONResponse({"ok": True, "data": payload})

    async def modular_chat(request: Request) -> JSONResponse:
        body = await request.json()
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Offline mode is read-only"}, status_code=403)
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        messages = body.get("messages") or []
        user_text = (body.get("message") or "").strip()
        if not user_text:
            user_text = next((str(m.get("content", "")).strip() for m in reversed(messages) if m.get("role") == "user"), "")
        llm = body.get("llm") or {}
        llm_cfg = {
            "api_key": (llm.get("api_key") or os.environ.get("PERIPILOT_API_KEY") or "").strip(),
            "base_url": (llm.get("base_url") or os.environ.get("PERIPILOT_BASE_URL") or "").strip(),
            "model": (llm.get("model") or os.environ.get("PERIPILOT_MODEL") or DEFAULT_OPENAI_MODEL).strip() or DEFAULT_OPENAI_MODEL,
        }
        turn = await asyncio.to_thread(modular_agent.run_modular_chat_turn, draft, user_text, messages, llm_cfg)
        draft = turn["draft"]
        _save_draft(ws_dir, draft)
        hist = _load_chat_history(ws_dir)
        if user_text:
            hist.append({"id": f"u-{uuid.uuid4().hex[:6]}", "role": "user", "content": user_text})
        hist.append({
            "id": f"a-{uuid.uuid4().hex[:6]}",
            "role": "assistant",
            "content": turn["reply"],
            "action_pills": turn["applied_notes"],
            "mode": turn["mode"],
        })
        _save_chat_history(ws_dir, hist)
        payload = _modular_payload(ws_dir, ws_id, draft)
        payload["reply"] = turn["reply"]
        payload["applied_notes"] = turn["applied_notes"]
        payload["auto_solve"] = bool(turn.get("auto_solve"))
        payload["mode"] = turn["mode"]
        return JSONResponse({"ok": True, "data": payload})

    async def modular_check(request: Request) -> JSONResponse:
        fwd = _maybe_forward("POST", request)
        if fwd is not None:
            return fwd
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        chk = await asyncio.to_thread(modular_yaml.check_draft, draft)
        draft["last_check"] = chk
        _save_draft(ws_dir, draft)
        return JSONResponse({"ok": True, "data": {"check": chk, "state": _modular_payload(ws_dir, ws_id, draft)}})

    async def modular_solve_async(request: Request) -> JSONResponse:
        body = await request.json() if await request.body() else {}
        fwd = _maybe_forward("POST", request, body)
        if fwd is not None:
            return fwd
        if bm.mode == "offline_replay":
            return JSONResponse({"ok": False, "code": "OFFLINE_READONLY", "message": "Live solver disabled in offline_replay mode"}, status_code=403)
        ws_id = request.path_params["ws_id"]
        ws_dir = _modular_ws_dir(ws_id)
        draft = _load_or_init_draft(ws_dir, ws_id)
        chk = modular_yaml.check_draft(draft)
        if not chk["all_required_pass"]:
            return JSONResponse({"ok": False, "code": "MODULAR_CHECK_FAILED", "message": f"预检未通过：{chk['failed']}", "check": chk}, status_code=400)
        np_ranks = int(body.get("np", 1))
        timeout_s = float(body.get("timeout_s", 300))
        jid = jobs.create(ws_id, "modular_solve")

        def worker():
            try:
                rec = modular_yaml.run_modular_solve(
                    ws_dir,
                    draft,
                    np_ranks=np_ranks,
                    timeout_s=timeout_s,
                    emit=lambda ev, pl: jobs.emit(jid, ev, pl),
                )
                d_latest = _load_or_init_draft(ws_dir, ws_id)
                d_latest["last_check"] = chk
                d_latest.setdefault("runs", []).insert(0, rec)
                d_latest["runs"] = d_latest["runs"][:10]
                _save_draft(ws_dir, d_latest)
            except Exception as exc:
                jobs.emit(jid, "error", {"error": {"code": "INTERNAL", "message": str(exc)}})

        threading.Thread(target=worker, daemon=True).start()
        return JSONResponse({"ok": True, "data": {"job_id": jid, "ws_id": ws_id}})

    routes = [
        Route("/api/health", health, methods=["GET"]),
        Route("/api/backend", get_backend, methods=["GET"]),
        Route("/api/backend", set_backend, methods=["POST"]),
        Route("/api/workspaces", list_workspaces, methods=["GET"]),
        Route("/api/workspaces", create_workspace, methods=["POST"]),
        Route("/api/presets/{preset_id}/clone", clone_preset, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/state", workspace_state, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/tool", run_tool, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/scenarios/test_s0_refusal", test_s0_refusal, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/runs/submit_async", submit_async, methods=["POST"]),
        Route("/api/jobs/{job_id}/stream", job_stream, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/runs/{run_id}/replay", replay_run, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/snapshots/{snap_id}/geometry", get_snapshot_geometry, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/runs/{run_id}/frames/meta", get_run_frames_meta, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/runs/{run_id}/frames/{step:int}", get_run_frame, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/chat", chat, methods=["POST"]),
        # P2-modular 8-block YAML progressive convergence routes
        Route("/api/modular/starters", modular_starters, methods=["GET"]),
        Route("/api/modular/sessions", modular_sessions, methods=["GET"]),
        Route("/api/modular/sessions", modular_create_session, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/modular/state", modular_state, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/modular/preview_geometry", modular_preview_geometry, methods=["GET"]),
        Route("/api/workspaces/{ws_id}/modular/init", modular_init, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/modular/patch", modular_patch, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/modular/chat", modular_chat, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/modular/check", modular_check, methods=["POST"]),
        Route("/api/workspaces/{ws_id}/modular/solve_async", modular_solve_async, methods=["POST"]),
    ]

    app = Starlette(routes=routes)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


def main(argv: list[str] | None = None) -> int:
    import uvicorn

    ap = argparse.ArgumentParser(description="PeriPilot Desktop HTTP + SSE Bridge")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--mode", default="wsl_local", choices=("wsl_local", "remote_linux", "offline_replay"))
    ap.add_argument("--remote-url", default="")
    args = ap.parse_args(argv)

    cfg = BackendConfig(mode=args.mode, remote_url=args.remote_url)
    app = create_app(BackendManager(cfg))
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
