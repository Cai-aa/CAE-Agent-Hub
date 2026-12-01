# MxSim.Mechanical MCP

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
        ├── environment.py   – detect MxSim installation & license
        ├── launcher.py      – run MxSim.exe / DISATrans.exe
        ├── file_format.py   – generate .mx input files
        └── postprocessing.py – parse .msg / .sta / .mxdat results

        │  subprocess
        ▼
  E:\MxSim.Mechanical\Application\mxlibi\MxSim.exe
        │
        ├── <job>.mxdat   – solver log
        ├── <job>.msg     – convergence report  ★ primary result source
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

| Tool | Description |
|------|-------------|
| `mxsim_detect` | Detect installation, version, and license |
| `mxsim_session_status` | Current session state and working directory |
| `mxsim_write_cantilever_model` | Generate a cantilever beam `.mx` input file |
| `mxsim_analytical_solution` | Euler-Bernoulli analytical reference (no FEM) |
| `mxsim_run_solver` | Run `MxSim.exe` on a `.mx` file (async) |
| `mxsim_inspect_job_files` | Read solver log and diagnostics |
| `mxsim_extract_results` | Parse `.msg`/`.sta`/`.mxdat` results |
| `mxsim_run_distrans` | Convert GUI `.mxcae` to `.mx` via DISATrans |
| `mxsim_parse_log` | Parse a single `.mxdat` log file |

### Typical workflow

```
1. mxsim_detect                     → confirm installation
2. mxsim_write_cantilever_model     → generate .mx file
   (or supply your own .mx file)
3. mxsim_run_solver                 → submit job
4. mxsim_inspect_job_files          → diagnose if failed
5. mxsim_extract_results            → read max displacement, timing
```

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

**Confirmed element types**: `D3T4` (4-node tetrahedron).  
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

The `.mxdb` binary format contains field-name headers + 52 bytes/node of data.  
Full `.mxdb` parsing (displacement field, stress field) is a planned enhancement.

---

## Tests

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

22 tests cover environment detection, `.mx` generation, analytical solutions, and log parsing.  
Integration tests (actual solver) are skipped automatically if MxSim is not installed.

---

## Known Limitations

1. **No force loading** – `*cload` / `*force` are not recognized by MxSim v2.0.3.0's CLI solver. Only displacement-driven loading (`*spc`) is confirmed to work. Force loading may require the GUI or a future solver version.

2. **Element types** – Only `D3T4` (linear tetrahedra) is confirmed. `D3H8` (hex) support is unverified.

3. **`.mxdb` parsing** – Full field extraction (displacement cloud, stress cloud) from the binary `.mxdb` requires further reverse engineering of the format. Currently, only max displacement from `.msg` is extracted.

4. **Chinese paths** – The solver may fail if the `.mx` file path contains Chinese characters. Use ASCII-only directories for job output.

5. **DISATrans** – Converts the internal DISA preprocessing format to `.mx`, not the GUI's `.mxcae` binary files directly.

---

## Roadmap

- [ ] Confirm `D3H8` hex element support
- [ ] Fully parse `.mxdb` binary for displacement and stress field data  
- [ ] Find or document the correct force-loading keyword
- [ ] Add `mxsim_import_step` tool (STEP → MxSim model via DISATrans workflow)
- [ ] Add a MxSim Skill for complete structural analysis workflows
- [ ] Support result comparison to analytical solutions for validation

---

## Repository Rules

Do not commit:
- MxSim binaries or license files
- Solver output (`.mxdat`, `.msg`, `.mxdb`, `.mx` generated files)
- Virtual environments (`.venv/`)
- Local `.env` files
