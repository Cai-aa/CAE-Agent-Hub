# `lsdyna-evidence-check`

[English](README.md) | [简体中文](README.zh-CN.md)

Read-only, install-free Python CLI (3.10+ standard library only) for evidence-first LS-DYNA workflows: deck preflight (`deck`), dry-run execution and sweep planning (`run-plan`, `sweep-plan`), job log verification (`job`), and ASCII numerical result checks (`results`). Emits deterministic JSON evidence conforming to [`references/evidence-schema.json`](references/evidence-schema.json) under the restricted ASCII grammar `lsdyna-ascii-restricted-v1`.

See [`SKILL.md`](SKILL.md) for the complete 7-stage workflow router and [`examples/elastic-tensile-coupon/README.md`](examples/elastic-tensile-coupon/README.md) for the offline synthetic end-to-end demo (`pass_run/`, `fail_run/`, `unknown_run/`).

## Usage

```text
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir <path> [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py results --run-dir <path> --spec <spec.json> [--export-csv <out.csv>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py deck --run-dir <path> --input <main.k> [--spec <spec.json>] [--max-include-depth <N>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py run-plan --run-dir <path> --input <main.k> --solver <solver> --ncpus <N> [--memory <mem>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py sweep-plan --spec <sweep.json> [--json]
```

### M3 subcommands (`deck`, `run-plan`, `sweep-plan`)

- **`deck`**: read-only preflight verifying `*KEYWORD`/`*END`, resolving scoped `*INCLUDE` trees (quoted or unquoted) with cycle/depth checks, recording card and `*MAT_*` inventory verbatim, and reporting unsupported variants (`*INCLUDE_TRANSFORM`, `*INCLUDE_PATH`) as `UNKNOWN` (exit `3`). Optional `--spec` checks `requiredCards`, `expectedMaterials`, and `requiredParameters`.
- **`run-plan`**: strictly read-only dry-run planner emitting a safe `argv` list (`shell: false`, no command string), expected logs (`d3hsp`, `messag` or `mes0000..mes{N-1}`), and `solverAvailability`. Missing solver reports `NOT_RUN` (exit `0`). Never executes any solver from the CLI.
- **`sweep-plan`**: deterministic, bounded parameter sweep matrix from an explicit JSON spec (`seed`, `units`, `maxRuns`, bounded `parameters`). Zero solver runs, zero filesystem mutations.
- **Guarded execution adapter (`scripts/run_plan.py:execute_guarded_run`)**: library-only helper requiring `authorized=True`, input/solver validation, `shell=False`, `timeout`, isolated `output_root`, and mandatory post-run `check_job` verification.

### `results` spec example

```json
{
  "units": {
    "time": "ms",
    "energy": "N*mm",
    "displacement": "mm",
    "force": "N"
  },
  "glstat": {
    "file": "glstat_elastic.txt",
    "energyRatioMin": 0.99,
    "energyRatioMax": 1.01,
    "maxHourglassToInternalRatio": 0.02
  },
  "nodout": {
    "file": "nodout_elastic.txt",
    "nodeId": 101,
    "channel": "x_disp"
  },
  "bndout": {
    "file": "bndout_elastic.txt",
    "boundaryId": 1,
    "channel": "x_force"
  },
  "pairing": {
    "alignmentMethod": "exact"
  },
  "reference": {
    "file": "reference_force_disp.csv",
    "maxRmse": 1.0,
    "maxMae": 1.0,
    "maxAbsError": 2.0
  }
}
```

### Options (`job`)

| Flag | Description |
| --- | --- |
| `--run-dir <path>` | Required. Directory to inspect read-only. |
| `--required-log <rel>` | Relative POSIX path inside `--run-dir` that must exist and terminate normally. Repeatable. |
| `--expected-output <rel>` | Relative POSIX path inside `--run-dir` expected to exist and be non-empty. Repeatable. |
| `--expected-mpp-ranks <N>` | Positive integer `N`. Requires `mes0000` through `mes{N-1}` padded to `max(4, len(str(N-1)))` digits. |
| `--max-file-bytes <N>` | Per-file read budget in bytes (default: `16777216`, 16 MiB). Oversized files report `UNKNOWN` without truncation. |
| `--max-total-bytes <N>` | Cumulative read budget in bytes (default: `134217728`, 128 MiB). |
| `--json` | Emit structured JSON output (default behavior). |

