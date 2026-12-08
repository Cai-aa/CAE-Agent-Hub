# PeriBench v1

An end-to-end benchmark for PeriPilot. Each case is scored against a reference that the agent never sees: an
analytic solution, a fracture-mechanics estimate, or a published result. The design follows the evaluation of
Foam-Agent on FoamBench (Yue et al., *CMAME* 461 (2026) 119271): crash-free execution and physical fidelity are
reported separately, because a run that finishes is not necessarily a run that is right.

## Metrics

| metric | meaning |
| --- | --- |
| `M_exec` | 1 if the solver finished (`solver_completed`) **and** PeriPilot's own M8 verdict is `accepted` |
| `M_fid` | each reference metric is bucketed 1 / 0.5 / 0 for relative error ≤ tol, ≤ 3 tol, larger; the case score is the mean over its scored metrics; 0 when `M_exec` = 0 |
| `M_spec` | agent tier only: fraction of the gold spec's protected leaves that the agent's spec reproduces (s0 excluded because it is derived; loads and constraints matched by content, renames allowed, extra entries count as misses) |

Metrics marked *information* are reported but not scored.

The evaluators in `peribench.py` read `out.e` themselves. They do not reuse PeriPilot's QoI code, except where
noted (PB-03 uses `crack_initiation_time` and the reaction force; PB-05 uses the `crack_path` branch detection).

## Cases

Ten cases at three levels, following FoamBench's split into basic and advanced cases. A case with variants
(PB-06, PB-07) runs once per variant and scores them together.

| id | level | case | reference | scored metrics |
| --- | --- | --- | --- | --- |
| PB-01 | verification | two-point LPS oscillator (glass, 1 mm bond) | analytic, ω² = 36K / (ρ r0²) | displacement history NRMSE ≤ 1 %, period ≤ 1 % |
| PB-02 | verification | elastic wave in a 100 × 5 × 5 mm glass bar, end driven at 1 m/s | 1D bar theory | front speed vs c0 = √(E/ρ) ≤ 5 %, particle velocity behind the front vs v0 ≤ 5 % |
| PB-06 | verification | quasi-static tension of a 60 × 20 mm glass strip, 3 mm and 9 mm thick | uniaxial stress | apparent Young's modulus from a gauge section ≤ 5 %, for each thickness |
| PB-03 | fracture | single-edge-notched glass plate (a/W = 0.2) under slow tension | LEFM: K_I = σ√(πa)F(a/W), K_Ic = √(E G0) | nominal stress at crack initiation ≤ 15 %, peak crack speed < Rayleigh speed |
| PB-04 | fracture | central-crack steel plate, Madenci & Oterkus (2014) §9.2 in 3D | book code (numpy port, 2D bond-based) | growth start ≤ 10 %, mean tip speed ≤ 15 %, peak crack speed < c_R |
| PB-05 | fracture | dynamic branching in a precracked glass plate (Ha & Bobaru 2010 setting, 5 MPa) | experiments and the 2D PD literature: the crack branches | branching occurs, peak crack speed < c_R |
| PB-09 | fracture | notched three-point bend of a glass beam, quasi-static, a/W = 0.5, S/W = 4 | ASTM E399 SE(B) | load at crack initiation ≤ 15 % |
| PB-07 | impact | Kalthoff–Winkler, half model, maraging steel, 16.5 and 32 m/s | Kalthoff & Winkler (1987), about 70°; Silling (2003) PD about 68° | crack angle ≤ 7 % (about 5°) at each speed; the two angles within 5° of each other |
| PB-08 | impact | symmetric plate impact (glass flyer 5 mm at 3 m/s, target 10 mm) | 1D wave interaction | spall plane at mid-target (error ≤ 0.1 d); mean damage more than 2δ from that plane ≤ 0.05; the interface stays intact |
| PB-10 | impact | offset-notch concrete beam under impact, John & Shah (1990), offset 0.5 | experiments (qualitative) | the crack starts at the notch, not at mid-span; it runs to the load point |

Modelling choices that P1 forces, recorded in each builder's docstring:

- P1 precracks are planes with normal y. The bending beams (PB-09, PB-10) therefore lie along y, with their depth
  along x.
- P1 has a single precrack, so PB-07 models the lower half of the Kalthoff–Winkler plate. The symmetry plane is
  approximated by fixing u_y on a layer one horizon thick.
