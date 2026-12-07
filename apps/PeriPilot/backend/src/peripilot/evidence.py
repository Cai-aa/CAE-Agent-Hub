"""M7 evidence pack: hash chain spec -> input -> executable -> log -> output -> extractor -> QoI -> verdict."""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path

from . import executor, verifier
from .compiler import sha256_file
from .exodus import data_hash

COPY = ("spec.json", "manifest.json", "checks.json", "run.json", "run.log", "qoi.json", "verify.json",
        "input.yaml", "input.xml")


def _sha_json(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def chain(run_dir: Path) -> dict:
    rec = executor.read(run_dir)
    spec = json.loads((run_dir / "spec.json").read_text())
    man = json.loads((run_dir / "manifest.json").read_text())
    ver = json.loads((run_dir / "verify.json").read_text())
    out = run_dir / f"{man['output']['base']}.e"
    return {
        "spec_id": spec["spec_id"], "revision": spec["revision"], "parent_revision": spec["parent_revision"],
        "spec_hash": spec["frozen_hash"],
        "input_hash": man["input_hash"], "input_files": man["files"],
        "checks_all_required_pass": json.loads((run_dir / "checks.json").read_text())["all_required_pass"],
        "exe": rec["exe"], "exe_sha256": rec["exe_sha256"], "np": rec["np"], "run_id": rec["run_id"],
        "env": rec.get("env"),          # None for runs recorded before the env record existed
        "execution_input": rec.get("execution_input"), "merge": rec.get("merge"),
        "log_sha256": rec.get("log_sha256"),
        "output_sha256": rec["outputs"], "output_data_sha256": data_hash(out),
        "extractor": verifier.extractor_version(),
        "qoi_sha256": _sha_json(run_dir / "qoi.json"),
        "verdict": ver["verdict"], "failed": ver["failed"], "unknown": ver["unknown"],
        "wall_s": rec["wall_s"], "solver": rec["solver"], "history": rec["history"],
    }


REPLAY = """#!/usr/bin/env bash
# Rebuild everything from spec.json in a fresh store and compare with chain.json.
# Usage: bash replay.sh [WORKDIR]   (exit 0 = reproduced)
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
work=${{1:-$(mktemp -d /tmp/peri-replay-XXXX)}}
export PYTHONPATH="{src}${{PYTHONPATH:+:$PYTHONPATH}}"
"{python}" -m peripilot.cli replay "$here" --work "$work" --np {np}
"""


def build_pack(run_dir: str | Path, out_dir: str | Path, figures: list[Path] = ()) -> dict:
    run_dir, out_dir = Path(run_dir), Path(out_dir)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    (out_dir / "inputs").mkdir(parents=True)
    for f in COPY:
        if (run_dir / f).exists():
            shutil.copy2(run_dir / f, out_dir / f)
    for f in run_dir.iterdir():
        if f.name.startswith("ns_") or f.name == "points.txt":
            shutil.copy2(f, out_dir / "inputs" / f.name)
    shutil.copy2(run_dir / "input.yaml", out_dir / "inputs" / "input.yaml")
    (out_dir / "figures").mkdir()
    for fig in figures:
        shutil.copy2(fig, out_dir / "figures" / Path(fig).name)
    c = chain(run_dir)
    c["output_path"] = str(run_dir / "out.e")
    (out_dir / "chain.json").write_text(json.dumps(c, indent=1) + "\n")
    rec = executor.read(run_dir)
    (out_dir / "replay.sh").write_text(REPLAY.format(src=Path(__file__).resolve().parents[1], python=sys.executable, np=rec["np"]))
    (out_dir / "replay.sh").chmod(0o755)
    (out_dir / "report.md").write_text(report_md(run_dir, c))
    return c


def report_md(run_dir: Path, c: dict) -> str:
    ver = json.loads((run_dir / "verify.json").read_text())
    checks = json.loads((run_dir / "checks.json").read_text())
    q = json.loads((run_dir / "qoi.json").read_text())["qoi"]
    lines = [f"# {c['spec_id']} rev {c['revision']} — verdict: **{c['verdict']}**", "",
             f"- run_id `{c['run_id']}`, np {c['np']}, wall {c['wall_s']} s, steps {c['solver'].get('n_steps')}, dt {c['solver'].get('dt')}",
             f"- spec hash `{c['spec_hash'][:16]}…`, input hash `{c['input_hash'][:16]}…`, exe `{c['exe_sha256'][:16]}…`",
             f"- output sha256 `{list(c['output_sha256'].values())[0][:16]}…`, data hash `{c['output_data_sha256'][:16]}…`, QoI sha256 `{c['qoi_sha256'][:16]}…`",
             "", "## Pre-run checks (M3)", "", "| rule | status |", "| --- | --- |"]
    lines += [f"| {r['id']} | {r['status']} |" for r in checks["results"]]
    lines += ["", "## Result checks (M8)", "", "| rule | status |", "| --- | --- |"]
    lines += [f"| {r['id']} | {r['status']} |" for r in ver["results"]]
    if ver.get("caveats"):
        lines += ["", "## Caveats", ""] + [f"- {x}" for x in ver["caveats"]]
    lines += ["", "## QoI", ""]
    for k, v in q.items():
        small = {a: b for a, b in v.items() if not isinstance(b, (list, dict))} if isinstance(v, dict) else v
        lines.append(f"- {k}: `{json.dumps(small)}`")
    return "\n".join(lines) + "\n"
