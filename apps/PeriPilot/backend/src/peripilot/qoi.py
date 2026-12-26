"""M8 QoI extraction: reads the Exodus output directly; never takes numbers from the agent or the log."""
from __future__ import annotations

import math

import numpy as np
from netCDF4 import Dataset

from . import impact, profile
from .exodus import coords, element_all, nodal_vector_all

AX = {"x": 0, "y": 1, "z": 2}


def region_ids(run_dir, manifest, name) -> np.ndarray:
    f = manifest["regions"][name]["nodeset_file"]
    p = run_dir / f
    return np.loadtxt(p, dtype=int, ndmin=1) - 1 if p.stat().st_size else np.array([], int)


def extract(run_dir, spec: dict, manifest: dict) -> dict:
    if impact.is_impact(spec):
        return impact.extract(run_dir, spec, manifest)
    qoi = spec["protected"]["qoi"]["value"]
    entries = [e["value"] for e in spec["protected"]["loading"] + spec["protected"]["constraints"]]
    out: dict = {"qoi": {}}
    with Dataset(str(run_dir / f"{manifest['output']['base']}.e")) as ds:
        t = ds.variables["time_whole"][:].data
        n = len(t)
        X = coords(ds)
        out["times"] = {"n": n, "first": float(t[0]), "last": float(t[-1])}
        ids = {e["name"]: region_ids(run_dir, manifest, e["name"]) for e in entries}
        U = nodal_vector_all(ds, "Displacement") if "displacement_history" in qoi else None
        if "displacement_history" in qoi:
            hist = {name: U[:, ix].mean(1).tolist()
                    for name, ix in ids.items()}
            out["qoi"]["displacement_history"] = {"t": t.tolist(), "region_mean_u": hist}
        if "reaction_force" in qoi:
            V = element_all(ds, "Volume")[0]
            F = nodal_vector_all(ds, "Force_Density")
            rf = {}
            for e in entries:
                if e["type"] in ("fixed", "velocity", "displacement"):
                    a, ix = AX[e["dir"]], ids[e["name"]]
                    rf[e["name"]] = (-(F[:, ix, a] * V[ix]).sum(1)).tolist()
            out["qoi"]["reaction_force"] = {"t": t.tolist(), "definition": "-sum_i F_i,dir * V_i over the region", "N": rf}
        dmg_q = {"crack_initiation_time", "crack_tip_history", "crack_path", "damage_field"} & set(qoi)
        if dmg_q:
            D = element_all(ds, "Damage")
            if "crack_initiation_time" in qoi:
                k0 = next((k for k in range(n) if D[k].max() > 0), None)
                out["qoi"]["crack_initiation_time"] = {
                    "value": float(t[k0]) if k0 is not None else None,
                    "where_xyz": X[D[k0] > 0].mean(0).tolist() if k0 is not None else None,
                    "n_points": int((D[k0] > 0).sum()) if k0 is not None else 0,
                    "resolution": float(t[1] - t[0]) if n > 1 else None,
                    "definition": "first output time with any point damage > 0 (precrack bonds are removed, not broken)"}
            pc = spec["protected"]["precrack"]["value"]
            h = manifest["h"]
            thr = profile.DAMAGE_CRACK_THRESHOLD
            if "crack_tip_history" in qoi and pc:
                band = np.abs(X[:, 1] - pc["y0"]) <= 3 * manifest["horizon"]
                tips = []
                for k in range(n):
                    sel = band & (D[k] >= thr)
                    tips.append(float(X[sel, 0].max()) if sel.any() else float(pc["x0"] + pc["length"]))
                out["qoi"]["crack_tip_history"] = {"t": t.tolist(), "x_tip": tips, "threshold": thr,
                                                   "band_half_width": 3 * manifest["horizon"]}
            if "crack_path" in qoi and pc:
                out["qoi"]["crack_path"] = crack_path(X, D[-1], pc, manifest["horizon"], h, thr)
            if "damage_field" in qoi:
                out["qoi"]["damage_field"] = {"final_max": float(D[-1].max()), "final_mean": float(D[-1].mean()),
                                              "final_fraction_above_threshold": float((D[-1] >= thr).mean()),
                                              "threshold": thr}
    return out


EDGE_EXCLUSION = 2.0   # crack_path ignores points within this many horizons of the side faces x = min, max


def crack_path(X, d, pc, delta, h, thr) -> dict:
    """Damaged points (mid-thickness layer) beyond the precrack tip; branching point and branch angles."""
    zs = np.unique(np.round(X[:, 2], 12))
    mid = np.isclose(X[:, 2], zs[len(zs) // 2])
    tip = pc["x0"] + pc["length"]
    edge = EDGE_EXCLUSION * delta   # damage spots at the side free surfaces (normal x) are not crack branches
    side = (X[:, 0] < X[:, 0].min() + edge) | (X[:, 0] > X[:, 0].max() - edge)
    sel = mid & (d >= thr) & (X[:, 0] > tip) & ~side
    P = X[sel][:, :2]
    res = {"threshold": thr, "n_points": int(len(P)), "points_xy": P.tolist(), "branch_x": None,
           "side_exclusion_m": float(edge), "n_excluded_side": int((mid & (d >= thr) & (X[:, 0] > tip) & side).sum()),
           "upper_angle_deg": None, "lower_angle_deg": None, "total_angle_deg": None,
           "reference": "UNKNOWN (literature path not digitised); Hausdorff distance not computed"}
    if not len(P):
        return res
    y0 = pc["y0"]
    up, lo = P[P[:, 1] > y0 + 2 * delta], P[P[:, 1] < y0 - 2 * delta]
    if len(up) and len(lo):
        xb = max(up[:, 0].min(), lo[:, 0].min()) - 2 * delta / math.tan(math.radians(30))
        xb = max(xb, tip)
        res["branch_x_estimate_method"] = "first x where both arms leave |y-y0|>2 delta, moved back along a 30 deg arm"
        res["branch_x"] = float(xb)
        win = 0.01
        for name, arm, sgn in (("upper", P[P[:, 1] > y0 + delta], 1), ("lower", P[P[:, 1] < y0 - delta], -1)):
            a = arm[(arm[:, 0] >= xb) & (arm[:, 0] <= xb + win + 2 * delta)]
            if len(a) >= 3:
                slope = np.polyfit(a[:, 0], a[:, 1], 1)[0]
                res[f"{name}_angle_deg"] = float(math.degrees(math.atan(sgn * slope)))
        if res["upper_angle_deg"] is not None and res["lower_angle_deg"] is not None:
            res["total_angle_deg"] = res["upper_angle_deg"] + res["lower_angle_deg"]
    return res
