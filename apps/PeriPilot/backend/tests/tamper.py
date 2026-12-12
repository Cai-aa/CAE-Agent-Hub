"""Write a modified copy of an Exodus file (injection experiments)."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from netCDF4 import Dataset, chartostring


def _names(ds, var):
    return [str(s).strip() for s in chartostring(ds.variables[var][:])]


def copy_exodus(src, dst, keep_steps: int | None = None, edit=None):
    """edit(kind, name, step, array) -> array, kind in {"nod", "elem"}; name is the Exodus variable name."""
    with Dataset(str(src)) as a, Dataset(str(dst), "w", format=a.data_model) as b:
        b.setncatts({k: a.getncattr(k) for k in a.ncattrs()})
        nt = len(a.dimensions["time_step"])
        keep = nt if keep_steps is None else keep_steps
        for name, dim in a.dimensions.items():
            b.createDimension(name, None if dim.isunlimited() else len(dim))
        nod = _names(a, "name_nod_var") if "name_nod_var" in a.variables else []
        el = _names(a, "name_elem_var") if "name_elem_var" in a.variables else []
        for name, v in a.variables.items():
            w = b.createVariable(name, v.datatype, v.dimensions)
            w.setncatts({k: v.getncattr(k) for k in v.ncattrs() if k != "_FillValue"})
            data = v[:]
            if v.dimensions and v.dimensions[0] == "time_step":
                data = data[:keep]
                if edit and name.startswith("vals_nod_var"):
                    i = int(name[len("vals_nod_var"):]) - 1
                    data = np.array([edit("nod", nod[i], k, np.array(data[k])) for k in range(keep)])
                elif edit and name.startswith("vals_elem_var"):
                    i = int(name[len("vals_elem_var"):].split("eb")[0]) - 1
                    data = np.array([edit("elem", el[i], k, np.array(data[k])) for k in range(keep)])
            w[:] = data
    return Path(dst)
