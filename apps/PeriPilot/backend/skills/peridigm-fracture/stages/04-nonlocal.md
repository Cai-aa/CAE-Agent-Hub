# Stage 4: horizon and discretisation

Fields: protected.model.horizon (δ, protected: it is a model length scale), numerics.h (lattice spacing, derived).

If the user gives δ, set it with a quote. If not, `peri_spec_recommend protected.model.horizon` returns δ with
the point count and the features it was checked against (R-NL-02); ask the user to confirm. Then
`peri_spec_recommend numerics.h` and set it (`derived`).

Constraints the kernel checks: m = δ/h range (R-NL-01), δ below the crack length, ligament and in-plane size
(R-NL-02), δ off the lattice shells (R-NL-03), h divides every dimension (R-GEO-01). Never coarsen h to make a
run cheaper without the user's decision; that changes the discretisation of the confirmed problem.

After h is set, run `peri_spec_gaps` again. A `conflict` on protected.precrack with rule R-PC-03 means an interior
crack end sits exactly on a lattice tie. `peri_spec_recommend protected.precrack` returns the end moved off the
tie; show the user the old and new crack length and set it only after the user confirms (`recommended_confirmed`
with the rec id and the user's words). Do not freeze while the conflict is open.
