# Stage 6: solver settings

Explicit Verlet. Fields: numerics.dt_fixed (null = Peridigm's estimate × dt_safety), numerics.dt_safety,
numerics.t_final.

Use `peri_spec_recommend` for each. dt is checked against an independent stability limit (R-TI-01); Peridigm's own
estimate is not trusted (see kb reviewed case t0). t_final is an observation window the user must accept: the
recommendation says how it was derived (wave transits or oscillation periods); confirm it with the user.

Stability is not accuracy: a dt that passes R-TI-01 can still be too coarse for a benchmark comparison.
