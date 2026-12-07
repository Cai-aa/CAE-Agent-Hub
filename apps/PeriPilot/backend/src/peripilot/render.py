"""PNG rendering of Exodus output through ParaView pvbatch (render_exodus.py)."""
from __future__ import annotations

import re
import subprocess
import time
from pathlib import Path

from . import config

SCRIPT = Path(__file__).with_name("render_exodus.py")


def render(exodus: str | Path, png: str | Path | None = None, array: str = "DisplacementMagnitude",
           warp_scale: float | None = None, size: str = "1200x900", timeout_s: float = 300) -> dict:
    exodus = Path(exodus).resolve()
    png = Path(png).resolve() if png else exodus.with_name(f"{exodus.stem}_{array}.png")
    args = [str(config.PVBATCH), str(SCRIPT), str(exodus), "-o", str(png), "--array", array, "--size", size]
    if warp_scale is not None:
        args += ["--warp", "--warp-scale", str(warp_scale)]
    t0 = time.monotonic()
    p = subprocess.run(args, capture_output=True, text=True, timeout=timeout_s)
    wall = time.monotonic() - t0
    out = p.stdout + p.stderr
    m = re.search(r"coloring=(.*?) point_size", out)
    ok = p.returncode == 0 and png.exists()
    return {"ok": ok, "png": str(png), "wall_s": round(wall, 3), "coloring": m.group(1) if m else None,
            "log_tail": out.strip().splitlines()[-6:]}
