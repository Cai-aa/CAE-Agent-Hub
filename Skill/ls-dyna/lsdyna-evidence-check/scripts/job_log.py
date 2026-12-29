"""Offline LS-DYNA job log evidence checker (restricted ASCII grammar v1)."""

from __future__ import annotations

import os
import re
import stat
from pathlib import Path
from typing import Any, Sequence

from evidence import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_TOTAL_BYTES,
    FileSizeLimitError,
    Outcome,
    SecurityBoundaryError,
    build_result,
    exit_code_for_status,
    is_link_or_reparse_point,
    make_check,
    make_evidence,
    make_inventory_entry,
    make_warning,
    read_file_bounded,
    resolve_scoped_relative_path,
)

# Exact grammar from references/sources-and-grammar.md (lsdyna-ascii-restricted-v1).
_NORMAL_BANNER_RE = re.compile(r"^\s*N o r m a l\s+t e r m i n a t i o n\s*$", re.ASCII)
_ERROR_BANNER_RE = re.compile(r"^\s*E r r o r\s+t e r m i n a t i o n\s*$", re.ASCII)
_ERROR_DIAG_RE = re.compile(r"^\s*\*{3}\s+(?i:Error)\s+(\d+)\s+\(([^)]+)\)(.*)$", re.ASCII)
_WARNING_DIAG_RE = re.compile(r"^\s*\*{3}\s+(?i:Warning)\s+(\d+)\s+\(([^)]+)\)(.*)$", re.ASCII)

_DISCOVER_EXACT_NAMES = frozenset({"d3hsp", "messag"})
_MPP_SHARD_RE = re.compile(r"^mes([0-9]+)$", re.ASCII | re.IGNORECASE)


def _is_auto_discoverable(name: str) -> bool:
    lower = name.lower()
    if lower in _DISCOVER_EXACT_NAMES:
        return True
    return _MPP_SHARD_RE.match(name) is not None


def _discover_direct_logs(run_dir: Path) -> list[str]:
    """Return sorted relative POSIX names of direct child logs matching allowlist."""
    discovered: list[str] = []
    with os.scandir(run_dir) as it:
        for entry in it:
            if not _is_auto_discoverable(entry.name):
                continue
            # Include symlinks/junctions matching the allowlist so they are
            # explicitly rejected by the security boundary check instead of skipped.
            if entry.is_file(follow_symlinks=False) or is_link_or_reparse_point(Path(entry.path)):
                discovered.append(entry.name)
    discovered.sort()
    return discovered


def _expected_mpp_names(rank_count: int) -> list[str]:
    width = max(4, len(str(rank_count - 1)))
    return [f"mes{idx:0{width}d}" for idx in range(rank_count)]


