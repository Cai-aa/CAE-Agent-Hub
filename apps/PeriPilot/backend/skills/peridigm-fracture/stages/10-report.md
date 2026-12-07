# Stage 10: verification and report

1. `peri_result_verify` → verdict accepted / rejected / unresolved with the failed or unknown rules and caveats.
2. `peri_report` → evidence pack (hash chain spec → input → binary → log → output → extractor → QoI → verdict,
   report.md, figures, replay.sh).
3. Tell the user: verdict, key QoI with units, what was assumed (fields with status assumed, the s0 formula
   status), any repair (action, changed numerics/env, protected diff = 0) and where the pack is.

Never upgrade a verdict: UNKNOWN is not PASS, and rejected stays rejected.
