# Local Linux / WSL Peridigm Setup

Run these commands inside Linux or Ubuntu WSL. Solver scratch outputs stay outside the repository (e.g. `/tmp` or `~/.peripilot/`).

```bash
cd apps/PeriPilot/backend
python3 -m venv .venv
.venv/bin/pip install -e '.[test,plot]'
.venv/bin/peri --help
```

Point PeriPilot to your local Peridigm executable (and optional Peridigm source tree if you want the built-in `Contact_Perforation.g` / `disk_impact.g` Exodus benchmarks):

```bash
export PERIDIGM_BIN=/path/to/Peridigm/build/src/Peridigm
export PERIDIGM_ROOT=/path/to/Peridigm
# Optional overrides:
# export PERIDIGM_SOURCE_ENV=/path/to/executable-env-wrapper.sh
# export PERIDIGM_PVBATCH=/path/to/pvbatch-wrapper.sh
```

If your Peridigm build's `CriticalStretchDamageModel` reads `Critical Stretch_tension` and
`Critical Stretch_compression` instead of the upstream `Critical Stretch` (the solver fails with
`The parameter "Critical Stretch_tension" does not exist`), switch the deck style:

```bash
export PERIPILOT_DAMAGE_PARAM_STYLE=split          # default: standard
# optional, default -1e30 (no compressive bond failure, same rule as upstream):
# export PERIPILOT_CRITICAL_STRETCH_COMPRESSION=-1e30
```

The tension threshold is the same `s0` (R-CAL-01), so checks, verification and evidence are unchanged; the deck
and therefore the snapshot hash differ between the two styles.

Verify environment and tests:

```bash
.venv/bin/python -m peripilot.cli env inspect
.venv/bin/python -m pytest tests -q --basetemp=/tmp/peri-wsl-pytest
```

## Notes on Peridigm Compatibility

- **Typed XML adapter**: If your Peridigm/Trilinos build lacks a YAML reader (`Error, YAML reader not available.`), the executor losslessly converts the checked YAML deck into a typed Teuchos XML file (`input.xml`) and records original YAML, generated XML, and adapter SHA-256 hashes in the run evidence.
- **Multi-rank Exodus merging**: Parallel runs prefer SEACAS `epu` when available in `PERIDIGM_SOURCE_ENV`. Otherwise the built-in Python `netCDF4` merger (`peripilot.merge_exodus`) merges point/block partitions with duplicate-node consistency checks.
- **Deterministic environment**: `src/peripilot/local-env.sh` enforces `OPENBLAS_NUM_THREADS=1`.

## Desktop HTTP + SSE Bridge

```bash
# Build optional Paper 13 offline demo packs under ~/.peripilot/demo_packs
.venv/bin/python scripts/build_demo_packs.py

# Start the local bridge (default 127.0.0.1:8765)
.venv/bin/python -m peripilot.bridge --host 127.0.0.1 --port 8765
```

From Windows PowerShell, launch the Electron desktop workbench under `apps/PeriPilot/desktop`:

```powershell
cd apps\PeriPilot\desktop
npm install
# Optional if your Python venv lives in a separate WSL directory:
# $env:PERIPILOT_WSL_AGENT_DIR = "/path/in/wsl/to/apps/PeriPilot/backend"
npm start
```
