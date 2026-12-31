"""Offline LS-DYNA run planner, guarded execution adapter, and sweep planner (M3)."""

from __future__ import annotations

import itertools
import json
import math
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any, Callable, Sequence

from evidence import (
    DEFAULT_MAX_FILE_BYTES,
    FileSizeLimitError,
    Outcome,
    SecurityBoundaryError,
    build_result,
    is_link_or_reparse_point,
    make_check,
    make_evidence,
    read_file_bounded,
    resolve_scoped_relative_path,
    sanitize_text,
)
from job_log import check_job

_INJECTION_TOKEN_RE = re.compile(r"[;&|`<>]|\$\(|[\x00\r\n]")
_SAFE_MEMORY_RE = re.compile(r"^[0-9]+[kKmMgGtT]?$")


class RunPlanValidationError(ValueError):
    """Raised when run-plan CLI arguments fail basic range validation (exit 2)."""


class SweepSpecValidationError(ValueError):
    """Raised when a sweep-plan JSON spec is invalid (exit 2)."""


def _has_injection_token(value: str) -> bool:
    return bool(_INJECTION_TOKEN_RE.search(value))


def _expected_logs_for_ncpus(ncpus: int) -> list[str]:
    if ncpus <= 1:
        return ["d3hsp", "messag"]
    width = max(4, len(str(ncpus - 1)))
    return ["d3hsp"] + [f"mes{rank:0{width}d}" for rank in range(ncpus)]


def _sanitize_solver_label(solver: str) -> str:
    """Return a non-leaking display label for a solver executable reference."""
    if not solver:
        return "<empty>"
    sanitized = sanitize_text(solver)
    if sanitized != solver:
        return Path(solver).name or "<abs-path>"
    if "/" in solver or "\\" in solver:
        return Path(solver).name or "<solver>"
    return solver


def _is_solver_available(solver: str) -> bool:
    candidate = Path(solver)
    if candidate.is_file():
        return True
    return shutil.which(solver) is not None


def _validate_run_inputs(
    root: Path,
    *,
    input_file: str,
    solver: str,
    ncpus: int,
    memory: str | None,
    timeout_seconds: int,
    max_ncpus: int,
    expected_outputs: Sequence[str] = (),
) -> tuple[str | None, list[str], list[dict[str, Any]], bool]:
    """Validate run arguments. Returns (input_rel_posix, safe_expected_outputs, checks, has_security_failure)."""
    if not isinstance(ncpus, int) or isinstance(ncpus, bool) or ncpus < 1 or ncpus > max_ncpus:
        raise RunPlanValidationError(f"--ncpus must be an integer between 1 and {max_ncpus}, got {ncpus!r}.")
    if not isinstance(timeout_seconds, int) or isinstance(timeout_seconds, bool) or timeout_seconds < 1:
        raise RunPlanValidationError(f"--timeout-seconds must be a positive integer, got {timeout_seconds!r}.")

    checks: list[dict[str, Any]] = []
    safe_expected_outputs: list[str] = []
    has_fail = False
    input_rel: str | None = None

    if not solver or _has_injection_token(solver) or solver.startswith("-"):
        has_fail = True
        checks.append(
            make_check(
                "security_boundary.solver",
                Outcome.FAIL.value,
                expected="safe solver executable name or path without shell metacharacters",
                actual="REJECTED",
                reason="Solver executable string contains disallowed characters or leading dash.",
                evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
            )
        )

    if memory is not None:
        if _has_injection_token(memory) or memory.startswith("-") or not _SAFE_MEMORY_RE.match(memory):
            has_fail = True
            checks.append(
                make_check(
                    "security_boundary.memory",
                    Outcome.FAIL.value,
                    expected="positive integer memory value with optional k/m/g/t suffix",
                    actual="REJECTED",
                    reason="Memory argument contains disallowed characters or invalid format.",
                    evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                )
            )

    if not input_file or _has_injection_token(input_file) or input_file.startswith("-"):
        has_fail = True
        checks.append(
            make_check(
                "security_boundary.input",
                Outcome.FAIL.value,
                expected="safe relative POSIX input path without shell metacharacters or leading dash",
                actual="REJECTED",
                reason="Input deck path contains disallowed characters or leading dash.",
                evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
            )
        )
    else:
        try:
            _, input_rel = resolve_scoped_relative_path(root, input_file)
        except SecurityBoundaryError as exc:
            has_fail = True
            checks.append(
                make_check(
                    "security_boundary.input",
                    Outcome.FAIL.value,
                    expected="relative path strictly inside run-dir without symlinks or junctions",
                    actual="REJECTED",
                    reason=str(exc),
                    evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                )
            )

    seen_outputs: set[str] = set()
    for idx, raw_out in enumerate(expected_outputs):
        if not isinstance(raw_out, str) or not raw_out or _has_injection_token(raw_out) or raw_out.startswith("-"):
            has_fail = True
            checks.append(
                make_check(
                    f"security_boundary.expected_output.{idx}",
                    Outcome.FAIL.value,
                    expected="safe relative POSIX expected output path inside run-dir",
                    actual="REJECTED",
                    reason="Expected output path contains disallowed characters or leading dash.",
                    evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                )
            )
            continue
        try:
            _, out_rel = resolve_scoped_relative_path(root, raw_out)
        except SecurityBoundaryError as exc:
            has_fail = True
            checks.append(
                make_check(
                    f"security_boundary.expected_output.{idx}",
                    Outcome.FAIL.value,
                    expected="relative path strictly inside run-dir without symlinks or junctions",
                    actual="REJECTED",
                    reason=str(exc),
                    evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                )
            )
            continue
        if out_rel not in seen_outputs:
            seen_outputs.add(out_rel)
            safe_expected_outputs.append(out_rel)

    return input_rel, sorted(safe_expected_outputs), checks, has_fail


