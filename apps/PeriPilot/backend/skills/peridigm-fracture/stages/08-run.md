# Stage 8: run and repair

1. `peri_case_compile` → snapshot name.
2. `peri_case_check` → every required rule must PASS. On `CHECK_FAILED:<rule>` read `diagnosis`:
   - class E5 or no actions: go back to the user with the failing rule and what it means; fix by a new revision
     (`peri_spec_revise`, set with quotes, freeze again).
   - class E1–E4 with actions: choose one action id and call `peri_run_repair` on the snapshot.
3. `peri_run_submit` (waits). On `RUN_FAILED:E*` read `diagnosis` and call `peri_run_repair` with one listed
   action on the run id. The repair returns a child run with `protected_diff` (must be empty) and the remaining
   budget. Tell the user what was changed and why.
4. If the rules could not classify the failure, read `peri_run_logs`, decide the class, and pass your reading as
   `diagnosis` together with an action id of that class.
5. `REPAIR_BUDGET_EXHAUSTED` → stop; the result is unresolved. `REPAIR_PROTECTED_DIFF` → the action would have
   changed the confirmed problem; nothing ran; report it.

Details per class: `pd-diagnosis`.
