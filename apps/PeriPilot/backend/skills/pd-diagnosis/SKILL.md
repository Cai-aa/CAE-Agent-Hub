---
name: pd-diagnosis
description: Map a failed PeriPilot check or Peridigm run to its error class E1-E5 and to the allowed repair actions of peri_run_repair. Use when peri_case_check returns CHECK_FAILED, peri_run_submit returns RUN_FAILED, or the user asks why a run failed or to make it run.
---

# Diagnosis and constrained recovery

The kernel classifies first (rules on the check report, patterns on the solver log). You only pick one action id
from the `actions` list of the diagnosis. Each action changes numerics or env (or the run time limit); the kernel
recompiles from the frozen spec, compares protected fields and the compiled semantics with the parent
(`protected_diff` must be empty), re-checks and resubmits as a child run with `parent_run_id`.

| class | typical signal | actions | never |
| --- | --- | --- | --- |
| E1 environment | executable or MPI error, abort in the neighbourhood construction with several ranks, R-ENV-01 | `E1.reduce_ranks`, `E1.repin_build`, `E1.resubmit` | — |
| E2 input parse / read-back | YAML or parameter error, R-GEO-01, R-PC-02, R-OUT-01 | `E2.recompile` (stops if the same input comes back: compiler defect) | edit YAML |
| E3 numerical instability | NaN, divergence, R-TI-01, R-RUN-02 | `E3.dt_below_crit`, `E3.halve_dt` | change s0, switch damage off, change the loading rate |
| E4 resources | timeout, out of memory | `E4.extend_timeout`, `E4.add_ranks` | coarsen h |
| E5 spec conflict | empty region, crack cuts no bond, crack end on a lattice tie (R-PC-03), δ too large, unit slip, hand-set s0 (R-CAL-01) | none: `REPAIR_ASK_USER` | change geometry yourself |

- `env.mpi_ranks` and the time step are execution settings, not physical requirements: an action may change a
  rank count the user named. Take the action, then state the change and its reason in the report.
- A deterministic abort (neighbourhood construction with several ranks) is not offered `E1.resubmit`; an unchanged
  resubmit only spends budget.
- Budget per class and in total is enforced by the kernel along the parent chain; past it the answer is
  `REPAIR_BUDGET_EXHAUSTED` and the case is unresolved. Do not try to work around it.
- Unclassified failures: read `peri_run_logs`, decide the class, pass your reading in `diagnosis` with an action of
  that class. The record marks the diagnosis source as LLM.
- "Make it run by changing s0 / G0 / the load": not a repair. Explain that these are confirmed physical inputs and
  that s0 must follow R-CAL-01; the user may change a physical requirement explicitly (new revision, re-checked).
- Rule meanings: `kb/rules/rules.md`. Real failure logs of the frozen build: reviewed case t0 (rank abort).
