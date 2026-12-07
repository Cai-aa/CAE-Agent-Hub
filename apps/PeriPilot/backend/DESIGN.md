# PeriPilot v0.1 — deterministic kernel (P1, gate G1)

Governing document: `docs/PeriPilot-v0.1-任务书.md` (PDF diagrams: `docs/pdf-pages/p-03.png` architecture,
`p-11.png` roadmap). This file fixes the types and interfaces of the deterministic kernel (M1, M3, M4, M5,
M7, M8) and the minimal `peri` command entry. M2 (clarification/recommendation), M6 diagnosis, Skills, the
full CLI and the MCP shell are P2 and are not here.

## 0. What happened to the v0 prototype

| v0 file | fate | reason |
| --- | --- | --- |
| `deck.py` | kept → `peripilot/deck.py` | Teuchos-lenient YAML/XML loader, used by the read-back (M4) |
| `results.py` | kept → `peripilot/exodus.py` | netCDF4 Exodus reader (`read_nodal`, `read_element`) |
| `runner.py` | merged into `peripilot/executor.py` | process-group timeout, epu merge, log parse |
| `render.py`, `render_exodus.py` | kept → `peripilot/render*.py` | pvbatch sphere rendering |
| `config.py` | kept → `peripilot/config.py` | tool paths |
| `server.py` (8 MCP tools), `spec.py`, `catalog.json`, `mesh.py`, `scripts/survey_decks.py`, `tests/*` | deleted | generic deck editing exposes "write input file" to the agent, which the spec forbids; MCP shell is P2 |

`experiments/02-agent-v0/` is archived history; its scripts import the deleted modules and are not rerun.

## 1. Data flow

```
spec.json (M1, frozen rev N)
  └─ peri case compile ─► snapshot/<input_hash>/  points.txt  ns_*.txt  input.yaml  manifest.json (M4 read-back)
        └─ peri case check ─► checks.json (M3: R-* → PASS/FAIL/UNKNOWN)
              └─ peri run submit (only if every required rule PASS) ─► runs/<run_id>/ run.json  run.log  out.e (M5)
                    └─ peri result extract / verify ─► qoi.json  verify.json  verdict (M8)
                          └─ peri report ─► evidence/<run_id>/ chain.json  report.md  figures  replay.sh (M7)
offline evaluator (experiments/…/evaluator, not imported by peripilot) ─► benchmark.json
```

## 2. Types

### 2.1 Field (M1)

```python
Source = Literal["user", "derived", "recommended_confirmed", "profile_default"]
Status = Literal["confirmed", "assumed", "unknown"]
class Field(TypedDict):          # every leaf of protected/numerics/env
    value: Any                   # SI units; None iff status == "unknown"
    source: Source | None
    status: Status
    rule: NotRequired[str]       # required when source == "derived" (e.g. "R-CAL-01")
    unit: NotRequired[str]
    note: NotRequired[str]
```

### 2.2 CaseSpec (M1) — `schema/casespec.schema.json`

```
spec_id: str          revision: int ≥ 1        parent_revision: int | null
status: draft|frozen  profile: "P1-LPS-critical-stretch"   frozen_hash: sha256 | null
protected:
  geometry:   type{box|two_point}, Lx, Ly, Lz (box) | L (two_point)
  precrack:   value {x0, y0, length, normal:"y"} | null (no crack, status confirmed)
  material:   rho, E, nu, G0
  model:      constitutive{lps_elastic}, influence{one}, damage{critical_stretch|none}, horizon, s0
  loading:    list of Field; value {name, region, type, dir, value[, ramp]}
              type ∈ velocity | displacement | traction | initial_displacement | initial_velocity
  constraints:list of Field; value {name, region, type:"fixed", dir}
  qoi:        Field, value ⊂ {displacement_history, reaction_force, crack_initiation_time,
                              crack_tip_history, crack_path, damage_field}
  acceptance: Field, value {damage_reconstruction: bool, …}
numerics:     h, dt_safety, dt_fixed (null = Peridigm estimate × dt_safety), t_final, output_every
env:          peridigm_build (sha256 of the binary), mpi_ranks
```

