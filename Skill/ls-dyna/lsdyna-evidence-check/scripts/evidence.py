"""Shared evidence contract utilities for lsdyna-evidence-check."""

from __future__ import annotations

import enum
import hashlib
import json
import os
import re
import stat
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1.0.0"
TOOL_NAME = "lsdyna-evidence-check"
GRAMMAR_VERSION = "lsdyna-ascii-restricted-v1"
DEFAULT_MAX_FILE_BYTES = 16 * 1024 * 1024
DEFAULT_MAX_TOTAL_BYTES = 128 * 1024 * 1024

NOT_VERIFIED_DEFAULTS: tuple[str, ...] = (
    "physical_accuracy",
    "mesh_convergence",
    "material_calibration",
    "live_solver_execution",
    "native_release_parity",
)

FILE_ATTRIBUTE_REPARSE_POINT = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x0400)

_SAFE_REL_PATH_RE = re.compile(r"^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))[^/\\:]+(?:/[^/\\:]+)*$")

_ABS_PATH_REDACT_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\[^\s\"'<>|]+"),
    re.compile(r"[A-Za-z]:\\[^\s\"'<>|]*"),
    re.compile(r"[A-Za-z]:/[^\s\"'<>|]*"),
    re.compile(r"(?<!\w)/(?:Users|home|tmp|var|etc|opt|root)/[^\s\"'<>|]*"),
)


class Outcome(str, enum.Enum):
    PASS = "PASS"
    FAIL = "FAIL"
    UNKNOWN = "UNKNOWN"
    NOT_RUN = "NOT_RUN"


class SecurityBoundaryError(ValueError):
    """Raised when a requested path violates run-dir scoping or traverses a link."""


class FileSizeLimitError(ValueError):
    """Raised when a file exceeds per-file or cumulative read budgets."""

    def __init__(self, reason: str, *, scope: str, size_bytes: int | None = None) -> None:
        super().__init__(reason)
        self.scope = scope
        self.size_bytes = size_bytes


def exit_code_for_status(status: str) -> int:
    if status == Outcome.PASS.value:
        return 0
    if status == Outcome.FAIL.value:
        return 1
    return 3


def sanitize_text(text: str) -> str:
    """Redact host absolute paths (Windows drive, UNC, and POSIX roots) from text."""
    sanitized = text
    for pattern in _ABS_PATH_REDACT_PATTERNS:
        sanitized = pattern.sub("<abs-path>", sanitized)
    return sanitized


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def is_link_or_reparse_point(path: Path) -> bool:
    """Return True if path is a symlink, junction, or Windows reparse point."""
    try:
        if os.path.islink(path):
            return True
    except OSError:
        return True

    isjunction = getattr(os.path, "isjunction", None)
    if isjunction is not None:
        try:
            if isjunction(path):
                return True
        except OSError:
            return True

    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return True

    if stat.S_ISLNK(st.st_mode):
        return True
    file_attrs = getattr(st, "st_file_attributes", 0)
    if file_attrs & FILE_ATTRIBUTE_REPARSE_POINT:
        return True
    return False


def is_safe_relative_posix(rel_path: str) -> bool:
    return bool(_SAFE_REL_PATH_RE.match(rel_path))


def resolve_scoped_relative_path(root_dir: Path, raw_rel: str) -> tuple[Path, str]:
    """Validate and resolve a relative path strictly inside root_dir.

    Rejects empty strings, NUL bytes, drive letters, leading slashes, traversal
    segments ('.' or '..'), and any symlink/junction/reparse point along the path.
    """
    if not isinstance(raw_rel, str) or not raw_rel:
        raise SecurityBoundaryError("Empty path is not allowed.")
    if "\x00" in raw_rel:
        raise SecurityBoundaryError("NUL byte in path is not allowed.")
    if raw_rel.startswith(("/", "\\")) or ":" in raw_rel:
        raise SecurityBoundaryError("Absolute or drive-qualified path is not allowed.")

    normalized = raw_rel.replace("\\", "/")
    parts = [p for p in normalized.split("/")]
    if any(p in ("", ".", "..") for p in parts):
        raise SecurityBoundaryError("Path traversal or empty segment is not allowed.")

    rel_posix = "/".join(parts)
    if not is_safe_relative_posix(rel_posix):
        raise SecurityBoundaryError("Path does not conform to safe relative POSIX form.")

    root_resolved = root_dir.resolve(strict=True)
    current = root_dir
    for part in parts:
        current = current / part
        if is_link_or_reparse_point(current):
            raise SecurityBoundaryError("Symlink, junction, or reparse point is not allowed.")

    candidate_resolved = current.resolve(strict=False)
    try:
        candidate_resolved.relative_to(root_resolved)
    except ValueError as exc:
        raise SecurityBoundaryError("Resolved path escapes run-dir boundary.") from exc

    return current, rel_posix


