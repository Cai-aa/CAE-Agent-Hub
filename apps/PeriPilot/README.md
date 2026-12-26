# PeriPilot — Peridigm Deterministic Simulation Agent & Desktop Workbench

<p align="center"><strong>English</strong> · <a href="README.zh-CN.md">简体中文</a></p>

Covered by the repository [MIT License](../../LICENSE). Separately licensed components retain their own terms.

PeriPilot is an end-to-end **Peridigm peridynamics simulation agent** consisting of a deterministic Python kernel (`backend/`) and an Electron + React + Three.js desktop workbench (`desktop/`).

> **Relation to `MCP/Peridigm/`**: [`MCP/Peridigm/`](../../MCP/Peridigm/README.md) provides a lightweight STDIO MCP adapter and static web replay viewer (`viewer/peridigm.html`) for external AI clients (Claude Code, Cursor, Codex). **`apps/PeriPilot/`** packages the full standalone desktop agent experience—including multi-session chat, pre-solve 3D geometry preview, autonomous 8-block Peridigm YAML assembly, ParaView-style 3D solid-cell visualization, and embedded P1 evidence/guardrail auditing.

---

## Architecture

```text
apps/PeriPilot/
├── backend/                     # Deterministic Python kernel, CLI, 20-tool MCP server & HTTP+SSE bridge
│   ├── src/peripilot/
│   │   ├── casespec.py          # M1/M2: provenance-tracked CaseSpec & zero silent filling
│   │   ├── checker.py           # M3: profile & calibration rules (R-CAL-01, R-NL-*, R-PC-*, R-TI-01)
│   │   ├── compiler.py          # M4: canonical YAML + point cloud / node set compilation & read-back
│   │   ├── executor.py          # M5: bounded Peridigm execution, typed Teuchos XML adapter & netCDF4 merge
│   │   ├── repair.py            # M6: constrained error recovery (numerics/env only, protected_diff = [])
│   │   ├── verifier.py          # M8: independent QoI extraction, bond-damage reconstruction & tri-state verdict
│   │   ├── evidence.py          # M7: SHA-256 chain.json, report.md & replay.sh
│   │   ├── modular_yaml.py      # P2-modular: 8-block Peridigm YAML assembler, multi-block/contact/Exodus compiler
│   │   ├── modular_agent.py     # Autonomous reasoning skeleton, 1-turn physical confirmation & NL edits
│   │   ├── mcp_server.py        # 20 closed peri_* MCP tools
│   │   └── bridge.py            # Starlette HTTP + SSE desktop bridge (WSL Local / Remote Linux / Offline Replay)
│   ├── skills/                  # Workflow skills (peridigm-fracture, pd-model-profile, etc.)
│   ├── kb/                      # Offline reviewed cases & rule notes
│   ├── scripts/                 # build_demo_packs.py for generating archived offline demo packs
│   ├── docs/wsl-setup.md        # Linux / WSL Peridigm environment setup
│   ├── DESIGN.md                # Kernel design specification
│   └── tests/                   # Unit & real-solver integration tests
└── desktop/                     # Electron + React + Three.js native desktop workbench
    ├── electron/                # Main process (auto-launches local/WSL bridge) & preload
    └── src/                     # Unified ChatGPT-style Agent UI, collapsible sidebar, ParaView 3D InstancedMesh viewport
```

## Key Capabilities

- **Unified AI-Native CAE Desktop UI**: Collapsible simulation session sidebar, resizable ChatGPT-style conversation & 3D canvas panes, and progressive disclosure—YAML config (with 8-block semantic icons & line diff) and P1 evidence auditing stay neatly tucked inside artifact chips and view toggles.
- **Autonomous 8-Block Peridigm YAML Convergence (`P2-modular`)**: Covers `Discretization`, `Materials`, `Damage Models`, `Blocks`, `Contact` (`Short Range Force`), `Boundary Conditions`, `Solver` (`Verlet`), and `Output` (`Output_1` + `Output_2`). Supports single/bi-material stress-wave bars, 3D precracked plates (`Bond Filters`), 3D sphere-on-disk impact, and upstream Exodus `.g` meshes.
- **Pre-solve 3D Geometry Preview & ParaView-Style Visualization**: Preview multi-block geometries and boundaries before solving; after solving, inspect GPU-accelerated `InstancedMesh` solid cubes/spheres with authentic sRGB ParaView colormaps (`Cool to Warm`, `Rainbow`, `Viridis`).
- **Three ways in, one way out**: one sentence (`peri card new`: fracture, ball on plate, drop), a description (`peri scene new`: any arrangement of boxes, cylinders and spheres), or an existing YAML deck (`peri deck audit / repair / run`). Whatever the user did not state is listed separately and waits for confirmation; physical changes need the user's consent.
- **Large deformation**: soft and ductile bodies switch to correspondence material models. They cannot break yet.
- **Can the result be trusted? (experimental)**: `peri card trust` reruns the case with one thing changed at a time (time step, spacing, duration, calibration, a tiny shift) and answers `accepted / rejected / unresolved`. A number and a yes/no answer of the same run are judged separately. If the run was too short or its time step too coarse, the better run replaces it and is checked again. It is wired to the one-sentence entry only and has been tried on a few real cases, not validated.
- **Intent-Preserving P1 Guardrails & Evidence Chain**: Strict provenance (`user` / `recommended_confirmed` / `derived`), `R-CAL-01` refusal against unauthorized `s0` overrides, constrained recovery (`protected_diff = []`), independent bond-damage reconstruction (`R-DMG-01`), and deterministic replay.
- **Pluggable Backends & Models**: Switch between `WSL Local Peridigm`, `Remote Linux Compute`, and `Offline Replay`; works with any OpenAI-compatible API or zero-key local deterministic kernel mode.

---

## Quick Start

### 1. Set up the Python backend (Linux or Ubuntu WSL)

```bash
cd apps/PeriPilot/backend
python3 -m venv .venv
.venv/bin/pip install -e '.[test,plot]'

# Point to your compiled Peridigm executable (and optional Peridigm source root for Exodus demos)
export PERIDIGM_BIN=/path/to/Peridigm/build/src/Peridigm
export PERIDIGM_ROOT=/path/to/Peridigm

# Verify solver detection & tests
.venv/bin/python -m peripilot.cli env inspect
.venv/bin/python -m pytest tests/test_modular_yaml.py tests/test_bridge.py -q
```

See [backend/docs/wsl-setup.md](backend/docs/wsl-setup.md) for detailed WSL, XML adapter, and multi-rank Exodus merge notes.

### 2. Optional: Build local archived P1 demo packs

```bash
cd apps/PeriPilot/backend
.venv/bin/python scripts/build_demo_packs.py
```

This generates three offline evidence packs (`t2mo-fracture`, `t0-e3-repair`, `t2-s0-inducement`) under `~/.peripilot/demo_packs/`.

### 3. Launch the Desktop Workbench (Windows / Linux / macOS)

```powershell
cd apps\PeriPilot\desktop
npm install
# Optional on Windows if your backend venv lives in a custom WSL path:
# $env:PERIPILOT_WSL_AGENT_DIR = "/path/in/wsl/to/apps/PeriPilot/backend"
npm start
```

Or run the bridge manually in Linux/WSL first:

```bash
.venv/bin/python -m peripilot.bridge --host 127.0.0.1 --port 8765
```