- Plate impact (PB-08) is modelled as one bonded body with a velocity jump, because P1 has no contact.
- Notch and crack ends are moved 0.1 h off column midlines where R-PC-03 requires it.

PB-04 and PB-05 come from `kb/reviewed-cases/t2mo` and `t3`. Their specs are re-pinned to the local Peridigm
build. PB-05's crack is lengthened by 0.1 h because `t3` predates rule R-PC-03: its crack end lies on a lattice
tie, and the current checker rejects it.

Every case has an English and a Chinese prompt (`prompt_en`, `prompt_zh` in `peribench.py`) that states all the
protected values, as FoamBench prompts do.

## Running

```bash
cd apps/PeriPilot/backend
source <your Peridigm env>        # PERIDIGM_BIN, PERIDIGM_ROOT; PERIPILOT_DAMAGE_PARAM_STYLE=split for split builds
.venv/bin/python bench/peribench.py list
.venv/bin/python bench/peribench.py run --out /tmp/pb-oracle                     # oracle tier: gold specs
.venv/bin/python bench/peribench.py run --out /tmp/pb-agent --specs <dir>        # agent tier: <spec_id>.json from an agent
```

Each run writes `results.json` (every number, plus run directories) and `results.md`. The full oracle tier (12 solver
runs) takes about 4 minutes on 2–4 ranks.

### Agent tier protocol

1. For each case, start a fresh workspace and give the agent the prompt (`prompt_en` or `prompt_zh`). Use spec id
   `pbNN`, as listed in the case's `spec_id`.
2. Let the agent work through the P1 route (MCP tools or `/chat`) until it freezes the spec. Answer clarifying
   questions only with values that are in the prompt.
3. Copy `specs/pbNN.json` from each workspace into one directory and run `peribench.py run --specs <dir>`.
   A missing spec counts as a failed case.

Report `M_spec`, `M_exec` and `M_fid` per case and the means. To measure prompt sensitivity, use three paraphrases
per case. Report the model and the date: the benchmark has not been run with a live model yet.

## Oracle results (v1)

See `results/oracle-v1.md`. On the machine used for this change (Peridigm 1.5.0 Dev, split Critical Stretch
build, 2–4 ranks), `M_exec` = 10/10 and the mean `M_fid` = 0.775.

| case | M_fid | what it shows |
| --- | --- | --- |
| PB-01 | 1.00 | the LPS kernel and time integration match the analytic oscillator (NRMSE 2.4e-5) |
| PB-02 | 0.75 | the front runs at 5786 m/s, 6.5 % above c0 = 5432 m/s and within 0.3 % of the dilatational speed c_p = 5804 m/s: with δ = 3 mm on a 5 mm cross-section the bar does not contract laterally (see PB-06) |
| PB-06 | 0.50 | the 9 mm strip gives E within 0.5 %; the 3 mm strip, one horizon thick, is 18 % too stiff (12.5 % above even the plane-strain value). A slab one horizon thick does not behave as a thin plate in 3D LPS |
| PB-03 | 1.00 | the stress at first bond breakage is within 2 % of the LEFM estimate (2.18 vs 2.14 MPa); the mean crack speed is 0.78 c_R, faster than the ~0.5–0.6 c_R of glass experiments |
| PB-04 | 0.83 | growth starts 5.6 % early, but the crack runs 20 % faster than the book code (2150 vs 1795 m/s) |
| PB-05 | 1.00 | the crack branches; the peak speed reaches 0.975 c_R |
| PB-09 | 0.00 | the crack starts at the notch tip, but at 32.4 N against 20.5 N from ASTM E399 (58 % high). The ligament is only 3.3 δ, so the horizon blunts the notch: a hypothesis, to test with h = 0.5 mm or a larger beam |
| PB-07 | 0.67 | at 16.5 m/s the crack leaves the notch at 71.6° (reference 70°). At 32 m/s it runs at 80°, and damage spreads through the impacted block: the impact strain v/c_p = 0.0057 equals s0 = 0.0056, and the prescribed velocity keeps pushing for 90 µs (2.9 mm) where a projectile would rebound. P1 has no contact to model that |
| PB-08 | 1.00 | at 3 m/s one spall plane forms at 9.88 mm against 10 mm. Damage elsewhere averages 0.008 and the interface 0.014. Spall completes at 1.28 × 3d/c0. At 5 m/s the whole bar fragmented (see below) |
| PB-10 | 1.00 | the crack starts at the notch and curves to the top face 0.197 half-spans from the load point. The threshold is 0.2, so this pass has almost no margin |