def _analyze_mpp_ranks(
    discovered_names: list[str],
    *,
    expected_mpp_ranks: int | None,
) -> tuple[dict[str, Any] | None, bool]:
    """Check MPP rank completeness. Returns (check_dict_or_none, has_incomplete)."""
    lower_to_actual: dict[str, int] = {}
    for name in discovered_names:
        match = _MPP_SHARD_RE.match(name)
        if match is not None:
            lower_to_actual[name.lower()] = int(match.group(1))

    if expected_mpp_ranks is not None:
        expected_names = _expected_mpp_names(expected_mpp_ranks)
        missing = [name for name in expected_names if name.lower() not in lower_to_actual]
        if missing:
            evidence = [
                make_evidence(
                    "mpp_rank_missing",
                    relative_path=name,
                    actual_value="MISSING",
                )
                for name in missing
            ]
            return (
                make_check(
                    "mpp_rank_completeness",
                    Outcome.FAIL.value,
                    expected=f"ranks 0..{expected_mpp_ranks - 1} ({expected_mpp_ranks} files)",
                    actual=f"missing {len(missing)} shard(s): {', '.join(missing)}",
                    reason="Expected MPP message shard(s) are missing from run-dir.",
                    evidence=evidence,
                ),
                True,
            )
        return (
            make_check(
                "mpp_rank_completeness",
                Outcome.PASS.value,
                expected=f"ranks 0..{expected_mpp_ranks - 1} ({expected_mpp_ranks} files)",
                actual=f"all {expected_mpp_ranks} expected shards present",
                reason="All expected MPP message shards are present.",
                evidence=[
                    make_evidence(
                        "mpp_rank_count",
                        actual_value=expected_mpp_ranks,
                    )
                ],
            ),
            False,
        )

    observed_ranks = sorted(set(lower_to_actual.values()))
    if observed_ranks:
        max_rank = observed_ranks[-1]
        missing_ranks = [r for r in range(max_rank + 1) if r not in observed_ranks]
        if missing_ranks:
            evidence = [
                make_evidence(
                    "mpp_rank_gap",
                    actual_value=r,
                )
                for r in missing_ranks
            ]
            return (
                make_check(
                    "mpp_rank_completeness",
                    Outcome.FAIL.value,
                    expected=f"contiguous ranks 0..{max_rank}",
                    actual=f"missing rank(s): {', '.join(str(r) for r in missing_ranks)}",
                    reason="Detected missing rank(s) (including rank 0 or sequence gap) in MPP message shards.",
                    evidence=evidence,
                ),
                True,
            )
        return (
            make_check(
                "mpp_rank_completeness",
                Outcome.PASS.value,
                expected=f"contiguous ranks 0..{max_rank}",
                actual=f"contiguous {len(observed_ranks)} shard(s)",
                reason="Observed MPP shards starting from rank 0 are contiguous (intended total count unverified without --expected-mpp-ranks).",
                evidence=[make_evidence("mpp_rank_count", actual_value=len(observed_ranks))],
            ),
            False,
        )

    return None, False


def _parse_log_lines(
    rel_path: str,
    sha256: str,
    text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]], list[dict[str, Any]]]:
    """Parse decoded log text using lsdyna-ascii-restricted-v1.

    Returns (normal_hits, error_banner_hits, error_diag_hits, warnings).
    """
    normal_hits: list[dict[str, Any]] = []
    error_banner_hits: list[dict[str, Any]] = []
    error_diag_hits: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        excerpt = raw_line.strip()
        if _NORMAL_BANNER_RE.match(raw_line):
            normal_hits.append(
                make_evidence(
                    "normal_termination",
                    relative_path=rel_path,
                    sha256=sha256,
                    line=line_no,
                    excerpt=excerpt,
                    actual_value="NORMAL_TERMINATION",
                )
            )
            continue
        if _ERROR_BANNER_RE.match(raw_line):
            error_banner_hits.append(
                make_evidence(
                    "error_termination",
                    relative_path=rel_path,
                    sha256=sha256,
                    line=line_no,
                    excerpt=excerpt,
                    actual_value="ERROR_TERMINATION",
                )
            )
            continue
        err_match = _ERROR_DIAG_RE.match(raw_line)
        if err_match:
            code, module, rest = err_match.group(1), err_match.group(2), err_match.group(3).strip()
            error_diag_hits.append(
                make_evidence(
                    "error_diagnostic",
                    relative_path=rel_path,
                    sha256=sha256,
                    line=line_no,
                    excerpt=excerpt,
                    actual_value=f"{code} ({module})" + (f" {rest}" if rest else ""),
                )
            )
            continue
        warn_match = _WARNING_DIAG_RE.match(raw_line)
        if warn_match:
            code, module, rest = warn_match.group(1), warn_match.group(2), warn_match.group(3).strip()
            message = f"({module}) {rest}".strip()
            warnings.append(
                make_warning(
                    relative_path=rel_path,
                    sha256=sha256,
                    line=line_no,
                    excerpt=excerpt,
                    code=code,
                    message=message,
                )
            )

    return normal_hits, error_banner_hits, error_diag_hits, warnings