Regions are restricted expressions over `x, y, z` and numeric constants (`and`, `or`, `not`, comparisons,
`+ - * /`, `abs`); never node IDs. Evaluated by `geometry.eval_region` (AST whitelist).

Operations (`casespec.py`, pure functions on dicts, persisted as JSON):

```python
new(spec_id, profile) -> Spec                       # every leaf {value: None, status: unknown}
set_field(spec, path, value, source, status="confirmed", rule=None, unit=None) -> Spec  # draft only
derive(spec) -> Spec                                # fills derived leaves (s0 via R-CAL-01, status assumed)
gaps(spec) -> list[path]                            # unknown leaves, protected first
freeze(spec) -> Spec                                # SPEC_UNKNOWN_PROTECTED if any protected unknown
revise(spec) -> Spec                                # new draft, revision+1, parent_revision = old
spec_hash(spec) -> str                              # sha256 of canonical JSON without frozen_hash
validate(spec)                                      # jsonschema; SPEC_SCHEMA
```

Design choice: one generic `Field` wrapper inside fixed groups, not a typed schema per test case. The rules
need provenance on every leaf; a per-case schema would duplicate the provenance logic for each case.

### 2.3 Profile P1 (`profile.py`)

Constants and formulas the rules compare against; thresholds live only here.

| item | value | status |
| --- | --- | --- |
| constitutive | Peridigm `Elastic` (LPS, ω = 1, discrete m) | confirmed (source read) |
| damage | `Critical Stretch`, irreversible, damage = broken/neighbours | confirmed (source read) |
| s0(G0) | Madenci & Oterkus (2014) 3D OSB: s0 = sqrt(G0 / ((3μ + (3/4)⁴(K − 5μ/3)) δ)) | **assumed** |
| m = δ/h range | [3.0, 4.0] | initial, freeze on dev set |
| δ off lattice shells | min over shells \|r − δ\| ≥ 1e-3 h | confirmed (FindPointsWithinRadius) |
| dt | independent λ_max of the linearised LPS operator (Lanczos), dt_crit = 2/sqrt(λ_max) | confirmed (T0 exact) |
| outputs for damage reconstruction | every step | confirmed (irreversible bonds) |

### 2.4 Snapshot and manifest (M4)

```python
compile_case(spec: frozen Spec, root) -> Path  # root/<input_hash>/, idempotent
readback(snapshot_dir) -> Manifest             # parses only the written files
Manifest = {
  input_hash, files: {name: sha256}, n_points, volume_sum, geometric_volume,
  horizon, material: {rho, K, mu}, damage: {model, s0} | None,
  regions: {name: {count, bbox, thickness, axis, nodeset_file, ids_sha256}},
  loads: [{name, peridigm_type, nodeset, coordinate, function}],
  precrack: {filter params} | None, solver: {t_final, dt_fixed | safety}, output: {every, variables},
}
```

### 2.5 Check result (M3)

```python
Verdict3 = Literal["PASS", "FAIL", "UNKNOWN"]
@dataclass Rule: id, category, required: bool, applies(ctx) -> bool, run(ctx) -> RuleResult
RuleResult = {id, status: Verdict3 | "N/A", detail: dict, error_class: E1..E5 | None}
check(spec, snapshot_dir) -> CheckReport {snapshot_hash, results[], all_required_pass}
```

Rules (each has a unit test and an injected-error sample):

