# Stage 7: output settings

Fields: protected.qoi (subset of displacement_history, reaction_force, crack_initiation_time, crack_tip_history,
crack_path, damage_field; ask the user), protected.acceptance (recommend; with damage, damage reconstruction is
recommended), numerics.output_every (derived: R-OUT-02 needs every step when damage is reconstructed).

Then `peri_spec_gaps` must say `ready_to_freeze`. Call `peri_spec_freeze` without confirm, show the summary, wait
for the user's "yes", then `peri_spec_freeze` with the token.