def check_job(
    run_dir: Path | str,
    *,
    required_logs: Sequence[str] = (),
    expected_outputs: Sequence[str] = (),
    expected_mpp_ranks: int | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
) -> dict[str, Any]:
    """Run offline read-only evidence check on an LS-DYNA run directory."""
    root = Path(run_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError("run-dir does not exist or is not a directory.")

    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    inventory: list[dict[str, Any]] = []
    checked_files: list[str] = []

    has_conflict = False
    has_error = False
    has_incomplete = False

    discovered = _discover_direct_logs(root)

    # Deduplicate required logs while preserving deterministic sorted evaluation.
    def _dedup_key(rel_posix: str) -> str:
        return rel_posix.lower() if os.name == "nt" else rel_posix

    log_targets: list[tuple[str, bool]] = []  # (raw_path, is_required)
    seen_required: set[str] = set()
    for raw_req in required_logs:
        key = _dedup_key(raw_req.replace("\\", "/"))
        if key not in seen_required:
            seen_required.add(key)
            log_targets.append((raw_req, True))

    seen_posix: set[str] = set()
    for raw_req, _ in log_targets:
        try:
            _, rel_posix = resolve_scoped_relative_path(root, raw_req)
            seen_posix.add(_dedup_key(rel_posix))
        except SecurityBoundaryError:
            pass

    for name in discovered:
        key = _dedup_key(name)
        if key not in seen_posix:
            log_targets.append((name, False))
            seen_posix.add(key)

    # Sort deterministically by normalized string.
    log_targets.sort(key=lambda item: item[0].replace("\\", "/"))

    remaining_total = max_total_bytes

    for raw_path, is_required in log_targets:
        check_id_suffix = re.sub(r"[^A-Za-z0-9_.-]+", "_", raw_path.replace("\\", "/")).strip("_") or "invalid"
        try:
            target, rel_posix = resolve_scoped_relative_path(root, raw_path)
        except SecurityBoundaryError as exc:
            has_error = True
            checks.append(
                make_check(
                    f"security_boundary.{check_id_suffix}",
                    Outcome.FAIL.value,
                    expected="relative path strictly inside run-dir without symlinks or junctions",
                    actual="REJECTED",
                    reason=str(exc),
                    evidence=[make_evidence("security_boundary", relative_path=None, sha256=None, actual_value="REJECTED")],
                )
            )
            continue

        if not target.exists():
            if is_required:
                has_incomplete = True
                inventory.append(
                    make_inventory_entry(
                        relative_path=rel_posix,
                        role="log",
                        exists=False,
                        non_empty=None,
                        size_bytes=None,
                        sha256=None,
                        note="Required log file is missing.",
                    )
                )
                checks.append(
                    make_check(
                        f"required_log.{rel_posix}",
                        Outcome.FAIL.value,
                        expected="present",
                        actual="missing",
                        reason="Required log file is missing from run-dir.",
                        evidence=[make_evidence("missing_required_log", relative_path=rel_posix, actual_value="MISSING")],
                    )
                )
            continue

        checked_files.append(rel_posix)

        try:
            raw_bytes, file_sha, file_size = read_file_bounded(
                target,
                max_file_bytes=max_file_bytes,
                remaining_total_bytes=remaining_total,
            )
            remaining_total -= file_size
        except FileSizeLimitError as exc:
            inventory.append(
                make_inventory_entry(
                    relative_path=rel_posix,
                    role="log",
                    exists=True,
                    non_empty=(exc.size_bytes > 0) if exc.size_bytes is not None else None,
                    size_bytes=exc.size_bytes,
                    sha256=None,
                    note="Log file exceeded read budget and was not truncated.",
                )
            )
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected=f"within {exc.scope} read budget",
                    actual="size_limit_exceeded",
                    reason=str(exc),
                    evidence=[
                        make_evidence(
                            "size_limit_exceeded",
                            relative_path=rel_posix,
                            sha256=None,
                            actual_value=exc.size_bytes,
                        )
                    ],
                )
            )
            continue
        except OSError as exc:
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="readable regular file",
                    actual="read_error",
                    reason=f"Could not read log file: {type(exc).__name__}",
                    evidence=[make_evidence("parse_error", relative_path=rel_posix, sha256=None, actual_value="READ_ERROR")],
                )
            )
            continue

        inventory.append(
            make_inventory_entry(
                relative_path=rel_posix,
                role="log",
                exists=True,
                non_empty=file_size > 0,
                size_bytes=file_size,
                sha256=file_sha,
                note="Log file inspected under restricted ASCII grammar.",
            )
        )

        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="valid UTF-8 text",
                    actual="invalid_utf8",
                    reason=f"Log file is not valid UTF-8 (byte offset {exc.start}).",
                    evidence=[
                        make_evidence(
                            "parse_error",
                            relative_path=rel_posix,
                            sha256=file_sha,
                            actual_value="INVALID_UTF8",
                        )
                    ],
                )
            )
            continue

        normal_hits, error_banner_hits, error_diag_hits, file_warnings = _parse_log_lines(
            rel_posix, file_sha, text
        )
        warnings.extend(file_warnings)

        has_normal = len(normal_hits) > 0
        has_err_marker = bool(error_banner_hits or error_diag_hits)

        if len(normal_hits) > 1 or (has_normal and has_err_marker):
            has_conflict = True
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.FAIL.value,
                    expected="exactly one normal termination banner with no fatal error markers",
                    actual="CONFLICTING",
                    reason="Conflicting termination or fatal error markers found in the same log file.",
                    evidence=normal_hits + error_banner_hits + error_diag_hits,
                )
            )
        elif has_err_marker:
            has_error = True
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.FAIL.value,
                    expected="exactly one normal termination banner with no fatal error markers",
                    actual="ERROR_TERMINATION",
                    reason="Error termination banner or fatal error diagnostic found in log file.",
                    evidence=error_banner_hits + error_diag_hits,
                )
            )
        elif len(normal_hits) == 1:
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.PASS.value,
                    expected="exactly one normal termination banner",
                    actual="NORMAL_TERMINATION",
                    reason="Found exactly one documented normal termination banner and no fatal error markers.",
                    evidence=normal_hits,
                )
            )
        else:
            has_incomplete = True
            checks.append(
                make_check(
                    f"log_termination.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="exactly one normal termination banner",
                    actual="INCOMPLETE",
                    reason="No recognized termination banner found in log file.",
                    evidence=[
                        make_evidence(
                            "missing_termination_banner",
                            relative_path=rel_posix,
                            sha256=file_sha,
                            actual_value="INCOMPLETE",
                        )
                    ],
                )
            )

    # Check MPP rank completeness.
    mpp_check, mpp_incomplete = _analyze_mpp_ranks(discovered, expected_mpp_ranks=expected_mpp_ranks)
    if mpp_check is not None:
        checks.append(mpp_check)
        if mpp_incomplete:
            has_incomplete = True

    # If no log targets were evaluated at all, explicitly report absent logs as UNKNOWN.
    if not log_targets and mpp_check is None:
        checks.append(
            make_check(
                "log_discovery",
                Outcome.UNKNOWN.value,
                expected="at least one LS-DYNA log file (d3hsp, messag, mes*, or --required-log)",
                actual="none_found",
                reason="No LS-DYNA log files were discovered in run-dir.",
                evidence=[make_evidence("absent_logs", actual_value=0)],
            )
        )

    # Check expected outputs (deduplicated, sorted).
    seen_outputs: set[str] = set()
    for raw_out in sorted(expected_outputs, key=lambda s: s.replace("\\", "/")):
        norm_key = raw_out.replace("\\", "/")
        if norm_key in seen_outputs:
            continue
        seen_outputs.add(norm_key)
        check_id_suffix = re.sub(r"[^A-Za-z0-9_.-]+", "_", norm_key).strip("_") or "invalid"
        try:
            out_path, rel_posix = resolve_scoped_relative_path(root, raw_out)
        except SecurityBoundaryError as exc:
            has_error = True
            checks.append(
                make_check(
                    f"security_boundary.output.{check_id_suffix}",
                    Outcome.FAIL.value,
                    expected="relative path strictly inside run-dir without symlinks or junctions",
                    actual="REJECTED",
                    reason=str(exc),
                    evidence=[make_evidence("security_boundary", relative_path=None, sha256=None, actual_value="REJECTED")],
                )
            )
            continue

        if not out_path.exists():
            inventory.append(
                make_inventory_entry(
                    relative_path=rel_posix,
                    role="expected_output",
                    exists=False,
                    non_empty=None,
                    size_bytes=None,
                    sha256=None,
                    note="Expected output is missing; existence and nonempty status do not prove validity.",
                )
            )
            checks.append(
                make_check(
                    f"expected_output.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="present and non-empty",
                    actual="missing",
                    reason="Expected output file is missing from run-dir.",
                    evidence=[make_evidence("missing_expected_output", relative_path=rel_posix, actual_value="MISSING")],
                )
            )
            continue

        try:
            st = os.lstat(out_path)
        except OSError as exc:
            checks.append(
                make_check(
                    f"expected_output.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="readable regular file",
                    actual="stat_error",
                    reason=f"Could not inspect expected output: {type(exc).__name__}",
                    evidence=[make_evidence("parse_error", relative_path=rel_posix, actual_value="STAT_ERROR")],
                )
            )
            continue

        if not stat.S_ISREG(st.st_mode):
            inventory.append(
                make_inventory_entry(
                    relative_path=rel_posix,
                    role="expected_output",
                    exists=True,
                    non_empty=None,
                    size_bytes=None,
                    sha256=None,
                    note="Expected output path is not a regular file (for example, a directory).",
                )
            )
            checks.append(
                make_check(
                    f"expected_output.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="present and non-empty regular file",
                    actual="not_regular_file",
                    reason="Expected output path exists but is not a regular file.",
                    evidence=[make_evidence("not_regular_file", relative_path=rel_posix, actual_value="NOT_REGULAR_FILE")],
                )
            )
            continue

        size_bytes = int(st.st_size)

        non_empty = size_bytes > 0
        inventory.append(
            make_inventory_entry(
                relative_path=rel_posix,
                role="expected_output",
                exists=True,
                non_empty=non_empty,
                size_bytes=size_bytes,
                sha256=None,
                note="Nonempty file presence does not prove binary integrity or physical validity.",
            )
        )
        if not non_empty:
            checks.append(
                make_check(
                    f"expected_output.{rel_posix}",
                    Outcome.UNKNOWN.value,
                    expected="present and non-empty",
                    actual="empty",
                    reason="Expected output file exists but is empty (0 bytes).",
                    evidence=[make_evidence("empty_expected_output", relative_path=rel_posix, actual_value=0)],
                )
            )
        else:
            checks.append(
                make_check(
                    f"expected_output.{rel_posix}",
                    Outcome.PASS.value,
                    expected="present and non-empty",
                    actual="non_empty",
                    reason="Expected output file exists and is non-empty (validity not checked).",
                    evidence=[make_evidence("expected_output_present", relative_path=rel_posix, actual_value=size_bytes)],
                )
            )

    # Always record explicitly that physical validation was not run.
    checks.append(
        make_check(
            "physical_validation",
            Outcome.NOT_RUN.value,
            expected="separate engineering/physics validation outside job-log scope",
            actual=Outcome.NOT_RUN.value,
            reason="Log termination checks do not verify physical accuracy, mesh convergence, or material calibration.",
            evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
        )
    )

    # Determine overallStatus, solverStatus, and exitCode with strict precedence.
    statuses = {chk["status"] for chk in checks}
    if Outcome.FAIL.value in statuses:
        overall_status = Outcome.FAIL.value
        if has_conflict:
            solver_status = "CONFLICTING"
        elif has_error:
            solver_status = "ERROR_TERMINATION"
        elif has_incomplete:
            solver_status = "INCOMPLETE"
        else:
            solver_status = "ERROR_TERMINATION"
    elif Outcome.UNKNOWN.value in statuses:
        overall_status = Outcome.UNKNOWN.value
        solver_status = "INCOMPLETE" if has_incomplete else "UNKNOWN"
    else:
        overall_status = Outcome.PASS.value
        solver_status = "NORMAL_TERMINATION"

    return build_result(
        command="job",
        workflow_stage="job_evidence_check",
        overall_status=overall_status,
        solver_status=solver_status,
        exit_code=exit_code_for_status(overall_status),
        checked_files=checked_files,
        checks=checks,
        warnings=warnings,
        result_inventory=inventory,
    )
