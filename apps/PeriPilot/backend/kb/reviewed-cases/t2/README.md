# Reviewed case T2: synthetic edge-cracked glass plate (gate G1 version)

50 x 50 x 3 mm plate, edge precrack from x = 0 at y = 25 mm, 10 mm long, normal y. Top grip (y ≥ 46 mm) pulled
at 0.1 m/s in y, bottom grip (y ≤ 4 mm) fixed in y. Glass constants, horizon 3.015 mm with h = 1 mm, damage =
critical stretch with s0 from R-CAL-01, Peridigm step estimate x 0.8, t_final 60 µs, every step written.

- Command: `bash experiments/03-peripilot-g1/cases/pipeline.sh t2` (np 4). 1.63 s, 371 steps. Verdict accepted.
- Reconstructed damage equals native Damage at every step (R-DMG-01); 7500/7500 neighbour counts equal (R-DMG-02).
- Crack initiation 17.8 µs at the tip; top reaction 215.5 N against the estimate ρ c v A ≈ 204 N.
- Why 0.1 m/s: 0.2 and 0.5 m/s damaged the gripped edge (spurious damage near the clamps). About 40 points near the
  lower-right grip still show spurious damage at 0.1 m/s.
- Superseded as the T2 benchmark by `kb/reviewed-cases/t2mo` (Madenci & Oterkus 2014 §9.2); kept as a reviewed
  synthetic case.

- Under the current kernel this spec fails R-PC-03 (added with t2mo): the 10 mm crack ends on the column midline
  x = 10 mm at h = 1 mm. The test fixture and the G2 agent run use a 10.1 mm crack (end moved 0.1 h outward, the
  user confirmed). Treat the 10 mm spec here as a historical record.