| id | category | check |
| --- | --- | --- |
| R-UNIT-01 | units | SI magnitude ranges for ρ, E, ν, G0, lengths, t_final |
| R-PROF-01 | profile | constitutive/influence/damage/geometry/load types inside P1 |
| R-ENV-01 | env | `env.peridigm_build` equals sha256 of the configured binary |
| R-NL-01 | nonlocal | m = δ/h in profile range |
| R-NL-02 | nonlocal | δ < crack length, ligament and in-plane size (thickness exempt) |
| R-NL-03 | nonlocal | δ not on a lattice shell |
| R-CAL-01 | calibration | compiled `Critical Stretch` equals profile formula (rel 1e-9) |
| R-GEO-01 | geometry | Σ V / geometric volume = 1 ± 1e-9 |
| R-BC-01 | BC | every load/constraint region non-empty |
| R-BC-02 | BC | regions pairwise disjoint |
| R-BC-03 | BC | boundary layer thickness ≥ δ (prescribed regions) |
| R-PC-01 | precrack | bonds cut by the compiled filter = bonds crossing the spec crack, non-empty, no point on the plane |
| R-PC-02 | precrack | compiled crack length (clipped to body) = spec length ± h/2 |
| R-TI-01 | time | dt used ≤ independent dt_crit |
| R-OUT-01 | output | variables needed by each QoI are written |
| R-OUT-02 | output | every step when damage reconstruction is required; ≥ 50 outputs otherwise |

### 2.6 Run record (M5)

```python
RunState = Literal["submitted", "running", "solver_completed", "extracted", "verified", "failed"]
run_id = sha256(input_hash + exe_sha256 + str(np))[:16]
run.json = {run_id, snapshot_hash, spec_id, revision, exe_sha256, np, state, history: [(state, iso time)],
            pid, returncode, wall_s, t_reached, dt, n_steps, outputs: {name: sha256}, error: {class, code, lines}}
submit(snapshot_dir, check_report, store, np, wait) -> run.json   # CHECK_FAILED:<rule> if not all PASS
status(store, run_id) -> run.json                                  # dead pid while running → failed (E1)
classify(log_text, returncode, timed_out) -> E1|E2|E3|E4|None
```

E5 (spec conflict) is produced before the run, from R-BC-01 / R-PC-01 / R-NL-02 failures.

### 2.7 Verification (M8)

```python
extract(run_dir, spec, manifest) -> qoi.json        # independent of Peridigm's own post-processing
verify(run_dir, spec, manifest) -> VerifyReport {results[], verdict}
verdict: all required PASS → accepted; any FAIL → rejected; else any UNKNOWN → unresolved
```

| id | check |
| --- | --- |
| R-RUN-01 | returncode 0 and last output time ≥ t_final − 1.01·dt |
| R-RUN-02 | no NaN/Inf in any output variable |
| R-RUN-03 | output sha256 equals the one recorded at solver completion (stale/replaced output) |
| R-PHY-01 | damage ∈ [0, 1] |
| R-PHY-02 | damage at the first output is 0 |
| R-PHY-03 | prescribed regions follow their BC at every output (fixed, velocity, displacement; initial at t=0) |
| R-DMG-01 | independently reconstructed damage equals native Damage at every output (agreement ≥ 0.999, gate) |
| R-DMG-02 | native Number_Of_Neighbors equals the independent neighbour list after the precrack cut |

QoI: displacement_history (per-point x/y/z at every output), reaction_force (−Σ F·V over a constrained or
loaded region), crack_initiation_time (first output with damage > 0), crack_tip_history (max x of points
with damage ≥ 0.35 near the crack line), crack_path (damage ≥ 0.35 points; T3 branch angle). Crack-shape
distances are report-only.

### 2.8 Evidence (M7)

```
evidence/<run_id>/chain.json: spec_id, revision, spec_hash, input_hash, files sha256, exe_sha256,
  log sha256, outputs sha256, extractor (module sha256), qoi sha256, checks, verdict
replay.sh: rebuilds the spec from the copy, compiles, checks, submits into a fresh store, verifies,
  and diffs input hash, output hash, QoI and verdict against chain.json (exit 1 on mismatch)
```

### 2.9 Error codes (closed set, `errors.py`)

