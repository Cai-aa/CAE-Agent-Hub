# Reviewed case T3: dynamic branching in a precracked glass plate (gate G1 version)

Literature setting: Ha & Bobaru (2010), 2D bond-based, δ = 1 mm, 12 MPa traction on the top and bottom edges.
G1 version: 3D LPS, ν = 0.22, δ ≈ 1.5 mm, 5 MPa (12 and 7.56 MPa broke the whole ligament where the two stress
waves meet). These differences are recorded; the branch angle is report-only.

- Command: `bash experiments/03-peripilot-g1/cases/pipeline.sh t3` (np 2). 23.0 s, 569 steps. Verdict accepted.
- Initiation 4.04 µs; branching at x ≈ 63 mm; arms ±17.4°, 34.9° total (report only).
- Scaling on this box: np 2 took 23 s, np 4 took 166 s, np 1 46 s. Cause (experiments/04-calibration-cases/np4-diagnosis):
  OpenBLAS starts 8 threads per rank; with OPENBLAS_NUM_THREADS=1, np 4 took 12.2 s. The global setting is not
  decided; use 1 or 2 ranks.
- δ = 1 mm at 12 MPa (`experiments/04-calibration-cases/cases/t3d1`): the run is accepted by M8 but the whole
  ligament spalls at 3.2–4.0 µs (bound 7.93 MPa), so a step load does not reproduce branching in this model.
- t3d1r (`experiments/04-calibration-cases/cases/t3d1r`): same δ = 1 mm and 12 MPa reached by a linear traction ramp
  over 2H/c = 14.37 µs (crack length 50 mm + 0.1 h for R-PC-03); accepted, the crack propagates and then branches.
  np 2, solver 129.8 s, 857 steps.
