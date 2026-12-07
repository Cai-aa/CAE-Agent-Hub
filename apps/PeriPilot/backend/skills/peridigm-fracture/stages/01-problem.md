# Stage 1: problem definition

Confirm: body shape and size (box Lx, Ly, Lz in m, or two_point L), precrack (x0, y0, length, normal y; or none),
how the body is loaded and held, and what the user wants to learn (QoI).

Commands: `peri_env_inspect` once (what P1 supports), `peri_spec_new`, then `peri_spec_set` for every value the
user stated, each with `quote`. Convert units to SI before setting (mm → m, GPa → Pa, µs → s) and keep the quote in
the user's units.

Common errors: assuming a plate thickness, assuming the crack is centred, assuming a load magnitude. These are
questions, not defaults. Coordinates: the box spans [0, Lx] × [0, Ly] × [0, Lz]; two_point puts the points at
x = ±L/2.

Next: `peri_spec_gaps`.
