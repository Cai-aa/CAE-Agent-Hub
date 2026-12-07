"""Tool locations on the host. Each can be overridden via environment variables."""
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
TOOLS = Path(os.environ.get("PERIDIGM_TOOLS", "/workspace/peridigm-tools"))
PERIDIGM_ROOT = Path(os.environ.get("PERIDIGM_ROOT", str(REPO.parent)))
INSTALL = REPO / "experiments/00-install"
_installed = TOOLS / "peridigm/bin/Peridigm"
_local = PERIDIGM_ROOT / "build/src/Peridigm"
_use_local = not _installed.exists() and _local.is_file() and "PERIDIGM_TOOLS" not in os.environ
_default_src_env = (
    INSTALL / "peridigm-src-env.sh"
    if (not _use_local and (INSTALL / "peridigm-src-env.sh").is_file())
    else Path(__file__).with_name("local-env.sh")
)
SOURCE_ENV = Path(os.environ.get("PERIDIGM_SOURCE_ENV", str(_default_src_env)))
PERIDIGM_BIN = Path(os.environ.get("PERIDIGM_BIN", str(_local if _use_local else _installed)))
PVBATCH = Path(os.environ.get("PERIDIGM_PVBATCH", str(REPO / "experiments/01-paraview/pvbatch.sh")))
MAX_NP = int(os.environ.get("PERIPILOT_MAX_NP", "4"))