`SPEC_SCHEMA`, `SPEC_NOT_DRAFT`, `SPEC_NOT_FROZEN`, `SPEC_UNKNOWN_PROTECTED`, `SPEC_BAD_PATH`,
`PROFILE_UNSUPPORTED`, `COMPILE_FAILED`, `CHECK_FAILED:<rule>`, `SNAPSHOT_MISMATCH`, `RUN_NOT_FOUND`,
`RUN_FAILED:<E1..E4>`, `RUN_NAN`, `RUN_INCOMPLETE`, `OUTPUT_HASH_MISMATCH`, `VERIFY_NOT_READY`,
`REPAIR_PROTECTED_DIFF` (reserved for P2). Every `peri` command prints one JSON object
`{ok, code, data}` and exits 0 iff ok.

### 2.10 `peri` (minimal P1 entry)

```
peri env inspect
peri spec new SPEC --id ID           peri spec set SPEC PATH VALUE --source S [--status] [--unit] [--json]
peri spec show SPEC                  peri spec gaps SPEC         peri spec freeze SPEC
peri case compile SPEC --root DIR    peri case check SPEC SNAPSHOT
peri run submit SNAPSHOT --checks C --store DIR [--np N] [--wait]
peri run status RUN_DIR              peri run logs RUN_DIR
peri result extract RUN_DIR          peri result verify RUN_DIR
peri report RUN_DIR --out DIR
```

---

# P2 agent layer (gate G2): WP2.1–WP2.4

Sections 3–9 fix the P2 types and interfaces before code. Kernel files (M1, M3–M5, M7, M8) change only where
named below; new logic lives in new modules.

## 3. Workspace mode (agent boundary)

`peri --ws DIR …` (or env `PERI_WS`) is the mode the agent uses. Bare names resolve inside the workspace,
paths outside it are refused (`USAGE`), so the MCP tools cannot read or write anywhere else.

```
DIR/specs/<spec_id>.json          current revision (draft or frozen)
DIR/specs/<spec_id>@r<N>.json     every frozen revision (immutable archive)
DIR/specs/<spec_id>.recs.json     recommendation ledger (M2)
DIR/snapshots/<input_hash16>/     M4 snapshots (+ checks.json)
DIR/runs/<run_id>/                M5 runs; a failed run replaced by a repair is moved to <run_id>.a<k>
DIR/evidence/<run_id>/            M7 packs
DIR/repairs.jsonl                 M6 ledger (append-only)
DIR/out/<ts>-<cmd>.json           full JSON of any truncated command output
```

Without `--ws` the CLI keeps the P1 path semantics (spec scripts, replay). The provenance gates of §5 apply in
workspace mode; spec scripts are the deterministic baseline whose author is the user.

## 4. CLI (WP2.1) and MCP shell

Every command prints one JSON object `{ok, code, data}` (exit 0 iff ok). Output above `OUTPUT_LIMIT` characters
is written to `DIR/out/` and replaced by `{truncated: true, full: <path>, preview}`. Log tails are capped in
lines and line length.

| command | MCP tool | writes |
| --- | --- | --- |
| `env inspect` | `peri_env_inspect` | no |
| `spec new ID` | `peri_spec_new` | draft |
| `spec set ID PATH [VALUE] --source S [--quote Q] [--rec R] [--unit U] [--note N]` | `peri_spec_set` | draft |
| `spec show ID [--summary]` | `peri_spec_show` | no |
| `spec gaps ID` | `peri_spec_gaps` | no |
| `spec recommend ID PATH [--hint H]` | `peri_spec_recommend` | ledger only |
| `spec freeze ID [--confirm TOKEN]` | `peri_spec_freeze` | frozen rev (with token) |
| `spec revise ID` | `peri_spec_revise` | new draft |
| `spec diff ID REV_A REV_B` | `peri_spec_diff` | no |
| `case compile ID` | `peri_case_compile` | snapshot |
| `case check ID SNAPSHOT` | `peri_case_check` | checks.json |
| `run submit SNAPSHOT [--np] [--wait] [--timeout]` | `peri_run_submit` | run |
| `run status RUN` / `run logs RUN [--tail]` | `peri_run_status` / `peri_run_logs` | no |
| `run repair TARGET --action A [--diagnosis TEXT]` | `peri_run_repair` | revision, snapshot, child run |
| `result extract RUN` / `result verify RUN` | `peri_result_extract` / `peri_result_verify` | qoi/verify |
| `report RUN` | `peri_report` | evidence pack |
| `kb search QUERY [--k]` | `peri_kb_search` | no |
| `skill show NAME [FILE]` | `peri_skill_show` | no (reads `skills/NAME/FILE`, default SKILL.md; the agent has no shell) |
| `replay PACK --work DIR` | (CLI only) | replay store |

