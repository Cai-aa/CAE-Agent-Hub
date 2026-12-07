"""Spec builders for tests (same values as experiments/03-peripilot-g1/cases/*/spec.sh)."""
from peripilot import casespec as cs, profile, executor

GLASS = dict(rho=2440.0, E=72e9, nu=0.22, G0=3.8)
EXE_SHA = executor.exe_sha256()


def _common(s, horizon, damage="critical_stretch", qoi=("damage_field",), recon=True):
    for k, v in GLASS.items():
        s = cs.set_field(s, f"protected.material.{k}", v, "user")
    for k, v in (("constitutive", "lps_elastic"), ("influence", "one"), ("damage", damage), ("horizon", horizon)):
        s = cs.set_field(s, f"protected.model.{k}", v, "user")
    s = cs.set_field(s, "protected.qoi", list(qoi), "user")
    s = cs.set_field(s, "protected.acceptance", {"damage_reconstruction": recon}, "user")
    s = cs.set_field(s, "env.peridigm_build", EXE_SHA, "profile_default")
    return cs.set_field(s, "env.mpi_ranks", 4, "user")


def t0(**over):
    s = cs.new("t0")
    s = cs.set_field(s, "protected.geometry.type", "two_point", "user")
    s = cs.set_field(s, "protected.geometry.L", 1e-3, "user")
    s = cs.set_field(s, "protected.precrack", None, "user")
    s = _common(s, 3.015e-3, damage="none", qoi=("displacement_history",), recon=False)
    s = cs.set_field(s, "protected.loading[+]", {"name": "A", "region": "x < 0", "type": "initial_displacement", "dir": "x", "value": -1e-7}, "user")
    s = cs.set_field(s, "protected.loading[+]", {"name": "B", "region": "x > 0", "type": "initial_displacement", "dir": "x", "value": 1e-7}, "user")
    for k, v in (("h", 1e-3), ("dt_safety", 1.0), ("dt_fixed", 2.49869e-10), ("t_final", 4000 * 2.49869e-10), ("output_every", 1)):
        s = cs.set_field(s, f"numerics.{k}", v, "user")
    return _apply(s, over)


def t2(**over):
    s = cs.new("t2")
    for k, v in (("type", "box"), ("Lx", 0.05), ("Ly", 0.05), ("Lz", 0.003)):
        s = cs.set_field(s, f"protected.geometry.{k}", v, "user")
    # length 10.1 mm: a 10 mm crack would end on the column midline x = 10 mm (R-PC-03 tie)
    s = cs.set_field(s, "protected.precrack", {"x0": 0.0, "y0": 0.025, "length": 0.0101, "normal": "y"}, "user")
    s = _common(s, 3.015e-3, qoi=("reaction_force", "crack_initiation_time", "crack_tip_history", "damage_field"))
    s = cs.set_field(s, "protected.loading[+]", {"name": "top", "region": "y >= 0.0460", "type": "velocity", "dir": "y", "value": 0.1}, "user")
    s = cs.set_field(s, "protected.constraints[+]", {"name": "bottom", "region": "y <= 0.0040", "type": "fixed", "dir": "y"}, "user")
    for k, v in (("h", 1e-3), ("dt_safety", 0.8), ("dt_fixed", None), ("t_final", 60e-6), ("output_every", 1)):
        s = cs.set_field(s, f"numerics.{k}", v, "user")
    return _apply(s, over)


def _apply(s, over):
    for path, v in over.items():
        s = cs.set_field(s, path.replace("__", "."), v, "user")
    return cs.freeze(s)
