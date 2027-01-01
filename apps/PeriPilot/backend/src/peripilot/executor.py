"""M5 executor and run store. run_id = hash(input files, executable, ranks); one directory per run.

States: submitted -> running -> solver_completed -> extracted -> verified, or failed (with E1..E4).
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

from . import config
from .compiler import INPUT, OUTPUT_BASE, input_hash, sha256_file, snapshot_files
from .errors import PeriError

STATES = ("submitted", "running", "solver_completed", "extracted", "verified", "failed")
OUTPUT = f"{OUTPUT_BASE}.e"


def _now() -> str:
    return _dt.datetime.now().astimezone().isoformat(timespec="seconds")


def exe_sha256(exe: Path | None = None) -> str:
    return sha256_file(exe or config.PERIDIGM_BIN)


# Run environment forced for every solver/epu call (also exported by config.SOURCE_ENV). Recorded in run.json "env";
# deliberately not part of run_id (it does not change the arithmetic; see 04-calibration-cases/np4-diagnosis).
RUN_ENV = {"OPENBLAS_NUM_THREADS": "1"}


def run_env_record() -> dict:
    return {**RUN_ENV, "source_env": str(config.SOURCE_ENV), "source_env_sha256": sha256_file(config.SOURCE_ENV)}


def make_run_id(snapshot_hash: str, exe_sha: str, np: int) -> str:
    return hashlib.sha256(f"{snapshot_hash}|{exe_sha}|{np}".encode()).hexdigest()[:16]


def read(run_dir: str | Path) -> dict:
    p = Path(run_dir) / "run.json"
    if not p.exists():
        raise PeriError("RUN_NOT_FOUND", str(run_dir))
    return json.loads(p.read_text())


def _write(run_dir: Path, rec: dict) -> dict:
    tmp = run_dir / "run.json.tmp"
    tmp.write_text(json.dumps(rec, indent=1) + "\n")
    tmp.replace(run_dir / "run.json")
    return rec


def advance(run_dir: str | Path, state: str, **fields) -> dict:
    assert state in STATES
    run_dir = Path(run_dir)
    rec = read(run_dir)
    rec.update(fields)
    rec["state"] = state
    rec["history"].append([state, _now()])
    return _write(run_dir, rec)


# ---------------------------------------------------------------- log parsing and E1..E4

_PROGRESS = re.compile(r"(Explicit time integration|Quasi-static|Implicit time integration)?\s*\[=*\s*\d+% Complete=*\]\s*")

# rank decomposition abort (more ranks than the point set supports): deterministic, a resubmit cannot fix it
DECOMPOSITION_ABORT = r"PDNEIGH.*NeighborhoodList|UTILITIES.*constructFrameSet"

E_PATTERNS = [   # first match wins; order = most specific first
    ("E4", r"std::bad_alloc|out of memory|Cannot allocate memory|Killed|exited on signal 9|TIMEOUT"),
    ("E3", r"\b(nan|NaN|inf)\b.*(displacement|force|time step)|NaN detected|diverg|"
           r"failed to (?:compute rotation tensor|invert deformation gradient|compute shape tensor)"),
    ("E2", r"Parser failure|does not exist\s*$|in the parameter \(sub\)list|Unrecognized|Throw test that evaluated|"
           r"Teuchos::Exceptions|InvalidParameter|yaml-cpp|ParserException|Error reading"),
    ("E1", r"command not found|No such file or directory|error while loading shared libraries|not enough slots|"
           r"mpirun.*(not found|was unable)|\bORTE\b|PMIx|\borted\b|"
           + DECOMPOSITION_ABORT),
]


def parse_log(text: str) -> dict:
    text = text.rsplit("\n### YAML unavailable; typed XML adapter:", 1)[-1]
    info: dict = {}
    # Newer builds print a full timing table (Total is not necessarily first).
    totals = list(re.finditer(r"^\s*Total\s+((?:[\d.eE+-]+\s*)+)$", text, re.MULTILINE))
    m = totals[-1] if totals else None
    if m:
        cols = m.group(1).split()
        info["peridigm_wallclock_s"] = float(cols[1] if len(cols) == 3 else cols[0])
    for key, pat, cast in (("n_steps", r"Total number of time steps\s+(\d+)", int),
                           ("stable_dt", r"Stable time step\s+([\d.eE+-]+)", float),
                           ("dt", r"\n\s*Time step\s+([\d.eE+-]+)", float),
                           ("version", r"-- version (.+)", str)):
        m = re.search(pat, text)
        if m:
            info[key] = cast(m.group(1).strip())
    return info


def classify(text: str, returncode: int | None, timed_out: bool = False) -> dict | None:
    """E1..E4 from the log; None when the run succeeded. E5 comes from M3 before submission."""
    if timed_out:
        return {"class": "E4", "signal": "timeout", "lines": []}
    # A handled capability error must not hide a failure from the actual XML run.
    text = text.rsplit("\n### YAML unavailable; typed XML adapter:", 1)[-1]
    clean = [ln for ln in _PROGRESS.sub("", text).replace("\b", "").splitlines() if ln.strip() and "mca_base_component_repository_open" not in ln]
    if returncode == 0 and not any(re.search(E_PATTERNS[1][1], ln) for ln in clean):
        return None
    for cls, pat in E_PATTERNS:
        hits = [ln for ln in clean if re.search(pat, ln)]
        if hits:
            return {"class": cls, "signal": pat, "lines": hits[:8]}
    return {"class": "UNCLASSIFIED", "signal": None, "lines": clean[-8:]}


# ---------------------------------------------------------------- submit / worker / status

def submit(snapshot: str | Path, checks: dict, store: str | Path, np: int = 1, wait: bool = False,
           timeout_s: float = 3600, exe: Path | None = None, meta: dict | None = None,
           spec: dict | None = None) -> dict:
    """meta: extra run.json fields (M6 repairs: parent_run_id, repair). spec: the revision to record when it
    differs from the snapshot's copy only outside the input files (e.g. env.mpi_ranks)."""
    snapshot, store = Path(snapshot).resolve(), Path(store).resolve()
    snap_hash = input_hash(snapshot_files(snapshot))
    if checks.get("snapshot_hash") != snap_hash:
        raise PeriError("SNAPSHOT_MISMATCH", "check report is for a different snapshot", checked=checks.get("snapshot_hash"), actual=snap_hash)
    if not checks.get("all_required_pass"):
        bad = (checks.get("failed") or checks.get("unknown") or ["?"])[0]
        raise PeriError(f"CHECK_FAILED:{bad}", "submit only accepts snapshots whose required checks all PASS",
                        failed=checks.get("failed"), unknown=checks.get("unknown"))
    if not 1 <= np <= config.MAX_NP:
        raise PeriError("USAGE", f"np must be in 1..{config.MAX_NP}")
    exe = exe or config.PERIDIGM_BIN
    xsha = exe_sha256(exe)
    run_id = make_run_id(snap_hash, xsha, np)
    run_dir = store / run_id
    if (run_dir / "run.json").exists():
        rec = read(run_dir)
        if rec["state"] != "failed":
            return status(run_dir) if not wait else _wait(run_dir)
        shutil.rmtree(run_dir)       # a failed run may be resubmitted unchanged (E1 environment fixes)
    run_dir.mkdir(parents=True)
    for f in snapshot.iterdir():
        if f.is_file():
            shutil.copy2(f, run_dir / f.name)
    if spec is not None:
        (run_dir / "spec.json").write_text(json.dumps(spec, indent=1) + "\n")
    spec = json.loads((run_dir / "spec.json").read_text())
    rec = {"run_id": run_id, "snapshot": str(snapshot), "snapshot_hash": snap_hash, "spec_id": spec["spec_id"],
           "revision": spec["revision"], "spec_hash": spec["frozen_hash"], "exe": str(exe), "exe_sha256": xsha,
           "np": np, "timeout_s": timeout_s, "state": "submitted", "history": [["submitted", _now()]],
           "pid": None, "returncode": None, "wall_s": None, "solver": {}, "outputs": {}, "error": None,
           "checks_sha256": hashlib.sha256(json.dumps(checks, sort_keys=True).encode()).hexdigest(),
           "env": run_env_record(), **(meta or {})}
    (run_dir / "checks.json").write_text(json.dumps(checks, indent=1) + "\n")
    _write(run_dir, rec)
    p = subprocess.Popen([sys.executable, "-m", "peripilot.executor", "_worker", str(run_dir)],
                         stdout=open(run_dir / "worker.log", "w"), stderr=subprocess.STDOUT, start_new_session=True)
    advance(run_dir, "running", pid=p.pid)
    return _wait(run_dir) if wait else read(run_dir)


