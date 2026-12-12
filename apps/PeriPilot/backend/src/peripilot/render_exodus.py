#!/usr/bin/env python3
"""Render Peridigm Exodus (.e) as a point-cloud of spheres via pvbatch/pvpython.

Peridigm writes sphere / meshfree point data. This script:
  - Representation = Points + RenderPointsAsSpheres
  - auto or --point-size (pixels)
  - white background, ResetCamera + isometric view
  - optional --warp Displacement with --warp-scale
  - color by Displacement X (default) with scalar bar
Exits via os._exit to avoid EGL teardown hangs.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
import time


def _pick_coloring(point_arrays, requested: str, cell_arrays=()):
    """Map a name like DisplacementX, VelocityMagnitude, Damage to (assoc, array[, component]).

    Peridigm vectors are Exodus FooX/FooY/FooZ, which the reader exposes as one array Foo.
    Element variables (Damage, Volume, ...) are CELLS; each sphere element is one point.
    """
    arrays = [("POINTS", a) for a in point_arrays or []] + [("CELLS", a) for a in cell_arrays or []]
    by_lower = {a.lower(): (assoc, a) for assoc, a in arrays}
    req = requested.strip().lower()
    if req in by_lower:
        assoc, name = by_lower[req]
        return (assoc, name)
    for suffix, comp in (("magnitude", "Magnitude"), ("mag", "Magnitude"), ("x", "X"), ("y", "Y"), ("z", "Z")):
        base = req[: -len(suffix)].rstrip("_-") if req.endswith(suffix) else None
        if base and base in by_lower:
            assoc, name = by_lower[base]
            return (assoc, name, comp)
    print(f"WARNING: array {requested!r} not found in {[a for _, a in arrays]}", file=sys.stderr)
    return (arrays[0][0], arrays[0][1]) if arrays else None


def _auto_point_size(n_points: int, bounds, width: int, height: int) -> float:
    """Pick a sphere diameter in pixels so neighbors are visible but not huge."""
    n = max(int(n_points), 1)
    if bounds is None:
        # sparse tiny cloud fallback
        return 28.0 if n <= 20 else max(4.0, min(width, height) / (2.5 * (n ** (1.0 / 3.0))))

    dx = max(bounds[1] - bounds[0], 0.0)
    dy = max(bounds[3] - bounds[2], 0.0)
    dz = max(bounds[5] - bounds[4], 0.0)
    diag = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    # characteristic spacing for a roughly filled 3-D cloud
    spacing = diag / max(n ** (1.0 / 3.0), 1.0)
    # After ResetCamera the object spans ~0.7 of the short image side
    short = float(min(width, height))
    px = (spacing / diag) * short * 0.55
    # Tiny regression meshes (e.g. 12 nodes): make spheres obviously visible
    if n <= 32:
        px = max(px, short / 18.0)
    elif n <= 500:
        px = max(px, 8.0)
    return float(max(5.0, min(px, short / 8.0)))


def _set_isometric(view) -> None:
    """ResetCamera then place camera at classic isometric azimuth/elevation."""
    view.ResetCamera()
    fp = list(view.CameraFocalPoint)
    pos = list(view.CameraPosition)
    dx, dy, dz = pos[0] - fp[0], pos[1] - fp[1], pos[2] - fp[2]
    dist = math.sqrt(dx * dx + dy * dy + dz * dz) or 1.0
    elev = math.radians(35.264)  # asin(1/sqrt(3))
    azim = math.radians(45.0)
    view.CameraPosition = [
        fp[0] + dist * math.cos(elev) * math.cos(azim),
        fp[1] + dist * math.cos(elev) * math.sin(azim),
        fp[2] + dist * math.sin(elev),
    ]
    view.CameraFocalPoint = fp
    view.CameraViewUp = [0.0, 0.0, 1.0]
    view.CameraParallelProjection = 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("exodus", help="Path to .e / .exo Exodus file")
    parser.add_argument("-o", "--output", required=True, help="Output PNG path")
    parser.add_argument(
        "--array",
        default="DisplacementX",
        help="Array to color by: DisplacementX, VelocityMagnitude, Damage, ... (default DisplacementX)",
    )
    parser.add_argument("--size", default="1200x900", help="Image size WxH")
    parser.add_argument(
        "--point-size",
        type=float,
        default=None,
        help="Sphere diameter in pixels (default: auto from bounds / #points)",
    )
    parser.add_argument(
        "--warp",
        action="store_true",
        help="Warp mesh by Displacement before rendering",
    )
    parser.add_argument(
        "--warp-scale",
        type=float,
        default=1.0,
        help="Scale factor for --warp (default 1.0)",
    )
    args = parser.parse_args()

    os.environ.setdefault("VTK_DEFAULT_OPENGL_WINDOW", "vtkEGLRenderWindow")

    t0 = time.perf_counter()

    from paraview.simple import (
        ColorBy,
        ExodusIIReader,
        GetActiveViewOrCreate,
        GetColorTransferFunction,
        GetOpacityTransferFunction,
        GetScalarBar,
        Hide,
        Render,
        SaveScreenshot,
        Show,
        UpdatePipeline,
        WarpByVector,
    )

    exo_path = os.path.abspath(args.exodus)
    out_path = os.path.abspath(args.output)
    if not os.path.isfile(exo_path):
        print(f"ERROR: Exodus file not found: {exo_path}", file=sys.stderr)
        return 1

    width, height = map(int, args.size.lower().split("x", 1))

    reader = ExodusIIReader(FileName=[exo_path])
    # GenerateObjectId / global ids not required; enable all point vars + all blocks
    reader.UpdatePipelineInformation()
    try:
        point_arrays = list(reader.PointVariables.Available)
    except Exception:
        point_arrays = []
    if point_arrays:
        reader.PointVariables = point_arrays
    try:
        cell_arrays = list(reader.ElementVariables.Available)
    except Exception:
        cell_arrays = []
    if cell_arrays:
        reader.ElementVariables = cell_arrays
    try:
        # Ensure all element blocks are read (Peridigm sphere blocks)
        blocks = list(reader.ElementBlocks.Available)
        if blocks:
            reader.ElementBlocks = blocks
    except Exception:
        pass

    times = list(reader.TimestepValues) if reader.TimestepValues else []
    view = GetActiveViewOrCreate("RenderView")
    view.ViewSize = [width, height]
    # ParaView 6 defaults to a grey color-palette background; turn that off.
    try:
        view.UseColorPaletteForBackground = 0
    except Exception:
        pass
    view.Background = [1.0, 1.0, 1.0]
    try:
        view.Background2 = [1.0, 1.0, 1.0]
    except Exception:
        pass
    view.OrientationAxesVisibility = 1
    if times:
        view.ViewTime = float(times[-1])

    UpdatePipeline(time=view.ViewTime if times else 0.0, proxy=reader)

    source = reader
    if args.warp:
        if "Displacement" not in {a for a in point_arrays}:
            print("WARNING: --warp requested but no Displacement array; skipping warp", file=sys.stderr)
        else:
            source = WarpByVector(Input=reader)
            source.Vectors = ["POINTS", "Displacement"]
            source.ScaleFactor = float(args.warp_scale)
            UpdatePipeline(time=view.ViewTime if times else 0.0, proxy=source)

    display = Show(source, view)
    if source is not reader:
        Hide(reader, view)

    # Point-cloud of spheres (Peridigm sphere / meshfree nodes)
    display.Representation = "Points"
    display.RenderPointsAsSpheres = 1
    display.Specular = 0.35
    display.SpecularPower = 25
    display.Ambient = 0.25
    display.Diffuse = 0.8

    # Bounds / point count for auto size
    try:
        info = source.GetDataInformation()
        n_points = int(info.GetNumberOfPoints())
        bounds = info.GetBounds()
    except Exception:
        n_points = 0
        bounds = None

    if args.point_size is not None:
        point_size = float(args.point_size)
    else:
        point_size = _auto_point_size(n_points or 12, bounds, width, height)
    display.PointSize = point_size

    coloring = _pick_coloring(point_arrays, args.array, cell_arrays)
    if coloring is None:
        print("WARNING: no point arrays; uncolored render", file=sys.stderr)
    else:
        ColorBy(display, coloring)
        lut_name = coloring[1]
        lut = GetColorTransferFunction(lut_name)
        GetOpacityTransferFunction(lut_name)
        try:
            lut.ApplyPreset("Cool to Warm", True)
        except Exception:
            pass
        display.RescaleTransferFunctionToDataRange(True, False)
        display.SetScalarBarVisibility(view, True)
        try:
            bar = GetScalarBar(lut, view)
            title = f"{coloring[1]} ({coloring[2]})" if len(coloring) >= 3 else coloring[1]
            props = [("Title", title), ("ComponentTitle", ""), ("TitleColor", [0.1, 0.1, 0.1]),
                     ("LabelColor", [0.1, 0.1, 0.1]), ("WindowLocation", "Lower Right Corner"),
                     ("TitleFontSize", 14), ("LabelFontSize", 12), ("AddRangeLabels", 1),
                     ("DrawTickLabels", 1), ("LabelFormat", "%-#6.2e"), ("RangeLabelFormat", "%-#6.2e")]
            for k, v in props:  # set each separately so one unsupported property can't skip the rest
                try:
                    setattr(bar, k, v)
                except Exception as e:
                    print(f"scalar bar: {k} not set: {e}")
        except Exception:
            pass

    Render()
    _set_isometric(view)
    # Slight zoom-out so spheres near the rim are not clipped
    try:
        view.CameraParallelScale  # touch
        cam_pos = list(view.CameraPosition)
        fp = list(view.CameraFocalPoint)
        for i in range(3):
            cam_pos[i] = fp[i] + 1.15 * (cam_pos[i] - fp[i])
        view.CameraPosition = cam_pos
    except Exception:
        pass
    Render()

    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    SaveScreenshot(
        out_path,
        view,
        ImageResolution=[width, height],
        TransparentBackground=0,
    )
    elapsed = time.perf_counter() - t0
    print(f"Wrote {out_path}")
    print(
        f"coloring={coloring} point_size={point_size:.2f} n_points={n_points} "
        f"warp={args.warp} warp_scale={args.warp_scale}"
    )
    print(f"timesteps={len(times)} last_time={times[-1] if times else 'n/a'}")
    print(f"point_arrays={point_arrays} cell_arrays={cell_arrays}")
    print(f"bounds={bounds}")
    print(f"ELAPSED_SEC={elapsed:.3f}")
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
