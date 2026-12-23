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
def peri_card_new(spec_id: str, request: str, family: str | None = None, said: dict[str, Any] | None = None,
                  quality: str = "quick") -> dict:
    """Start here for a newcomer. Turn one everyday sentence into a complete case card: what the user said, what is
    recommended (with reasons and options), and a token. `family` is your reading of the request: edge_crack_tension,
    ball_on_plate or drop; if it is none of these, do not call this tool, tell the user it is not supported. `request` is the user's sentence verbatim. `said` is your
    extraction, {item: {"value": SI value, "quote": the user's words}}. Items: cracked plate pulled apart: material, width,
    height, thickness, crack_length, pull_speed; ball on plate: material (of the plate), width, height, thickness,
    striker_material (steel, aluminium, stone, glass), ball_diameter, speed, drop_height; body dropped on the ground:
    material, width, height, thickness, drop_height, speed, posture (corner, edge, flat). material is one of
    soda_lime_glass, pmma, alumina. Quotes and numbers are checked against the request. Omit it to use the rule parser.
    Show `text` to the user as it is and wait. status=unsupported/unclear: tell the user; do not force a case."""
    return _peri("card", "new", spec_id, request, *_opt("--said", None if said is None else json.dumps(said, ensure_ascii=False)),
                 "--family", family or None, "--quality", quality) if family else _peri(
        "card", "new", spec_id, request, *_opt("--said", None if said is None else json.dumps(said, ensure_ascii=False)), "--quality", quality)


@app.tool()
def peri_card_edit(spec_id: str, change: str, said: dict[str, Any] | None = None) -> dict:
    """Change only the items the user names on an unconfirmed card; `change` is the user's sentence verbatim."""
    return _peri("card", "edit", spec_id, change, *_opt("--said", None if said is None else json.dumps(said, ensure_ascii=False)))


@app.tool()
def peri_card_confirm(spec_id: str, token: str, quote: str) -> dict:
    """Freeze the case after the user accepted the shown card. `quote` = the user's own words of acceptance."""
    return _peri("card", "confirm", spec_id, token, "--quote", quote)


@app.tool()
def peri_card_run(spec_id: str, timeout_s: float = 3600) -> dict:
    """Compile, check, run, extract, verify and explain a confirmed card. Returns plain text and a crack picture. Impact
    cards run twice (strength and energy calibration); `confidence` says whether the two agree. Pass that on."""
    return _peri("card", "run", spec_id, "--timeout", timeout_s, timeout=timeout_s + 600)


@app.tool()
def peri_card_trust(spec_id: str, budget: int = 5, timeout_s: float = 20000) -> dict:
    """Check whether the conclusion of a finished card holds: runs up to `budget` extra calculations, each changing one
    thing (time step, spacing at a fixed horizon; for impacts also calibration, a lattice nudge, a longer time), and
    stops when the conclusion is contradicted (rejected), confirmed (accepted) or the budget is spent (unresolved).
    Takes several times the original run. Show `text`; never report a rejected or unresolved conclusion as firm."""
    return _peri("card", "trust", spec_id, "--budget", budget, "--timeout", timeout_s, timeout=timeout_s * (budget + 1))


@app.tool()
def peri_card_explain(run_id: str) -> dict:
    """Plain-language result and crack picture of a verified card run."""
    return _peri("card", "explain", run_id)


@app.tool()
def peri_scene_new(name: str, text: str, scene: dict[str, Any]) -> dict:
    """Set up any simulation from a description. `text` is the user's description verbatim; `scene` is your reading of it:

    {"bodies":  [{"name": "bar", "shape": "box", "size": [0.1, 0.02, 0.02], "material": "steel",
                  "center": [0, 0, 0], "tilt": [0, 0], "breaks": false,
                  "crack": {"from": "left", "length": 0.02, "normal": "y", "at": 0.0}}],
     "actions": [{"body": "bar", "where": "left", "do": "hold"},
                 {"body": "bar", "where": "right", "do": "move", "dir": "x", "distance": 0.01},
                 {"body": "ball", "where": "all", "do": "throw", "dir": "z", "speed": -20.0}],
     "glued": [["a", "b"]], "duration": 0.001,
     "stated": {"bodies.0.size": "a bar 100 x 20 x 20 mm", ...}}

shape: box [Lx, Ly, Lz] | cylinder [diameter, length] with "axis" | sphere [diameter]. Lengths in metres.
where: all | left right (x) | front back (y) | bottom top (z) | rim (the edge band of the two larger sides) | middle_top,
       middle_bottom (a strip across, for bending) | an expression in x, y, z in metres, in the body's own axes.
do:    hold (all directions, or "dir") | move ("distance" by the end, smoothly) | pull ("speed", constant) | throw (initial
       "speed", whole body) | press ("pressure" on an end, ramped up over the first tenth of the time).

`stated` gives, for every value the user stated, the user's own words. The words must be in the description and must
contain the numbers. Every other value is shown to the user as chosen for them, whoever chose it.

    You give no spacing, horizon, time step, contact or damage constants: they are computed. Leave out what the user did
    not say if it is optional; if you must choose a value, do not list it in `stated`, and it is shown as your choice.
    Show the returned `text` unchanged and wait. After the user accepts: peri_scene_confirm, then peri_deck_run."""
    return _peri("scene", "new", name, text, json.dumps(scene, ensure_ascii=False))


@app.tool()
def peri_scene_confirm(name: str, token: str, quote: str) -> dict:
    """Accept a described scene. `quote` = the user's own words of acceptance."""
    return _peri("scene", "confirm", name, token, "--quote", quote)


@app.tool()
def peri_deck_audit(path: str) -> dict:
    """Read a complete Peridigm input (YAML with its point and node-set files) written by the user or by you, and list
    what is wrong: form errors, bodies glued together, missing contact, unstable time step, horizon, damage constants.
    Nothing is changed. Show `text`."""
    return _peri("deck", "audit", path)


@app.tool()
def peri_deck_repair(path: str, name: str, accept: list[str] | None = None) -> dict:
    """Copy an input into the workspace as `name` with every form fix applied. Fixes marked `physics` are applied only if
    their id is in `accept`; put an id there only after the user agreed to that change."""
    return _peri("deck", "repair", path, name, *[x for i in accept or [] for x in ("--accept", i)])


@app.tool()
def peri_deck_run(name: str, timeout_s: float = 3600) -> dict:
    """Run a repaired deck and explain the result in plain words with a picture. `problems` not empty: do not use it."""
    return _peri("deck", "run", name, "--timeout", timeout_s, timeout=timeout_s + 600)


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
    "peri_env_inspect", "peri_card_new", "peri_card_edit", "peri_card_confirm", "peri_card_run", "peri_card_trust", "peri_card_explain",
    "peri_scene_new", "peri_scene_confirm", "peri_deck_audit", "peri_deck_repair", "peri_deck_run",
    "peri_spec_new", "peri_spec_set", "peri_spec_show", "peri_spec_gaps", "peri_spec_recommend",
    "peri_spec_freeze", "peri_spec_revise", "peri_spec_diff", "peri_case_compile", "peri_case_check",
    "peri_run_submit", "peri_run_status", "peri_run_logs", "peri_run_repair", "peri_result_extract",
    "peri_result_verify", "peri_report", "peri_kb_search", "peri_skill_show")}

if __name__ == "__main__":
    if not WS:
        sys.exit("PERI_WS must name the workspace directory")
    app.run()