def _build_argv(solver_label: str, input_rel: str, ncpus: int, memory: str | None) -> list[str]:
    argv = [solver_label, f"i={input_rel}", f"ncpus={ncpus}"]
    if memory is not None:
        argv.append(f"memory={memory}")
    return argv


def build_run_plan(
    run_dir: Path | str,
    *,
    input_file: str,
    solver: str,
    ncpus: int,
    memory: str | None = None,
    timeout_seconds: int = 3600,
    output_root: Path | str | None = None,
    expected_outputs: Sequence[str] = (),
    max_ncpus: int = 1024,
) -> dict[str, Any]:
    """Build a strictly read-only dry-run execution plan (never invokes any solver)."""
    root = Path(run_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError("run-dir does not exist or is not a directory.")

    input_rel, safe_expected_outputs, checks, has_fail = _validate_run_inputs(
        root,
        input_file=input_file,
        solver=solver,
        ncpus=ncpus,
        memory=memory,
        timeout_seconds=timeout_seconds,
        max_ncpus=max_ncpus,
        expected_outputs=expected_outputs,
    )

    cwd_label = "."
    if output_root is not None:
        raw_out_root = str(output_root)
        if not raw_out_root or _has_injection_token(raw_out_root) or raw_out_root.startswith("-"):
            has_fail = True
            checks.append(
                make_check(
                    "security_boundary.output_root",
                    Outcome.FAIL.value,
                    expected="safe relative POSIX output root strictly inside run-dir",
                    actual="REJECTED",
                    reason="Output root contains disallowed characters or leading dash.",
                    evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                )
            )
        else:
            try:
                _, cwd_label = resolve_scoped_relative_path(root, raw_out_root)
            except SecurityBoundaryError as exc:
                has_fail = True
                checks.append(
                    make_check(
                        "security_boundary.output_root",
                        Outcome.FAIL.value,
                        expected="relative path strictly inside run-dir without symlinks or junctions",
                        actual="REJECTED",
                        reason=str(exc),
                        evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
                    )
                )

    if has_fail or input_rel is None:
        checks.append(
            make_check(
                "physical_validation",
                Outcome.NOT_RUN.value,
                expected="separate engineering/physics validation outside run-plan scope",
                actual=Outcome.NOT_RUN.value,
                reason="Run planning does not execute solvers or validate physics.",
                evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
            )
        )
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.FAIL.value,
            solver_status=Outcome.NOT_RUN.value,
            exit_code=1,
            checked_files=[],
            checks=checks,
            warnings=[],
            result_inventory=[],
            metrics={"dryRun": True, "shell": False, "argv": [], "expectedOutputs": safe_expected_outputs},
        )

    solver_label = _sanitize_solver_label(solver)
    solver_available = _is_solver_available(solver)
    availability = "AVAILABLE" if solver_available else "UNAVAILABLE"
    expected_logs = _expected_logs_for_ncpus(ncpus)
    argv = _build_argv(solver_label, input_rel, ncpus, memory)

    checks.append(
        make_check(
            "solver_availability",
            Outcome.NOT_RUN.value,
            expected="solver availability checked without execution",
            actual=availability,
            reason=(
                "Solver executable located (not invoked in dry-run mode)."
                if solver_available
                else "Solver executable not found on host; dry-run plan emitted without error."
            ),
            evidence=[make_evidence("solver_availability", actual_value=availability)],
        )
    )
    checks.append(
        make_check(
            "physical_validation",
            Outcome.NOT_RUN.value,
            expected="separate engineering/physics validation outside run-plan scope",
            actual=Outcome.NOT_RUN.value,
            reason="Dry-run planning never executes solvers or verifies physical validity.",
            evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
        )
    )

    metrics = {
        "dryRun": True,
        "shell": False,
        "argv": argv,
        "cwd": cwd_label,
        "solver": solver_label,
        "solverAvailability": availability,
        "ncpus": ncpus,
        "memory": memory,
        "timeoutSeconds": timeout_seconds,
        "expectedLogs": expected_logs,
        "expectedOutputs": safe_expected_outputs,
    }

    return build_result(
        command="run-plan",
        workflow_stage="run_plan",
        overall_status=Outcome.NOT_RUN.value,
        solver_status=Outcome.NOT_RUN.value,
        exit_code=0,
        checked_files=[],
        checks=checks,
        warnings=[],
        result_inventory=[],
        metrics=metrics,
    )