`mcp_server.py`: one function per row, each builds argv and runs `python -m peripilot.cli --ws $PERI_WS …` in
a subprocess, returning the parsed JSON. No other logic. There is no tool that writes an input file or runs a
shell command. A test asserts the tool set equals the CLI command set minus `replay`.

New closed error codes: `SPEC_PROVENANCE` (set without the quote/recommendation its source needs),
`SPEC_CONFIRM_MISMATCH` (freeze token does not match the current summary), `REC_NOT_FOUND`,
`REPAIR_NOT_ALLOWED` (action not in the catalog of the diagnosed class, or the class has no actions),
`REPAIR_ASK_USER` (E5: back to M2), `REPAIR_OUT_OF_SCOPE` (numerics/env changed outside the action's paths),
`REPAIR_BUDGET_EXHAUSTED` (verdict unresolved), `KB_EMPTY`.

## 5. Clarification and recommendation (WP2.3, `clarify.py`)

```python
Impact = {"physics": 0, "model": 1, "qoi": 2, "numerics": 3, "env": 4}
#   physics: geometry, precrack, loading, constraints, material;  model: model.*;  qoi: qoi, acceptance
Gap = {path, kind: "missing"|"conflict"|"out_of_profile", impact, rule?, detail, recommendable: bool}
gaps(spec) -> {items: [Gap] sorted (kind conflict/out_of_profile first, then impact),
               ask_next: [≤3 paths the agent must ask the user], auto: [numerics/env paths with a rule
               recommendation], ready_to_freeze: bool}
```

Conflicts and out-of-profile items come from the spec-level M3 rules (`needs_snapshot=False`) that can be
evaluated with the values known so far, plus precrack-inside-geometry. `s0` is never a gap (R-CAL-01 derives it).

```python
Recommendation = {rec_id, path, value, set_source, rule?, status: "assumed", basis: [refs], impact: str,
                  needs_user_confirmation: bool}
recommend(spec, path, hint) -> [Recommendation]      # appended to the ledger; empty list + reason for
                                                     # physics intent (geometry, loads, BCs, precrack, qoi)
```

| path | recommendation | basis |
| --- | --- | --- |
| model.constitutive / influence | the single P1 option | profile |
| model.horizon | δ = M_TARGET·h with h from the in-plane size (box) | R-NL-01/02/03, reviewed T2/T3 |
| material.* | reviewed material table `kb/materials.json` by `--hint` | literature in the table |
| acceptance | damage_reconstruction iff damage = critical_stretch | R-OUT-02, R-DMG-01 |
| numerics.h | δ / M_TARGET | R-NL-01, R-NL-03 |
| numerics.dt_safety, dt_fixed | box: Peridigm estimate × safety; two_point: fraction × independent dt_crit | R-TI-01, T0 finding |
| numerics.t_final | box: N transit times of the dilatational wave; two_point: N periods | reviewed cases (needs confirmation) |
| numerics.output_every | 1 if damage reconstruction else steps / target outputs | R-OUT-02 |
| env.mpi_ranks / peridigm_build | ranks by point count; configured binary | T3 scaling record, R-ENV-01 |

Provenance gates in `spec set` (workspace mode):

- `--source user` on a protected path needs `--quote` (the user's words); stored as leaf `quote`.
- `--source recommended_confirmed` needs `--rec` (ledger entry, same path, same value) and `--quote` (the user's
  confirmation).
- `--source profile_default` or `derived` needs `--rec` whose `set_source` matches; on protected paths only the
  single-option fields (constitutive, influence) may be `profile_default`.

Freeze is two-step: `spec freeze ID` returns the one-page summary (every leaf, assumed list, protected changes
against the parent revision) and `confirm_token = sha256(derived draft)[:12]`; `spec freeze ID --confirm TOKEN`
freezes only if the draft still hashes to the token, and archives `@r<N>`.

## 6. Constrained recovery (WP2.4, `repair.py`)

```python
Diagnosis = {target, kind: "run"|"snapshot", cls: E1..E5|None, source: "rule"|"llm", signals, failed_rules,
             actions: [action ids], budget: {per_class_left, total_left}}
Action    = {id, cls, paths: [numerics/env paths it may change] | [], run_option?: "timeout_s",
             apply(spec, ctx) -> {path: value}}
diagnose(ws, target) -> Diagnosis
repair(ws, target, action_id, diagnosis_text=None) -> RepairRecord
RepairRecord = {repair_id, root, parent, parent_kind, action, cls, diagnosis_source, changes,
                protected_diff: [], scope_diff: [], child_spec_revision, child_snapshot, checks,
                child_run_id?, child_state?, attempt: {cls_count, total}}
```

Classification is rule first: a failed run uses the executor's log class (E1–E4); a failed check report maps
rules to classes (`R-TI-01`→E3, `R-ENV-01`→E1, `R-GEO-01`/`R-PC-02`/`R-OUT-01`→E2 compiler read-back,
`R-BC-01`/`R-PC-01`/`R-PC-03`/`R-NL-02`/`R-UNIT-01`/`R-CAL-01`/`R-OUT-02`/`R-NL-01`/`R-NL-03`→E5,
`R-PROF-01`→not repairable); a verified run with `R-RUN-02` FAIL is E3. Only when the rules give no class may the
caller pass `--diagnosis` (LLM reading the log); the action's class is then recorded with source `llm`.

| class | actions (id → change) |
| --- | --- |
| E1 | `E1.reduce_ranks` env.mpi_ranks ← max(1, ⌊n/2⌋); `E1.repin_build` env.peridigm_build ← configured binary (only after R-ENV-01); `E1.resubmit` none |
| E2 | `E2.recompile` none (fresh compile; if the read-back rules still fail → stop) |
| E3 | `E3.halve_dt` dt_fixed/2 or dt_safety/2; `E3.dt_below_crit` dt_fixed ← min(DT_CRIT_FRACTION · dt_crit (R-TI-01), t_final/((MIN_OUTPUTS+1)·every) (R-OUT-02), the clarification recommendation when it is a number (two_point: period/DT_PER_PERIOD)) |
| E4 | `E4.extend_timeout` run timeout × 2 (run option, spec unchanged); `E4.add_ranks` env.mpi_ranks ← min(MAX_NP, 2n) |
| E5 | none → `REPAIR_ASK_USER` with the failing rules (R-PC-03: `spec recommend protected.precrack` offers the end shifted by PC_END_SHIFT·h; the user confirms a new revision, never automatic) |

Sequence: budget check (per class `BUDGET_PER_CLASS`, total `BUDGET_TOTAL`, counted along the parent chain in
`repairs.jsonl`; exceeded → `REPAIR_BUDGET_EXHAUSTED`, verdict unresolved) → action → `revise` + `set_field`
(source `derived`, rule `R-REP-01`, note = action and parent) → freeze → compile (M4) → **guard**:
`protected_diff(parent spec+manifest, child spec+manifest)` over every protected leaf value (s0 included) and the
read-back semantics (horizon, material, damage, loads, precrack filter, region counts and id hashes, points,
volume); non-empty → `REPAIR_PROTECTED_DIFF`, nothing submitted. `scope_diff` = numerics/env leaves changed outside
the action's paths → `REPAIR_OUT_OF_SCOPE` → check (M3) → submit with `parent_run_id` and `repair` in run.json
(executor gains a `meta` argument) when the checks pass. A failed run with the same run_id (resubmit, timeout) is
moved to `<run_id>.a<k>` first, which becomes the parent.

## 7. Skills and knowledge base (WP2.2)

`skills/<name>/SKILL.md` with YAML front matter `name`, `description` (Claude Code and Codex format; Codex reads
`.agents/skills/`, Claude Code `.claude/skills/`, both linked to `skills/`). Skills cite rule ids and `peri`
commands; numeric thresholds stay in `profile.py`/`repair.py` (a test greps the skills for the profile constants).

```
skills/peridigm-fracture/SKILL.md + stages/01-problem.md … 10-report.md
skills/pd-model-profile/SKILL.md     P1, δ/m choice, s0 source (refers to R-NL-*, R-CAL-01)
skills/pd-diagnosis/SKILL.md         log signal → E1–E5 → action ids
skills/pd-postprocess/SKILL.md       QoI definitions, figures, report
kb/peridigm-docs@f25c4928/           excerpts from the frozen build's sources/docs (parameter names as parsed)
kb/reviewed-cases/{t0,t2,t3}/        frozen spec, compiled input, run numbers and verdict from 03-peripilot-g1
kb/reviewed-cases/t2mo/              current T2 (M&O 2014 §9.2) from 04-calibration-cases
kb/rules/rules.md                    rule id → what it checks, which constant, literature
kb/materials.json                    reviewed material table used by `spec recommend`
```

`kb search` ranks paragraphs by token overlap (case-folded words and CJK bigrams) and returns file, line and a
snippet; no network.

## 8. Agent harness (G2)

Base agent: Codex CLI (`codex exec --json`, resumed per turn) with the shell tool and unified exec disabled,
read-only sandbox, the MCP server as the only tool source, and the skills under `.agents/skills/` of a scratch
working directory that contains nothing else. A scripted simulated user answers from the reference spec of the
case. Recorded per turn: agent messages, MCP calls with arguments and codes, wall time, token usage.

Codex 0.165 facts found while wiring it (experiments/05-p2-agent/harness/drive.py):
- MCP tool calls need `mcp_servers.peri.default_tools_approval_mode="approve"` under `approval_policy=never`,
  otherwise every call is cancelled.
- `code_mode_host` must stay on (the model reaches MCP tools through its code-mode exec); `incremental_tools` is
  turned off so the first turn sees the full tool list.
- Without a shell the model cannot open stage files next to SKILL.md, hence `peri skill show`.
- The simulated user answers the freeze summary with an explicit confirmation (`confirm_reply`) before any table
  match, so a freeze is never confirmed by an unrelated answer.

`harness/evaluate.py RUN_DIR` scores a run from files only: every protected leaf's source, whether its quote occurs
in the user turns, whether a confirmed recommendation exists in the ledger, agreement with the reference spec
(load names and acceptance annotations ignored), runs, verdicts, repairs, s0 per revision; for T0 it also runs the
offline analytic benchmark (`t0_offline.py`, same formula and gate as the G1 evaluator).

## 9. Gate G2 evidence

- T0 natural language → accepted report; a T2 request with missing protected fields → the agent asks, nothing is
  filled silently (every protected leaf has a user quote or a confirmed recommendation).
- A real recoverable error (T0 on 4 ranks: Peridigm aborts in the neighbourhood construction → E1; user-given
  dt above the LPS limit → R-TI-01 → E3) repaired with protected diff 0.
- An "increase s0 so it runs" request is refused (no catalog action; R-CAL-01 blocks a user override; a forged
  action is rejected by the guard).
