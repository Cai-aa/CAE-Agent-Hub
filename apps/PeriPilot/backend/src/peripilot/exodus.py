"""Summaries of Peridigm Exodus output, read with netCDF4."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from netCDF4 import Dataset, chartostring


def _names(ds: Dataset, var: str) -> list[str]:
    return [str(s).strip() for s in chartostring(ds.variables[var][:])] if var in ds.variables else []


def _stats(a: np.ndarray) -> dict:
    a = np.asarray(a, dtype=float)
    return {"min": float(a.min()), "max": float(a.max()), "mean": float(a.mean()), "absmax": float(np.abs(a).max())}


def _vectors(names: list[str]) -> dict[str, list[str]]:
    """Group FooX, FooY, FooZ into Foo."""
    out = {}
    for n in names:
        if n.endswith("X") and n[:-1] + "Y" in names and n[:-1] + "Z" in names:
            out[n[:-1]] = [n, n[:-1] + "Y", n[:-1] + "Z"]
    return out


def read_nodal(ds: Dataset, step: int) -> dict[str, np.ndarray]:
    names = _names(ds, "name_nod_var")
    if "vals_nod_var" in ds.variables:  # older layout (time, var, node)
        return {n: ds.variables["vals_nod_var"][step, i, :].data for i, n in enumerate(names)}
    return {n: ds.variables[f"vals_nod_var{i + 1}"][step, :].data for i, n in enumerate(names)}


def read_element(ds: Dataset, step: int) -> dict[str, dict[str, np.ndarray]]:
    """name -> block name -> values. Blocks without the variable are skipped."""
    names, blocks = _names(ds, "name_elem_var"), _names(ds, "eb_names")
    out: dict = {}
    for i, n in enumerate(names):
        for b in range(len(blocks)):
            v = ds.variables.get(f"vals_elem_var{i + 1}eb{b + 1}")
            if v is not None:
                out.setdefault(n, {})[blocks[b] or f"block_{b + 1}"] = v[step, :].data
    return out


def summarize(exodus: str | Path, step: int = -1) -> dict:
    """Time steps, global variables, nodal field statistics, element variables, and damage at one step."""
    with Dataset(str(exodus)) as ds:
        times = ds.variables["time_whole"][:].data if "time_whole" in ds.variables else np.array([])
        n = len(times)
        if n == 0:
            return {"file": str(exodus), "num_time_steps": 0}
        s = step % n
        blocks = _names(ds, "eb_names")
        out = {
            "file": str(exodus),
            "num_nodes": ds.dimensions["num_nodes"].size,
            "num_time_steps": n,
            "step": s,
            "time": float(times[s]),
            "time_range": [float(times[0]), float(times[-1])],
            "blocks": {b or f"block_{i + 1}": ds.dimensions[f"num_el_in_blk{i + 1}"].size for i, b in enumerate(blocks)},
            "node_sets": _names(ds, "ns_names"),
        }
        gnames = _names(ds, "name_glo_var")
        if gnames:
            g = ds.variables["vals_glo_var"][:].data
            out["globals"] = {
                name: {"value": float(g[s, i]), "min": float(g[:, i].min()), "max": float(g[:, i].max())}
                for i, name in enumerate(gnames)
            }
        nodal = read_nodal(ds, s)
        fields = {}
        for vec, comps in _vectors(list(nodal)).items():
            arr = np.column_stack([nodal[c] for c in comps])
            fields[vec] = {"x": _stats(arr[:, 0]), "y": _stats(arr[:, 1]), "z": _stats(arr[:, 2]),
                           "magnitude": _stats(np.linalg.norm(arr, axis=1))}
        grouped = {c for comps in _vectors(list(nodal)).values() for c in comps}
        for name, a in nodal.items():
            if name not in grouped:
                fields[name] = _stats(a)
        out["nodal"] = fields
        elem = read_element(ds, s)
        out["element"] = {name: _stats(np.concatenate(list(per.values()))) for name, per in elem.items()}
        if "Damage" in elem:
            d = np.concatenate(list(elem["Damage"].values()))
            out["damage"] = {
                "max": float(d.max()), "mean": float(d.mean()),
                "fraction_damaged": float((d > 0).mean()),
                "fraction_above_0.5": float((d > 0.5).mean()),
                "per_block_max": {b: float(v.max()) for b, v in elem["Damage"].items()},
            }
        return out


def data_hash(exodus: str | Path) -> str:
    """sha256 over coordinates, times and every variable array, excluding QA/info records (which carry dates)."""
    import hashlib
    h = hashlib.sha256()
    with Dataset(str(exodus)) as ds:
        for name in sorted(ds.variables):
            if name.startswith(("qa_records", "info_records")):
                continue
            if name.startswith(("coord", "time_whole", "vals_", "name_", "connect", "eb_", "ns_", "node_ns")):
                a = ds.variables[name][:]
                h.update(name.encode())
                h.update(np.ascontiguousarray(np.ma.getdata(a)).tobytes())
    return h.hexdigest()


def coords(ds: Dataset) -> np.ndarray:
    return np.column_stack([ds.variables[c][:].data for c in ("coordx", "coordy", "coordz")])


def element_var(ds: Dataset, name: str, step: int) -> np.ndarray | None:
    e = read_element(ds, step)
    return np.concatenate(list(e[name].values())) if name in e else None


def nodal_vector(ds: Dataset, name: str, step: int) -> np.ndarray:
    n = read_nodal(ds, step)
    return np.column_stack([n[f"{name}{c}"] for c in "XYZ"])


def nodal_all(ds: Dataset, name: str) -> np.ndarray:
    """(time, node) array of one nodal variable."""
    names = _names(ds, "name_nod_var")
    return np.asarray(ds.variables[f"vals_nod_var{names.index(name) + 1}"][:].data)


def nodal_vector_all(ds: Dataset, name: str) -> np.ndarray:
    return np.stack([nodal_all(ds, f"{name}{c}") for c in "XYZ"], axis=-1)


def element_all(ds: Dataset, name: str) -> np.ndarray | None:
    """(time, element) array of one element variable, blocks concatenated; None if not written."""
    names, blocks = _names(ds, "name_elem_var"), _names(ds, "eb_names")
    if name not in names:
        return None
    i = names.index(name)
    parts = [ds.variables[f"vals_elem_var{i + 1}eb{b + 1}"][:].data for b in range(len(blocks))
             if f"vals_elem_var{i + 1}eb{b + 1}" in ds.variables]
    return np.concatenate(parts, axis=1)


def element_by_point(ds: Dataset, name: str, n: int) -> np.ndarray | None:
    """(time, point) array of one element variable of a point cloud, zero where it was not written; None if nowhere.

    Peridigm leaves a variable out of the blocks that do not have it (Damage of a body that cannot break), and elements
    are numbered block by block. The connectivity says which point an element is."""
    names, out = _names(ds, "name_elem_var"), None
    if name not in names:
        return None
    for b in range(len(_names(ds, "eb_names"))):
        v = f"vals_elem_var{names.index(name) + 1}eb{b + 1}"
        if v in ds.variables:
            x = ds.variables[v][:].data
            out = np.zeros((len(x), n)) if out is None else out
            out[:, ds.variables[f"connect{b + 1}"][:, 0] - 1] = x
    return out


def all_value_arrays(ds: Dataset):
    for v in ds.variables:
        if v.startswith(("vals_nod_var", "vals_elem_var", "vals_glo_var")):
            yield v, ds.variables[v]
