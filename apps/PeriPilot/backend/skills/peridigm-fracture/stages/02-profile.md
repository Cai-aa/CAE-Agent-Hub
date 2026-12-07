# Stage 2: profile selection

P1 = 3D, uniform horizon, regular lattice, LPS elastic (Peridigm `Elastic`), influence function One, critical
stretch damage (or none for elastic benchmarks), explicit dynamics. Supported geometry, load types and QoI are
listed by `peri_env_inspect`.

Out of P1 (answer "not supported in this prototype"): contact or impactors (e.g. Kalthoff–Winkler), plasticity
or other constitutive laws, variable horizon, several materials, implicit/quasi-static solvers, cracks with a
normal other than y.

`peri_spec_gaps` reports `out_of_profile` items (rule R-PROF-01). Do not rephrase an unsupported request into a
supported one without the user's explicit agreement.
