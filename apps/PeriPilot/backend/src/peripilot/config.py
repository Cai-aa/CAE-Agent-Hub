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

# Damage parameter style of the Peridigm build. "standard": upstream `Critical Stretch`. "split": builds whose
# CriticalStretchDamageModel reads `Critical Stretch_tension` and `Critical Stretch_compression` instead.
# In split mode the tension threshold is s0 and the compression threshold defaults to -1e30 (no compressive
# failure), so the bond-breaking rule matches the upstream model. Read at call time so tests can override it.
DAMAGE_PARAM_STYLES = ("standard", "split")


def damage_param_style() -> str:
    style = os.environ.get("PERIPILOT_DAMAGE_PARAM_STYLE", "standard").strip().lower()
    if style not in DAMAGE_PARAM_STYLES:
        raise ValueError(f"PERIPILOT_DAMAGE_PARAM_STYLE must be one of {DAMAGE_PARAM_STYLES}, got {style!r}")
    return style


def verification_m_max() -> float | None:
    """Upper limit of delta / h for a fixed-horizon refinement study, or None for ordinary runs.

    Refining h at a fixed horizon raises delta / h above the profile's range. Set PERIPILOT_VERIFICATION_M_MAX for
    such a study only; the check result records that the extended limit was in force.
    """
    v = os.environ.get("PERIPILOT_VERIFICATION_M_MAX", "").strip()
    return float(v) if v else None


def split_compression_stretch() -> float:
    return float(os.environ.get("PERIPILOT_CRITICAL_STRETCH_COMPRESSION", "-1e30"))
