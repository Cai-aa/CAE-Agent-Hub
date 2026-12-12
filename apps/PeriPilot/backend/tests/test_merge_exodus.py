from pathlib import Path

import numpy as np
import pytest
from netCDF4 import Dataset

from peripilot.merge_exodus import merge


def partition(path, nodes, elements, connectivity, times=(0., 1.)):
    with Dataset(path, "w", format="NETCDF3_64BIT_OFFSET") as ds:
        for name, size in {"num_nodes": len(nodes), "num_elem": len(elements), "num_el_blk": 1,
                           "num_el_in_blk1": len(elements), "num_nod_per_el1": 2,
                           "time_step": None}.items():
            ds.createDimension(name, size)
        def put(name, dtype, dims, data):
            ds.createVariable(name, dtype, dims)[:] = data
        put("node_num_map", "i4", ("num_nodes",), nodes)
        put("elem_num_map", "i4", ("num_elem",), elements)
        put("eb_prop1", "i4", ("num_el_blk",), [7])
        put("eb_status", "i4", ("num_el_blk",), [1])
        put("connect1", "i4", ("num_el_in_blk1", "num_nod_per_el1"), connectivity)
        ds.variables["connect1"].elem_type = "BAR2"
        put("time_whole", "f8", ("time_step",), times)
        for axis in "xyz":
            put("coord" + axis, "f8", ("num_nodes",), np.asarray(nodes) * .01)
        put("vals_nod_var1", "f8", ("time_step", "num_nodes"), np.asarray(times)[:, None] + nodes)
        put("vals_elem_var1eb1", "f8", ("time_step", "num_el_in_blk1"), np.asarray(times)[:, None] + elements)


@pytest.fixture
def parts(tmp_path):
    a, b = tmp_path / "out.e.2.0", tmp_path / "out.e.2.1"
    partition(a, [30, 10], [200], [[2, 1]])
    partition(b, [20, 30], [100], [[1, 2]])
    return [a, b]


def test_merge_preserves_ids_connectivity_and_all_steps(parts, tmp_path):
    out = tmp_path / "out.e"
    rec = merge(parts, out)
    assert rec["nodes"] == 3 and rec["elements"] == 2
    with Dataset(out) as ds:
        np.testing.assert_array_equal(ds["node_num_map"][:], [10, 20, 30])
        np.testing.assert_array_equal(ds["elem_num_map"][:], [100, 200])
        np.testing.assert_array_equal(ds["connect1"][:], [[2, 3], [1, 3]])
        np.testing.assert_array_equal(ds["time_whole"][:], [0., 1.])
        np.testing.assert_allclose(ds["coordx"][:], [.1, .2, .3])
        np.testing.assert_array_equal(ds["vals_nod_var1"][:], [[10, 20, 30], [11, 21, 31]])
        np.testing.assert_array_equal(ds["vals_elem_var1eb1"][:], [[100, 200], [101, 201]])
        assert ds["connect1"].elem_type == "BAR2"
    assert all(p.exists() for p in parts)


@pytest.mark.parametrize("var,index,value", [("time_whole", 1, 2), ("coordx", 1, 999),
                                            ("vals_nod_var1", (1, 1), 999), ("node_num_map", 1, 20),
                                            ("connect1", (0, 0), 9)])
def test_merge_rejects_inconsistent_partitions_atomically(parts, tmp_path, var, index, value):
    with Dataset(parts[1], "a") as ds:
        ds[var][index] = value
    out = tmp_path / "out.e"
    out.write_bytes(b"existing output")
    with pytest.raises(ValueError):
        merge(parts, out)
    assert out.read_bytes() == b"existing output"
    assert not out.with_name("out.e.merging").exists()


def test_merge_refuses_unsupported_side_sets(parts, tmp_path):
    with Dataset(parts[1], "a") as ds:
        ds.createDimension("num_side_sets", 1)
    with pytest.raises(ValueError, match="requires SEACAS"):
        merge(parts, tmp_path / "out.e")


def test_merge_node_sets_present_on_only_one_rank(parts, tmp_path):
    for i, p in enumerate(parts):
        with Dataset(p, "a") as ds:
            ds.createDimension("num_node_sets", 2)
            ds.createVariable("ns_prop1", "i4", ("num_node_sets",))[:] = [4, 9]
            ds.createVariable("ns_status", "i4", ("num_node_sets",))[:] = [1 - i, i]
            dim = f"num_nod_ns{i + 1}"
            ds.createDimension(dim, 1)
            ds.createVariable(f"node_ns{i + 1}", "i4", (dim,))[:] = [1]
    out = tmp_path / "out.e"
    merge(parts, out)
    with Dataset(out) as ds:
        np.testing.assert_array_equal(ds["ns_status"][:], [1, 1])
        np.testing.assert_array_equal(ds["ns_prop1"][:], [4, 9])
        np.testing.assert_array_equal(ds["node_ns1"][:], [3])
        np.testing.assert_array_equal(ds["node_ns2"][:], [2])
