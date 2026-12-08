"""PeriBench v1: an end-to-end benchmark for PeriPilot, scored against references the agent never sees.

Each case has
- a natural-language prompt (what a user would type; for the agent tier),
- a gold CaseSpec (what a careful expert would freeze; for the oracle tier and for scoring agent specs),
- an independent evaluator that reads the solver output (`out.e`) itself and compares it with an analytic or
  literature reference.

Two metrics are reported separately, following Foam-Agent / CFDLLMBench (Yue et al., CMAME 2026):
- M_exec: the solver finished (state solver_completed) and PeriPilot's own M8 verdict is `accepted`;
- M_fid: each reference metric is bucketed 1 / 0.5 / 0 (relative error <= tol, <= 3 tol, larger) and the case
  score is the mean over its metrics. A run that fails M_exec scores M_fid = 0.

Tiers: `oracle` runs the gold specs (an upper bound: what the pipeline and the model can reach when the spec is
right); `agent` scores the specs an agent produced from the prompts (`--specs DIR` with <spec_id>.json files), and
adds M_spec, the fraction of protected leaves that match the gold spec.

Usage:
    python bench/peribench.py list
    python bench/peribench.py run --out bench/results/oracle [--cases PB-01,PB-02] [--specs DIR]
"""
from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from peripilot import casespec as cs, executor, profile
from peripilot.exodus import coords, element_all, nodal_vector_all

HERE = Path(__file__).resolve().parent
KB = HERE.parent / "kb" / "reviewed-cases"

GLASS = dict(rho=2440.0, E=72e9, nu=0.22, G0=3.8)


# ---------------------------------------------------------------------------------------------------- references
def moduli(E, nu):
    return E / (3 * (1 - 2 * nu)), E / (2 * (1 + nu))


def rayleigh_speed(E, nu, rho):
    """Rayleigh wave speed, Viktorov's approximation c_R = c_s (0.862 + 1.14 nu) / (1 + nu)."""
    _, mu = moduli(E, nu)
    return math.sqrt(mu / rho) * (0.862 + 1.14 * nu) / (1 + nu)


def sent_geometry_factor(a_over_w):
    """Single-edge-notched tension, F(a/W) of K_I = sigma sqrt(pi a) F (Tada, Paris & Irwin; valid a/W <= 0.6)."""
    r = a_over_w
    return 1.12 - 0.231 * r + 10.55 * r ** 2 - 21.72 * r ** 3 + 30.39 * r ** 4


def bucket(err, tol):
    if tol is None:
        return None                       # information only, not scored
    if err is None or not math.isfinite(err):
        return 0.0
    return 1.0 if err <= tol else 0.5 if err <= 3 * tol else 0.0


# ---------------------------------------------------------------------------------------------------- gold specs
def _set(s, path, v, source="user"):
    return cs.set_field(s, path, v, source)


def _model(s, horizon, damage, qoi, recon, material=GLASS):
    for k, v in material.items():
        s = _set(s, f"protected.material.{k}", v)
    for k, v in (("constitutive", "lps_elastic"), ("influence", "one"), ("damage", damage), ("horizon", horizon)):
        s = _set(s, f"protected.model.{k}", v)
    s = _set(s, "protected.qoi", list(qoi))
    return _set(s, "protected.acceptance", {"damage_reconstruction": recon})


def _build_hash():
    try:
        return executor.exe_sha256()
    except FileNotFoundError:          # no solver on this machine: the specs can still be built and scored
        return "0" * 64


def _env(s, ranks):
    s = _set(s, "env.peridigm_build", _build_hash(), "profile_default")
    return _set(s, "env.mpi_ranks", ranks)


def _numerics(s, **kw):
    for k, v in kw.items():
        s = _set(s, f"numerics.{k}", v)
    return s


def gold_oscillator(ranks=1):
    s = cs.new("pb01")
    s = _set(s, "protected.geometry.type", "two_point")
    s = _set(s, "protected.geometry.L", 1e-3)
    s = _set(s, "protected.precrack", None)
    s = _model(s, 3.015e-3, "none", ("displacement_history",), False)
    s = _set(s, "protected.loading[+]", {"name": "A", "region": "x < 0", "type": "initial_displacement", "dir": "x", "value": -1e-7})
    s = _set(s, "protected.loading[+]", {"name": "B", "region": "x > 0", "type": "initial_displacement", "dir": "x", "value": 1e-7})
    K, _ = moduli(GLASS["E"], GLASS["nu"])
    T = 2 * math.pi * math.sqrt(GLASS["rho"] * 1e-3 ** 2 / (36 * K))
    s = _numerics(s, h=1e-3, dt_safety=1.0, dt_fixed=T / 1000, t_final=4 * T, output_every=1)
    return cs.freeze(_env(s, ranks))


BAR = dict(L=0.1, W=0.005, v0=1.0, h=1e-3)


def gold_bar_wave(ranks=2):
    s = cs.new("pb02")
    for k, v in (("type", "box"), ("Lx", BAR["L"]), ("Ly", BAR["W"]), ("Lz", BAR["W"])):
        s = _set(s, f"protected.geometry.{k}", v)
    s = _set(s, "protected.precrack", None)
    s = _model(s, 3.015e-3, "none", ("displacement_history",), False)
    s = _set(s, "protected.loading[+]", {"name": "impact", "region": "x <= 0.0040", "type": "velocity", "dir": "x", "value": BAR["v0"]})
    s = _numerics(s, h=BAR["h"], dt_safety=0.8, dt_fixed=None, t_final=16e-6, output_every=1)
    return cs.freeze(_env(s, ranks))


def gold_sent_glass(ranks=2):
    s = cs.new("pb03")
    for k, v in (("type", "box"), ("Lx", 0.05), ("Ly", 0.05), ("Lz", 0.003)):
        s = _set(s, f"protected.geometry.{k}", v)
    s = _set(s, "protected.precrack", {"x0": 0.0, "y0": 0.025, "length": 0.0101, "normal": "y"})
    s = _model(s, 3.015e-3, "critical_stretch",
               ("reaction_force", "crack_initiation_time", "crack_tip_history", "damage_field"), True)
    s = _set(s, "protected.loading[+]", {"name": "top", "region": "y >= 0.0460", "type": "velocity", "dir": "y", "value": 0.1})
    s = _set(s, "protected.constraints[+]", {"name": "bottom", "region": "y <= 0.0040", "type": "fixed", "dir": "y"})
    s = _numerics(s, h=1e-3, dt_safety=0.8, dt_fixed=None, t_final=60e-6, output_every=1)
    return cs.freeze(_env(s, ranks))


def gold_from_kb(name, spec_id, ranks, **over):
    """A reviewed case from kb/reviewed-cases, re-pinned to this machine's Peridigm build."""
    s = cs.load(KB / name / "spec.json")
    s = {**s, "spec_id": spec_id, "revision": 1, "parent_revision": None, "status": "draft", "frozen_hash": None}
    for path, v in over.items():
        s = _set(s, path, v)
    return cs.freeze(_env(s, ranks))


def gold_branching(ranks=2):
    # kb/reviewed-cases/t3 predates R-PC-03: its crack end x = 50 mm lies on a column midline (a lattice tie). As in
    # the t3d1r calibration case, the crack is lengthened by 0.1 h.
    return gold_from_kb("t3", "pb05", ranks, **{"protected.precrack": {"x0": 0.0, "y0": 0.02, "length": 0.05005, "normal": "y"}})


# --- v1 additions: static stiffness, impact fracture, spall, three-point bending --------------------------------
STEEL_KW = dict(rho=8000.0, E=190e9, nu=0.3, G0=22170.0)        # maraging steel 18Ni(300), as in PD Kalthoff-Winkler studies
CONCRETE = dict(rho=2400.0, E=30e9, nu=0.2, G0=60.0)             # normal-strength concrete, linear-softening G_f range


def _box(s, Lx, Ly, Lz):
    for k, v in (("type", "box"), ("Lx", Lx), ("Ly", Ly), ("Lz", Lz)):
        s = _set(s, f"protected.geometry.{k}", v)
    return s