def execute_guarded_run(
    run_dir: Path | str,
    *,
    input_file: str,
    solver: str,
    ncpus: int,
    output_root: Path | str,
    authorized: bool = False,
    timeout_seconds: int = 300,
    memory: str | None = None,
    expected_outputs: Sequence[str] = (),
    max_ncpus: int = 1024,
    runner: Callable[..., subprocess.CompletedProcess[str]] = subprocess.run,
) -> dict[str, Any]:
    """Guarded optional solver execution adapter (NEVER called by CLI run-plan).

    Enforces explicit authorization, input boundary checks, shell=False argv,
    timeout, isolated output_root, and mandatory post-run check_job verification.
    """
    root = Path(run_dir)
    out_root = Path(output_root)

    input_rel, safe_expected_outputs, checks, has_fail = _validate_run_inputs(
        root,
        input_file=input_file,
        solver=solver,
        ncpus=ncpus,
        memory=memory,
        timeout_seconds=timeout_seconds,
        max_ncpus=max_ncpus,
        expected_outputs=expected_outputs,
    )
    if is_link_or_reparse_point(out_root):
        has_fail = True
        checks.append(
            make_check(
                "security_boundary.output_root",
                Outcome.FAIL.value,
                expected="isolated output_root directory without symlinks, junctions, or reparse points",
                actual="REJECTED",
                reason="output_root is a symlink, junction, or reparse point.",
                evidence=[make_evidence("security_boundary", actual_value="REJECTED")],
            )
        )
    if has_fail or input_rel is None:
        checks.append(
            make_check(
                "physical_validation",
                Outcome.NOT_RUN.value,
                expected="separate engineering/physics validation",
                actual=Outcome.NOT_RUN.value,
                reason="Guarded run refused due to invalid or unsafe input arguments.",
                evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
            )
        )
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.FAIL.value,
            solver_status=Outcome.NOT_RUN.value,
            exit_code=1,
            checked_files=[],
            checks=checks,
            warnings=[],
            result_inventory=[],
            metrics={"dryRun": False, "shell": False, "authorized": bool(authorized)},
        )

    if not authorized:
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.NOT_RUN.value,
            solver_status=Outcome.NOT_RUN.value,
            exit_code=0,
            checked_files=[],
            checks=[
                make_check(
                    "execution_authorization",
                    Outcome.NOT_RUN.value,
                    expected="authorized=True",
                    actual="NOT_AUTHORIZED",
                    reason="Guarded execution refused because authorized=True was not supplied.",
                    evidence=[make_evidence("execution_refused", actual_value="NOT_AUTHORIZED")],
                ),
                make_check(
                    "physical_validation",
                    Outcome.NOT_RUN.value,
                    expected="separate engineering/physics validation",
                    actual=Outcome.NOT_RUN.value,
                    reason="Solver was not executed.",
                    evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
                ),
            ],
            warnings=[],
            result_inventory=[],
            metrics={"dryRun": False, "shell": False, "authorized": False},
        )

    if not _is_solver_available(solver):
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.NOT_RUN.value,
            solver_status=Outcome.NOT_RUN.value,
            exit_code=0,
            checked_files=[],
            checks=[
                make_check(
                    "solver_availability",
                    Outcome.NOT_RUN.value,
                    expected="existing solver executable",
                    actual="UNAVAILABLE",
                    reason="Solver executable does not exist; guarded run was not invoked.",
                    evidence=[make_evidence("solver_availability", actual_value="UNAVAILABLE")],
                ),
                make_check(
                    "physical_validation",
                    Outcome.NOT_RUN.value,
                    expected="separate engineering/physics validation",
                    actual=Outcome.NOT_RUN.value,
                    reason="Solver was not executed.",
                    evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
                ),
            ],
            warnings=[],
            result_inventory=[],
            metrics={"dryRun": False, "shell": False, "authorized": True, "solverAvailability": "UNAVAILABLE"},
        )

    out_root.mkdir(parents=True, exist_ok=True)
    argv = _build_argv(solver, input_rel, ncpus, memory)
    safe_argv = _build_argv(_sanitize_solver_label(solver), input_rel, ncpus, memory)

    try:
        completed = runner(
            argv,
            cwd=str(out_root),
            shell=False,
            timeout=timeout_seconds,
            capture_output=True,
            text=True,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.FAIL.value,
            solver_status="TIMED_OUT",
            exit_code=1,
            checked_files=[],
            checks=[
                make_check(
                    "solver_execution",
                    Outcome.FAIL.value,
                    expected=f"completion within {timeout_seconds}s",
                    actual="TIMED_OUT",
                    reason=f"Solver subprocess exceeded timeout ({timeout_seconds}s).",
                    evidence=[make_evidence("solver_timeout", actual_value=timeout_seconds)],
                ),
                make_check(
                    "physical_validation",
                    Outcome.NOT_RUN.value,
                    expected="separate engineering/physics validation",
                    actual=Outcome.NOT_RUN.value,
                    reason="Solver timed out before completion.",
                    evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
                ),
            ],
            warnings=[],
            result_inventory=[],
            metrics={"dryRun": False, "shell": False, "argv": safe_argv, "timeoutSeconds": timeout_seconds},
        )

    if completed.returncode != 0:
        return build_result(
            command="run-plan",
            workflow_stage="run_plan",
            overall_status=Outcome.FAIL.value,
            solver_status="ERROR_TERMINATION",
            exit_code=1,
            checked_files=[],
            checks=[
                make_check(
                    "solver_execution",
                    Outcome.FAIL.value,
                    expected="subprocess returncode == 0",
                    actual=completed.returncode,
                    reason=f"Solver subprocess exited with nonzero returncode {completed.returncode}.",
                    evidence=[make_evidence("solver_returncode", actual_value=completed.returncode)],
                ),
                make_check(
                    "physical_validation",
                    Outcome.NOT_RUN.value,
                    expected="separate engineering/physics validation",
                    actual=Outcome.NOT_RUN.value,
                    reason="Solver exited with error.",
                    evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
                ),
            ],
            warnings=[],
            result_inventory=[],
            metrics={
                "dryRun": False,
                "shell": False,
                "argv": safe_argv,
                "returncode": completed.returncode,
                "timeoutSeconds": timeout_seconds,
            },
        )

    # Mandatory post-run job log & expected output re-check. Exit 0 alone is NEVER trusted!
    post_check = check_job(
        out_root,
        expected_outputs=safe_expected_outputs,
        expected_mpp_ranks=ncpus if ncpus > 1 else None,
    )
    post_metrics = {
        "dryRun": False,
        "shell": False,
        "argv": safe_argv,
        "returncode": 0,
        "timeoutSeconds": timeout_seconds,
        "postRunJobCheckStatus": post_check["overallStatus"],
    }
    return build_result(
        command="run-plan",
        workflow_stage="run_plan",
        overall_status=post_check["overallStatus"],
        solver_status=post_check["solverStatus"],
        exit_code=int(post_check["exitCode"]),
        checked_files=post_check["scope"]["checkedFiles"],
        checks=post_check["checks"],
        warnings=post_check["warnings"],
        result_inventory=post_check["resultInventory"],
        metrics=post_metrics,
    )


