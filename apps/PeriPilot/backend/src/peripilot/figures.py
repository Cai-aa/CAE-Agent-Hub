"""Evidence figures chosen by the QoI present in qoi.json (not by case name). Used by `peri report`."""
from __future__ import annotations

from pathlib import Path

import json
import numpy as np


def make(run_dir: str | Path, out: str | Path) -> list[Path]:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from netCDF4 import Dataset
    from .exodus import coords, element_all

    run, out = Path(run_dir), Path(out)
    out.mkdir(parents=True, exist_ok=True)
    q = json.loads((run / "qoi.json").read_text())["qoi"]
    made = []
    with Dataset(str(run / "out.e")) as ds:
        t = ds.variables["time_whole"][:].data
        X = coords(ds)
        D = element_all(ds, "Damage")
    has_damage = D is not None
    if has_damage:
        zs = np.unique(np.round(X[:, 2], 12))
        mid = np.isclose(X[:, 2], zs[len(zs) // 2])
        idx = np.linspace(0, len(t) - 1, 4).astype(int)
        aspect = (np.ptp(X[:, 1]) or 1) / (np.ptp(X[:, 0]) or 1)
        fig, axs = plt.subplots(1, 4, figsize=(16, 4 * aspect + 0.8))
        for ax, k in zip(axs, idx):
            sc = ax.scatter(X[mid, 0] * 1e3, X[mid, 1] * 1e3, c=D[k, mid], s=2 if len(X) > 10000 else 6, cmap="jet",
                            vmin=0, vmax=1, marker="s")
            ax.set_aspect("equal"); ax.set_title(f"t = {t[k] * 1e6:.2f} µs"); ax.set_xlabel("x [mm]")
        axs[0].set_ylabel("y [mm]")
        fig.colorbar(sc, ax=axs, shrink=0.8, label="Damage (Peridigm)")
        p = out / "damage_midplane.png"; fig.savefig(p, dpi=110, bbox_inches="tight"); plt.close(fig); made.append(p)
    if "displacement_history" in q:
        h = q["displacement_history"]
        t = np.array(h["t"])
        fig = plt.figure(figsize=(7, 3.5))
        for name, u in h["region_mean_u"].items():
            plt.plot(t * 1e9, np.array(u)[:, 0] * 1e9, lw=0.8, label=f"{name} u_x")
        plt.xlabel("t [ns]"); plt.ylabel("region mean u_x [nm]"); plt.legend(); plt.title("displacement history (extracted QoI)")
        plt.tight_layout(); p = out / "displacement_history.png"; plt.savefig(p, dpi=110); plt.close(fig); made.append(p)
    panels = [k for k in ("crack_tip_history", "reaction_force", "crack_path") if q.get(k)]
    if panels:
        fig, axs = plt.subplots(1, len(panels), figsize=(5.5 * len(panels), 3.6), squeeze=False)
        for ax, k in zip(axs[0], panels):
            v = q[k]
            if k == "crack_tip_history":
                ax.plot(np.array(v["t"]) * 1e6, np.array(v["x_tip"]) * 1e3); ax.set_xlabel("t [µs]"); ax.set_ylabel("crack tip x [mm]")
            elif k == "reaction_force":
                for name, f in v["N"].items():
                    ax.plot(np.array(v["t"]) * 1e6, f, label=name)
                ax.legend(); ax.set_xlabel("t [µs]"); ax.set_ylabel("reaction [N]")
            else:
                P = np.array(v.get("points_xy") or [[np.nan, np.nan]])
                ax.scatter(P[:, 0] * 1e3, P[:, 1] * 1e3, s=2); ax.set_aspect("equal"); ax.set_xlabel("x [mm]")
            ax.set_title(k)
        fig.tight_layout(); p = out / "qoi.png"; fig.savefig(p, dpi=110); plt.close(fig); made.append(p)
    return made