def gold_tension(sid="pb06a", Lz=0.003, ranks=4):
    s = _box(cs.new(sid), 0.06, 0.02, Lz)
    s = _set(s, "protected.precrack", None)
    s = _model(s, 3.015e-3, "none", ("reaction_force", "displacement_history"), False)
    s = _set(s, "protected.loading[+]", {"name": "pull", "region": "x >= 0.056", "type": "velocity", "dir": "x", "value": 0.05})
    s = _set(s, "protected.constraints[+]", {"name": "grip", "region": "x <= 0.004", "type": "fixed", "dir": "x"})
    s = _numerics(s, h=1e-3, dt_safety=0.8, dt_fixed=None, t_final=200e-6, output_every=5)
    return cs.freeze(_env(s, ranks))


KW = dict(Lx=0.2, Ly=0.05, Lz=0.003, notch=0.0501, y0=0.025)


def gold_kalthoff(v, sid, ranks=4):
    """Half model of the Kalthoff-Winkler plate (200 x 100 mm, notches 50 mm long at y = 25 and 75 mm, impact on
    the edge between them): the lower half, 0 <= y <= 50 mm, with u_y = 0 on a one-horizon layer at the symmetry
    plane y = 50 mm. The impact strip runs up to the symmetry plane and the symmetry layer starts behind it: a first
    version stopped the impact at y = 46 mm, and the edge strip held in y but not driven in x sheared off. The notch is 50.1 mm long (0.1 h past the column midline, R-PC-03)."""
    s = _box(cs.new(sid), KW["Lx"], KW["Ly"], KW["Lz"])
    s = _set(s, "protected.precrack", {"x0": 0.0, "y0": KW["y0"], "length": KW["notch"], "normal": "y"})
    s = _model(s, 3.015e-3, "critical_stretch", ("crack_initiation_time", "damage_field"), False, STEEL_KW)   # R-OUT-02: reconstruction needs every step; too large here
    s = _set(s, "protected.loading[+]", {"name": "impact", "region": "x <= 0.004 and y > 0.025",
                                          "type": "velocity", "dir": "x", "value": v})
    s = _set(s, "protected.constraints[+]", {"name": "symmetry", "region": "y >= 0.046 and x > 0.004", "type": "fixed", "dir": "y"})
    s = _numerics(s, h=1e-3, dt_safety=0.8, dt_fixed=None, t_final=90e-6, output_every=5)
    return cs.freeze(_env(s, ranks))


# v = 3 m/s: impact stress rho c v / 2 of about 20 MPa, 1.2 x the bond strength E s0 = 17 MPa. At 5 m/s (2 x) the whole
# bar fragments and no single spall plane forms; at 2 m/s the 6 mm bar does not spall at all.
SPALL = dict(d=0.005, L=0.015, W=0.003, v=3.0, h=0.25e-3)


def gold_spall(ranks=2, v=None, W=None):
    """Symmetric plate impact as one body: a 5 mm flyer (x <= 5 mm) meets a 10 mm target at rest."""
    v, W = v or SPALL["v"], W or SPALL["W"]
    s = _box(cs.new("pb08"), SPALL["L"], W, W)
    s = _set(s, "protected.precrack", None)
    s = _model(s, 3.015 * SPALL["h"], "critical_stretch", ("damage_field", "displacement_history"), True)
    s = _set(s, "protected.loading[+]", {"name": "flyer", "region": "x <= 0.005", "type": "initial_velocity", "dir": "x", "value": v})
    s = _numerics(s, h=SPALL["h"], dt_safety=0.8, dt_fixed=None, t_final=6e-6, output_every=1)
    return cs.freeze(_env(s, ranks))


TPB = dict(W=0.02, L=0.09, B=0.003, S=0.08, a=0.0101)


def gold_tpb_static(ranks=4):
    """Three-point bend, beam axis along y (P1 precracks have normal y): depth W along x with the notch on the
    tension face x = 0 at mid-span, supports on x = 0 at y = 5 and 85 mm (span 80 mm), load on x = W at mid-span."""
    W, L, B = TPB["W"], TPB["L"], TPB["B"]
    s = _box(cs.new("pb09"), W, L, B)
    s = _set(s, "protected.precrack", {"x0": 0.0, "y0": L / 2, "length": TPB["a"], "normal": "y"})
    s = _model(s, 3.015e-3, "critical_stretch", ("reaction_force", "crack_initiation_time", "damage_field"), False)   # R-OUT-02: reconstruction needs every step; too large here
    s = _set(s, "protected.loading[+]", {"name": "load", "region": "x >= 0.016 and abs(y - 0.045) < 0.0025",
                                          "type": "velocity", "dir": "x", "value": -0.01})
    s = _set(s, "protected.constraints[+]", {"name": "support_a", "region": "x <= 0.004 and abs(y - 0.005) < 0.0025", "type": "fixed", "dir": "x"})
    s = _set(s, "protected.constraints[+]", {"name": "support_b", "region": "x <= 0.004 and abs(y - 0.085) < 0.0025", "type": "fixed", "dir": "x"})
    s = _numerics(s, h=1e-3, dt_safety=0.8, dt_fixed=None, t_final=1.0e-3, output_every=20)
    return cs.freeze(_env(s, ranks))


JS = dict(W=0.076, L=0.304, B=0.006, S=0.254, a=0.019, gamma=0.5, h=2e-3, v=1.0)


def gold_tpb_offset(ranks=4):
    """John & Shah (1990) offset-notch beam under impact, scaled to a 6 mm slab: depth 76 mm (x), length 304 mm (y),
    span 254 mm, notch 19 mm at offset gamma = 0.5 of the half-span from mid-span, load on the top at mid-span."""
    W, L, B, S = JS["W"], JS["L"], JS["B"], JS["S"]
    mid = L / 2
    y0 = mid - JS["gamma"] * S / 2
    s = _box(cs.new("pb10"), W, L, B)
    s = _set(s, "protected.precrack", {"x0": 0.0, "y0": y0, "length": JS["a"], "normal": "y"})
    s = _model(s, 3.015 * JS["h"], "critical_stretch", ("reaction_force", "crack_initiation_time", "damage_field"), False, CONCRETE)   # R-OUT-02: reconstruction needs every step; too large here
    s = _set(s, "protected.loading[+]", {"name": "hammer", "region": f"x >= 0.068 and abs(y - {mid}) < 0.0045",
                                          "type": "velocity", "dir": "x", "value": -JS["v"]})
    for name, ys in (("support_a", mid - S / 2), ("support_b", mid + S / 2)):
        s = _set(s, "protected.constraints[+]", {"name": name, "region": f"x <= 0.008 and abs(y - {ys:.4f}) < 0.0045",
                                                  "type": "fixed", "dir": "x"})
    s = _numerics(s, h=JS["h"], dt_safety=0.8, dt_fixed=None, t_final=400e-6, output_every=5)
    return cs.freeze(_env(s, ranks))


# ---------------------------------------------------------------------------------------------------- evaluators
def _read(run_dir: Path):
    man = json.loads((run_dir / "manifest.json").read_text())
    spec = json.loads((run_dir / "spec.json").read_text())
    return man, spec, Dataset(str(run_dir / f"{man['output']['base']}.e"))


def _ids(run_dir, man, name):
    p = run_dir / man["regions"][name]["nodeset_file"]
    return np.loadtxt(p, dtype=int, ndmin=1) - 1 if p.stat().st_size else np.array([], int)


def _tip_history(run_dir, right_tip_x):
    """Crack tip x(t) from the damage field, independent of PeriPilot's QoI code: the largest x of a point with
    damage >= 0.35 inside |y - y0| <= 3 delta, never behind the precrack tip."""
    man, spec, ds = _read(run_dir)
    with ds:
        t = ds.variables["time_whole"][:].data
        X = coords(ds)
        D = element_all(ds, "Damage")
    pc = spec["protected"]["precrack"]["value"]
    band = np.abs(X[:, 1] - pc["y0"]) <= 3 * man["horizon"]
    tips = np.array([max(right_tip_x, X[band & (D[k] >= 0.35), 0].max()) if (band & (D[k] >= 0.35)).any()
                     else right_tip_x for k in range(len(t))])
    return t, tips, man, spec


