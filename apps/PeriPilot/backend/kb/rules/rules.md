# Rule index (P1)

Each rule is code in `src/peripilot/checker.py` (pre-run, M3), `verifier.py` (post-run, M8) or `repair.py` (M6).
Thresholds are named constants in `profile.py` / `clarify.py` / `repair.py`; this file names the constant, never
its value. A FAIL blocks submission (M3) or acceptance (M8). UNKNOWN is never PASS.

| rule | checks | constant | repair class if it fails | source |
| --- | --- | --- | --- | --- |
| R-UNIT-01 | SI magnitude of ρ, E, ν, G0, lengths, t_final, h | `profile.SI_RANGES` | E5 (ask the user: likely a unit slip) | — |
| R-PROF-01 | constitutive, influence, damage, geometry, load types, QoI inside P1 | `profile.CONSTITUTIVE`, `INFLUENCE`, `DAMAGE`, `GEOMETRY`, `LOAD_TYPES`, `QOI` | not repairable: say "unsupported" | task book §1 |
| R-ENV-01 | spec pins the configured Peridigm binary (sha256) | — | E1 (`E1.repin_build`) | WP0.1 build record |
| R-NL-01 | m = δ/h inside the profile range | `profile.M_RANGE` | E5 | Bobaru et al. on m-convergence; range initial |
| R-NL-02 | δ smaller than crack length, ligament, in-plane size | — | E5 | — |
| R-NL-03 | δ not on a lattice shell (neighbour set unstable under round-off) | `profile.SHELL_CLEARANCE` | E5 | Peridigm FindPointsWithinRadius |
| R-CAL-01 | compiled Critical Stretch equals the profile s0(G0) formula | `profile.S0_FORMULA` | E5 (s0 is never repaired) | Madenci & Oterkus (2014); status assumed (calibration gate failed, effective energy ≈ 1.76 G0) |
| R-GEO-01 | Σ point volumes = geometric volume | — | E2 (recompile) | — |
| R-BC-01 | every load/constraint region selects points | — | E5 | — |
| R-BC-02 | regions pairwise disjoint | — | E5 | — |
| R-BC-03 | prescribed layer thickness ≥ δ | — | E5 | volume-constraint practice |
| R-PC-01 | bonds cut by the compiled filter = bonds crossing the spec crack, none on the plane | — | E5 | — |
| R-PC-02 | compiled crack length = spec length within h/2 | — | E2 | — |
| R-TI-01 | dt ≤ independent stability limit of the linearised LPS operator | — | E3 (`E3.dt_below_crit`, `E3.halve_dt`) | T0 finding |
| R-OUT-01 | variables needed by the QoI are written | `profile.QOI_VARIABLES` | E2 | — |
| R-OUT-02 | every step when damage is reconstructed, enough outputs otherwise | `profile.MIN_OUTPUTS` | E5 (re-evaluated after an E3 dt repair) | irreversible bonds |
| R-RUN-01 | run reached t_final | — | E4 / see log | — |
| R-RUN-02 | no NaN/Inf in outputs | — | E3 | — |
| R-RUN-03 | output hash equals the one recorded at completion | — | stop (stale output) | — |
| R-PHY-01..03 | damage in [0,1], zero at t=0, prescribed regions follow their BC | `profile.DAMAGE_*` | stop, report | — |
| R-DMG-01 | reconstructed damage equals native Damage | `profile.DAMAGE_AGREEMENT_MIN` | stop, report | P1 damage definition |
| R-DMG-02 | native neighbour counts equal the independent list after the precrack cut | — | stop, report | — |
| R-REP-01 | (provenance tag) value changed by an M6 catalog action | `repair.BUDGET_PER_CLASS`, `BUDGET_TOTAL`, `DT_CRIT_FRACTION` | — | task book §4 M6 |