def load_sweep_spec(spec_path: Path, *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> tuple[dict[str, Any], str]:
    """Load sweep-plan JSON spec within byte bounds and return (parsed_spec, raw_sha256)."""
    try:
        raw_bytes, spec_hash, _ = read_file_bounded(
            spec_path,
            max_file_bytes=max_file_bytes,
            remaining_total_bytes=max_file_bytes,
        )
    except FileSizeLimitError as exc:
        raise SweepSpecValidationError(str(exc)) from exc
    except OSError as exc:
        raise SweepSpecValidationError(f"Could not read sweep spec file: {type(exc).__name__}") from exc

    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SweepSpecValidationError(f"Invalid UTF-8 or JSON in sweep spec: {type(exc).__name__}") from exc

    if not isinstance(data, dict):
        raise SweepSpecValidationError("Sweep spec root must be a JSON object.")
    return data, spec_hash


def _is_finite_number(val: Any) -> bool:
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def build_sweep_plan(spec: dict[str, Any], *, spec_sha256: str | None = None) -> dict[str, Any]:
    """Build a reproducible deterministic parameter sweep matrix without executing any solver."""
    seed = spec.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise SweepSpecValidationError("Sweep spec requires an explicit integer 'seed'.")

    units = spec.get("units")
    if not isinstance(units, dict) or not units or not all(
        isinstance(k, str) and isinstance(v, str) and v.strip() for k, v in units.items()
    ):
        raise SweepSpecValidationError("Sweep spec requires a non-empty 'units' mapping.")

    max_runs = spec.get("maxRuns")
    if not isinstance(max_runs, int) or isinstance(max_runs, bool) or max_runs < 1:
        raise SweepSpecValidationError("Sweep spec requires a positive integer 'maxRuns'.")

    params = spec.get("parameters")
    if not isinstance(params, list) or not params:
        raise SweepSpecValidationError("Sweep spec requires a non-empty 'parameters' list.")

    param_names: list[str] = []
    param_axes: list[list[float]] = []
    param_summaries: list[dict[str, Any]] = []
    total_combos = 1

    for idx, p in enumerate(params):
        if not isinstance(p, dict):
            raise SweepSpecValidationError(f"parameters[{idx}] must be an object.")
        name = p.get("name")
        unit = p.get("unit")
        if not isinstance(name, str) or not name.strip():
            raise SweepSpecValidationError(f"parameters[{idx}] requires a non-empty string 'name'.")
        if not isinstance(unit, str) or not unit.strip():
            raise SweepSpecValidationError(f"parameters[{idx}] requires a non-empty string 'unit'.")

        lo = p.get("min")
        hi = p.get("max")
        if not _is_finite_number(lo) or not _is_finite_number(hi):
            raise SweepSpecValidationError(f"parameters[{idx}] ('{name}') requires finite numeric 'min' and 'max'.")
        lo_f, hi_f = float(lo), float(hi)
        if lo_f > hi_f:
            raise SweepSpecValidationError(f"parameters[{idx}] ('{name}') has inverted bounds: min > max.")

        has_values = "values" in p
        has_steps = "steps" in p
        if has_values == has_steps:
            raise SweepSpecValidationError(
                f"parameters[{idx}] ('{name}') must specify exactly one of 'values' or 'steps'."
            )

        if has_values:
            raw_vals = p["values"]
            if not isinstance(raw_vals, list) or not raw_vals:
                raise SweepSpecValidationError(f"parameters[{idx}] ('{name}') 'values' must be a non-empty list.")
            axis: list[float] = []
            for v in raw_vals:
                if not _is_finite_number(v):
                    raise SweepSpecValidationError(f"parameters[{idx}] ('{name}') contains non-finite value.")
                vf = float(v)
                if vf < lo_f or vf > hi_f:
                    raise SweepSpecValidationError(
                        f"parameters[{idx}] ('{name}') value {vf} lies outside [{lo_f}, {hi_f}]."
                    )
                axis.append(vf)
        else:
            steps = p["steps"]
            if not isinstance(steps, int) or isinstance(steps, bool) or steps < 1:
                raise SweepSpecValidationError(f"parameters[{idx}] ('{name}') 'steps' must be an integer >= 1.")
            if steps == 1:
                axis = [lo_f]
            else:
                delta = (hi_f - lo_f) / (steps - 1)
                axis = [round(lo_f + i * delta, 12) for i in range(steps)]
                axis[-1] = hi_f

        total_combos *= len(axis)
        if total_combos > max_runs:
            raise SweepSpecValidationError(
                f"Parameter sweep combinations ({total_combos}) exceed maxRuns cap ({max_runs})."
            )

        param_names.append(name)
        param_axes.append(axis)
        param_summaries.append({"name": name, "unit": unit, "min": lo_f, "max": hi_f, "count": len(axis)})

    matrix: list[dict[str, Any]] = []
    for run_idx, combo in enumerate(itertools.product(*param_axes), start=1):
        matrix.append(
            {
                "runId": f"run_{run_idx:04d}",
                "parameters": dict(zip(param_names, combo)),
            }
        )

    metrics: dict[str, Any] = {
        "seed": seed,
        "specSha256": spec_sha256,
        "units": dict(units),
        "maxRuns": max_runs,
        "runCount": len(matrix),
        "parameters": param_summaries,
        "matrix": matrix,
    }

    return build_result(
        command="sweep-plan",
        workflow_stage="sweep_plan",
        overall_status=Outcome.NOT_RUN.value,
        solver_status=Outcome.NOT_RUN.value,
        exit_code=0,
        checked_files=[],
        checks=[
            make_check(
                "sweep_plan_generation",
                Outcome.NOT_RUN.value,
                expected=f"bounded deterministic matrix (<= {max_runs} runs)",
                actual=len(matrix),
                reason="Reproducible sweep matrix generated offline without executing any solver.",
                evidence=[make_evidence("sweep_plan_count", actual_value=len(matrix))],
            ),
            make_check(
                "physical_validation",
                Outcome.NOT_RUN.value,
                expected="separate engineering/physics validation outside sweep-plan scope",
                actual=Outcome.NOT_RUN.value,
                reason="Sweep planning never executes solvers or validates physics.",
                evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
            ),
        ],
        warnings=[],
        result_inventory=[],
        metrics=metrics,
    )
