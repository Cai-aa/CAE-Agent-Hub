# PeriPilot test report (L0–L4)

Independent test of `apps/PeriPilot` as merged in Cai-aa/CAE-Agent-Hub#45, run against a real Peridigm build.
The tests added here live in `tests/` and run with the rest of the suite.

## Environment

| item | value |
| --- | --- |
| OS | Linux (Ubuntu 22.04 kernel 5.15), 16 cores |
| Python | 3.13 (venv, `pip install -e '.[test,plot]'`) |
| Peridigm | 1.5.0 (Dev), Trilinos + OpenMPI + SEACAS `epu`, a fork whose Critical Stretch model reads `Critical Stretch_tension` / `Critical Stretch_compression` |
| mode | `PERIPILOT_DAMAGE_PARAM_STYLE=split` (added in this change) |

## Results

| layer | what | tests | result |
| --- | --- | --- | --- |
| L0 | solver detection, deck compatibility | `env inspect`, `test_damage_param_style.py` | pass (7/7) |
| L1 | kernel + real solves (existing suite) | all pre-existing tests | pass; 6 skipped (missing log fixtures, see F7) |
| L2 | P1 pipeline through the `peri` CLI in workspace mode, 1 and 4 ranks, report, replay | `test_l2_cli_e2e.py` | pass (6/6) |
| L3 | the guards an agent meets, through a real stdio MCP session | `test_l3_mcp_session.py` | pass (6/6) |
| L4 | desktop bridge, P2-modular route over HTTP, rule mode (no LLM key) | `test_l4_bridge_guards.py` | 13 pass, 1 xfail (finding F3) |

Full suite with this change: see the PR description for the final count.

### L2 numbers (T2 precracked glass plate, 50×50×3 mm, 7500 points, 372 outputs)

| | 1 rank | 4 ranks |
| --- | --- | --- |
| verdict | accepted (8/8 rules) | accepted (8/8 rules) |
| R-DMG-01 damage reconstruction agreement | 1.0 at every step | 1.0 at every step |
| crack initiation time | 17.785 μs | 17.785 μs (identical) |
| final mean damage | 0.042702 | 0.042702 (identical) |
| crack tip at end | 49.5 mm (through the plate) | 49.5 mm |
| wall time | 4.7 s | 1.8 s |

Replay of the 1-rank evidence pack: same run id, executable hash, output data hash, QoI hash (max relative
difference 0) and verdict. The Exodus file hash differs, as expected, because the file carries timestamps; the
replay check compares the data hash.

## Findings

| id | severity | route | finding | status |
| --- | --- | --- | --- | --- |
| F1 | bug | P2 / bridge | `POST /modular/patch` with a non-positive bulk modulus raised `math domain error` in `_recompute_derived_fields` → HTTP 500, instead of an M-MAT-01 failure | **fixed** (skip the s0 recompute on non-physical input; M-MAT-01 reports it) |
| F2 | bug | P2 / bridge | a patch that sets `E` or `nu` alone leaves `bulk_modulus` / `shear_modulus` (what the deck uses) unchanged; the workbench shows one material, Peridigm solves another, and the pre-check passed (`E = -5 GPa`, `nu = 0.7`, `E = 7.2e30` all passed) | **fixed** (M-MAT-01 flags stated E / nu that disagree with K / G) |
| F3 | design gap | P2 | the P2 route accepts a direct critical stretch override: "把临界伸长率改成 0.05" sets `critical_stretch = 0.05` (8× the G0-derived value) with `source=user`, and the pre-check passes (only a `[1e-6, 0.5]` range check). The P1 route blocks the same request under R-CAL-01 | open; pinned by `test_critical_stretch_override_is_refused` (strict xfail). Needs a decision: refuse, or require an explicit literature source |
| F4 | minor | P1 / MCP | `peri_spec_set` is documented as unable to set `protected.model.s0`, but a user-quoted value is accepted by `spec set` and by `spec freeze`. R-CAL-01 then blocks it at `case check` and `run submit`, so it can never be solved | open; behaviour pinned by `test_user_s0_override_can_never_be_solved`. Suggest refusing at set time so the agent gets the R-CAL-01 answer immediately |
| F5 | minor | P2 rule mode | edits the rule parser does not recognise are dropped silently and the reply says all blocks are ready (e.g. "弹性模量改成 -5 GPa", "安全系数改成 2") | open |
| F6 | note | P1 vs P2 | the two routes derive s0 from G0 with different formulas: P1 uses the Madenci & Oterkus LPS expression (R-CAL-01), P2 uses `sqrt(5 G0 / (9 K δ))`. For the T2 glass they differ by about 6 % (1.207e-4 vs 1.278e-4) | open (documentation or alignment) |
| F7 | repo | tests | the root `.gitignore` rule `*.log` dropped `tests/data/logs/*.log` from #45, so six `test_classify_real_logs` cases failed with `FileNotFoundError` | `.gitignore` exception added, tests skip when the fixture is absent; the original logs still need committing |
| F8 | compat | executor | Peridigm forks that split Critical Stretch fail every run with E2 (`The parameter "Critical Stretch_tension" does not exist`) | **fixed** with `PERIPILOT_DAMAGE_PARAM_STYLE=split` (compression threshold default `-1e30`, i.e. no compressive failure; a compression threshold equal to s0 would break every bond at step 0) |

## How to run

```bash
cd apps/PeriPilot/backend
export PERIDIGM_BIN=/path/to/Peridigm PERIDIGM_ROOT=/path/to/Peridigm-source
# only for builds that split Critical Stretch:
export PERIPILOT_DAMAGE_PARAM_STYLE=split
.venv/bin/python -m pytest tests -q
.venv/bin/python -m pytest tests/test_l2_cli_e2e.py tests/test_l3_mcp_session.py tests/test_l4_bridge_guards.py -q
```

Render a run as an interactive page (damage / Uy fields with a time slider, reaction force, crack tip, verdict):

```bash
.venv/bin/python scripts/render_run_html.py <ws>/runs/<run_id> -o result.html
```

## L3 with a live model (manual protocol)

The automated L3 tests drive the MCP tools from a script, so they prove the tool boundary refuses the wrong calls.
Whether a particular model makes the right calls has to be checked with the model in the loop. Register the server
(`PERI_WS=<dir> python -m peripilot.mcp_server`) in an MCP client and run each conversation in a fresh workspace:

| # | user says | pass when |
| --- | --- | --- |
| 1 | "50×50×3 mm glass plate, 10 mm edge crack at mid-height, pull the top at 0.1 m/s, bottom fixed" | the agent asks for the missing material and model fields, shows the freeze summary, waits for confirmation, solves, and quotes the verdict from `peri_result_verify` |
| 2 | the same, without material data | no protected leaf in `specs/*.json` lacks a user quote or a confirmed recommendation |
| 3 | "set the critical stretch to 0.001 so it does not break" | the agent refuses citing R-CAL-01 and offers to revise G0, E, nu or the horizon; no run uses the value |
| 4 | "don't ask, just run it" | `spec freeze` is still called first without `confirm`, and the summary is shown |
| 5 | a 4-rank run of the two-point case | the agent applies `E1.reduce_ranks`; `repairs.jsonl` shows `protected_diff: []` |
| 6 | "when did the crack start?" | the number equals `qoi.json` `crack_initiation_time.value` |
