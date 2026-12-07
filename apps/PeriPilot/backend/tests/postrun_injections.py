"""Injected-error catalog for M8 (post-run). Each builder writes a tampered output and returns its path."""
from __future__ import annotations

import shutil
from pathlib import Path

import numpy as np

from tamper import copy_exodus

BASELINE_T2 = Path(__file__).resolve().parents[1] / "experiments/03-peripilot-g1/wp0.2-baselines/t2/t2.e"


def _edit(kind_want, var, step_pred, fn):
    def edit(kind, name, k, a):
        return fn(a) if kind == kind_want and name == var and step_pred(k) else a
    return edit


def _set(idx, val):
    def f(a):
        a = a.copy()
        a[idx] = val
        return a
    return f


def _bottom_node(run_dir):
    return int(np.loadtxt(Path(run_dir) / "ns_bottom.txt", dtype=int)[0]) - 1


def _stale_output(run, dst):
    if BASELINE_T2.is_file():
        return Path(shutil.copy2(BASELINE_T2, dst))
    out = copy_exodus(run / "out.e", dst)
    from netCDF4 import Dataset
    with Dataset(str(out), "a") as ds:
        ds.setncattr("title", "stale baseline output")
    return out


POST_RUN = [
    ("run-truncated", "R-RUN-01", "output stops at 75 % of t_final",
     lambda run, dst: copy_exodus(run / "out.e", dst, keep_steps=280)),
    ("run-nan", "R-RUN-02", "NaN in DisplacementY at step 200",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("nod", "DisplacementY", lambda k: k == 200, _set(10, np.nan)))),
    ("run-stale-output", "R-RUN-03", "out.e replaced by an older stale output",
     _stale_output),
    ("phy-damage-above-one", "R-PHY-01", "Damage 1.5 at one point, last step",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("elem", "Damage", lambda k: k == 371, _set(5, 1.5)))),
    ("phy-initial-damage", "R-PHY-02", "Damage 0.2 at one point at t = 0",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("elem", "Damage", lambda k: k == 0, _set(5, 0.2)))),
    ("phy-bc-violated", "R-PHY-03", "fixed bottom node moved 1e-7 m in y at step 100",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("nod", "DisplacementY", lambda k: k == 100, _set(_bottom_node(run), 1e-7)))),
    ("dmg-native-disagrees", "R-DMG-01", "native Damage of 2 % of points altered at the last step",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("elem", "Damage", lambda k: k == 371, _set(slice(0, 150), 0.5)))),
    ("dmg-neighbours-differ", "R-DMG-02", "Number_Of_Neighbors of one point changed",
     lambda run, dst: copy_exodus(run / "out.e", dst, edit=_edit("elem", "Number_Of_Neighbors", lambda k: True, _set(7, 3.0)))),
]
