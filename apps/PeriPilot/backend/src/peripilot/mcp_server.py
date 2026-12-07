"""Thin MCP shell over the `peri` CLI: one tool per command, no logic of its own.

Each tool builds argv and runs `python -m peripilot.cli --ws $PERI_WS ...` in a subprocess, returning the JSON the
CLI printed ({ok, code, data}). Workspace mode confines every path to $PERI_WS. There is deliberately no tool that
writes an input file or runs a shell command. `replay` is CLI-only (scripts).

Run: PERI_WS=/path/to/ws python -m peripilot.mcp_server
"""
from __future__ import annotations

import json
import os
import subprocess
import sys

from typing import Any

from mcp.server import MCPServer

OMIT = "__omit__"

WS = os.environ.get("PERI_WS")
app = MCPServer("peripilot", instructions=(
    "PeriPilot kernel for Peridigm fracture simulations (profile P1). Read the workflow first with "
    "peri_skill_show(name='peridigm-fracture') and its stage files; there is no shell or file tool. "
    "Every tool returns {ok, code, data}; codes are closed (e.g. SPEC_PROVENANCE, CHECK_FAILED:R-TI-01, "
    "REPAIR_PROTECTED_DIFF). Names (spec id, snapshot, run id) are resolved inside the workspace."))


def _peri(*argv, timeout: float = 4000) -> dict:
    args = [sys.executable, "-m", "peripilot.cli", "--ws", WS, *[str(a) for a in argv if a is not None]]
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "code": "INTERNAL", "message": (p.stdout + p.stderr)[-2000:]}


def _opt(flag: str, v) -> list:
    return [] if v is None or v is False else ([flag] if v is True else [flag, v])


@app.tool()
def peri_env_inspect() -> dict:
    """Frozen Peridigm build hash, MPI limits, and what profile P1 supports (constitutive, damage, geometry, load types, QoI)."""
    return _peri("env", "inspect")


@app.tool()
def peri_spec_new(spec_id: str) -> dict:
    """Create an empty draft CaseSpec (every field unknown). Returns the first questions to ask."""
    return _peri("spec", "new", spec_id)


@app.tool()
def peri_spec_set(spec_id: str, path: str, source: str, value: Any = OMIT, quote: str | None = None,
                  rec: str | None = None, unit: str | None = None, note: str | None = None) -> dict:
    """Set one field of a draft spec. value: a JSON value in SI units (0.05, "box", null, {"name": ...}, [...]);
    omit it when rec is given. path e.g. protected.material.E,
    protected.loading[+] (append), numerics.h. source: user (protected fields need quote = the user's words) |
    recommended_confirmed (needs rec from peri_spec_recommend AND quote = the user's confirmation) |
    profile_default / derived (needs rec whose set_source matches). With rec, value may be omitted."""
    v = None if value == OMIT else value if isinstance(value, str) else json.dumps(value)
    return _peri("spec", "set", spec_id, path, v, "--source", source, *_opt("--quote", quote), *_opt("--rec", rec),
                 *_opt("--unit", unit), *_opt("--note", note))


@app.tool()
def peri_spec_show(spec_id: str, summary: bool = False) -> dict:
    """Show the spec (summary=true: one row per field with value, source, status, quote)."""
    return _peri("spec", "show", spec_id, *_opt("--summary", summary))


@app.tool()
def peri_spec_gaps(spec_id: str) -> dict:
    """Missing, conflicting and out-of-profile fields ranked by impact (physics > model > QoI > numerics > env).
    ask_next = what to ask the user this round; auto = numerics/env fields a rule can recommend."""
    return _peri("spec", "gaps", spec_id)


@app.tool()
def peri_spec_recommend(spec_id: str, path: str, hint: str | None = None) -> dict:
    """Rule- or reviewed-case-based candidate value for one field, with basis and impact (status assumed).
    hint e.g. a material name. Protected recommendations need the user's confirmation before peri_spec_set."""
    return _peri("spec", "recommend", spec_id, path, *_opt("--hint", hint))


@app.tool()
def peri_spec_freeze(spec_id: str, confirm: str | None = None) -> dict:
    """Without confirm: returns the one-page summary and confirm_token (nothing frozen). Show it to the user;
    after the user confirms, call again with confirm=<confirm_token> to freeze a new revision."""
    return _peri("spec", "freeze", spec_id, *_opt("--confirm", confirm))