def _wait(run_dir: Path, poll: float = 0.5) -> dict:
    while True:
        rec = status(run_dir)
        if rec["state"] not in ("submitted", "running"):
            return rec
        time.sleep(poll)


DEAD = re.compile(rb"\*\*\*\* Error|Throw test that evaluated|terminate called|Terminate test that evaluated")
DEAD_GRACE_S = 60.0             # a rank that threw is given this long to bring the others down


def _tool(args: list[str], cwd: Path, log, timeout_s: float) -> int | None:
    """Exit code, or None after a timeout. If one MPI rank throws, the others can wait for it for ever: such a run is
    stopped DEAD_GRACE_S after the error appears in the log. Only what this call adds to the log counts."""
    log.flush()
    start = Path(log.name).stat().st_size
    p = subprocess.Popen([str(config.SOURCE_ENV), *args], cwd=cwd, stdout=log, stderr=subprocess.STDOUT, start_new_session=True,
                         env={**os.environ, **RUN_ENV})
    end, seen, path = time.monotonic() + timeout_s, None, Path(log.name)
    while True:
        try:
            return p.wait(timeout=max(.001, min(5.0, end - time.monotonic())))
        except subprocess.TimeoutExpired:
            pass
        now = time.monotonic()
        if seen is None:
            with open(path, "rb") as f:
                f.seek(max(start, path.stat().st_size - 200_000))
                seen = now if DEAD.search(f.read()) else None
        if now >= end or (seen is not None and now - seen > DEAD_GRACE_S):
            os.killpg(p.pid, signal.SIGKILL)
            code = p.wait()
            return None if now >= end else code


