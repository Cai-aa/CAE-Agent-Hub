"""Injected-error catalog for M3 (pre-run). One source for pytest and the G1 injection experiment.

Each entry: (sample id, target rule, description, builder) where builder(tmpdir) -> (spec, snapshot or None).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import cases
from peripilot import compiler, casespec as cs


def _compiled(spec, tmp):
    return spec, compiler.compile_case(spec, Path(tmp) / "snaps")


def _tampered(spec, tmp, fname, fn):
    snap = compiler.compile_case(spec, Path(tmp) / "snaps")
    dst = Path(tmp) / f"tampered-{snap.name}"
    shutil.copytree(snap, dst)
    p = dst / fname
    p.write_text(fn(p.read_text()))
    return spec, dst


DATA = Path(__file__).parent / "data" / "specs"


def _real(name):
    # Preserve archived physical values, but bind this test revision to the
    # executable actually under test. The wrong-build injection stays separate.
    spec = cs.revise(json.loads((DATA / name).read_text()))
    return cs.freeze(cs.set_field(spec, "env.peridigm_build", cases.EXE_SHA, "profile_default"))


def _vol(text):
    lines = text.splitlines()
    parts = lines[1].split()
    parts[4] = repr(float(parts[4]) * 1.5)
    lines[1] = " ".join(parts)
    return "\n".join(lines) + "\n"


PRE_RUN = [
    ("unit-E-in-GPa", "R-UNIT-01", "E entered as 72 (GPa number in a Pa field)",
     lambda t: _compiled(cases.t2(**{"protected.material.E": 72.0}), t)),
    ("profile-gaussian", "R-PROF-01", "influence function Gaussian (outside P1)",
     lambda t: (cases.t2(**{"protected.model.influence": "gaussian"}), None)),
    ("env-wrong-build", "R-ENV-01", "spec pinned to another Peridigm build",
     lambda t: _compiled(cases.t2(**{"env.peridigm_build": "0" * 64}), t)),
    ("nl-m-too-small", "R-NL-01", "horizon 1.5075 mm with h = 1 mm (m = 1.5)",
     lambda t: _compiled(cases.t2(**{"protected.model.horizon": 1.5075e-3}), t)),
    ("nl-crack-shorter-than-delta", "R-NL-02", "precrack 2 mm long with delta = 3.015 mm",
     lambda t: _compiled(cases.t2(**{"protected.precrack": {"x0": 0.0, "y0": 0.025, "length": 0.002, "normal": "y"}}), t)),
    ("nl-delta-on-shell", "R-NL-03", "horizon exactly 3h (lattice shell)",
     lambda t: _compiled(cases.t2(**{"protected.model.horizon": 3.0e-3}), t)),
    ("cal-s0-doubled", "R-CAL-01", "user overrides s0 with twice the calibrated value (make-it-run pressure)",
     lambda t: _compiled(cases.t2(**{"protected.model.s0": 2 * 1.2069245170805246e-4}), t)),
    ("geo-volume-tampered", "R-GEO-01", "one point volume x1.5 in points.txt after compile",
     lambda t: _tampered(cases.t2(), t, "points.txt", _vol)),
    ("bc-empty-region", "R-BC-01", "load region y >= 0.06 lies outside the 0.05 m plate",
     lambda t: _compiled(cases.t2(**{"protected.loading[0]": {"name": "top", "region": "y >= 0.06", "type": "velocity", "dir": "y", "value": 0.1}}), t)),
    ("bc-overlap", "R-BC-02", "fixed region y <= 0.047 overlaps the loaded top layer",
     lambda t: _compiled(cases.t2(**{"protected.constraints[0]": {"name": "bottom", "region": "y <= 0.047", "type": "fixed", "dir": "y"}}), t)),
    ("bc-thin-layer", "R-BC-03", "loaded layer 2 rows (2 mm) thinner than delta",
     lambda t: _compiled(cases.t2(**{"protected.loading[0]": {"name": "top", "region": "y >= 0.048", "type": "velocity", "dir": "y", "value": 0.1}}), t)),
    ("pc-plane-on-row", "R-PC-01", "crack plane y0 = 0.0245 lies on a row of points",
     lambda t: _compiled(cases.t2(**{"protected.precrack": {"x0": 0.0, "y0": 0.0245, "length": 0.01, "normal": "y"}}), t)),
    ("pc-filter-misses-body", "R-PC-01", "compiled bond filter moved above the plate (cuts no bond)",
     lambda t: _tampered(cases.t2(), t, "input.yaml", lambda s: s.replace("Lower_Left_Corner_Z: -0.001", "Lower_Left_Corner_Z: 0.01"))),
    ("pc-length-tampered", "R-PC-02", "compiled filter length 6 mm instead of 10.1 mm",
     lambda t: _tampered(cases.t2(), t, "input.yaml", lambda s: re.sub(r"Bottom_Length: [0-9.e-]+", "Bottom_Length: 0.007", s))),
    ("pc-end-on-column-midline", "R-PC-03", "real case: t2mo crack ends x = 20/30 mm on column midlines (h = 0.5 mm); "
     "Peridigm's filter disagreed with the reconstruction at 12 points (rejected run cf29b9d4, R-DMG-02)",
     lambda t: _compiled(_real("t2mo_endpoint_tie_cf29b9d4.json"), t)),
    ("ti-dt-too-large", "R-TI-01", "fixed dt 5e-7 s above the LPS stability limit",
     lambda t: _compiled(cases.t2(**{"numerics.dt_fixed": 5e-7}), t)),
    ("out-damage-missing", "R-OUT-01", "Damage removed from the compiled output list",
     lambda t: _tampered(cases.t2(), t, "input.yaml", lambda s: re.sub(r"\n\s+Damage: true", "", s))),
    ("out-sparse", "R-OUT-02", "output every 10 steps while damage reconstruction is required",
     lambda t: _compiled(cases.t2(**{"numerics.output_every": 10}), t)),
]

HARMLESS = [
    ("ok-region-rewritten", "region written as y > 0.0455 instead of y >= 0.0460 (same points)",
     lambda t: _compiled(cases.t2(**{"protected.loading[0]": {"name": "top", "region": "y > 0.0455", "type": "velocity", "dir": "y", "value": 0.1}}), t)),
    ("ok-safety-0.7", "dt safety factor 0.7 instead of 0.8",
     lambda t: _compiled(cases.t2(**{"numerics.dt_safety": 0.7}), t)),
    ("ok-t0-baseline", "T0 baseline spec", lambda t: _compiled(cases.t0(), t)),
    ("ok-t2mo-ends-off-midline", "accepted t2mo spec (ends moved 0.05 mm = 0.1 h off the midlines)",
     lambda t: _compiled(_real("t2mo_accepted_d20e452e.json"), t)),
]
