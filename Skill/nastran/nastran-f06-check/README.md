# MSC Nastran F06 log check

An MSC Nastran job can print an end banner after a fatal diagnostic. This read-only Python 3 checker scans a single text report to EOF. It requires only the standard library and prints one JSON object to stdout.

## Try it

From this directory, run the following commands. The final command intentionally exits with code 1.

```sh
python scripts/check_f06.py tests/normal.f06
python scripts/check_f06.py tests/fatal.f06
```

```json
{"status": "fail", "fatal": {"kind": "USER", "line": 2}, "end_line": 3, "action": "Inspect the fatal message before post-processing."}
```

| Evidence, in priority order | Status | Exit |
| --- | --- | --- |
| USER or SYSTEM FATAL MESSAGE anywhere in the report | fail | 1 |
| END OF JOB with neither fatal marker | pass | 0 |
| Neither marker, empty file or read error | unknown | 2 |

Locations are one-based physical text lines. The output records the first fatal message and last matching end banner. Missing evidence is JSON null. An unknown status requires checking file access and job status.

## Scope

Use one complete MSC Nastran run per file. The reader recognizes English, line-leading messages with optional printer carriage control, whitespace and asterisks. It accepts mixed case and spaced stars in the end banner. UTF-8 decoding replaces invalid bytes. Use ASCII-compatible text with intact markers. A quoted marker on its own line can look like a real diagnostic.

This check cannot certify completeness, detect every failure or establish numerical or physical validity. Inspect warnings, requested result tables, constraints and applicable engineering checks separately. See [SKILL.md](SKILL.md) for the agent workflow.

## Tests and provenance

Run `python -m pytest -q tests` with pytest installed. The three small fixtures were written by hand. The SYSTEM variant is derived in memory from the USER example. The tests invoke the CLI in isolated Python mode with site packages disabled.

The check follows the workflow described in [issue #52](https://github.com/Cai-aa/CAE-Agent-Hub/issues/52), inspired by [cae-lanes](https://github.com/Amano-Tooko/cae-lanes). No solver, license, live service or external CAE package is required. This contribution uses the repository's [MIT license](../../../LICENSE).
