"""Profile P1: LPS elastic (Peridigm "Elastic"), influence function One, Critical Stretch damage.

Every threshold the M3/M8 rules compare against lives here and nowhere else.
"""
from __future__ import annotations

import math

NAME = "P1-LPS-critical-stretch"
IMPACT_NAME = "P3-LPS-impact"                      # two bodies with contact; rules in impact.py

CONSTITUTIVE = {"lps_elastic": "Elastic"}          # spec value -> Peridigm Material Model
INFLUENCE = {"one"}                                # Peridigm default; other options are outside P1
DAMAGE = {"critical_stretch": "Critical Stretch", "none": None}
GEOMETRY = {"box", "two_point"}
LOAD_TYPES = {"velocity", "displacement", "traction", "initial_displacement", "initial_velocity"}
CONSTRAINT_TYPES = {"fixed"}
DIRS = {"x", "y", "z"}
QOI = {"displacement_history", "reaction_force", "crack_initiation_time", "crack_tip_history",
       "crack_path", "damage_field"}

# R-NL-01: m = delta / h. Initial range; to be frozen on the development set.
M_RANGE = (3.0, 4.0)
# R-NL-03: |lattice shell radius - delta| must be at least this fraction of h (FindPointsWithinRadius
# includes or drops a neighbour at exactly delta depending on round-off).
SHELL_CLEARANCE = 1e-3
# R-UNIT-01: plausible SI magnitudes.
SI_RANGES = {"rho": (1e2, 3e4), "E": (1e6, 1.5e12), "nu": (-0.99, 0.499), "G0": (1e-2, 1e6),
             "length": (1e-6, 10.0), "t_final": (1e-9, 10.0), "h": (1e-7, 1.0)}
# R-OUT-02
MIN_OUTPUTS = 50
# R-DMG-01 gate (agreement fraction); R-PHY-* tolerances
DAMAGE_AGREEMENT_MIN = 0.999
DAMAGE_CRACK_THRESHOLD = 0.35

QOI_VARIABLES = {
    "displacement_history": {"Displacement"},
    "reaction_force": {"Force_Density", "Volume"},
    "crack_initiation_time": {"Damage"},
    "crack_tip_history": {"Damage"},
    "crack_path": {"Damage"},
    "damage_field": {"Damage"},
}
RECONSTRUCTION_VARIABLES = {"Displacement", "Damage", "Number_Of_Neighbors"}

S0_FORMULA = {
    "rule": "R-CAL-01",
    "expression": "s0 = sqrt(G0 / ((3*mu + (3/4)**4 * (K - 5*mu/3)) * delta))",
    "source": "Madenci & Oterkus (2014) Peridynamic Theory and Its Applications, 3D ordinary state-based, "
              "influence 1/|xi|-free (omega = 1), continuum m; reduces to Silling & Askari (2005) at nu = 1/4",
    "status": "assumed",
    "unknown": "correspondence with Peridigm's discrete weighted volume m (no partial volumes) is not proven; "
               "change to verified after the numerical calibration",
    "note": "experiments/03-peripilot-g1/wp0.2-s0/s0_from_G0.md",
    "calibration": "numerical calibration shows an effective fracture energy of about 1.76 G0 (fast crack; "
                   "see experiments/04-calibration-cases/s0-calibration); status kept assumed by user decision",
}

PC_END_TIE_TOL = 0.01   # R-PC-03: interior crack end closer than this fraction of h to a column midline is ambiguous


def moduli(E: float, nu: float) -> tuple[float, float]:
    """(K, mu) from E and nu (isotropic, 3D)."""
    return E / (3 * (1 - 2 * nu)), E / (2 * (1 + nu))


def s0_from_G0(G0: float, E: float, nu: float, delta: float) -> float:
    K, mu = moduli(E, nu)
    return math.sqrt(G0 / ((3 * mu + (3 / 4) ** 4 * (K - 5 * mu / 3)) * delta))


# P3 only. An uncracked body breaks where the stress first reaches the strength, not where a crack runs. The G0 formula
# implies a strength E s0 ~ delta**-0.5: 8 MPa for glass at delta = 3.8 mm, against 45 MPa for float glass, and the
# body is crushed. The strength formula fixes that and makes the bonds tougher than G0 (cracks run less easily).
CALIBRATIONS = {"energy", "strength"}
S0_STRENGTH = "s0 = ft / E (uniaxial stretch at the tensile strength); effective fracture energy above G0"


def s0_from_strength(ft: float, E: float) -> float:
    return ft / E


def critical_stretch_params(s0: float) -> dict:
    """Peridigm parameters for a Critical Stretch damage model with tensile threshold s0, in the style of the
    configured build (config.damage_param_style)."""
    from . import config
    if config.damage_param_style() == "split":
        return {"Critical Stretch_tension": float(s0), "Critical Stretch_compression": config.split_compression_stretch()}
    return {"Critical Stretch": float(s0)}


def read_critical_stretch(dm: dict) -> float | None:
    """Tensile critical stretch from a Damage Models entry written in either style."""
    for key in ("Critical Stretch", "Critical Stretch_tension"):
        if key in dm:
            return float(dm[key])
    return None