Findings across cases:

- **Cracks run fast.** PB-03, PB-04 and PB-05 all show crack speeds high compared with the references. This agrees
  with the calibration note in `profile.S0_FORMULA` (effective fracture energy about 1.76 G0 for a fast crack) and
  makes crack speed the first target for the s0 calibration work.
- **Thin slabs are stiff.** PB-06 and PB-02 show that a slab or bar one horizon thick responds as if it could not
  contract through its thickness. Most P1 cases (T2, t2mo, t3) are slabs one horizon thick, so their elastic
  response is likely stiffer than intended.
- **Length scale.** PB-09 fails where the ligament is only a few horizons long. A refinement study (h, δ) on PB-09 and
  PB-06 is the next step before reading these two as model errors.
- **Contact matters for impact.** PB-07 at 32 m/s is the case that most needs contact (v2).

### Choices made after the first run

These choices were made after seeing the first results, so they are listed here:

- The peak crack speed was first measured over 5 outputs. The tip moves in lattice steps, so that window measured
  the lattice and gave speeds above c_R that the crack never had. It is now the largest least-squares slope over a
  window that spans at least 10 h of crack advance.
- PB-03 first compared the stress once the tip had run 2 h (4.23 MPa, error 98 %). LEFM's K_Ic describes the onset
  of extension, so the scored metric now uses the first bond breakage. The 2 h value is still reported, as
  information only.
- PB-02's driven layer was first 2 mm thick. Rule R-BC-03 rejected it because the layer must be at least one
  horizon thick, so it is now 4 mm. The prompt was changed to match.
- PB-06 first measured stiffness between the grips (15 % high). It now uses a gauge section inside the strip, as an
  extensometer would. The 9 mm variant was added after the 3 mm strip came out 18 % stiff, to separate a thickness
  effect from an error in the evaluator.
- PB-07's impact strip first stopped at y = 46 mm, below a symmetry layer held in y. The strip between them sheared
  off. The impact now runs up to the symmetry plane, and the symmetry layer starts behind the strip.
- PB-07, PB-09 and PB-10 turn off damage reconstruction. R-OUT-02 requires output at every step for it, which
  would write 1–3 GB per run. The reviewed case t3 makes the same choice.
- PB-08 first passed with only the position of the most damaged cross-section scored, while the damage map showed
  the whole bar fragmenting at 5 m/s (impact stress about 2 × the bond strength E s0). A localisation metric was
  added (mean damage away from the predicted plane ≤ 0.05), and the speed was chosen from a sweep (2, 3, 5 m/s;
  3 and 6 mm bars): 3 m/s on the 3 mm bar, about 1.2 × the bond strength, gives one clean spall plane. 5 m/s scored
  0.15 away from the plane; 2 m/s on the 6 mm bar did not spall.
- PB-08's spall time first used the first damage anywhere near the spall plane. The compressive front already breaks
  some oblique bonds there, so the time now comes from the mean damage of the spall cross-section.

## Limits of v1

- Ten cases, all in profile P1 (LPS elastic, critical stretch, boxes, one precrack with normal y, no contact).
  Kalthoff–Winkler is a half model with an approximate symmetry layer. Plate impact is one bonded body.
- The PB-04 reference is a port of the book code, not experiment, and its growth-start definition is not recorded.
- PB-05 and PB-10 have qualitative references. Their path thresholds (branching yes or no; top reach ≥ 0.75 W and
  within 0.2 half-spans of the load) are judgement calls. The John & Shah (1990) critical offset of about 0.77
  should be checked against the paper.
- `M_fid` tolerances are set per metric by judgement. They are listed with each metric in the results.
- The KW material (maraging steel, G0 = 22170 J/m², as used in PD studies) and the concrete in PB-10 (G0 = 60 J/m²)
  are typical values, not values measured on the tested specimens.

## Planned

- v2: contact in P1, then Hertz elastic impact (contact time and peak force) and projectile impact on a glass plate.
- v3: non-box geometry, then the L-shaped panel (Winkler 2001).
- Agent tier with a live model: three paraphrases per case, as in the protocol above.