### Exit codes

| Code | `overallStatus` | Meaning |
| --- | --- | --- |
| `0` | `PASS` | Every inspected log has exactly one normal termination banner, no fatal errors or conflicts, and any requested MPP ranks/outputs satisfy local presence rules. Warnings are preserved separately in `warnings`. |
| `1` | `FAIL` | Error termination banner, fatal error diagnostic, conflicting banners, missing required log, MPP rank gap/shortfall, or security boundary violation. |
| `2` | `UNKNOWN` | CLI argument or usage error (`workflowStage: "cli_argument_validation"`, `solverStatus: "NOT_RUN"`). |
| `3` | `UNKNOWN` | Absent logs, truncated/unrecognized logs, invalid UTF-8, over-budget files, or missing/empty expected output without a definite failure. |

## Example JSON output

```json
{
  "schemaVersion": "1.0.0",
  "tool": "lsdyna-evidence-check",
  "command": "job",
  "workflowStage": "job_evidence_check",
  "overallStatus": "PASS",
  "solverStatus": "NORMAL_TERMINATION",
  "physicalValidation": "NOT_RUN",
  "exitCode": 0,
  "scope": {
    "grammarVersion": "lsdyna-ascii-restricted-v1",
    "checkedFiles": ["d3hsp", "messag"],
    "notVerified": [
      "physical_accuracy",
      "mesh_convergence",
      "material_calibration",
      "live_solver_execution",
      "native_release_parity"
    ]
  },
  "checks": [
    {
      "id": "log_termination.messag",
      "status": "PASS",
      "expected": "exactly one normal termination banner",
      "actual": "NORMAL_TERMINATION",
      "reason": "Found exactly one documented normal termination banner and no fatal error markers.",
      "evidence": [
        {
          "evidenceType": "normal_termination",
          "relativePath": "messag",
          "sha256": "<64-hex-sha256>",
          "line": 2,
          "excerpt": "N o r m a l    t e r m i n a t i o n",
          "actualValue": "NORMAL_TERMINATION"
        }
      ]
    }
  ],
  "warnings": [],
  "resultInventory": []
}
```

## Security & privacy guarantees

- Read-only: never writes, creates, or modifies files in `--run-dir`.
- Scoped paths: rejects path traversal (`..`), drive-qualified paths, absolute paths, symlinks, and Windows junctions/reparse points fail-closed without reading or hashing targets.
- Path sanitization: redacts host absolute paths from JSON outputs (including CLI error messages and log excerpts).
- Bounded reads: enforces per-file and cumulative byte limits without silent truncation.

## Scope & limitations

- All offline unit tests use **synthetic fixtures** to verify the parser contract only. They do not validate a live Ansys LS-DYNA solver, release parity, mesh convergence, energy balance, contact stability, or physical accuracy.
- `physicalValidation` is always `"NOT_RUN"`. Non-empty expected output files never prove binary integrity or physical validity.
- Full grammar and official documentation links live in [`references/sources-and-grammar.md`](references/sources-and-grammar.md).

## Sources & attribution

- Official Ansys documentation:
  - [Implicit Analysis Guide — database cards](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/lsdi_cc_analyses.html)
  - [Solution message files (section 11.1)](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/lsdyna_imp_an/ch11s01.html)
  - [Solution message files (section 11.2)](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/ch11s02.html)
  - [LS-DYNA Keyword User's Manual, Volume I, R13](https://lsdyna.ansys.com/wp-content/uploads/2025/02/LS-DYNA_Manual_Volume_I_R13.pdf)
- Prior-work motivation (MIT License; no project code, private data, or native solver output imported):
  - [Material_Model](https://github.com/Kevoyuan/Material_Model) (MIT, Zhengxuan Yuan, 2023)
  - [arTIco](https://github.com/Kevoyuan/arTIco) (MIT, IDIADA/THI, 2023)
