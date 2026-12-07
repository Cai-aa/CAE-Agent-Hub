"""Rebuild kb/peridigm-docs@<build>/ from the frozen source tree (upstream master f25c4928).

Each topic file lists the source lines that define the input parameters P1 uses, with file:line, so the agent
reads what the frozen build parses rather than documentation of another version. Usage: python kb/build_docs.py
"""
import re
import subprocess
from pathlib import Path

SRC = Path("/workspace/peridigm")
BUILD = "f25c4928"
OUT = Path(__file__).with_name(f"peridigm-docs@{BUILD}")

TOPICS = {
    "material-elastic-lps": ("Elastic (LPS) material: parameters read by the frozen build",
        ["src/materials/Peridigm_ElasticMaterial.cpp", "src/materials/Peridigm_Material.cpp", "src/materials/Peridigm_MaterialFactory.cpp"],
        r'params\.get|isParameter|"Elastic"|Bulk Modulus|Shear Modulus|Young|Poisson'),
    "damage-critical-stretch": ("Critical Stretch damage model",
        ["src/damage/Peridigm_CriticalStretchDamageModel.cpp"],
        r'params\.get|isParameter|criticalStretch|damage\s*=|bondDamage|Damage'),
    "influence-function": ("Influence functions (P1 uses One)",
        ["src/core/Peridigm_InfluenceFunction.cpp"],
        r'"One"|"Parabolic|"Gaussian"|Influence Function|InfluenceFunction'),
    "solver-verlet": ("Explicit Verlet solver parameters",
        ["src/core/Peridigm.cpp"],
        r'"Verlet"|Safety Factor|Fixed dt|Final Time|Initial Time|Output Frequency|Stable time step|Time step'),
    "critical-time-step": ("Peridigm's own stable time-step estimate (compare R-TI-01 and the T0 finding)",
        ["src/core/Peridigm_CriticalTimeStep.cpp"],
        r'springConstant|horizon|density|sqrt|criticalTimeStep|timeStep'),
    "boundary-conditions": ("Boundary and initial conditions",
        ["src/core/Peridigm_BoundaryAndInitialConditionManager.cpp", "src/core/Peridigm_BoundaryCondition.cpp"],
        r'"Prescribed Displacement"|"Initial Displacement"|"Initial Velocity"|"Body Force"|"Node Set"|"Coordinate"|"Value"|"Type"'),
    "discretization-text-file": ("Text File discretization and node sets",
        ["src/io/discretization/Peridigm_TextFileDiscretization.cpp"],
        r'isParameter|get<|"Input Mesh File"|"Node Set"|Omit Bonds|Bond Filters'),
    "bond-filter-rectangular-plane": ("Rectangular_Plane bond filter (precracks)",
        ["src/io/discretization/Peridigm_Discretization.cpp", "src/io/discretization/Peridigm_BondFilter.cpp"],
        r'Rectangular_Plane|Normal_X|Lower_Left_Corner|Bottom_Unit_Vector|Bottom_Length|Side_Length'),
    "output": ("Exodus output parameters",
        ["src/io/Peridigm_OutputManager.cpp", "src/io/Peridigm_OutputManager_ExodusII.cpp"],
        r'Output Filename|Output Frequency|Output Variables|Output Format|Parallel Write'),
}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    head = subprocess.run(["git", "-C", str(SRC), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    index = [f"# Peridigm docs for the frozen build {BUILD}\n", f"Source tree: {SRC} at commit `{head}`.",
             "Each file lists source lines (file:line) that parse the parameters P1 compiles. Regenerate with "
             "`python kb/build_docs.py`.\n"]
    for name, (title, files, pat) in TOPICS.items():
        rx = re.compile(pat)
        lines = [f"# {title}\n", f"Build `{BUILD}`; extracted from source, not from documentation of another version.\n"]
        for f in files:
            p = SRC / f
            if not p.exists():
                lines.append(f"- `{f}`: not present in this build\n")
                continue
            hits = [(i + 1, ln.rstrip()) for i, ln in enumerate(p.read_text(errors="replace").splitlines()) if rx.search(ln)]
            lines.append(f"## {f}\n")
            lines += [f"- `{f}:{n}` `{ln.strip()[:200]}`" for n, ln in hits[:80]]
            lines.append("")
        (OUT / f"{name}.md").write_text("\n".join(lines) + "\n")
        index.append(f"- [{title}]({name}.md)")
    rs = SRC / "doc" / "RunningSimulations.md"
    if rs.exists():
        (OUT / "RunningSimulations.md").write_text(f"<!-- copied from {rs} at {head} -->\n" + rs.read_text())
        index.append("- [RunningSimulations.md](RunningSimulations.md) (upstream doc at the same commit)")
    (OUT / "README.md").write_text("\n".join(index) + "\n")


if __name__ == "__main__":
    main()
