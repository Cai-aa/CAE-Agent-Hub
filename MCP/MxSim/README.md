# MxSim.Mechanical MCP

**Language:** English | [中文](README.zh-CN.md)

MCP server for [MxSim.Mechanical](https://www.mxsim.com) implicit FEM solver (v2.0.3.0+).  
Connects Codex, Claude Code, Claude Desktop, and Cursor to MxSim's headless solver.

---

## Architecture

```
AI Client (Codex / Claude Code)
        │  MCP stdio
        ▼
  mcp_server.py  (FastMCP)
        │
        ├── environment.py    – detect MxSim installation & license
        ├── launcher.py       – run MxSim.exe / DISATrans.exe
        ├── file_format.py    – generate .mx input files
        ├── geometry.py       – STEP import and TET10 meshing (gmsh)
        ├── postprocessing.py – parse .msg / .sta / .mxdat results
        ├── result_parsing.py – read .mxdb headers and Nastran .pch files
        └── project.py        – .mxproj project records

        │  subprocess
        ▼
  E:\MxSim.Mechanical\Application\mxlibi\MxSim.exe
        │
        ├── <job>.mxdat   – solver log
        ├── <job>.msg     – convergence report, modal frequency table  ★ primary result source
        ├── <job>.sta     – increment summary
        └── <job>_<sub>_<inc>.mxdb  – binary result database
```

**MxSim input format** (`.mx`): plain-text keyword format similar to Abaqus `.inp`.  
**Solver**: fully headless (`MxSim.exe <model.mx>`), no GUI required.

---

## Install

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .[dev]
```

Copy `.env.example` to `.env` and set your paths:

```powershell
Copy-Item .env.example .env
```

Key variables:

```dotenv
MXSIM_ROOT=E:\MxSim.Mechanical
MXSIM_MCP_RUNS_DIR=E:\mxsim_runs
MXSIM_MCP_TIMEOUT=3600
```

---

## Quick Start

### 1. Verify installation

```powershell
.\.venv\Scripts\python.exe -c "
from mxsim_mcp.environment import detect_mxsim
import json; print(json.dumps(detect_mxsim(), indent=2))
"
```

### 2. Run the cantilever demo (end-to-end)

```powershell
.\.venv\Scripts\python.exe examples\cantilever_demo.py
```

Expected output:

```
[1/5] 检测 MxSim.Mechanical 安装...
   ✅ 版本: 2.0.3.0  许可证: 210 天

[2/5] 解析解...
   δ_tip = 15.2381 mm,  σ_max = 1200.00 MPa

[3/5] 生成 .mx 文件...  702,379 字节

[4/5] 运行 MxSim.exe...  耗时: 0.6 秒  ✅ 求解完成

[5/5] 结果对比...
   FEM 最大位移: 15.0100 mm  (节点 3332, Z 方向)
   解析参考:     15.2381 mm
   差异:          1.50%
   ✅ FEM 收敛正常，偏差 < 5%！
```

### 3. Register with Claude Code

Add to your `claude_desktop_config.json` or `.claude/mcp.json`:

```json
{
  "mxsim": {
    "command": "C:\\path\\to\\MCP\\MxSim\\.venv\\Scripts\\python.exe",
    "args": ["-m", "mxsim_mcp"],
    "cwd": "C:\\path\\to\\MCP\\MxSim",
    "env": {
      "MXSIM_ROOT": "E:\\MxSim.Mechanical",
      "MXSIM_MCP_RUNS_DIR": "E:\\mxsim_runs"
    }
  }
}
```

### 4. Register with Codex

Add to `~/.codex/config.toml`:

```toml
[mcp_servers.mxsim]
command = "C:\\path\\to\\MCP\\MxSim\\.venv\\Scripts\\python.exe"
args = ["-m", "mxsim_mcp"]
cwd = "C:\\path\\to\\MCP\\MxSim"
env = { MXSIM_ROOT = "E:\\MxSim.Mechanical" }
```

---

## MCP Tools

**Session and environment**

| Tool | Description |
|------|-------------|
| `mxsim_detect` | Detect installation, version, and license |
| `mxsim_check_prerequisites` | Check MxSim installation and optional dependencies (gmsh) |
| `mxsim_session_status` | Current session state and working directory |
| `mxsim_set_workdir` | Set the session working directory (use an ASCII-only path) |

**Pre-processing**

| Tool | Description |
|------|-------------|
| `mxsim_import_geometry` | Mesh a STEP file into TET10 (quadratic tetrahedra) with gmsh; returns node/element counts, volume, mass and edge lengths. Does not write a `.mx` file |
| `mxsim_write_cantilever_model` | Generate a cantilever beam `.mx` input file (D3T4 linear tetrahedra) |
| `mxsim_analytical_solution` | Euler-Bernoulli analytical reference (no FEM) |
| `mxsim_validate_mx_file` | Check a `.mx` file before solving: `*implicit_analysis`, `*eigrl` V2 = 0, element type, `*spc`, counts |
| `mxsim_run_distrans` | Convert a DISA preprocessing file to `.mx` via DISATrans |

**Solve and post-processing**

| Tool | Description |
|------|-------------|
| `mxsim_run_solver` | Run `MxSim.exe` on a `.mx` file (async, blocks until the solver exits) |
| `mxsim_inspect_job_files` | Read `.mxdat` / `.msg` logs and diagnostics |
| `mxsim_extract_results` | Parse `.msg`/`.sta`/`.mxdat` results; modal jobs return the eigenvalue table |
| `mxsim_parse_log` | Parse a single `.mxdat` log file |
| `mxsim_read_mxdb_header` | Read the header of a `.mxdb` result database |
| `mxsim_read_pch_frequencies` | Read the frequency table from a Nastran punch (`.pch`) file |
| `mxsim_read_pch_displacements` | Read mode-shape displacement vectors from a `.pch` file |

**Project records**

| Tool | Description |
|------|-------------|
| `mxsim_save_project` | Save a `.mxproj` JSON record of the model, analysis and job files |
| `mxsim_load_project` | Load a `.mxproj` record |

### Typical workflow

```
1. mxsim_detect / mxsim_check_prerequisites → confirm installation
2. mxsim_set_workdir                        → ASCII-only job directory
3. mxsim_write_cantilever_model             → generate .mx file
   (or supply your own .mx file)
4. mxsim_validate_mx_file                   → catch known input pitfalls
5. mxsim_run_solver                         → submit job
6. mxsim_inspect_job_files                  → diagnose if failed
7. mxsim_extract_results                    → displacement, timing, frequencies
8. mxsim_save_project                       → keep a .mxproj record
```

### Modal analysis

```text
*implicit_analysis
*subcase, name = "Case_1"
*analysis, type = modes, solver = blocklanczos
*eigrl, normalization = displacement
0, 10000, 10                ← (V1, V2, ND): frequency range in Hz, number of modes
*spc
"FIX"
*output
displacement
```

- **`*eigrl` V2 must be greater than V1.** With `0, 0, 10` the solver silently runs a static solve: exit code 0, "计算成功", 0 errors, but no eigenvalue table. `mxsim_validate_mx_file` flags V2 = 0 before solving, but it does not check other V2 ≤ V1 cases (for example `100, 50, 10`). After a solve with no eigenvalue table, `mxsim_extract_results` reports `status = "modal_zero"`.
- The solver returns only the modes inside `[V1, V2]`, so it can return fewer than ND modes without a warning.
- Frequencies are printed in `<job>.msg`, not `<job>.mxdat`.
- Add `*output, type = pch, punch = real` to get mode shapes in a Nastran punch file. The file is named `<job>_mx.pch`.

---

## .mx File Format Reference

MxSim `.mx` uses a text keyword format similar to Abaqus `.inp`:

```text
*implicit_analysis
*subcase, name = "Case_1"
*analysis, type = nonlinear, nlgeo = no, sparsematrix = symm, direct = no
*static
1.0, 1, 0.1, 1.0            ← (tinc, nstep, tinc_min, tinc_max)
*spc
"SPC_NAME"                  ← reference named SPC sets
*output
displacement
estress

*node
  id, x, y, z

*element, type = D3T4, part = "...", section = "..."
  id, n1, n2, n3, n4

*assembly, name = "..."
*subpart
"part-name"

*material, type = isolinearelastic, name = "..."
E, nu
*density
rho

*section, type = structural, name = "...", mat = "..."
*solidsection

*spc, set = "SET_NAME", name = "SPC_NAME"
encastre          ← or: dof, value

*set, type = node, name = "SET_NAME"
n1, n2, n3, ...

*globaloutput
stress
displacement
*end*
```

`*implicit_analysis` must be the first line. It is not in the keyword manual, but the solver rejects the file without it.

**Confirmed element types**: `D3T4` (4-node tetrahedron), `D3T10` (10-node tetrahedron).  
For `D3T10` from gmsh, the last two mid-edge nodes (slots 9 and 10) are swapped relative to the Abaqus/MxSim order. The solver does not report the wrong order, so check the connectivity against edge midpoints (`geometry.py` does this).  
**Force loading**: `*cload` and `*force` keywords are **not** recognized in v2.0.3.0.  
Use prescribed displacement via `*spc` as a workaround.

---

## Result Files

After a successful solve, the following files are created in the job directory:

| File | Format | Content |
|------|--------|---------|
| `<job>.msg` | Text ★ | Convergence, **max displacement**, solve time |
| `<job>.sta` | Text | Increment summary table |
| `<job>.mxdat` | Text | Solver log, hardware info, errors |
| `<job>.echo` | Text | Input file echo |
| `<job>_<sub>_<inc>.mxdb` | Binary | Full field results (displacement, stress) |
| `<job>.mxdb0` | Binary | Initial state |
| `<job>_Case_1_<mode>.mxdb` | Binary | One file per mode (modal analysis) |
| `<job>_mx.pch` | Text | Nastran punch: eigenvalues and mode shapes (only with `*output, type = pch`) |

The `.mxdb` binary format contains field-name headers + 52 bytes/node of data.  
`mxsim_read_mxdb_header` reads the header only. Full field parsing is a planned enhancement; use the `.pch` file for mode shapes.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

Unit tests cover environment detection, `.mx` generation, analytical solutions, log and result parsing, and the modal-analysis checks.  
Integration tests (actual solver) are skipped automatically if MxSim is not installed.

---

## Known Limitations

1. **No force loading** – `*cload` / `*force` are not recognized by MxSim v2.0.3.0's CLI solver. Only displacement-driven loading (`*spc`) is confirmed to work. Force loading may require the GUI or a future solver version.

2. **Element types** – `D3T4` and `D3T10` tetrahedra are confirmed. `D3H8` (hex) support is unverified. `mxsim_write_cantilever_model` only writes `D3T4`.

3. **`.mxdb` parsing** – Full field extraction (displacement cloud, stress cloud) from the binary `.mxdb` requires further reverse engineering of the format. Max displacement and modal frequencies come from `.msg`; mode shapes come from `.pch`.

4. **No `.mx` export from STEP** – `mxsim_import_geometry` meshes the geometry and reports statistics, but writing the meshed model, material, sets and analysis steps into a `.mx` file is still up to the caller.

5. **Chinese paths** – The solver may fail if the `.mx` file path contains Chinese characters. Use ASCII-only directories for job output.

6. **DISATrans** – Converts the internal DISA preprocessing format to `.mx`, not the GUI's `.mxcae` binary files directly.

7. **Synchronous solve** – `mxsim_run_solver` returns only after the solver exits; there is no progress polling for long jobs.

8. **`wmic` warning** – On Windows 11 the solver prints `'wmic' is not recognized` to stderr on every run. It is harmless; do not treat non-empty stderr as failure.

---

## Roadmap

- [ ] Confirm `D3H8` hex element support
- [ ] Fully parse `.mxdb` binary for displacement and stress field data  
- [ ] Find or document the correct force-loading keyword
- [x] Add STEP import and TET10 meshing (`mxsim_import_geometry`)
- [ ] Write the meshed STEP model straight to a `.mx` file
- [ ] Background solve with job-status polling
- [ ] Add a MxSim Skill for complete structural analysis workflows
- [ ] Support result comparison to analytical solutions for validation

---

## Repository Rules

Do not commit:
- MxSim binaries or license files
- Solver output (`.mxdat`, `.msg`, `.mxdb`, `.mx` generated files)
- Virtual environments (`.venv/`)
- Local `.env` files
