---
name: pd-postprocess
description: Definitions of the PeriPilot QoI (displacement history, reaction force, crack initiation time, crack tip history, crack path, damage field), the figures in the evidence pack and how to read the report. Use after a run completes, when the user asks for results, plots, crack paths or the evidence pack.
---

# Post-processing and report

All QoI come from `peri_result_extract` (independent reader of the Exodus file).

| QoI | definition | output variables |
| --- | --- | --- |
| displacement_history | per-region mean displacement at every output | Displacement |
| reaction_force | −Σ F·V over a loaded or constrained region, per output | Force_Density, Volume |
| crack_initiation_time | first output with damage > 0 | Damage |
| crack_tip_history | furthest x of points with damage at or above the crack threshold near the crack line | Damage |
| crack_path | points with damage at or above the crack threshold; branch angle for branching cases (report only) | Damage |
| damage_field | Peridigm Damage per point and output | Damage |

The crack threshold is a profile constant (`profile.DAMAGE_CRACK_THRESHOLD`). Crack-shape comparisons are report-
only and never decide acceptance.

Verification (`peri_result_verify`): run completeness (R-RUN-01), no NaN (R-RUN-02), output hash (R-RUN-03),
physical plausibility (R-PHY-01..03), independent damage reconstruction (R-DMG-01) and neighbour lists (R-DMG-02).

Report (`peri_report`): `report.md`, `chain.json` (hash chain), `figures/` (damage on the mid-plane at four
times when damage is written; displacement history; crack tip, reaction and path panels), `replay.sh`
(regenerates everything from the spec and diffs it). For 3D views the box has ParaView (pvbatch) in
`experiments/01-paraview/`.

When presenting results: verdict first, then QoI with units and the time they refer to, then assumptions and
caveats (s0 status), then the pack path.