def read_file_bounded(
    path: Path,
    *,
    max_file_bytes: int,
    remaining_total_bytes: int,
) -> tuple[bytes, str, int]:
    """Read raw file bytes strictly within per-file and total byte budgets.

    Returns (raw_bytes, sha256_hex, size_bytes).
    Raises FileSizeLimitError without silently truncating.
    """
    st = os.lstat(path)
    if not stat.S_ISREG(st.st_mode):
        raise OSError("Target path is not a regular file.")

    reported_size = int(st.st_size)
    if reported_size > max_file_bytes:
        raise FileSizeLimitError(
            f"File size ({reported_size} bytes) exceeds per-file limit ({max_file_bytes} bytes).",
            scope="file",
            size_bytes=reported_size,
        )
    if reported_size > remaining_total_bytes:
        raise FileSizeLimitError(
            f"Reading file ({reported_size} bytes) exceeds remaining total budget ({remaining_total_bytes} bytes).",
            scope="total",
            size_bytes=reported_size,
        )

    read_cap = min(max_file_bytes, remaining_total_bytes)
    with path.open("rb") as fh:
        data = fh.read(read_cap + 1)

    if len(data) > max_file_bytes:
        raise FileSizeLimitError(
            f"File exceeded per-file limit ({max_file_bytes} bytes) while reading.",
            scope="file",
            size_bytes=len(data),
        )
    if len(data) > remaining_total_bytes:
        raise FileSizeLimitError(
            f"File exceeded remaining total budget ({remaining_total_bytes} bytes) while reading.",
            scope="total",
            size_bytes=len(data),
        )

    return data, sha256_bytes(data), len(data)


def make_evidence(
    evidence_type: str,
    *,
    relative_path: str | None = None,
    sha256: str | None = None,
    line: int | None = None,
    excerpt: str | None = None,
    actual_value: str | int | float | bool | None = None,
) -> dict[str, Any]:
    safe_path = relative_path if (relative_path is not None and is_safe_relative_posix(relative_path)) else None
    safe_excerpt = sanitize_text(excerpt) if excerpt is not None else None
    safe_actual = sanitize_text(actual_value) if isinstance(actual_value, str) else actual_value
    return {
        "evidenceType": evidence_type,
        "relativePath": safe_path,
        "sha256": sha256,
        "line": line,
        "excerpt": safe_excerpt,
        "actualValue": safe_actual,
    }


def make_check(
    check_id: str,
    status: str,
    *,
    expected: str | int | float | bool | None,
    actual: str | int | float | bool | None,
    reason: str,
    evidence: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "id": check_id,
        "status": status,
        "expected": sanitize_text(expected) if isinstance(expected, str) else expected,
        "actual": sanitize_text(actual) if isinstance(actual, str) else actual,
        "reason": sanitize_text(reason),
        "evidence": evidence,
    }


def make_warning(
    *,
    relative_path: str,
    sha256: str,
    line: int,
    excerpt: str,
    code: str,
    message: str,
) -> dict[str, Any]:
    return {
        "relativePath": relative_path,
        "sha256": sha256,
        "line": line,
        "excerpt": sanitize_text(excerpt),
        "code": code,
        "message": sanitize_text(message),
    }


def make_inventory_entry(
    *,
    relative_path: str,
    role: str,
    exists: bool | None,
    non_empty: bool | None,
    size_bytes: int | None,
    sha256: str | None,
    note: str,
) -> dict[str, Any]:
    return {
        "relativePath": relative_path,
        "role": role,
        "exists": exists,
        "nonEmpty": non_empty,
        "sizeBytes": size_bytes,
        "sha256": sha256,
        "note": sanitize_text(note),
    }


def build_result(
    *,
    command: str,
    workflow_stage: str,
    overall_status: str,
    solver_status: str,
    exit_code: int,
    checked_files: list[str],
    checks: list[dict[str, Any]],
    warnings: list[dict[str, Any]],
    result_inventory: list[dict[str, Any]],
    metrics: dict[str, Any] | None = None,
) -> dict[str, Any]:
    unique_checked = sorted({p for p in checked_files if is_safe_relative_posix(p)})
    payload: dict[str, Any] = {
        "schemaVersion": SCHEMA_VERSION,
        "tool": TOOL_NAME,
        "command": command,
        "workflowStage": workflow_stage,
        "overallStatus": overall_status,
        "solverStatus": solver_status,
        "physicalValidation": Outcome.NOT_RUN.value,
        "exitCode": exit_code,
        "scope": {
            "grammarVersion": GRAMMAR_VERSION,
            "checkedFiles": unique_checked,
            "notVerified": list(NOT_VERIFIED_DEFAULTS),
        },
        "checks": checks,
        "warnings": warnings,
        "resultInventory": result_inventory,
    }
    if metrics is not None:
        payload["metrics"] = metrics
    return payload


def dumps_canonical(payload: dict[str, Any]) -> str:
    return json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