def solve_tool(cmd: list[str], run_dir: Path, log, timeout_s: float) -> tuple[int | None, dict]:
    """Run the solver on INPUT, the last word of `cmd`. Some system Trilinos builds have XML but no YAML reader: retry only
    this precise capability failure, using a typed, lossless serialization. Returns the exit code and the input used."""
    t0, used = time.monotonic(), {"file": INPUT, "sha256": sha256_file(run_dir / INPUT)}
    log.write(f"### {' '.join(cmd)}\n")
    log.flush()
    rc = _tool(cmd, run_dir, log, timeout_s)
    if rc and "Error, YAML reader not available." in (run_dir / "run.log").read_text(errors="replace"):
        from . import xml_input
        xml_input.convert(run_dir / INPUT, run_dir / "input.xml")
        used = {"file": "input.xml", "sha256": sha256_file(run_dir / "input.xml"), "adapter_sha256": sha256_file(Path(xml_input.__file__))}
        cmd = [*cmd[:-1], "input.xml"]
        log.write(f"\n### YAML unavailable; typed XML adapter: {' '.join(cmd)}\n")
        log.flush()
        rc = _tool(cmd, run_dir, log, max(0.001, timeout_s - (time.monotonic() - t0)))
    return rc, used


def _worker(run_dir: Path) -> None:
    rec = read(run_dir)
    np_ = rec["np"]
    for old in run_dir.glob(f"{OUTPUT}*"):
        old.unlink()
    t0 = time.monotonic()
    merge_record = None
    with open(run_dir / "run.log", "w") as log:
        mpi = ["mpirun", "-np", str(np_), "--oversubscribe", *[a for k in RUN_ENV for a in ("-x", k)]] if np_ > 1 else []
        rc, execution_input = solve_tool([*mpi, rec["exe"], INPUT], run_dir, log, rec["timeout_s"])
        if rc == 0 and np_ > 1:
            # Probe in the same source environment as the solver, not the parent PATH.
            probe = subprocess.run([str(config.SOURCE_ENV), "sh", "-c", "command -v epu"],
                                   capture_output=True, text=True, env={**os.environ, **RUN_ENV})
            parts = sorted(run_dir.glob(f"{OUTPUT}.{np_}.*"))
            try:
                if len(parts) != np_ or {int(p.name.rsplit('.', 1)[1]) for p in parts} != set(range(np_)):
                    raise ValueError("incomplete partition rank set")
                if probe.returncode == 0:
                    log.write(f"\n### epu -p {np_} {OUTPUT_BASE}\n")
                    log.flush()
                    rc = _tool(["epu", "-p", str(np_), OUTPUT_BASE], run_dir, log, 900)
                    merge_record = {"backend": "epu", "path": probe.stdout.strip(), "returncode": rc}
                else:
                    from . import merge_exodus
                    log.write("\n### epu unavailable; Python netCDF4 Exodus merge\n")
                    log.flush()
                    merge_record = merge_exodus.merge(parts, run_dir / OUTPUT)
                    merge_record["implementation_sha256"] = sha256_file(Path(merge_exodus.__file__))
                if rc == 0 and (run_dir / OUTPUT).is_file():
                    for part in parts:
                        part.unlink()
            except Exception as exc:
                log.write(f"\n### Exodus merge failed: {type(exc).__name__}: {exc}\n")
                rc = 1
        wall = time.monotonic() - t0
    text = (run_dir / "run.log").read_text(errors="replace")
    err = classify(text, rc, timed_out=rc is None)
    outputs = {OUTPUT: sha256_file(run_dir / OUTPUT)} if (run_dir / OUTPUT).exists() else {}
    if err is None and not outputs:
        err = {"class": "UNCLASSIFIED", "signal": "no output file", "lines": []}
    fields = dict(returncode=rc, wall_s=round(wall, 3), solver=parse_log(text), outputs=outputs, error=err,
                  log_sha256=sha256_file(run_dir / "run.log"), execution_input=execution_input, merge=merge_record)
    advance(run_dir, "failed" if err else "solver_completed", **fields)


def _alive(pid: int | None) -> bool:
    if not pid:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:   # zombie children of this process count as dead
        return Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
    except OSError:
        return False


def status(run_dir: str | Path) -> dict:
    run_dir = Path(run_dir)
    rec = read(run_dir)
    if rec["state"] in ("submitted", "running") and not _alive(rec["pid"]):
        time.sleep(0.2)
        rec = read(run_dir)
        if rec["state"] in ("submitted", "running"):
            rec = advance(run_dir, "failed", error={"class": "E1", "signal": "worker died", "lines": []})
    return rec


def logs(run_dir: str | Path, tail: int = 30) -> dict:
    run_dir = Path(run_dir)
    p = run_dir / "run.log"
    text = p.read_text(errors="replace") if p.exists() else ""
    lines = [ln for ln in _PROGRESS.sub("", text).splitlines() if ln.strip() and "mca_base_component_repository_open" not in ln]
    rec = read(run_dir)
    return {"log": str(p), "tail": lines[-tail:], "n_lines": len(lines), "error": rec.get("error"), "solver": parse_log(text)}


if __name__ == "__main__":
    if len(sys.argv) == 3 and sys.argv[1] == "_worker":
        _worker(Path(sys.argv[2]))
