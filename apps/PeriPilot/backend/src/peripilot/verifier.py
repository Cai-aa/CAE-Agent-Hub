"""M8 result verifier: run checks, physical plausibility, independent damage reconstruction, verdict.

accepted  = every applicable required rule PASS
rejected  = any required rule FAIL
unresolved= otherwise (some UNKNOWN). UNKNOWN is never PASS.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import numpy as np
from netCDF4 import Dataset

from . import bonds, executor, impact, profile, qoi as qoi_mod
from .compiler import sha256_file
from .exodus import all_value_arrays, coords, element_all, element_var, nodal_vector_all

AX = {"x": 0, "y": 1, "z": 2}


def extractor_version() -> dict:
    here = Path(__file__).parent
    return {f: sha256_file(here / f) for f in ("qoi.py", "verifier.py", "bonds.py", "exodus.py", "impact.py")}


def _ctx(run_dir: Path):
    rec = executor.read(run_dir)
    spec = json.loads((run_dir / "spec.json").read_text())
    man = json.loads((run_dir / "manifest.json").read_text())
    return rec, spec, man


def _res(id, status, required=True, **detail):
    return {"id": id, "status": status, "required": required, "detail": detail}


def _pf(id, ok, **d):
    return _res(id, "PASS" if ok else "FAIL", **d)


def extract(run_dir: str | Path) -> dict:
    run_dir = Path(run_dir)
    rec, spec, man = _ctx(run_dir)
    if rec["state"] not in ("solver_completed", "extracted", "verified"):
        from .errors import PeriError
        raise PeriError("VERIFY_NOT_READY", f"run state {rec['state']}")
    q = qoi_mod.extract(run_dir, spec, man)
    q["extractor"] = extractor_version()
    text = json.dumps(q, sort_keys=True)
    (run_dir / "qoi.json").write_text(text + "\n")
    if rec["state"] == "solver_completed":
        executor.advance(run_dir, "extracted", qoi_sha256=hashlib.sha256(text.encode()).hexdigest())
    return q


def verify(run_dir: str | Path, output_override: Path | None = None) -> dict:
    """output_override points the checks at another Exodus file (injection experiments only)."""
    run_dir = Path(run_dir)
    rec, spec, man = _ctx(run_dir)
    out = output_override or run_dir / f"{man['output']['base']}.e"
    R: list[dict] = []
    damage_on = spec["protected"]["model"]["damage"]["value"] != "none"
    recon = bool((spec["protected"]["acceptance"]["value"] or {}).get("damage_reconstruction"))
    if rec["state"] not in ("solver_completed", "extracted", "verified") or not out.exists():
        R.append(_res("R-RUN-01", "FAIL", state=rec["state"], error=rec.get("error")))
        return _finish(run_dir, rec, R, write=output_override is None)
    dt = rec["solver"].get("dt") or man["solver"]["dt_fixed"]
    t_final = man["solver"]["t_final"]
    with Dataset(str(out)) as ds:
        t = ds.variables["time_whole"][:].data
        n = len(t)
        # R-RUN-01: reached t_final. Peridigm runs floor(t_final/dt) steps (it can stop one dt short) and writes
        # every `every` steps, so the last output may trail t_final by up to (every + 1) dt.
        every = man["output"]["every"]
        n_steps = rec["solver"].get("n_steps")
        if dt is None or n_steps is None:
            R.append(_res("R-RUN-01", "UNKNOWN", reason="dt or step count not found in log"))
        else:
            ok = (rec["returncode"] == 0 and n > 0 and n_steps * dt >= t_final - 1.01 * dt
                  and t[-1] >= t_final - (every + 1.01) * dt and n == n_steps // every + 1)
            R.append(_pf("R-RUN-01", ok, t_last=float(t[-1]) if n else None, t_final=t_final, dt=dt,
                         n_steps=n_steps, steps_x_dt=n_steps * dt, n_outputs=n, expected_outputs=n_steps // every + 1,
                         output_every=every))
        # R-RUN-02: finite everywhere
        bad = [name for name, var in all_value_arrays(ds) if not np.isfinite(var[:].data).all()]
        R.append(_pf("R-RUN-02", not bad, nonfinite_variables=bad[:5], error_class="E3" if bad else None))
        # R-RUN-03: output is the file recorded at solver completion
        sha = sha256_file(out)
        R.append(_pf("R-RUN-03", rec["outputs"].get(out.name if output_override is None else "out.e") == sha,
                     recorded=rec["outputs"].get("out.e"), actual=sha))
        if impact.is_impact(spec):
            R += impact.verify(run_dir, spec, man, _res, _pf)
            return _finish(run_dir, rec, R, write=output_override is None)
        X = coords(ds)
        P = np.loadtxt(run_dir / "points.txt", ndmin=2)
        order_ok = X.shape == P[:, :3].shape and float(np.abs(X - P[:, :3]).max()) == 0.0
        D = element_all(ds, "Damage") if damage_on else None
        U = nodal_vector_all(ds, "Displacement")
        if damage_on and D is not None:
            Dall = D
            R.append(_pf("R-PHY-01", bool(np.all((Dall >= 0) & (Dall <= 1))), min=float(Dall.min()), max=float(Dall.max())))
            R.append(_pf("R-PHY-02", float(np.abs(Dall[0]).max()) == 0.0, initial_max=float(np.abs(Dall[0]).max())))
        elif damage_on:
            R.append(_res("R-PHY-01", "UNKNOWN", reason="Damage not in output"))
            R.append(_res("R-PHY-02", "UNKNOWN", reason="Damage not in output"))
        R.append(_phy03(U, run_dir, spec, man, t))
        if recon:
            R.append(_reconstruct(U, P, order_ok, spec, man, D))
        nn = element_var(ds, "Number_Of_Neighbors", 0)
        if nn is not None and order_ok:
            pairs = bonds.pairs_within(P[:, :3], man["horizon"])
            if man["precrack"]:
                pairs = pairs[~bonds.cut_by_rectangular_plane(P[:, :3], pairs, man["precrack"])]
            cnt = bonds.neighbour_counts(len(P), pairs)
            R.append(_pf("R-DMG-02", bool(np.array_equal(cnt, nn.astype(int))), mismatched_points=int((cnt != nn).sum()),
                         max_neighbours=int(cnt.max())))
        else:
            R.append(_res("R-DMG-02", "UNKNOWN", reason="Number_Of_Neighbors missing or point order differs"))
    return _finish(run_dir, rec, R, write=output_override is None)


def _phy03(U, run_dir, spec, man, t) -> dict:
    entries = [e["value"] for e in spec["protected"]["loading"] + spec["protected"]["constraints"]]
    worst, checked = {}, []
    for e in entries:
        ix = qoi_mod.region_ids(run_dir, man, e["name"])
        a = AX[e["dir"]]
        steps = range(len(t)) if e["type"] in ("fixed", "velocity", "displacement") else ([0] if e["type"] == "initial_displacement" else [])
        for k in steps:
            u = U[k, ix, a]
            want = {"fixed": 0.0, "velocity": (e.get("value") or 0) * t[k], "displacement": e.get("value"),
                    "initial_displacement": e.get("value")}[e["type"]]
            err = float(np.abs(u - want).max())
            scale = max(abs(want), 1e-30)
            tol = 1e-9 * scale + 1e-15
            worst[e["name"]] = max(worst.get(e["name"], 0.0), err)
            if err > tol:
                return _res("R-PHY-03", "FAIL", region=e["name"], step=k, t=float(t[k]), max_abs_error=err, expected=want)
        if steps:
            checked.append(e["name"])
    if not checked:
        return _res("R-PHY-03", "N/A", required=False, reason="no prescribed displacement regions")
    return _res("R-PHY-03", "PASS", regions=checked, max_abs_error=worst)


def _reconstruct(U, P, order_ok, spec, man, D) -> dict:
    if not order_ok:
        return _res("R-DMG-01", "UNKNOWN", reason="output point order differs from points.txt")
    if man["output"]["every"] != 1:
        return _res("R-DMG-01", "UNKNOWN", reason="outputs not every step; transient over-stretch could be missed")
    if D is None:
        return _res("R-DMG-01", "UNKNOWN", reason="Damage not in output")
    s0 = spec["protected"]["model"]["s0"]["value"]
    X0 = P[:, :3]
    pairs = bonds.pairs_within(X0, man["horizon"])
    if man["precrack"]:
        pairs = pairs[~bonds.cut_by_rectangular_plane(X0, pairs, man["precrack"])]
    cnt = bonds.neighbour_counts(len(X0), pairs)
    L0 = np.linalg.norm(X0[pairs[:, 1]] - X0[pairs[:, 0]], axis=1)
    broken = np.zeros(len(pairs), bool)
    worst, per_step = 1.0, []
    n = len(D)
    for k in range(n):
        Y = X0 + U[k]
        L = np.linalg.norm(Y[pairs[:, 1]] - Y[pairs[:, 0]], axis=1)
        broken |= (L - L0) / L0 > s0
        b = bonds.neighbour_counts(len(X0), pairs[broken])
        d = np.where(cnt > 0, b / np.maximum(cnt, 1), 0.0)
        agree = float(np.mean(np.abs(d - D[k]) <= 1e-12))
        worst = min(worst, agree)
        if k in (0, n // 4, n // 2, 3 * n // 4, n - 1):
            per_step.append({"step": k, "broken_bonds": int(broken.sum()), "agreement": agree,
                             "max_abs_diff": float(np.abs(d - D[k]).max())})
    return _pf("R-DMG-01", worst >= profile.DAMAGE_AGREEMENT_MIN, min_agreement_over_steps=worst,
               gate=profile.DAMAGE_AGREEMENT_MIN, s0_used=s0, samples=per_step,
               definition="bond broken once (|y|-|xi|)/|xi| > s0 at any output; damage = broken/neighbours")


def damage_model(run_dir: Path) -> str:
    return json.loads((run_dir / "spec.json").read_text())["protected"]["model"]["damage"]["value"]


def _finish(run_dir: Path, rec: dict, R: list[dict], write: bool) -> dict:
    req = [r for r in R if r["required"] and r["status"] != "N/A"]
    if any(r["status"] == "FAIL" for r in req):
        verdict = "rejected"
    elif all(r["status"] == "PASS" for r in req):
        verdict = "accepted"
    else:
        verdict = "unresolved"
    checks = json.loads((run_dir / "checks.json").read_text())
    rep = {"run_id": rec["run_id"], "verdict": verdict, "results": R,
           "failed": [r["id"] for r in req if r["status"] == "FAIL"],
           "unknown": [r["id"] for r in req if r["status"] == "UNKNOWN"],
           "pre_run_checks_all_pass": checks["all_required_pass"],
           "caveats": [f"s0 formula status: {profile.S0_FORMULA['status']} ({profile.S0_FORMULA['unknown']}); "
                       f"{profile.S0_FORMULA['calibration']}"]
           if damage_model(run_dir) == "critical_stretch" else [],
           "extractor": extractor_version()}
    if any(r["id"] == "R-RUN-02" and r["status"] == "FAIL" for r in R):
        rep["error_code"] = "RUN_NAN"
    if write:
        (run_dir / "verify.json").write_text(json.dumps(rep, indent=1) + "\n")
        if rec["state"] in ("extracted", "verified"):     # re-verification is recorded in the history
            executor.advance(run_dir, "verified", verdict=verdict, verifier=extractor_version())
    return rep