@app.tool()
def peri_spec_revise(spec_id: str) -> dict:
    """Start a new draft revision from a frozen spec (needed to change anything after freezing)."""
    return _peri("spec", "revise", spec_id)


@app.tool()
def peri_spec_diff(spec_id: str, rev_a: str, rev_b: str) -> dict:
    """Field differences between two revisions (numbers or 'current'), protected and numerics/env separately."""
    return _peri("spec", "diff", spec_id, rev_a, rev_b)


@app.tool()
def peri_case_compile(spec_id: str) -> dict:
    """Compile the frozen spec into a Peridigm input snapshot and read it back (points, node sets, YAML)."""
    return _peri("case", "compile", spec_id)


@app.tool()
def peri_case_check(spec_id: str, snapshot: str) -> dict:
    """Run every profile rule R-* on the spec and the compiled snapshot. On failure: CHECK_FAILED:<rule> with the
    error class and the allowed repair actions."""
    return _peri("case", "check", spec_id, snapshot)


@app.tool()
def peri_run_submit(snapshot: str, wait: bool = True, timeout_s: float = 1800) -> dict:
    """Run Peridigm on a snapshot whose checks all passed (ranks from env.mpi_ranks). On failure returns the
    rule-based diagnosis (class E1-E4, allowed actions, remaining budget)."""
    return _peri("run", "submit", snapshot, *_opt("--wait", wait), "--timeout", timeout_s, timeout=timeout_s + 120)


@app.tool()
def peri_run_status(run_id: str) -> dict:
    """State of a run (submitted, running, solver_completed, extracted, verified, failed)."""
    return _peri("run", "status", run_id)


@app.tool()
def peri_run_logs(run_id: str, tail: int = 30) -> dict:
    """Tail of the solver log (lines capped), the classified error and the diagnosis with allowed actions."""
    return _peri("run", "logs", run_id, "--tail", tail)


@app.tool()
def peri_run_repair(target: str, action: str, diagnosis: str | None = None) -> dict:
    """Apply ONE action from the catalog of the diagnosed class to a failed run or failed snapshot. The action
    changes only numerics/env; the kernel recompiles, checks protected-field differences (must be empty),
    re-checks and resubmits as a child run. diagnosis: only when the rules could not classify the failure."""
    return _peri("run", "repair", target, "--action", action, *_opt("--diagnosis", diagnosis), timeout=4000)


@app.tool()
def peri_result_extract(run_id: str) -> dict:
    """Independent QoI extraction from the Exodus output (not Peridigm's own post-processing)."""
    return _peri("result", "extract", run_id)


@app.tool()
def peri_result_verify(run_id: str) -> dict:
    """Run the M8 checks (run completeness, NaN, output hash, physics, damage reconstruction) and give the verdict
    accepted / rejected / unresolved."""
    return _peri("result", "verify", run_id)


@app.tool()
def peri_report(run_id: str) -> dict:
    """Build the evidence pack: hash chain, report.md, figures, replay.sh."""
    return _peri("report", run_id)


@app.tool()
def peri_kb_search(query: str, k: int = 5) -> dict:
    """Search the knowledge base (docs of the frozen Peridigm build, reviewed cases, rule notes)."""
    return _peri("kb", "search", query, "--k", k)


@app.tool()
def peri_skill_show(name: str | None = None, file: str | None = None) -> dict:
    """Read a skill (no name: list skills; file: e.g. stages/05-bc.md). Start with name=peridigm-fracture."""
    return _peri("skill", "show", name, file)


TOOLS = {name: f"{name.removeprefix('peri_').replace('_', ' ')}" for name in (
    "peri_env_inspect", "peri_spec_new", "peri_spec_set", "peri_spec_show", "peri_spec_gaps", "peri_spec_recommend",
    "peri_spec_freeze", "peri_spec_revise", "peri_spec_diff", "peri_case_compile", "peri_case_check",
    "peri_run_submit", "peri_run_status", "peri_run_logs", "peri_run_repair", "peri_result_extract",
    "peri_result_verify", "peri_report", "peri_kb_search", "peri_skill_show")}

if __name__ == "__main__":
    if not WS:
        sys.exit("PERI_WS must name the workspace directory")
    app.run()