def _growth(t, tips, tip0, h, x_stop):
    """Growth start = first time the tip is 2 h past the precrack tip; mean speed = slope of a least-squares line
    through the tip positions from growth start until the tip first reaches x_stop (2 delta from the far edge)."""
    moved = np.nonzero(tips >= tip0 + 2 * h)[0]
    if not len(moved):
        return None, None, None
    k0 = moved[0]
    stop = np.nonzero(tips >= x_stop)[0]
    k1 = stop[0] if len(stop) else len(t) - 1
    if k1 - k0 < 3:
        return float(t[k0]), None, None
    v = float(np.polyfit(t[k0:k1 + 1], tips[k0:k1 + 1], 1)[0])
    # peak speed: largest least-squares slope over a window spanning at least 10 h of crack advance (the tip moves
    # in lattice steps, so a window of a few outputs measures the lattice, not the crack)
    peak = None
    for a in range(k0, k1 + 1):
        b = next((j for j in range(a + 3, k1 + 1) if tips[j] - tips[a] >= 10 * h), None)
        if b is None:
            break
        sl = float(np.polyfit(t[a:b + 1], tips[a:b + 1], 1)[0])
        peak = sl if peak is None else max(peak, sl)
    return float(t[k0]), v, peak


def eval_oscillator(run_dir):
    man, spec, ds = _read(run_dir)
    with ds:
        t = ds.variables["time_whole"][:].data
        U = nodal_vector_all(ds, "Displacement")
    ia = _ids(run_dir, man, "A")
    u = U[:, ia, 0].mean(1)
    m = spec["protected"]["material"]
    K, _ = moduli(m["E"]["value"], m["nu"]["value"])
    r0 = spec["protected"]["geometry"]["L"]["value"]
    omega = math.sqrt(36 * K / (m["rho"]["value"] * r0 ** 2))
    u_ex = -1e-7 * np.cos(omega * t)
    nrmse = float(np.linalg.norm(u - u_ex) / np.linalg.norm(u_ex))
    # period from upward zero crossings
    zc = [t[k] - u[k] * (t[k + 1] - t[k]) / (u[k + 1] - u[k]) for k in range(len(t) - 1) if u[k] < 0 <= u[k + 1]]
    T_ref = 2 * math.pi / omega
    T = float(np.mean(np.diff(zc))) if len(zc) >= 2 else None
    return [
        dict(name="displacement history NRMSE", value=nrmse, reference=0.0, unit="1", err=nrmse, tol=0.01,
             source="analytic two-point LPS oscillator, omega^2 = 36 K / (rho r0^2)"),
        dict(name="period", value=T, reference=T_ref, unit="s", err=None if T is None else abs(T - T_ref) / T_ref,
             tol=0.01, source="same"),
    ]


