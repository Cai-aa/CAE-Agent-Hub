---
name: lsdyna-evidence-check
description: Verify LS-DYNA job termination evidence read-only from d3hsp, messag, and mes* logs before reporting simulation status. Emits deterministic JSON under lsdyna-ascii-restricted-v1 and never claims physical validity from normal termination alone.
---

# LS-DYNA Evidence Check

Use this skill whenever an LS-DYNA run directory needs termination status verification before summarizing results, continuing post-processing, or reporting job success.

## Contract references

- Grammar & official Ansys provenance: [references/sources-and-grammar.md](references/sources-and-grammar.md)
- Output JSON schema: [references/evidence-schema.json](references/evidence-schema.json)
- CLI usage & exit codes: [README.md](README.md)

## Workflow

1. **Inspect environment and run status**
   Confirm the target run directory path and whether MPP shard count (`--expected-mpp-ranks`), required logs (`--required-log`), or expected outputs (`--expected-output`) are known. Do not run or re-run any solver from this skill.

2. **Run the read-only evidence checker**
   Execute with Python 3.10+ (standard library only, `-B` to avoid `__pycache__`):
   ```text
   python -B scripts/check.py job --run-dir <run-dir> --json
   ```
   Pass `--expected-mpp-ranks N`, `--required-log <rel>`, and `--expected-output <rel>` whenever those requirements are known.

3. **Gate claims on the returned exit code and JSON**
   - Exit `0` (`PASS`): report `NORMAL_TERMINATION` together with any entries in `warnings`. Explicitly note that `physicalValidation` is `"NOT_RUN"` and that normal termination does not prove physical accuracy, mesh convergence, material calibration, or live release parity.
   - Exit `1` (`FAIL`): **stop** and do NOT claim simulation success. Report the failing check IDs, line numbers, excerpts, and SHA-256 hashes from `checks`.
   - Exit `2` (`UNKNOWN`, `cli_argument_validation`): fix the invalid CLI arguments and re-run.
   - Exit `3` (`UNKNOWN`): **stop** and do NOT claim simulation success. Explain what is missing, incomplete, unreadable, over-budget, or undecodable.

4. **Ask for missing evidence when blocked**
   If status is `FAIL` or `UNKNOWN`, ask the user for the missing logs, intended MPP rank count, or corrected run directory rather than guessing or extrapolating from prose or non-empty binary files.
