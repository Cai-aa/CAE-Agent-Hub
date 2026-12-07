# Stage 3: material and fracture parameters

Fields: protected.material.rho, E, nu, G0. s0 is derived from G0 by the profile formula (R-CAL-01) and is never
asked, set or repaired. With `protected.model.damage = none` neither G0 nor s0 is needed: the kernel marks an
unknown G0 as not applicable (source derived, R-CAL-01); do not ask for it or fill it. If damage is switched to
critical_stretch, G0 becomes required again.

If the user names a material but no numbers, call `peri_spec_recommend` for each field with `hint` = material
name; present value, basis and impact together, and set them only after the user confirms
(`recommended_confirmed`, `rec`, `quote`). If the table has no entry, ask for the numbers.

Common errors: E in GPa entered as a bare number (R-UNIT-01 catches magnitude slips), ν taken from a 2D
bond-based paper (the 3D LPS model needs the real ν), G0 confused with K_IC.

Background: `pd-model-profile`.
