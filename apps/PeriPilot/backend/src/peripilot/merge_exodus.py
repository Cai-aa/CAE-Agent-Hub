"""Deterministic Exodus partition union for Peridigm point/block output.

Global maps define ordering, connectivity is remapped from local node indices, and
shared values must agree. Unsupported side-set/Nemesis layouts fail closed; this is not
a general replacement for every SEACAS epu option. Inputs are never deleted here.
"""
from contextlib import ExitStack
from pathlib import Path
import re

import numpy as np
from netCDF4 import Dataset


def _array(v):
    return np.asarray(v[:])


def _same(a, b):
    return np.array_equal(a, b, equal_nan=True) if a.dtype.kind in "fc" else np.array_equal(a, b)


def merge(parts: list[Path], output: Path) -> dict:
    if len(parts) < 2 or len(set(parts)) != len(parts):
        raise ValueError("need distinct partition files")
    output = Path(output)
    temp = output.with_name(output.name + ".merging")
    try:
        with ExitStack() as stack:
            datasets = [stack.enter_context(Dataset(p)) for p in parts]
            for ds in datasets:
                ds.set_auto_mask(False)
                if ds.groups or any(n.startswith(("num_side_sets", "num_side_ss", "num_proc")) for n in ds.dimensions):
                    raise ValueError("side-set/Nemesis/group layout requires SEACAS epu")
            first = datasets[0]
            blocks = _array(first.variables["eb_prop1"])
            for ds in datasets[1:]:
                for name in ("eb_prop1", "time_whole"):
                    if not _same(_array(first.variables[name]), _array(ds.variables[name])):
                        raise ValueError(f"partition {name} mismatch")
            node_maps = [_array(ds.variables["node_num_map"]).astype(np.int64) for ds in datasets]
            elem_maps = [_array(ds.variables["elem_num_map"]).astype(np.int64) for ds in datasets]
            for maps in (node_maps, elem_maps):
                if any(len(np.unique(m)) != len(m) or np.any(m <= 0) for m in maps):
                    raise ValueError("global IDs must be unique and positive within a partition")
            nodes = np.unique(np.concatenate(node_maps))
            maps_by_dim = {"num_nodes": [np.searchsorted(nodes, m) for m in node_maps]}
            sizes = {"num_nodes": len(nodes)}
            node_sets = {}
            if any("ns_prop1" in ds.variables for ds in datasets):
                if not all("ns_prop1" in ds.variables for ds in datasets):
                    raise ValueError("inconsistent node-set metadata")
                set_ids = _array(first.variables["ns_prop1"])
                if any(not _same(set_ids, _array(ds.variables["ns_prop1"])) for ds in datasets[1:]):
                    raise ValueError("node-set IDs mismatch")
                for s in range(1, len(set_ids) + 1):
                    name, dim = f"node_ns{s}", f"num_nod_ns{s}"
                    ids = []
                    for i, ds in enumerate(datasets):
                        local = _array(ds.variables[name]).astype(np.int64) if name in ds.variables else np.array([], dtype=np.int64)
                        if np.any(local < 1) or np.any(local > len(node_maps[i])) or len(np.unique(local)) != len(local):
                            raise ValueError("invalid node-set membership")
                        ids.append(node_maps[i][local - 1])
                    merged = np.unique(np.concatenate(ids))
                    if not len(merged):
                        raise ValueError("globally empty node set requires SEACAS epu")
                    node_sets[name] = np.searchsorted(nodes, merged) + 1
                    sizes[dim] = len(merged)
                    maps_by_dim[dim] = [np.searchsorted(merged, m) for m in ids]
                    factor_dim = f"num_df_ns{s}"
                    if any(factor_dim in ds.dimensions for ds in datasets):
                        for i, ds in enumerate(datasets):
                            count = len(ds.dimensions[factor_dim]) if factor_dim in ds.dimensions else 0
                            if count != len(ids[i]):
                                raise ValueError("unsupported node-set distribution factor layout")
                        sizes[factor_dim] = len(merged)
                        maps_by_dim[factor_dim] = maps_by_dim[dim]
            elem_ids = []
            offsets = [0] * len(datasets)
            for b in range(1, len(blocks) + 1):
                dim = f"num_el_in_blk{b}"
                ids = []
                for i, ds in enumerate(datasets):
                    count = len(ds.dimensions[dim]) if dim in ds.dimensions else 0
                    ids.append(elem_maps[i][offsets[i]:offsets[i] + count])
                    offsets[i] += count
                merged = np.unique(np.concatenate(ids))
                if not len(merged):
                    raise ValueError("globally empty block requires SEACAS epu")
                sizes[dim] = len(merged)
                maps_by_dim[dim] = [np.searchsorted(merged, m) for m in ids]
                elem_ids.append(merged)
            elements = np.concatenate(elem_ids)
            if len(np.unique(elements)) != len(elements) or offsets != [len(m) for m in elem_maps]:
                raise ValueError("invalid element block membership")
            sizes["num_elem"] = len(elements)
            lookup = {int(gid): i for i, gid in enumerate(elements)}
            maps_by_dim["num_elem"] = [np.array([lookup[int(g)] for g in m]) for m in elem_maps]
            dims, variables = {}, {}
            for ds in datasets:
                for name, dim in ds.dimensions.items():
                    size = sizes.get(name, len(dim))
                    if name in dims and dims[name] != size:
                        raise ValueError(f"dimension mismatch: {name}")
                    dims[name] = size
                for name, var in ds.variables.items():
                    if name in variables and (var.dimensions != variables[name].dimensions or var.dtype != variables[name].dtype):
                        raise ValueError(f"variable schema mismatch: {name}")
                    if name in variables:
                        old = variables[name]
                        if set(var.ncattrs()) != set(old.ncattrs()) or any(
                            not _same(np.asarray(var.getncattr(k)), np.asarray(old.getncattr(k))) for k in var.ncattrs()
                        ):
                            raise ValueError(f"variable attribute mismatch: {name}")
                    variables.setdefault(name, var)
            with Dataset(temp, "w", format="NETCDF3_64BIT_OFFSET") as dest:
                dest.setncatts({k: first.getncattr(k) for k in first.ncattrs()})
                for name, size in dims.items():
                    dest.createDimension(name, None if name == "time_step" else size)
                for name, template in variables.items():
                    attrs = {k: template.getncattr(k) for k in template.ncattrs()}
                    fill = attrs.pop("_FillValue", None)
                    out = dest.createVariable(name, template.dtype, template.dimensions, fill_value=fill)
                    out.setncatts(attrs)
                    if name in ("node_num_map", "elem_num_map"):
                        out[:] = nodes if name == "node_num_map" else elements
                        continue
                    if name in node_sets:
                        out[:] = node_sets[name]
                        continue
                    if name == "ns_status":
                        out[:] = np.ones(len(node_sets), dtype=template.dtype)
                        continue
                    if name == "eb_status":
                        out[:] = np.ones(len(blocks), dtype=template.dtype)
                        continue
                    spatial = [d for d in template.dimensions if d in maps_by_dim]
                    if len(spatial) > 1:
                        raise ValueError(f"unsupported multiple spatial dimensions: {name}")
                    timed = "time_step" in template.dimensions
                    steps = range(dims["time_step"]) if timed else [None]
                    for step in steps:
                        key = tuple(step if d == "time_step" else slice(None) for d in template.dimensions)
                        shape_dims = [d for d in template.dimensions if not (timed and d == "time_step")]
                        values = np.empty(tuple(dims[d] for d in shape_dims), dtype=template.dtype)
                        axis = shape_dims.index(spatial[0]) if spatial else None
                        seen = np.zeros(dims[spatial[0]], dtype=bool) if spatial else False
                        for i, ds in enumerate(datasets):
                            if name not in ds.variables:
                                if spatial and not len(maps_by_dim[spatial[0]][i]):
                                    continue
                                raise ValueError(f"missing variable: {name} in {parts[i]}")
                            data = np.asarray(ds.variables[name][key])
                            if re.fullmatch(r"connect\d+", name):
                                if np.any(data < 1) or np.any(data > len(node_maps[i])):
                                    raise ValueError("invalid local connectivity")
                                data = np.searchsorted(nodes, node_maps[i][data - 1]) + 1
                            if spatial:
                                idx = maps_by_dim[spatial[0]][i]
                                moved, incoming = np.moveaxis(values, axis, 0), np.moveaxis(data, axis, 0)
                                shared = seen[idx]
                                if np.any(shared) and not _same(moved[idx[shared]], incoming[shared]):
                                    raise ValueError(f"conflicting shared values: {name}, step {step}")
                                moved[idx] = incoming
                                seen[idx] = True
                            elif not seen:
                                values[...] = data
                                seen = True
                            elif name not in ("qa_records", "info_records") and not _same(values, data):
                                raise ValueError(f"partition values differ: {name}")
                        if not np.all(seen):
                            raise ValueError(f"incomplete variable: {name}")
                        out[key] = values
        temp.replace(output)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise
    return {"backend": "python-netCDF4", "partitions": len(parts), "nodes": len(nodes), "elements": len(elements)}