def eval_bar_wave(run_dir, probes=(0.03, 0.07)):
    man, spec, ds = _read(run_dir)
    with ds:
        t = ds.variables["time_whole"][:].data
        X = coords(ds)
        U = nodal_vector_all(ds, "Displacement")
    h = man["h"]
    m = spec["protected"]["material"]
    v0 = next(e["value"]["value"] for e in spec["protected"]["loading"] if e["value"]["type"] == "velocity")
    arrivals, plateau = [], []
    for xp in probes:
        sel = np.abs(X[:, 0] - xp) < 0.5 * h + 1e-12
        u = U[:, sel, 0].mean(1)
        v = np.gradient(u, t)
        k = np.nonzero(v >= 0.5 * v0)[0]
        if not len(k):
            arrivals.append(None)
            continue
        k = k[0]
        # linear interpolation of the half-amplitude crossing
        arrivals.append(float(t[k - 1] + (0.5 * v0 - v[k - 1]) * (t[k] - t[k - 1]) / (v[k] - v[k - 1])))
        plateau.append(float(np.median(v[k + (len(t) - k) // 4: k + (len(t) - k) // 2 + 1])) if len(t) - k > 8 else None)
    c0 = math.sqrt(m["E"]["value"] / m["rho"]["value"])
    c = (probes[1] - probes[0]) / (arrivals[1] - arrivals[0]) if None not in arrivals else None
    vp = plateau[0] if plateau and plateau[0] is not None else None
    return [
        dict(name="bar wave speed", value=c, reference=c0, unit="m/s", err=None if c is None else abs(c - c0) / c0,
             tol=0.05, source="1D bar velocity c0 = sqrt(E / rho), half-amplitude front between x = 30 and 70 mm"),
        dict(name="particle velocity behind the front", value=vp, reference=v0, unit="m/s",
             err=None if vp is None else abs(vp - v0) / v0, tol=0.05,
             source="1D impact: particle velocity behind the front equals the imposed end velocity"),
    ]


def eval_sent_glass(run_dir):
    t, tips, man, spec = _tip_history(run_dir, 0.0101)
    g, m, pc = spec["protected"]["geometry"], spec["protected"]["material"], spec["protected"]["precrack"]["value"]
    E, nu, rho, G0 = (m[k]["value"] for k in ("E", "nu", "rho", "G0"))
    W, B = g["Lx"]["value"], g["Lz"]["value"]
    a = pc["length"]
    t0, v, peak = _growth(t, tips, a, man["h"], W - 2 * man["horizon"])
    qoi = json.loads((run_dir / "qoi.json").read_text())["qoi"]
    rf = np.array(qoi["reaction_force"]["N"]["bottom"])
    tq = np.array(qoi["reaction_force"]["t"])
    # nominal stress on the gross section from the reaction at the fixed bottom grip, at the onset of crack
    # extension (first broken bond beyond the precrack, PeriPilot's crack_initiation_time) and, for information,
    # once the tip has run 2 h (dynamic overshoot builds up in between)
    t_init = qoi["crack_initiation_time"]["value"]
    sigma = None if t_init is None else float(abs(np.interp(t_init, tq, rf)) / (W * B))
    sigma_g = None if t0 is None else float(abs(np.interp(t0, tq, rf)) / (W * B))
    K_Ic = math.sqrt(E * G0)          # plane stress, E' = E
    sigma_c = K_Ic / (sent_geometry_factor(a / W) * math.sqrt(math.pi * a))
    cR = rayleigh_speed(E, nu, rho)
    return [
        dict(name="nominal stress at crack initiation (LEFM, SENT)", value=sigma, reference=sigma_c, unit="Pa",
             err=None if sigma is None else abs(sigma - sigma_c) / sigma_c, tol=0.15,
             source="K_I = sigma sqrt(pi a) F(a/W) (Tada, Paris & Irwin), K_Ic = sqrt(E G0) plane stress; "
                    "quasi-static estimate under slow loading; stress from the bottom reaction at first bond breakage"),
        dict(name="nominal stress once the tip has run 2 h (information)", value=sigma_g, reference=sigma_c, unit="Pa",
             err=None if sigma_g is None else abs(sigma_g - sigma_c) / sigma_c, tol=None, source="same"),
        dict(name="mean crack tip speed / Rayleigh speed (information)", value=None if v is None else v / cR,
             reference=None, unit="1", err=None, tol=None,
             source="glass experiments typically show terminal speeds of about 0.5-0.6 c_R (Ravi-Chandar 2004)"),
        dict(name="peak crack speed below Rayleigh speed", value=peak, reference=cR, unit="m/s",
             err=None if peak is None else max(0.0, (peak - cR) / cR), tol=0.0001,
             source="Freund (1990): a mode-I crack cannot exceed c_R; Viktorov c_R approximation"),
    ]


def eval_mo_central(run_dir):
    pc = json.loads((run_dir / "spec.json").read_text())["protected"]["precrack"]["value"]
    tip0 = pc["x0"] + pc["length"]
    t, tips, man, spec = _tip_history(run_dir, tip0)
    g, m = spec["protected"]["geometry"], spec["protected"]["material"]
    t0, v, peak = _growth(t, tips, tip0, man["h"], g["Lx"]["value"] - 2 * man["horizon"])
    cR = rayleigh_speed(m["E"]["value"], m["nu"]["value"], m["rho"]["value"])
    ref_t0, ref_v = 7.47e-6, 1795.0
    return [
        dict(name="crack growth start", value=t0, reference=ref_t0, unit="s",
             err=None if t0 is None else abs(t0 - ref_t0) / ref_t0, tol=0.10,
             source="Madenci & Oterkus (2014) sec. 9.2 book code, numpy port (2D bond-based, dx 0.1 mm)"),
        dict(name="mean crack tip speed", value=v, reference=ref_v, unit="m/s",
             err=None if v is None else abs(v - ref_v) / ref_v, tol=0.15, source="same"),
        dict(name="peak crack speed below Rayleigh speed", value=peak, reference=cR, unit="m/s",
             err=None if peak is None else max(0.0, (peak - cR) / cR), tol=0.0001,
             source="Freund (1990); Viktorov c_R approximation"),
    ]


def eval_branching(run_dir):
    pc = json.loads((run_dir / "spec.json").read_text())["protected"]["precrack"]["value"]
    tip0 = pc["x0"] + pc["length"]
    t, tips, man, spec = _tip_history(run_dir, tip0)
    m = spec["protected"]["material"]
    _, _, peak = _growth(t, tips, tip0, man["h"], spec["protected"]["geometry"]["Lx"]["value"] - 2 * man["horizon"])
    cR = rayleigh_speed(m["E"]["value"], m["nu"]["value"], m["rho"]["value"])
    path = json.loads((run_dir / "qoi.json").read_text())["qoi"].get("crack_path", {})
    branched = path.get("branch_x") is not None
    return [
        dict(name="crack branches", value=float(branched), reference=1.0, unit="1", err=0.0 if branched else 1.0,
             tol=0.0, source="Ha & Bobaru (2010) and Bobaru & Zhang experiments on soda-lime glass: the crack branches"),
        dict(name="peak crack speed below Rayleigh speed", value=peak, reference=cR, unit="m/s",
             err=None if peak is None else max(0.0, (peak - cR) / cR), tol=0.0001,
             source="Freund (1990); Viktorov c_R approximation"),
    ]


def _final_damage(run_dir):
    man, spec, ds = _read(run_dir)
    with ds:
        t = ds.variables["time_whole"][:].data
        X = coords(ds)
        D = element_all(ds, "Damage")
    return t, X, D, man, spec


def _mid_layer(X):
    zs = np.unique(np.round(X[:, 2], 12))
    return np.isclose(X[:, 2], zs[len(zs) // 2])


def eval_tension(run_dir, gauge=(0.02, 0.04)):
    """Apparent Young's modulus as a test machine with an extensometer measures it: stress from the grip reaction
    over the gross section, strain from the mean x-displacement of two cross-sections in the gauge length (grip end
    effects stay outside the gauge)."""
    man, spec, ds = _read(run_dir)
    with ds:
        t = ds.variables["time_whole"][:].data
        X = coords(ds)
        U = nodal_vector_all(ds, "Displacement")
    h = man["h"]
    q = json.loads((run_dir / "qoi.json").read_text())["qoi"]["reaction_force"]
    rf = np.abs(np.interp(t, q["t"], q["N"]["grip"]))
    g, m = spec["protected"]["geometry"], spec["protected"]["material"]
    u = [U[:, np.abs(X[:, 0] - x) < 0.5 * h + 1e-12, 0].mean(1) for x in gauge]
    eps = (u[1] - u[0]) / (gauge[1] - gauge[0])
    sig = rf / (g["Ly"]["value"] * g["Lz"]["value"])
    half = eps >= eps.max() / 2                 # second half of the loading: many wave transits, ringing averages out
    E_app = float(np.polyfit(eps[half], sig[half], 1)[0])
    E, nu = m["E"]["value"], m["nu"]["value"]
    return [
        dict(name="apparent Young's modulus (gauge section)", value=E_app, reference=E, unit="Pa",
             err=abs(E_app - E) / E, tol=0.05, source="uniaxial stress: sigma = E eps in the gauge section"),
        dict(name="apparent modulus / (E / (1 - nu^2)) (information)", value=E_app / (E / (1 - nu ** 2)),
             reference=1.0, unit="1", err=None, tol=None,
             source="a slab one horizon thick may not contract through its thickness (plane strain in z)"),
    ]


def eval_tension_pair(run_dirs):
    out = []
    for sid, rd in run_dirs.items():
        Lz = json.loads((rd / "spec.json").read_text())["protected"]["geometry"]["Lz"]["value"]
        for m in eval_tension(rd):
            m["name"] = f"{m['name']}, {Lz * 1e3:g} mm thick"
            out.append(m)
    return out


def _kw_angle(run_dir):
    """Crack angle from the notch direction: principal direction of the damaged mid-layer points beyond the notch
    tip, between 2 delta and 25 mm from the tip, on the side away from the impact (y < y0)."""
    t, X, D, man, spec = _final_damage(run_dir)
    pc = spec["protected"]["precrack"]["value"]
    tip = np.array([pc["x0"] + pc["length"], pc["y0"]])
    d = man["horizon"]
    P = X[_mid_layer(X) & (D[-1] >= 0.35)][:, :2] - tip
    r = np.hypot(P[:, 0], P[:, 1])
    sel = (r >= 2 * d) & (r <= 0.025) & (P[:, 1] < -d) & (P[:, 0] > 0)
    if sel.sum() < 5:
        return None, int(sel.sum()), None
    Q = P[sel]
    w, V = np.linalg.eigh(np.cov(Q.T))
    u = V[:, -1] * np.sign(V[0, -1] or 1.0)
    k0 = next((k for k in range(len(t)) if (D[k][_mid_layer(X)] > 0).any()), None)
    return float(math.degrees(math.atan2(abs(u[1]), abs(u[0])))), int(sel.sum()), (float(t[k0]) if k0 is not None else None)


def eval_kalthoff(run_dirs):
    out, angles = [], {}
    for sid, rd in run_dirs.items():
        v = next(e["value"]["value"] for e in json.loads((rd / "spec.json").read_text())["protected"]["loading"])
        ang, n, t0 = _kw_angle(rd)
        angles[sid] = ang
        out.append(dict(name=f"crack angle at {v:g} m/s", value=ang, reference=70.0, unit="deg",
                        err=None if ang is None else abs(ang - 70.0) / 70.0, tol=0.07,
                        source="Kalthoff & Winkler (1987) experiments, about 70 deg in the brittle regime; Silling "
                               "(2003) PD about 68 deg"))
        out.append(dict(name=f"first damage at {v:g} m/s (information)", value=t0, reference=None, unit="s",
                        err=None, tol=None, source="same"))
    a = [x for x in angles.values() if x is not None]
    diff = abs(a[0] - a[1]) if len(a) == 2 else None
    out.append(dict(name="angle independent of impact speed", value=diff, reference=0.0, unit="deg",
                    err=None if diff is None else diff / 70.0, tol=0.07,
                    source="Kalthoff (1988): the brittle-mode angle does not depend on the impact speed"))
    return out


def eval_spall(run_dir):
    t, X, D, man, spec = _final_damage(run_dir)
    d, h = SPALL["d"], man["h"]
    xs = np.unique(np.round(X[:, 0], 12))
    prof = np.array([D[-1][np.isclose(X[:, 0], x)].mean() for x in xs])
    tgt = xs > d + man["horizon"]               # the target, away from the impact face
    x_sp = float(xs[tgt][np.argmax(prof[tgt])]) if prof[tgt].max() > 0 else None
    x_ref = d + d                               # release waves from both free faces meet at mid-target
    # the compressive front already breaks a few oblique bonds (lateral expansion of the bar), so the spall time
    # is when the mean damage of the spall cross-section reaches 0.35
    near = np.isclose(X[:, 0], x_sp if x_sp is not None else x_ref)
    k0 = next((k for k in range(len(t)) if D[k][near].mean() >= 0.35), None)
    t_sp = float(t[k0]) if k0 is not None else None
    m = spec["protected"]["material"]
    E, nu, rho = m["E"]["value"], m["nu"]["value"], m["rho"]["value"]
    K, mu = moduli(E, nu)
    c0, cp = math.sqrt(E / rho), math.sqrt((K + 4 * mu / 3) / rho)
    outside = float(prof[np.abs(xs - x_ref) > 2 * man["horizon"]].mean())
    return [
        dict(name="spall plane position", value=x_sp, reference=x_ref, unit="m",
             err=None if x_sp is None else abs(x_sp - x_ref) / d, tol=0.1,
             source="1D wave interaction: flyer d and target 2d of one material spall at mid-target (error / d)"),
        dict(name="spall time / (3 d / c0) (information)", value=None if t_sp is None else t_sp / (3 * d / c0),
             reference=1.0, unit="1", err=None, tol=None, source="bar speed c0 = sqrt(E/rho)"),
        dict(name="spall time / (3 d / c_p) (information)", value=None if t_sp is None else t_sp / (3 * d / cp),
             reference=1.0, unit="1", err=None, tol=None, source="dilatational speed c_p"),
        dict(name="damage away from the spall plane", value=outside, reference=0.0, unit="1", err=outside, tol=0.05,
             source="a single spall plane: mean damage of the cross-sections more than 2 delta from the predicted "
                    "plane (flyer included) stays below 0.05"),
        dict(name="flyer / target interface stays intact (mean damage < 0.35)", value=float(prof[np.abs(xs - d) <= man["horizon"]].max()),
             reference=0.0, unit="1", err=float(prof[np.abs(xs - d) <= man["horizon"]].max() >= 0.35), tol=0.0,
             source="the interface carries no tension in a symmetric impact; some damage appears because the "
                    "impact is modelled as a velocity jump inside one bonded body"),
    ]


def astm_tpb_f(r):
    """ASTM E399 / E1820 single-edge bend, S/W = 4."""
    return 3 * math.sqrt(r) * (1.99 - r * (1 - r) * (2.15 - 3.93 * r + 2.7 * r ** 2)) / (2 * (1 + 2 * r) * (1 - r) ** 1.5)


def eval_tpb_static(run_dir):
    q = json.loads((run_dir / "qoi.json").read_text())["qoi"]
    t = np.array(q["reaction_force"]["t"])
    P = np.abs(np.array(q["reaction_force"]["N"]["support_a"])) + np.abs(np.array(q["reaction_force"]["N"]["support_b"]))
    t_init = q["crack_initiation_time"]["value"]
    spec = json.loads((run_dir / "spec.json").read_text())
    m = spec["protected"]["material"]
    K_Ic = math.sqrt(m["E"]["value"] * m["G0"]["value"])
    W, B, S, a = TPB["W"], TPB["B"], TPB["S"], TPB["a"]
    P_c = K_Ic * B * W ** 1.5 / (S * astm_tpb_f(a / W))
    # support reaction smoothed over 50 us (the first bending period is about 130 us) to remove the loading ringing
    win = max(1, int(round(50e-6 / (t[1] - t[0]))))
    Ps = np.convolve(P, np.ones(win) / win, mode="same")
    P_i = None if t_init is None else float(np.interp(t_init, t, Ps))
    return [
        dict(name="load at crack initiation (ASTM E399 SE(B))", value=P_i, reference=P_c, unit="N",
             err=None if P_i is None else abs(P_i - P_c) / P_c, tol=0.15,
             source="K_I = P S f(a/W) / (B W^1.5), S/W = 4, K_Ic = sqrt(E G0); load from the support reactions"),
        dict(name="peak support load (information)", value=float(Ps.max()), reference=P_c, unit="N", err=None, tol=None,
             source="same"),
    ]


def eval_tpb_offset(run_dir):
    t, X, D, man, spec = _final_damage(run_dir)
    pc = spec["protected"]["precrack"]["value"]
    d, W, mid = man["horizon"], JS["W"], JS["L"] / 2
    mid_l = _mid_layer(X)
    crack = mid_l & (D[-1] >= 0.35)
    # damage reached first: notch tip or the mid-span tension face
    near_tip = mid_l & (np.hypot(X[:, 0] - pc["length"], X[:, 1] - pc["y0"]) <= 2 * d)
    mid_face = mid_l & (X[:, 0] <= 2 * d) & (np.abs(X[:, 1] - mid) <= 2 * d)
    first = lambda sel: next((float(t[k]) for k in range(len(t)) if (D[k][sel] >= 0.35).any()), None)
    t_tip, t_mid = first(near_tip), first(mid_face)
    from_notch = t_tip is not None and (t_mid is None or t_tip < t_mid)
    # where the notch crack ends: highest damaged point between the notch and the load, away from the supports
    band = crack & (X[:, 0] > pc["length"] + d) & (X[:, 1] > pc["y0"] - 4 * d) & (X[:, 1] < mid + 4 * d)
    if band.any():
        top = X[band][np.argmax(X[band][:, 0])]
        reach, dy = float(top[0] / W), float(abs(top[1] - mid) / (JS["S"] / 2))
    else:
        reach, dy = None, None
    ok_path = reach is not None and reach >= 0.75 and dy <= 0.2
    return [
        dict(name="crack starts at the notch, not at mid-span", value=float(from_notch), reference=1.0, unit="1",
             err=0.0 if from_notch else 1.0, tol=0.0,
             source="John & Shah (1990): below the critical offset (about 0.77) the failure crack starts at the notch"),
        dict(name="notch crack runs to the load point", value=float(ok_path), reference=1.0, unit="1",
             err=0.0 if ok_path else 1.0, tol=0.0,
             source="John & Shah (1990), offset 0.5: the crack curves toward the load point (top reach >= 0.75 W, "
                    "within 0.2 half-spans of mid-span)"),
        dict(name="crack top reach / depth (information)", value=reach, reference=None, unit="1", err=None, tol=None,
             source="same"),
        dict(name="crack top offset from mid-span / half-span (information)", value=dy, reference=None, unit="1",
             err=None, tol=None, source="same"),
    ]


# ---------------------------------------------------------------------------------------------------- cases
CASES = [
    dict(id="PB-01", spec_id="pb01", tier="verification", np=1, gold=gold_oscillator, evaluate=eval_oscillator,
         title="Two-point LPS oscillator",
         prompt_en="Two material points 1 mm apart along x, soda-lime glass (density 2440 kg/m3, E = 72 GPa, "
                   "Poisson ratio 0.22, fracture energy 3.8 J/m2), LPS elastic model, influence function one, no "
                   "damage, horizon 3.015 mm. Give the left point -1e-7 m and the right point +1e-7 m initial "
                   "displacement along x and let them vibrate freely for 4 periods, with a fixed time step of one "
                   "thousandth of the period and output every step. Report the displacement history.",
         prompt_zh="两个物质点沿 x 方向相距 1 mm，钠钙玻璃（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 "
                   "3.8 J/m2），LPS 弹性模型，影响函数取 1，不考虑损伤，近场范围 3.015 mm。左点沿 x 初始位移 "
                   "-1e-7 m，右点 +1e-7 m，自由振动 4 个周期，固定时间步为周期的千分之一，每步输出。给出位移时程。"),
    dict(id="PB-02", spec_id="pb02", tier="verification", np=2, gold=gold_bar_wave, evaluate=eval_bar_wave,
         title="Elastic wave in a slender bar",
         prompt_en="A glass bar 100 mm long with a 5 mm x 5 mm cross-section (density 2440 kg/m3, E = 72 GPa, "
                   "Poisson ratio 0.22, fracture energy 3.8 J/m2), LPS elastic, influence function one, no damage, "
                   "horizon 3.015 mm, grid spacing 1 mm. Drive the end x <= 4 mm (at least one horizon thick) at 1 m/s along x from t = 0 and "
                   "simulate 16 microseconds, output every step. Report the displacement history.",
         prompt_zh="一根长 100 mm、截面 5 mm × 5 mm 的玻璃杆（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 "
                   "3.8 J/m2），LPS 弹性，影响函数取 1，不考虑损伤，近场范围 3.015 mm，点间距 1 mm。x ≤ 4 mm（不小于一个近场范围）的"
                   "端部从 0 时刻起以 1 m/s 沿 x 运动，计算 16 微秒，每步输出，给出位移时程。"),
    dict(id="PB-03", spec_id="pb03", tier="fracture", np=2, gold=gold_sent_glass, evaluate=eval_sent_glass,
         title="Single-edge-notched glass plate under slow tension",
         prompt_en="A 50 x 50 x 3 mm soda-lime glass plate (density 2440 kg/m3, E = 72 GPa, Poisson ratio 0.22, "
                   "fracture energy 3.8 J/m2) with a 10.1 mm edge crack from the left edge at mid-height. LPS "
                   "elastic, influence one, critical stretch damage, horizon 3.015 mm, grid 1 mm. Fix the bottom "
                   "4 mm in y and pull the top 4 mm up at 0.1 m/s for 60 microseconds. Report the reaction force, "
                   "crack initiation time, crack tip history and damage field, and check the damage by "
                   "reconstruction.",
         prompt_zh="50 × 50 × 3 mm 钠钙玻璃板（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 3.8 J/m2），"
                   "左边中高处有 10.1 mm 的边裂纹。LPS 弹性，影响函数取 1，临界伸长率损伤，近场范围 3.015 mm，"
                   "点间距 1 mm。底部 4 mm 固定 y 方向，顶部 4 mm 以 0.1 m/s 向上拉，计算 60 微秒。给出反力、"
                   "起裂时间、裂尖历史和损伤场，并用重构校核损伤。"),
    dict(id="PB-04", spec_id="pb04", tier="fracture", np=2, gold=lambda: gold_from_kb("t2mo", "pb04", 2),
         evaluate=eval_mo_central, title="Central crack plate, Madenci & Oterkus (2014) sec. 9.2",
         prompt_en="Madenci & Oterkus (2014) section 9.2 central-crack plate in 3D: a 50 mm x 54 mm x 1.5 mm steel "
                   "plate (50 mm plate plus a 2 mm grip layer at top and bottom; density 8000 kg/m3, E = 192 GPa, "
                   "Poisson ratio 1/3, fracture energy 82900 J/m2) with a 10.1 mm central crack along x at "
                   "y = 27 mm starting at x = 19.95 mm. LPS elastic, influence one, critical stretch damage, horizon "
                   "1.5075 mm, grid 0.5 mm. Pull the top 2 mm grip up and the bottom 2 mm grip down at 20 m/s for "
                   "16.707 microseconds, output every step. Report the crack initiation time, tip history, crack "
                   "path and damage field, and check the damage by reconstruction.",
         prompt_zh="Madenci & Oterkus (2014) 第 9.2 节中心裂纹板的三维版本：50 mm × 54 mm × 1.5 mm 钢板（50 mm 板"
                   "加上下各 2 mm 夹持层；密度 8000 kg/m3，E = 192 GPa，泊松比 1/3，断裂能 82900 J/m2），在 "
                   "y = 27 mm 处有一条从 x = 19.95 mm 起、长 10.1 mm 的中心裂纹。LPS 弹性，影响函数取 1，临界伸长率"
                   "损伤，近场范围 1.5075 mm，点间距 0.5 mm。上夹持层以 20 m/s 向上、下夹持层以 20 m/s 向下拉，"
                   "计算 16.707 微秒，每步输出。给出起裂时间、裂尖历史、裂纹路径和损伤场，并用重构校核损伤。"),
    dict(id="PB-05", spec_id="pb05", tier="fracture", np=2, gold=gold_branching,
         evaluate=eval_branching, title="Dynamic branching in a precracked glass plate (Ha & Bobaru 2010 setting)",
         prompt_en=None, prompt_zh=None),
]


CASES[4]["prompt_en"] = ("Ha & Bobaru (2010) branching setting in 3D LPS, see kb/reviewed-cases/t3: soda-lime glass "
                         "plate with a central-left precrack under a 5 MPa traction on the top and bottom edges.")
CASES[4]["prompt_zh"] = "Ha & Bobaru (2010) 玻璃板动态分叉算例的三维 LPS 版本，参数见 kb/reviewed-cases/t3。"


CASES += [
    dict(id="PB-06", spec_id="pb06", tier="verification", np=4, evaluate=eval_tension_pair,
         variants={"pb06a": lambda: gold_tension("pb06a", 0.003), "pb06b": lambda: gold_tension("pb06b", 0.009)},
         title="Quasi-static tension of a glass strip, 3 mm and 9 mm thick",
         prompt_en="A 60 x 20 mm soda-lime glass strip, 3 mm thick (spec pb06a) and 9 mm thick (spec pb06b) (density 2440 kg/m3, E = 72 GPa, Poisson ratio 0.22, "
                   "fracture energy 3.8 J/m2), LPS elastic, influence one, no damage, horizon 3.015 mm, grid 1 mm. "
                   "Hold the end x <= 4 mm in x and pull the end x >= 56 mm along x at 0.05 m/s for 200 "
                   "microseconds, output every 5 steps. Report the reaction force and displacement history.",
         prompt_zh="60 × 20 mm 钠钙玻璃条，厚 3 mm（pb06a）和 9 mm（pb06b）两种（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 3.8 J/m2），LPS "
                   "弹性，影响函数取 1，不考虑损伤，近场范围 3.015 mm，点间距 1 mm。x ≤ 4 mm 的端部固定 x 方向，"
                   "x ≥ 56 mm 的端部以 0.05 m/s 沿 x 拉伸，计算 200 微秒，每 5 步输出。给出反力和位移时程。"),
    dict(id="PB-07", spec_id="pb07", tier="impact", np=4, evaluate=eval_kalthoff,
         variants={"pb07a": lambda: gold_kalthoff(16.5, "pb07a"), "pb07b": lambda: gold_kalthoff(32.0, "pb07b")},
         title="Kalthoff-Winkler impact, half model, 16.5 and 32 m/s",
         prompt_en="Kalthoff-Winkler test, lower half of the 200 x 100 mm plate (so 200 x 50 x 3 mm), maraging steel "
                   "(density 8000 kg/m3, E = 190 GPa, Poisson ratio 0.3, fracture energy 22170 J/m2), LPS elastic, "
                   "influence one, critical stretch damage, horizon 3.015 mm, grid 1 mm. A notch along x at "
                   "y = 25 mm from the left edge, 50.1 mm long. Symmetry plane y = 50 mm: fix y on y >= 46 mm and x > 4 mm. Impact: "
                   "drive x <= 4 mm, y > 25 mm along +x at {16.5 | 32} m/s for 90 microseconds, output every 5 "
                   "steps. Report crack initiation time and damage field. "
                   "Two runs: spec pb07a at 16.5 m/s and pb07b at 32 m/s.",
         prompt_zh="Kalthoff-Winkler 试验，取 200 × 100 mm 板的下半部分（200 × 50 × 3 mm），马氏体时效钢（密度 "
                   "8000 kg/m3，E = 190 GPa，泊松比 0.3，断裂能 22170 J/m2），LPS 弹性，影响函数取 1，临界伸长率"
                   "损伤，近场范围 3.015 mm，点间距 1 mm。在 y = 25 mm 处从左边起有一条沿 x、长 50.1 mm 的切口。"
                   "y = 50 mm 为对称面：y ≥ 46 mm 且 x > 4 mm 固定 y 方向。冲击：x ≤ 4 mm 且 y > 25 mm 的区域沿 +x 以 "
                   "16.5 或 32 m/s 运动，计算 90 微秒，每 5 步输出。给出起裂时间和损伤场。两次计算："
                   "pb07a 为 16.5 m/s，pb07b 为 32 m/s。"),
    dict(id="PB-08", spec_id="pb08", tier="impact", np=2, gold=gold_spall, evaluate=eval_spall,
         title="Plate-impact spall (flyer 5 mm, target 10 mm)",
         prompt_en="Symmetric plate impact modelled as one glass bar 15 x 3 x 3 mm (density 2440 kg/m3, E = 72 GPa, "
                   "Poisson ratio 0.22, fracture energy 3.8 J/m2): the flyer x <= 5 mm starts at 3 m/s along +x, the "
                   "10 mm target is at rest. LPS elastic, influence one, critical stretch damage, grid 0.25 mm, "
                   "horizon 0.75375 mm. Simulate 6 microseconds, output every step. Report the damage field and "
                   "displacement history, check the damage by reconstruction.",
         prompt_zh="对称平板撞击，用一根 15 × 3 × 3 mm 的玻璃杆表示（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 "
                   "3.8 J/m2）：x ≤ 5 mm 的飞片初速度 3 m/s 沿 +x，10 mm 的靶板静止。LPS 弹性，影响函数取 1，临界"
                   "伸长率损伤，点间距 0.25 mm，近场范围 0.75375 mm。计算 6 微秒，每步输出。给出损伤场和位移时程，"
                   "并用重构校核损伤。"),
    dict(id="PB-09", spec_id="pb09", tier="fracture", np=4, gold=gold_tpb_static, evaluate=eval_tpb_static,
         title="Notched three-point bend, quasi-static (SE(B), a/W = 0.5)",
         prompt_en="Three-point bending of a notched soda-lime glass beam (density 2440 kg/m3, E = 72 GPa, Poisson "
                   "ratio 0.22, fracture energy 3.8 J/m2): depth 20 mm along x, length 90 mm along y, thickness 3 mm. "
                   "A 10.1 mm notch from the face x = 0 at mid-length y = 45 mm. Supports: x <= 4 mm and "
                   "|y - 5 mm| < 2.5 mm, and x <= 4 mm and |y - 85 mm| < 2.5 mm, fixed in x (span 80 mm). Load: "
                   "x >= 16 mm and |y - 45 mm| < 2.5 mm moves along -x at 0.01 m/s. LPS elastic, influence one, "
                   "critical stretch damage, horizon 3.015 mm, grid 1 mm, 1 ms, output every 20 steps. Report the "
                   "reaction force, crack initiation time and damage field.",
         prompt_zh="带切口玻璃梁的三点弯（密度 2440 kg/m3，E = 72 GPa，泊松比 0.22，断裂能 3.8 J/m2）：沿 x 高 20 mm，"
                   "沿 y 长 90 mm，厚 3 mm。在跨中 y = 45 mm 处从 x = 0 面起有 10.1 mm 切口。支座：x ≤ 4 mm 且 "
                   "|y − 5 mm| < 2.5 mm，以及 x ≤ 4 mm 且 |y − 85 mm| < 2.5 mm，固定 x 方向（跨距 80 mm）。加载："
                   "x ≥ 16 mm 且 |y − 45 mm| < 2.5 mm 的区域以 0.01 m/s 沿 −x 运动。LPS 弹性，影响函数取 1，临界"
                   "伸长率损伤，近场范围 3.015 mm，点间距 1 mm，计算 1 ms，每 20 步输出。给出反力、起裂时间和"
                   "损伤场。"),
    dict(id="PB-10", spec_id="pb10", tier="impact", np=4, gold=gold_tpb_offset, evaluate=eval_tpb_offset,
         title="Offset-notch beam under impact (John & Shah 1990, offset 0.5)",
         prompt_en="Impact on an offset-notched concrete beam after John & Shah (1990) (density 2400 kg/m3, E = 30 GPa, "
                   "Poisson ratio 0.2, fracture energy 60 J/m2): depth 76 mm along x, length 304 mm along y, slab "
                   "thickness 6 mm, span 254 mm. A 19 mm notch from the face x = 0 at y = 88.5 mm (offset 0.5 of the "
                   "half-span from mid-span y = 152 mm). Supports x <= 8 mm and |y - 25 mm| < 4.5 mm, x <= 8 mm and "
                   "|y - 279 mm| < 4.5 mm, fixed in x. Hammer: x >= 68 mm and |y - 152 mm| < 4.5 mm moves along -x "
                   "at 1 m/s. LPS elastic, influence one, critical stretch damage, grid 2 mm, horizon 6.03 mm, "
                   "400 microseconds, output every 5 steps. Report the reaction force, crack initiation time and "
                   "damage field.",
         prompt_zh="参照 John & Shah (1990) 的偏置切口混凝土梁冲击（密度 2400 kg/m3，E = 30 GPa，泊松比 0.2，断裂能 "
                   "60 J/m2）：沿 x 高 76 mm，沿 y 长 304 mm，厚 6 mm，跨距 254 mm。在 y = 88.5 mm 处从 x = 0 面起有 "
                   "19 mm 切口（距跨中 y = 152 mm 为半跨的 0.5 倍）。支座：x ≤ 8 mm 且 |y − 25 mm| < 4.5 mm，以及 "
                   "x ≤ 8 mm 且 |y − 279 mm| < 4.5 mm，固定 x 方向。冲头：x ≥ 68 mm 且 |y − 152 mm| < 4.5 mm 的区域"
                   "以 1 m/s 沿 −x 运动。LPS 弹性，影响函数取 1，临界伸长率损伤，点间距 2 mm，近场范围 6.03 mm，"
                   "计算 400 微秒，每 5 步输出。给出反力、起裂时间和损伤场。"),
]


# ---------------------------------------------------------------------------------------------------- spec score
def _leaves(node, prefix=""):
    if isinstance(node, dict) and "value" in node and "source" in node:
        yield prefix, node["value"]
    elif isinstance(node, dict):
        for k, v in node.items():
            yield from _leaves(v, f"{prefix}.{k}" if prefix else k)
    elif isinstance(node, list):
        for i, v in enumerate(node):
            yield from _leaves(v, f"{prefix}[{i}]")


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return math.isclose(float(a), float(b), rel_tol=1e-6, abs_tol=1e-12)
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(_same(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_same(x, y) for x, y in zip(a, b))
    return a == b


def score_spec(spec: dict, gold: dict) -> dict:
    """Fraction of the gold spec's protected leaves (s0 excluded: it is derived) that the spec reproduces.
    Loading and constraint entries are matched by content, not by position or name."""
    def entries(s, key):
        return [{k: v for k, v in e["value"].items() if k != "name"} for e in s["protected"].get(key, [])]
    g = {p: v for p, v in _leaves({k: v for k, v in gold["protected"].items() if k not in ("loading", "constraints")})
         if p != "model.s0"}
    s = dict(_leaves({k: v for k, v in spec["protected"].items() if k not in ("loading", "constraints")}))
    miss = [p for p, v in g.items() if not _same(s.get(p), v)]
    total, ok = len(g), len(g) - len(miss)
    for key in ("loading", "constraints"):
        ge, se = entries(gold, key), entries(spec, key)
        for e in ge:
            total += 1
            if any(_same(e, x) for x in se):
                ok += 1
            else:
                miss.append(f"{key}: {e}")
        if len(se) > len(ge):
            miss.append(f"{key}: {len(se) - len(ge)} extra entr{'y' if len(se) - len(ge) == 1 else 'ies'}")
            total += len(se) - len(ge)
    return {"M_spec": ok / total if total else 1.0, "n": total, "mismatches": miss}


# ---------------------------------------------------------------------------------------------------- runner
def peri(ws: Path, *argv) -> dict:
    p = subprocess.run([sys.executable, "-m", "peripilot.cli", "--ws", str(ws), *map(str, argv)],
                       capture_output=True, text=True, env=os.environ.copy(), timeout=3600)
    try:
        return json.loads(p.stdout)
    except json.JSONDecodeError:
        return {"ok": False, "code": "NO_JSON", "message": (p.stdout + p.stderr)[-2000:]}


def golds(case: dict) -> dict:
    """{spec_id: gold spec}; a case with variants (one physical case at several loads) has one spec per variant."""
    if "variants" in case:
        return {sid: build() for sid, build in case["variants"].items()}
    return {case["spec_id"]: case["gold"]()}


def _solve(ws: Path, spec: dict, np_: int) -> dict:
    """Compile, check, run, extract and verify one spec in workspace ws, as an agent would through the CLI."""
    (ws / "specs").mkdir(parents=True, exist_ok=True)
    sid = spec["spec_id"]
    cs.save(spec, ws / "specs" / f"{sid}.json")
    cs.save(spec, ws / "specs" / f"{sid}@r{spec['revision']}.json")
    out = {"spec_id": sid, "solved": False, "accepted": False, "stage": None, "code": None}
    t_start = time.time()
    comp = peri(ws, "case", "compile", sid)
    if not comp.get("ok"):
        return {**out, "stage": "compile", "code": comp.get("code"), "message": comp.get("message")}
    snap = comp["data"]["snapshot"]
    chk = peri(ws, "case", "check", sid, snap)
    if not chk.get("ok") or not chk["data"].get("all_required_pass"):
        return {**out, "stage": "check", "code": chk.get("code"), "failed": chk.get("data", {}).get("failed")}
    run = peri(ws, "run", "submit", snap, "--np", np_, "--wait")
    if not run.get("ok") or run["data"]["state"] != "solver_completed":
        return {**out, "stage": "run", "code": run.get("code"), "message": run.get("message")}
    rid, run_dir = run["data"]["run_id"], ws / run["data"]["run_dir"]
    out.update(solved=True, run_id=rid, run_dir=str(run_dir), solver=run["data"].get("solver"))
    peri(ws, "result", "extract", rid)
    verdict = peri(ws, "result", "verify", rid).get("data", {}).get("verdict")
    return {**out, "verdict": verdict, "accepted": verdict == "accepted", "stage": "verified",
            "wall_s": round(time.time() - t_start, 1)}


def run_case(case: dict, work: Path, specs: dict | None = None) -> dict:
    """Run one case. specs: {spec_id: spec} from an agent (agent tier); None runs the gold specs (oracle tier)."""
    gold = golds(case)
    res = {"id": case["id"], "title": case["title"], "tier": case["tier"], "spec_ids": list(gold),
           "solved": False, "accepted": False, "M_exec": 0, "M_fid": 0.0, "metrics": [], "stage": None, "code": None}
    scores, runs = [], {}
    for sid, g in gold.items():
        spec = g if specs is None else specs.get(sid)
        if spec is None:
            scores.append({"M_spec": 0.0, "n": 0, "mismatches": ["no spec"]})
            runs[sid] = {"spec_id": sid, "solved": False, "accepted": False, "stage": "spec", "code": "MISSING"}
            continue
        scores.append(score_spec(spec, g))
        runs[sid] = _solve(work / case["id"] / sid, spec, case["np"])
    res["spec_score"] = {"M_spec": float(np.mean([x["M_spec"] for x in scores])),
                         "mismatches": [m for x in scores for m in x["mismatches"]]}
    res["runs"] = runs
    res["solved"] = all(r["solved"] for r in runs.values())
    res["accepted"] = all(r["accepted"] for r in runs.values())
    res["verdict"] = "accepted" if res["accepted"] else next((r.get("verdict") for r in runs.values() if r.get("verdict")), None)
    res["wall_s"] = round(sum(r.get("wall_s", 0) for r in runs.values()), 1)
    res["M_exec"] = int(res["solved"] and res["accepted"])
    bad = next((r for r in runs.values() if r["stage"] != "verified"), None)
    if bad:
        return {**res, "stage": bad["stage"], "code": bad.get("code"), "failed": bad.get("failed"),
                "message": bad.get("message")}
    dirs = {sid: Path(r["run_dir"]) for sid, r in runs.items()}
    try:
        metrics = case["evaluate"](dirs if "variants" in case else next(iter(dirs.values())))
    except Exception as e:                       # an evaluator failure is a fidelity failure, not a crash
        return {**res, "stage": "evaluate", "code": type(e).__name__, "message": str(e)}
    for m in metrics:
        m["bucket"] = bucket(m["err"], m["tol"])
    res["metrics"] = metrics
    scored = [m["bucket"] for m in metrics if m["bucket"] is not None]
    res["M_fid"] = float(np.mean(scored)) if res["M_exec"] and scored else 0.0
    res["stage"] = "done"
    return res


def fmt(v, unit=""):
    if v is None:
        return "—"
    if isinstance(v, float):
        return f"{v:.4g}{(' ' + unit) if unit and unit != '1' else ''}"
    return str(v)


def report(results: list[dict], tier: str) -> str:
    n = len(results)
    lines = [f"# PeriBench v1 results ({tier} tier)", "",
             f"M_exec = {sum(r['M_exec'] for r in results)}/{n}, mean M_fid = "
             f"{np.mean([r['M_fid'] for r in results]):.3f}, mean M_spec = "
             f"{np.mean([r['spec_score']['M_spec'] for r in results]):.3f}", "",
             "| case | title | M_spec | solved | verdict | M_exec | M_fid | wall (s) |", "| --- | --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        lines.append(f"| {r['id']} | {r['title']} | {r['spec_score']['M_spec']:.2f} | {'yes' if r['solved'] else 'no (' + str(r['stage']) + ': ' + str(r['code']) + ')'} "
                     f"| {r.get('verdict') or '—'} | {r['M_exec']} | {r['M_fid']:.2f} | {r.get('wall_s', '—')} |")
    lines += ["", "## Metrics", "", "| case | metric | value | reference | rel. error | tol | bucket |",
              "| --- | --- | --- | --- | --- | --- | --- |"]
    for r in results:
        for m in r["metrics"]:
            lines.append(f"| {r['id']} | {m['name']} | {fmt(m['value'], m['unit'])} | {fmt(m['reference'], m['unit'])} "
                         f"| {fmt(m['err'])} | {'—' if m['tol'] is None else format(m['tol'], 'g')} "
                         f"| {'info' if m['bucket'] is None else format(m['bucket'], 'g')} |")
    lines += ["", "## Reference sources", ""]
    seen = set()
    for r in results:
        for m in r["metrics"]:
            if (r["id"], m["source"]) not in seen and m["source"] != "same":
                seen.add((r["id"], m["source"]))
                lines.append(f"- {r['id']} {m['name']}: {m['source']}")
    return "\n".join(lines) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    r = sub.add_parser("run")
    r.add_argument("--out", required=True, type=Path)
    r.add_argument("--cases", default=None, help="comma-separated ids, default all")
    r.add_argument("--specs", default=None, type=Path, help="agent tier: directory of <spec_id>.json frozen specs")
    a = ap.parse_args(argv)
    if a.cmd == "list":
        for c in CASES:
            print(f"{c['id']}  {c['tier']:<12} np={c['np']}  {c['title']}  [{', '.join(golds(c))}]")
        return 0
    want = set(a.cases.split(",")) if a.cases else None
    a.out.mkdir(parents=True, exist_ok=True)
    work = a.out / "work"
    results = []
    for c in CASES:
        if want and c["id"] not in want:
            continue
        specs = None
        if a.specs:
            specs = {sid: cs.load(a.specs / f"{sid}.json") for sid in golds(c) if (a.specs / f"{sid}.json").exists()}
        print(f"[{c['id']}] {c['title']} ...", flush=True)
        res = run_case(c, work, specs)
        print(f"[{c['id']}] stage={res['stage']} M_exec={res['M_exec']} M_fid={res['M_fid']:.2f}", flush=True)
        results.append(res)
    tier = "agent" if a.specs else "oracle"
    (a.out / "results.json").write_text(json.dumps({"tier": tier, "results": results}, indent=1, default=float))
    (a.out / "results.md").write_text(report(results, tier))
    print(report(results, tier))
    return 0


if __name__ == "__main__":
    sys.exit(main())
