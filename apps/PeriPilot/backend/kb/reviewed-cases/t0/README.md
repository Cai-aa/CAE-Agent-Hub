# Reviewed case T0: two-point LPS oscillator (gate G1)

Two material points 1 mm apart (one bond), soda-lime glass constants, no damage, horizon 3.015 mm, opposite
initial displacements ±1e-7 m along x, free vibration for 4 periods with a fixed step of T/1000, output every step.

- Command: `bash experiments/03-peripilot-g1/cases/pipeline.sh t0` (np 1). Peridigm wall 0.37 s, 4000 steps. Verdict accepted.
- Offline evaluator (not visible to the agent): max relative error 3.88e-5 against the continuous oscillator.
- Finding: Peridigm's own stable step estimate for this case is 1.28e-6 s while the independent limit (R-TI-01) is
  7.95e-8 s. Using Peridigm's estimate (dt_fixed null) is unsafe here; a fixed dt below the independent limit is needed.
- Running on more MPI ranks than the point set supports aborts in the neighbourhood construction (E1, see pd-diagnosis).
- Files: `spec.json` (frozen), `input.yaml` (compiled), `chain.json` (hash chain), `report.md`.
