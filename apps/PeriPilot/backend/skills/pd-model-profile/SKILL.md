---
name: pd-model-profile
description: What the PeriPilot profile P1 (3D LPS elastic + critical stretch, Peridigm Elastic) contains, how the horizon delta and lattice spacing h are chosen, and where the s0-from-G0 formula comes from. Use when choosing or explaining delta, h, m, s0, or deciding whether a request is inside P1.
---

# Profile P1

- Constitutive: Peridigm `Elastic` = linear peridynamic solid (LPS), influence function One, weighted volume m
  computed by discrete sums. Parameters as parsed by the frozen build: `kb/peridigm-docs@f25c4928/material-elastic-lps.md`.
- Damage: `Critical Stretch`, irreversible, point damage = broken bonds / initial bonds
  (`kb/peridigm-docs@f25c4928/damage-critical-stretch.md`).
- Solver: explicit Verlet (`solver-verlet.md`); Peridigm's own step estimate (`critical-time-step.md`) is not
  trusted, R-TI-01 computes the limit independently.
- Precracks: Rectangular_Plane bond filters with normal y (`bond-filter-rectangular-plane.md`); R-PC-01/02 check
  that the compiled filter cuts exactly the bonds crossing the requested crack.

## δ, h and m

δ is part of the model (protected): it sets the nonlocal length scale, enters s0 through R-CAL-01 and changes
stiffness near boundaries. h is numerics. The recommender picks h from the in-plane size and δ = m·h with an m
inside R-NL-01 that keeps δ off the lattice shells (R-NL-03) and below the geometric features (R-NL-02); see
`peri_spec_recommend protected.model.horizon` for the values and the reviewed cases it relies on. v0.1 does no
horizon sensitivity study: say so if the user asks whether results depend on δ.

## s0 from G0 (R-CAL-01)

The expression, its literature source and its status are returned by `peri_env_inspect` (`s0_formula`) and live
only in `profile.py`. It is the 3D ordinary state-based result of Madenci & Oterkus (2014) with ω = 1 and the
continuum m, and reduces to the Silling–Askari bond-based expression at ν = 1/4. Status **assumed**: Peridigm uses
the discrete m without partial volumes, and the energy-balance calibration
(`experiments/04-calibration-cases/s0-calibration/`) did not pass: the effective fracture energy came out at about
1.76 G0, so the formula stays assumed.
Report this caveat with every damage result. s0 is never set by hand, never recommended separately and never
repaired; a hand-set s0 fails R-CAL-01.

Rule details: `kb/rules/rules.md`.
