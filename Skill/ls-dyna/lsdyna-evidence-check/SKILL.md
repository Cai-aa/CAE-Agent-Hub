---
name: lsdyna-evidence-check
description: Evidence-first LS-DYNA workflow skill for read-only deck preflight, dry-run execution and sweep planning, job termination log verification, and ASCII numerical result checks. Emits deterministic JSON under lsdyna-ascii-restricted-v1 and always keeps physicalValidation as NOT_RUN.
---

# LS-DYNA Workflow & Evidence Check

Use this skill for end-to-end, evidence-gated LS-DYNA workflows: preflighting keyword decks, planning dry-run executions and parameter sweeps, verifying job termination logs (`d3hsp`, `messag`, `mes*`), and checking ASCII numerical outputs (`glstat`, `nodout`, `bndout`).

## Contract references

- Grammar & official Ansys provenance: [references/sources-and-grammar.md](references/sources-and-grammar.md)
- Output JSON schema: [references/evidence-schema.json](references/evidence-schema.json)
- CLI usage & exit codes: [README.md](README.md)
- Synthetic offline demo (PASS / FAIL / UNKNOWN): [examples/elastic-tensile-coupon/README.md](examples/elastic-tensile-coupon/README.md)

## Workflow router

Follow these stages in order. Run every CLI command with Python 3.10+ (standard library only, `-B` to avoid `__pycache__`):

1. **Environment & preflight (`deck`)**
   Inspect the run directory and keyword deck read-only before planning or claiming readiness:
   ```text
   python -B scripts/check.py deck --run-dir <run-dir> --input <main.k> [--spec <deck_spec.json>] --json
   ```
   Resolves scoped `*INCLUDE` trees with cycle/depth checks and inventories cards and `*MAT_*` entries verbatim. Unsupported variants (such as `*INCLUDE_TRANSFORM` or `*INCLUDE_PATH`) report `UNKNOWN` (exit `3`).

2. **User-confirmed setup**
   Before planning runs or evaluating results, ask the user to confirm:
   - Consistent unit system (time, length, mass, force, energy, stress)
   - Analysis type and expected termination criteria
   - Required keyword cards and material models
   - Explicit numerical acceptance thresholds (energy ratio range, hourglass/internal ratio limit, reference error bounds)
   - Expected MPP rank count (`--expected-mpp-ranks`) and required output files (`--expected-output`)

3. **Dry-run execution & sweep planning (`run-plan` / `sweep-plan`)**
   Generate safe, reproducible plans without executing any solver:
   ```text
   python -B scripts/check.py run-plan --run-dir <run-dir> --input <main.k> --solver <solver> --ncpus <N> [--memory <mem>] --json
   python -B scripts/check.py sweep-plan --spec <sweep_spec.json> --json
   ```
   - `run-plan` emits a structured `argv` array (`shell: false`, `dryRun: true`) and reports `NOT_RUN` (exit `0`). Never auto-execute a solver from the CLI.
   - `sweep-plan` emits a bounded, seeded parameter matrix (`NOT_RUN`, exit `0`).
   - Guarded execution (`scripts/run_plan.py:execute_guarded_run`) is library-only and requires an explicitly installed licensed solver plus separate explicit user authorization (`authorized=True`), `shell=False`, a timeout, an isolated output root, and mandatory post-run `job` verification.

4. **Job evidence gate (`job`)**
   Verify termination logs read-only before inspecting or summarizing results:
   ```text
   python -B scripts/check.py job --run-dir <run-dir> [--expected-mpp-ranks N] [--required-log <rel>] [--expected-output <rel>] --json
   ```
   - Exit `0` (`PASS`): `NORMAL_TERMINATION` found with no fatal errors or conflicts.
   - Exit `1` (`FAIL`): **stop** and do NOT claim simulation success; report check IDs, line numbers, excerpts, and SHA-256 hashes.
   - Exit `2` (`UNKNOWN`, `cli_argument_validation`): fix CLI arguments and re-run.
   - Exit `3` (`UNKNOWN`): **stop** and do NOT claim simulation success; report missing, incomplete, unreadable, over-budget, or undecodable logs.

5. **Numerical result evidence (`results`)**
   Only after `job` passes (or when explicitly reviewing archived ASCII outputs), evaluate numerical metrics against the user-confirmed spec:
   ```text
   python -B scripts/check.py results --run-dir <run-dir> --spec <results_spec.json> [--export-csv <out.csv>] --json
   ```
   Gate claims on the returned exit code (`0` = `PASS`, `1` = `FAIL`, `2` = CLI error, `3` = `UNKNOWN`). Never invent thresholds or interpolate silently.

6. **Engineering review & honesty guardrails**
   - Always keep `physicalValidation` as `"NOT_RUN"` and explicitly state that normal termination or passing ASCII checks do not prove physical accuracy, mesh convergence, material calibration, or live release parity.
   - Preserve and report every entry in `warnings`, plus all limitations and unchecked items.
   - **Never** silently modify keyword decks, alter boundary/material parameters, or "repair" physics to force a `PASS`.
   - When blocked (`FAIL` or `UNKNOWN`), ask the user for the missing logs, specs, MPP rank count, or corrected run directory rather than guessing.

7. **Optional downstream ML / inverse calibration handoff**
   For workflows extending verified simulation outputs into surrogate modeling or inverse parameter identification, reference these public MIT-licensed prior works without importing their code or claiming built-in training, solver execution, or ISO 18571 compliance:
   - `Material_Model` (MIT License, Zhengxuan Yuan, 2023): <https://github.com/Kevoyuan/Material_Model>
   - `arTIco` (MIT License, IDIADA/THI, 2023): <https://github.com/Kevoyuan/arTIco>

## When LS-DYNA is not installed locally

This skill does **not** require a local Ansys LS-DYNA installation for preflight, planning, or evidence verification:

- Inspect user-provided keyword decks, logs (`d3hsp`, `messag`, `mes*`), and ASCII database files (`glstat`, `nodout`, `bndout`) directly read-only.
- Run `run-plan` with any unavailable solver name to produce a safe dry-run plan (`solverAvailability: "UNAVAILABLE"`, `overallStatus: "NOT_RUN"`, exit `0`).
- Exercise the complete offline workflow using the synthetic [elastic tensile coupon demo](examples/elastic-tensile-coupon/README.md) (`pass_run/`, `fail_run/`, `unknown_run/`).
