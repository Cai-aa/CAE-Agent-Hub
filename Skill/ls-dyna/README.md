# LS-DYNA Skills

[English](README.md) | [简体中文](README.zh-CN.md)

This directory contains reusable, solver-free, evidence-first skills for LS-DYNA workflows (Python 3.10+ standard library only, zero third-party dependencies).

| Folder | Contents |
| --- | --- |
| [`lsdyna-evidence-check/`](lsdyna-evidence-check/README.md) | Complete offline LS-DYNA workflow skill: read-only deck preflight (`deck`), dry-run execution & sweep planning (`run-plan`, `sweep-plan`), job log evidence gate (`job`), ASCII numerical result checks (`results`), deterministic JSON schema, and synthetic [elastic tensile coupon demo](lsdyna-evidence-check/examples/elastic-tensile-coupon/README.md). |

See [`lsdyna-evidence-check/SKILL.md`](lsdyna-evidence-check/SKILL.md) for the full workflow router and guardrails (`physicalValidation` is always `"NOT_RUN"`).
