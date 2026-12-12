# Reviewed case T2 (current): Madenci & Oterkus (2014) §9.2 central-crack plate, scaled to P1

Source, original parameters and scaling: `experiments/04-calibration-cases/t2-mo2014-reference/README.md`;
case record: `experiments/04-calibration-cases/cases/t2mo/README.md`.

- Command: `bash experiments/04-calibration-cases/cases/pipeline.sh t2mo` (np 2). Solver 7.2 s, 241 steps,
  dt = 0.8 × Peridigm's estimate. Verdict accepted (all 8 required M8 rules PASS), replay equal.
- Against the numpy port of the book code (2D, dx 0.1 mm): growth starts 7.81 µs vs 7.47 µs; the crack runs about
  33 % faster (mean tip speed 2380 vs 1795 m/s). Causes not separated by runs (3D LPS vs 2D bond-based, coarser h,
  surface correction, effective dissipation about 1.76 G0).
- An earlier extraction reported a branch: damage spots at the free side edges. `crack_path` now excludes points
  within 2δ of the side edges and the re-extracted result shows no false branch (commit c2f1e4d).
- A first run whose crack ended on lattice ties was rejected on R-DMG-02 (`rejected-endpoint-tie/`).
