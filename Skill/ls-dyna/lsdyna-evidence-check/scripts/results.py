"""Read-only offline LS-DYNA ASCII result checker (GLSTAT, NODOUT, BNDOUT, reference CSV).

All thresholds and unit declarations must come from an explicit user spec.
This module NEVER invents universal energy/hourglass thresholds, NEVER silently
converts units, NEVER truncates mismatched time series, NEVER extrapolates
outside measured support, and NEVER claims ISO 18571 compliance.

Prior-work motivation (MIT License; generic new implementation, no code or data imported):
- Material_Model (Zhengxuan Yuan, 2023)
- arTIco (IDIADA/THI, 2023)
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
from pathlib import Path
from typing import Any

from evidence import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_TOTAL_BYTES,
    FileSizeLimitError,
    Outcome,
    SecurityBoundaryError,
    build_result,
    exit_code_for_status,
    make_check,
    make_evidence,
    make_inventory_entry,
    read_file_bounded,
    resolve_scoped_relative_path,
    sanitize_text,
)

ENERGY_RATIO_FORMULA = "total_energy / (initial_total_energy + external_work)"
DENOM_EPS = 1e-12
TIME_EQ_TOL = 1e-12
COMPARISON_PROVENANCE = (
    "Generic error metrics (RMSE, MAE, max_abs_error, peak_diff, peak_time_diff); "
    "no ISO 18571 rating claimed. Inspired conceptually by Material_Model (MIT, "
    "Zhengxuan Yuan 2023) and arTIco (MIT, IDIADA/THI 2023)."
)

# Matches: " internal energy................   1.25000E+02"
# Flexible dot count >= 2, or ':' / '=' separator. Captures full RHS so
# multi-token corruption fails closed instead of being silently skipped.
_GLSTAT_KV_RE = re.compile(
    r"^\s*([A-Za-z][A-Za-z0-9 /\-()]*?)\s*(?:\.{2,}|[:=])\s*(.+?)\s*$"
)

# Canonical GLSTAT field aliases (case-insensitive after whitespace collapse)
_GLSTAT_FIELD_MAP: dict[str, str] = {
    "time": "time",
    "kinetic energy": "kinetic_energy",
    "internal energy": "internal_energy",
    "spring and damper energy": "spring_damper_energy",
    "hourglass energy": "hourglass_energy",
    "system damping energy": "system_damping_energy",
    "sliding interface energy": "sliding_interface_energy",
    "stonewall energy": "stonewall_energy",
    "external work": "external_work",
    "total energy": "total_energy",
    "energy ratio": "energy_ratio_reported",
    "eroded internal energy": "eroded_internal_energy",
    "eroded kinetic energy": "eroded_kinetic_energy",
}

_TIME_BLOCK_RE = re.compile(
    r"\(\s*at\s+time\s+([^\s)]+)\s*\)|(?<![A-Za-z])time\s*=\s*(\S+)",
    re.IGNORECASE,
)

_UNIT_META_RE = re.compile(r"\bunit_(time|displacement|force|energy)\s*=\s*([^\s,#;]+)", re.IGNORECASE)


class SpecValidationError(ValueError):
    """Raised when the user-supplied JSON spec is missing required fields or malformed."""


def _normalize_label(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip().lower())


def _normalize_channel(raw: str) -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", raw.strip().lower()).strip("_")
    return cleaned


def _parse_finite_float(token: str) -> float:
    cleaned = token.strip()
    try:
        val = float(cleaned)
    except ValueError as exc:
        raise ValueError(f"Malformed numeric token {cleaned!r}.") from exc
    if not math.isfinite(val):
        raise ValueError(f"Non-finite numeric value {cleaned!r} encountered.")
    return val


def _check_monotonic_times(times: list[float], *, label: str) -> tuple[bool, str | None]:
    for idx in range(1, len(times)):
        if times[idx] < times[idx - 1]:
            return False, f"{label} timestamps are non-monotonic (decreased at index {idx}: {times[idx]} < {times[idx - 1]})."
        if math.isclose(times[idx], times[idx - 1], rel_tol=0.0, abs_tol=TIME_EQ_TOL):
            return False, f"{label} contains duplicate timestamp at index {idx}: {times[idx]}."
    return True, None


def _require_nonempty_str(mapping: dict[str, Any], key: str, *, context: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise SpecValidationError(f"{context}.{key} must be a non-empty string.")
    return val.strip()


def _optional_float(mapping: dict[str, Any], key: str, *, context: str) -> float | None:
    if key not in mapping or mapping[key] is None:
        return None
    val = mapping[key]
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        raise SpecValidationError(f"{context}.{key} must be a finite number.")
    fval = float(val)
    if not math.isfinite(fval):
        raise SpecValidationError(f"{context}.{key} must be finite.")
    return fval


def load_spec(spec_path: Path, *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> dict[str, Any]:
    """Load and validate user results spec JSON without leaking its absolute path."""
    if not spec_path.exists() or not spec_path.is_file():
        raise SpecValidationError("Provided --spec file does not exist or is not a regular file.")
    try:
        raw, _sha, _size = read_file_bounded(
            spec_path,
            max_file_bytes=max_file_bytes,
            remaining_total_bytes=max_file_bytes,
        )
    except (OSError, FileSizeLimitError) as exc:
        raise SpecValidationError(sanitize_text(f"Unable to read --spec file: {exc}")) from exc
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise SpecValidationError("Spec file must be valid UTF-8.") from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise SpecValidationError(f"Spec file is not valid JSON: {exc.msg}.") from exc
    if not isinstance(data, dict):
        raise SpecValidationError("Spec JSON root must be an object.")

    units = data.get("units")
    if not isinstance(units, dict) or not units:
        raise SpecValidationError("Spec must declare explicit non-empty 'units' object (units are never inferred).")
    for k, v in units.items():
        if not isinstance(k, str) or not isinstance(v, str) or not v.strip():
            raise SpecValidationError("All entries in 'units' must be non-empty strings.")

    has_any_section = any(k in data for k in ("glstat", "nodout", "bndout", "reference"))
    if not has_any_section:
        raise SpecValidationError("Spec must include at least one of 'glstat', 'nodout', 'bndout', or 'reference'.")

    if "glstat" in data:
        gl = data["glstat"]
        if not isinstance(gl, dict):
            raise SpecValidationError("glstat section must be an object.")
        _require_nonempty_str(gl, "file", context="glstat")
        for key in ("energyRatioMin", "energyRatioMax", "maxHourglassToInternalRatio"):
            _optional_float(gl, key, context="glstat")

    if "nodout" in data:
        nd = data["nodout"]
        if not isinstance(nd, dict):
            raise SpecValidationError("nodout section must be an object.")
        _require_nonempty_str(nd, "file", context="nodout")
        if isinstance(nd.get("nodeId"), bool) or not isinstance(nd.get("nodeId"), int):
            raise SpecValidationError("nodout.nodeId must be an integer.")
        _require_nonempty_str(nd, "channel", context="nodout")

    if "bndout" in data:
        bd = data["bndout"]
        if not isinstance(bd, dict):
            raise SpecValidationError("bndout section must be an object.")
        _require_nonempty_str(bd, "file", context="bndout")
        if isinstance(bd.get("boundaryId"), bool) or not isinstance(bd.get("boundaryId"), int):
            raise SpecValidationError("bndout.boundaryId must be an integer.")
        _require_nonempty_str(bd, "channel", context="bndout")

    if "pairing" in data:
        pr = data["pairing"]
        if not isinstance(pr, dict):
            raise SpecValidationError("pairing section must be an object.")
        method = pr.get("alignmentMethod", "exact")
        if method not in ("exact", "linear_interpolation"):
            raise SpecValidationError("pairing.alignmentMethod must be 'exact' or 'linear_interpolation'.")

    if "reference" in data:
        rf = data["reference"]
        if not isinstance(rf, dict):
            raise SpecValidationError("reference section must be an object.")
        _require_nonempty_str(rf, "file", context="reference")
        for key in ("maxRmse", "maxMae", "maxAbsError", "maxPeakDiff", "maxPeakTimeDiff"):
            _optional_float(rf, key, context="reference")
        if "alignmentMethod" in rf and rf["alignmentMethod"] not in ("exact", "linear_interpolation"):
            raise SpecValidationError("reference.alignmentMethod must be 'exact' or 'linear_interpolation'.")

    return data


def _read_scoped_file(
    run_dir: Path,
    raw_rel: str,
    *,
    role: str,
    max_file_bytes: int,
    remaining_bytes: list[int],
    checked_files: list[str],
    inventory: list[dict[str, Any]],
    checks: list[dict[str, Any]],
) -> tuple[str, str, str] | None:
    """Resolve and read a scoped file inside run_dir.

    Returns (rel_posix, sha256, utf8_text) or None (with FAIL/UNKNOWN check recorded).
    """
    try:
        target, rel_posix = resolve_scoped_relative_path(run_dir, raw_rel)
    except SecurityBoundaryError as exc:
        checks.append(
            make_check(
                f"security_boundary.{role}",
                Outcome.FAIL.value,
                expected="safe relative path inside run-dir without links",
                actual="BLOCKED",
                reason=sanitize_text(str(exc)),
                evidence=[make_evidence("security_boundary", actual_value="BLOCKED")],
            )
        )
        return None

    if not target.exists():
        inventory.append(
            make_inventory_entry(
                relative_path=rel_posix,
                role=role,
                exists=False,
                non_empty=None,
                size_bytes=None,
                sha256=None,
                note="Requested file does not exist.",
            )
        )
        checks.append(
            make_check(
                f"file_presence.{role}",
                Outcome.FAIL.value,
                expected=f"existing regular file {rel_posix}",
                actual="MISSING",
                reason=f"Requested {role} file '{rel_posix}' does not exist inside run-dir.",
                evidence=[make_evidence("missing_file", relative_path=rel_posix, actual_value="MISSING")],
            )
        )
        return None

    try:
        raw, sha256, size_bytes = read_file_bounded(
            target,
            max_file_bytes=max_file_bytes,
            remaining_total_bytes=remaining_bytes[0],
        )
    except FileSizeLimitError as exc:
        inventory.append(
            make_inventory_entry(
                relative_path=rel_posix,
                role=role,
                exists=True,
                non_empty=(exc.size_bytes or 0) > 0 if exc.size_bytes is not None else None,
                size_bytes=exc.size_bytes,
                sha256=None,
                note=sanitize_text(str(exc)),
            )
        )
        checks.append(
            make_check(
                f"resource_limit.{role}",
                Outcome.UNKNOWN.value,
                expected=f"file within {max_file_bytes} bytes per file and remaining budget",
                actual="SIZE_LIMIT_EXCEEDED",
                reason=sanitize_text(str(exc)),
                evidence=[make_evidence("file_size_limit", relative_path=rel_posix, actual_value="SIZE_LIMIT_EXCEEDED")],
            )
        )
        return None
    except OSError as exc:
        checks.append(
            make_check(
                f"file_read.{role}",
                Outcome.UNKNOWN.value,
                expected="readable regular file",
                actual="UNREADABLE",
                reason=sanitize_text(str(exc)),
                evidence=[make_evidence("read_error", relative_path=rel_posix, actual_value="UNREADABLE")],
            )
        )
        return None

    remaining_bytes[0] -= size_bytes
    checked_files.append(rel_posix)
    inventory.append(
        make_inventory_entry(
            relative_path=rel_posix,
            role=role,
            exists=True,
            non_empty=size_bytes > 0,
            size_bytes=size_bytes,
            sha256=sha256,
            note="Read strictly within byte budgets.",
        )
    )

    if b"\x00" in raw:
        checks.append(
            make_check(
                f"format.{role}",
                Outcome.UNKNOWN.value,
                expected="UTF-8 ASCII LS-DYNA result text",
                actual="BINARY_OR_UNRECOGNIZED",
                reason=f"File '{rel_posix}' contains binary NUL bytes and cannot be parsed as ASCII text.",
                evidence=[
                    make_evidence(
                        "unrecognized_format",
                        relative_path=rel_posix,
                        sha256=sha256,
                        actual_value="BINARY_OR_UNRECOGNIZED",
                    )
                ],
            )
        )
        return None

    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        checks.append(
            make_check(
                f"format.{role}",
                Outcome.UNKNOWN.value,
                expected="valid UTF-8 text",
                actual="INVALID_UTF8",
                reason=f"File '{rel_posix}' could not be decoded strictly as UTF-8.",
                evidence=[
                    make_evidence(
                        "invalid_utf8",
                        relative_path=rel_posix,
                        sha256=sha256,
                        actual_value="INVALID_UTF8",
                    )
                ],
            )
        )
        return None

    return rel_posix, sha256, text


def _parse_glstat(
    text: str,
    *,
    rel_path: str,
    sha256: str,
) -> tuple[list[dict[str, float]] | None, str | None, str | None, int | None, str | None]:
    """Parse GLSTAT dotted-label time blocks.

    Returns (steps, error_status, error_reason, error_line, error_excerpt).
    """
    steps: list[dict[str, float]] = []
    current: dict[str, float] | None = None
    saw_any_kv = False

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        match = _GLSTAT_KV_RE.match(raw_line)
        if not match:
            continue
        label_norm = _normalize_label(match.group(1))
        field = _GLSTAT_FIELD_MAP.get(label_norm)
        if field is None:
            continue
        saw_any_kv = True
        rhs_tokens = match.group(2).split()
        if len(rhs_tokens) != 1:
            return (
                None,
                Outcome.FAIL.value,
                f"Malformed GLSTAT numeric line for '{label_norm}': expected exactly 1 token, got {len(rhs_tokens)}.",
                line_no,
                stripped,
            )
        try:
            value = _parse_finite_float(rhs_tokens[0])
        except ValueError as exc:
            return None, Outcome.FAIL.value, str(exc), line_no, stripped

        if field == "time":
            if current is not None:
                steps.append(current)
            current = {"time": value}
        else:
            if current is None:
                return (
                    None,
                    Outcome.FAIL.value,
                    f"GLSTAT field '{label_norm}' appeared before any 'time' header.",
                    line_no,
                    stripped,
                )
            current[field] = value

    if current is not None and "time" in current:
        steps.append(current)

    if not saw_any_kv or not steps:
        return (
            None,
            Outcome.UNKNOWN.value,
            f"No recognized GLSTAT time/energy blocks found in '{rel_path}'.",
            None,
            None,
        )

    times = [s["time"] for s in steps]
    ok, mono_reason = _check_monotonic_times(times, label="GLSTAT")
    if not ok:
        return None, Outcome.FAIL.value, mono_reason, None, None

    return steps, None, None, None, None


def _evaluate_glstat(
    gl_spec: dict[str, Any],
    *,
    run_dir: Path,
    max_file_bytes: int,
    remaining_bytes: list[int],
    checked_files: list[str],
    inventory: list[dict[str, Any]],
    checks: list[dict[str, Any]],
    metrics: dict[str, Any],
) -> None:
    loaded = _read_scoped_file(
        run_dir,
        gl_spec["file"],
        role="glstat",
        max_file_bytes=max_file_bytes,
        remaining_bytes=remaining_bytes,
        checked_files=checked_files,
        inventory=inventory,
        checks=checks,
    )
    if loaded is None:
        return
    rel_path, sha256, text = loaded

    steps, err_status, err_reason, err_line, err_excerpt = _parse_glstat(text, rel_path=rel_path, sha256=sha256)
    if steps is None:
        checks.append(
            make_check(
                "glstat_parse",
                err_status or Outcome.UNKNOWN.value,
                expected="valid monotonic GLSTAT ASCII time/energy blocks",
                actual="INVALID_OR_UNRECOGNIZED",
                reason=err_reason or "Failed to parse GLSTAT.",
                evidence=[
                    make_evidence(
                        "glstat_parse_error",
                        relative_path=rel_path,
                        sha256=sha256,
                        line=err_line,
                        excerpt=err_excerpt,
                        actual_value="INVALID_OR_UNRECOGNIZED",
                    )
                ],
            )
        )
        return

    required_fields = ("total_energy", "external_work", "internal_energy")
    missing_required = [f for f in required_fields if any(f not in s for s in steps)]
    if missing_required:
        checks.append(
            make_check(
                "glstat_required_columns",
                Outcome.UNKNOWN.value,
                expected=", ".join(required_fields),
                actual="MISSING_COLUMNS",
                reason=f"GLSTAT is missing required energy field(s): {', '.join(missing_required)}.",
                evidence=[
                    make_evidence(
                        "glstat_missing_column",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=",".join(missing_required),
                    )
                ],
            )
        )
        return

    e_init = steps[0]["total_energy"]
    active_ratios: list[float] = []
    zero_denom_steps = 0
    negative_denom_steps = 0
    cancellation_steps = 0

    for idx, step in enumerate(steps):
        w_ext = step["external_work"]
        denom = e_init + w_ext
        if abs(denom) <= DENOM_EPS:
            zero_denom_steps += 1
            if idx > 0 and w_ext < -DENOM_EPS:
                cancellation_steps += 1
        elif denom < -DENOM_EPS:
            negative_denom_steps += 1
        else:
            active_ratios.append(step["total_energy"] / denom)

    hg_present_all = all("hourglass_energy" in s for s in steps)
    hg_ratios: list[float] = []
    if hg_present_all:
        for step in steps:
            e_int = step["internal_energy"]
            if e_int > DENOM_EPS:
                hg_ratios.append(step["hourglass_energy"] / e_int)

    ratio_min_obs = min(active_ratios) if active_ratios else None
    ratio_max_obs = max(active_ratios) if active_ratios else None
    hg_max_obs = max(hg_ratios) if hg_ratios else None

    metrics["glstat"] = {
        "relativePath": rel_path,
        "sha256": sha256,
        "energyRatioFormula": ENERGY_RATIO_FORMULA,
        "stepCount": len(steps),
        "zeroDenominatorSteps": zero_denom_steps,
        "negativeDenominatorSteps": negative_denom_steps,
        "activeEnergyRatioSteps": len(active_ratios),
        "energyRatioMin": ratio_min_obs,
        "energyRatioMax": ratio_max_obs,
        "hourglassFieldPresent": hg_present_all,
        "maxHourglassToInternalRatio": hg_max_obs,
    }

    req_min = _optional_float(gl_spec, "energyRatioMin", context="glstat")
    req_max = _optional_float(gl_spec, "energyRatioMax", context="glstat")
    if req_min is None and req_max is None:
        checks.append(
            make_check(
                "glstat_energy_ratio",
                Outcome.NOT_RUN.value,
                expected="explicit user energyRatioMin/energyRatioMax (none supplied)",
                actual=ratio_max_obs,
                reason="Observed energy ratio recorded without evaluating pass/fail; no user threshold was supplied.",
                evidence=[
                    make_evidence(
                        "glstat_energy_ratio_observed",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=ratio_max_obs,
                    )
                ],
            )
        )
    elif negative_denom_steps > 0 or cancellation_steps > 0:
        bad_count = negative_denom_steps + cancellation_steps
        checks.append(
            make_check(
                "glstat_energy_ratio",
                Outcome.UNKNOWN.value,
                expected=f"[{req_min}, {req_max}] with positive denominator",
                actual="DENOMINATOR_CANCELLATION",
                reason=(
                    f"Encountered {bad_count} step(s) where negative external work caused "
                    "zero or negative denominator (initial_total_energy + external_work <= 0); "
                    "energy ratio denominator cancellation must be reviewed manually."
                ),
                evidence=[
                    make_evidence(
                        "glstat_denominator_cancellation",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=bad_count,
                    )
                ],
            )
        )
    elif not active_ratios:
        checks.append(
            make_check(
                "glstat_energy_ratio",
                Outcome.UNKNOWN.value,
                expected=f"[{req_min}, {req_max}] with non-zero denominator",
                actual="ZERO_DENOMINATOR",
                reason="All GLSTAT steps have zero/near-zero denominator (initial_total_energy + external_work).",
                evidence=[
                    make_evidence(
                        "glstat_zero_denominator",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=zero_denom_steps,
                    )
                ],
            )
        )
    else:
        assert ratio_min_obs is not None and ratio_max_obs is not None
        low_ok = (req_min is None) or (ratio_min_obs >= req_min)
        high_ok = (req_max is None) or (ratio_max_obs <= req_max)
        status = Outcome.PASS.value if (low_ok and high_ok) else Outcome.FAIL.value
        actual_val = ratio_min_obs if not low_ok else ratio_max_obs
        checks.append(
            make_check(
                "glstat_energy_ratio",
                status,
                expected=f"[{req_min}, {req_max}]",
                actual=actual_val,
                reason=(
                    f"Observed energy ratio range [{ratio_min_obs:.6g}, {ratio_max_obs:.6g}] over "
                    f"{len(active_ratios)} active step(s) ({zero_denom_steps} zero-denominator step(s) separated)."
                ),
                evidence=[
                    make_evidence(
                        "glstat_energy_ratio",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=actual_val,
                    )
                ],
            )
        )

    req_hg = _optional_float(gl_spec, "maxHourglassToInternalRatio", context="glstat")
    if req_hg is None:
        checks.append(
            make_check(
                "glstat_hourglass_ratio",
                Outcome.NOT_RUN.value,
                expected="explicit user maxHourglassToInternalRatio (none supplied)",
                actual=hg_max_obs,
                reason="No user hourglass ratio threshold was supplied; no universal default is assumed.",
                evidence=[
                    make_evidence(
                        "glstat_hourglass_observed",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=hg_max_obs,
                    )
                ],
            )
        )
    elif not hg_present_all:
        checks.append(
            make_check(
                "glstat_hourglass_ratio",
                Outcome.UNKNOWN.value,
                expected=f"<= {req_hg}",
                actual="HOURGLASS_FIELD_MISSING",
                reason="Hourglass energy field is unavailable in GLSTAT; cannot verify requested threshold.",
                evidence=[
                    make_evidence(
                        "glstat_hourglass_missing",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value="MISSING",
                    )
                ],
            )
        )
    elif hg_max_obs is None:
        checks.append(
            make_check(
                "glstat_hourglass_ratio",
                Outcome.UNKNOWN.value,
                expected=f"<= {req_hg}",
                actual="ZERO_INTERNAL_ENERGY",
                reason="No step had positive internal energy; cannot evaluate hourglass/internal ratio.",
                evidence=[
                    make_evidence(
                        "glstat_hourglass_undefined",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value="ZERO_INTERNAL_ENERGY",
                    )
                ],
            )
        )
    else:
        status = Outcome.PASS.value if hg_max_obs <= req_hg else Outcome.FAIL.value
        checks.append(
            make_check(
                "glstat_hourglass_ratio",
                status,
                expected=f"<= {req_hg}",
                actual=hg_max_obs,
                reason=f"Observed max hourglass/internal energy ratio = {hg_max_obs:.6g} (threshold <= {req_hg:.6g}).",
                evidence=[
                    make_evidence(
                        "glstat_hourglass_ratio",
                        relative_path=rel_path,
                        sha256=sha256,
                        actual_value=hg_max_obs,
                    )
                ],
            )
        )


def _is_tabular_header(line: str, kind: str) -> list[str] | None:
    """Detect column header line for nodout or bndout and return normalized column names."""
    stripped = line.strip()
    lower = stripped.lower()
    if kind == "nodout":
        if lower.startswith("nodal point"):
            rest = stripped[len("nodal point") :].strip()
            cols = rest.split()
            if cols:
                return [_normalize_channel(c) for c in cols]
        tokens = stripped.split()
        if len(tokens) >= 2 and tokens[0].lower() in ("node", "nid"):
            return [_normalize_channel(c) for c in tokens[1:]]
    else:
        if lower.startswith("bc id"):
            rest = stripped[len("bc id") :].strip()
            cols = rest.split()
            if cols:
                return [_normalize_channel(c) for c in cols]
        tokens = stripped.split()
        if len(tokens) >= 2 and tokens[0].lower() in ("id", "node", "bcid"):
            return [_normalize_channel(c) for c in tokens[1:]]
    return None


def _parse_tabular_series(
    text: str,
    *,
    kind: str,
    target_id: int,
    channel: str,
    rel_path: str,
) -> tuple[list[float] | None, list[float] | None, str | None, str | None, int | None, str | None]:
    """Parse header-driven NODOUT or BNDOUT ASCII file for an exact integer ID and channel."""
    target_ch = _normalize_channel(channel)
    times: list[float] = []
    values: list[float] = []

    current_time: float | None = None
    columns: list[str] | None = None
    ch_index: int | None = None
    found_in_block = False
    saw_any_block = False
    saw_any_header = False
    saw_channel = False

    def _finalize_block() -> tuple[bool, str | None]:
        nonlocal found_in_block
        if current_time is None:
            return True, None
        if not found_in_block:
            return False, f"Requested {kind} ID {target_id} not found at time {current_time} in '{rel_path}'."
        found_in_block = False
        return True, None

    for line_no, raw_line in enumerate(text.splitlines(), start=1):
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#"):
            continue

        tmatch = _TIME_BLOCK_RE.search(stripped)
        if tmatch:
            if current_time is not None:
                ok, err = _finalize_block()
                if not ok:
                    return None, None, Outcome.FAIL.value, err, line_no, stripped
            raw_t = tmatch.group(1) if tmatch.group(1) is not None else tmatch.group(2)
            try:
                current_time = _parse_finite_float(raw_t)
            except ValueError as exc:
                return None, None, Outcome.FAIL.value, str(exc), line_no, stripped
            times.append(current_time)
            columns = None
            ch_index = None
            saw_any_block = True
            continue

        if current_time is None:
            continue

        hdr = _is_tabular_header(stripped, kind)
        if hdr is not None:
            columns = hdr
            saw_any_header = True
            if target_ch in columns:
                ch_index = columns.index(target_ch)
                saw_channel = True
            else:
                return (
                    None,
                    None,
                    Outcome.FAIL.value,
                    f"Requested channel '{channel}' not found in {kind} header {columns}.",
                    line_no,
                    stripped,
                )
            continue

        if columns is None or ch_index is None:
            continue

        tokens = stripped.split()
        if len(tokens) < len(columns) + 1:
            return (
                None,
                None,
                Outcome.FAIL.value,
                f"Malformed {kind} row: expected {len(columns) + 1} tokens, got {len(tokens)}.",
                line_no,
                stripped,
            )
        try:
            row_id = int(tokens[0])
        except ValueError:
            return (
                None,
                None,
                Outcome.FAIL.value,
                f"Malformed {kind} integer ID token {tokens[0]!r}.",
                line_no,
                stripped,
            )

        # Validate every numeric value in the row for NaN/Inf/malformed tokens
        parsed_row: list[float] = []
        for tok in tokens[1 : 1 + len(columns)]:
            try:
                parsed_row.append(_parse_finite_float(tok))
            except ValueError as exc:
                return None, None, Outcome.FAIL.value, str(exc), line_no, stripped

        if row_id == target_id:
            if found_in_block:
                return (
                    None,
                    None,
                    Outcome.FAIL.value,
                    f"Duplicate {kind} ID {target_id} at time {current_time}.",
                    line_no,
                    stripped,
                )
            values.append(parsed_row[ch_index])
            found_in_block = True

    if current_time is not None:
        ok, err = _finalize_block()
        if not ok:
            return None, None, Outcome.FAIL.value, err, None, None

    if not saw_any_block or not saw_any_header or not saw_channel or not times:
        return (
            None,
            None,
            Outcome.UNKNOWN.value,
            f"No recognized {kind} time/header blocks found in '{rel_path}'.",
            None,
            None,
        )

    ok, mono_err = _check_monotonic_times(times, label=kind.upper())
    if not ok:
        return None, None, Outcome.FAIL.value, mono_err, None, None

    return times, values, None, None, None, None


def _align_series(
    t_base: list[float],
    v_other_t: list[float],
    v_other_y: list[float],
    *,
    method: str,
) -> tuple[list[float] | None, dict[str, Any] | None, str | None]:
    """Align v_other onto t_base using 'exact' or strict in-support 'linear_interpolation'."""
    if not t_base or not v_other_t:
        return None, None, "Cannot align empty time series."

    if method == "exact":
        if len(t_base) != len(v_other_t):
            return (
                None,
                None,
                f"Timestamp count mismatch ({len(t_base)} vs {len(v_other_t)}); refusing to truncate/zip.",
            )
        for i, (ta, tb) in enumerate(zip(t_base, v_other_t)):
            if not math.isclose(ta, tb, rel_tol=0.0, abs_tol=TIME_EQ_TOL):
                return (
                    None,
                    None,
                    f"Timestamp mismatch at index {i} ({ta} vs {tb}); use alignmentMethod='linear_interpolation' explicitly if intended.",
                )
        return list(v_other_y), {
            "alignmentMethod": "exact",
            "overlapStart": max(t_base[0], v_other_t[0]),
            "overlapEnd": min(t_base[-1], v_other_t[-1]),
            "extrapolated": False,
        }, None

    # linear_interpolation strictly within measured support of v_other_t
    lo, hi = v_other_t[0], v_other_t[-1]
    if t_base[0] < lo - TIME_EQ_TOL or t_base[-1] > hi + TIME_EQ_TOL:
        return (
            None,
            None,
            f"Target timestamps [{t_base[0]}, {t_base[-1]}] extend outside source support [{lo}, {hi}]; refusing to extrapolate.",
        )

    aligned: list[float] = []
    j = 0
    n = len(v_other_t)
    for t in t_base:
        while j + 1 < n and v_other_t[j + 1] < t - TIME_EQ_TOL:
            j += 1
        if math.isclose(t, v_other_t[j], rel_tol=0.0, abs_tol=TIME_EQ_TOL):
            aligned.append(v_other_y[j])
        elif j + 1 < n and math.isclose(t, v_other_t[j + 1], rel_tol=0.0, abs_tol=TIME_EQ_TOL):
            aligned.append(v_other_y[j + 1])
        else:
            t0, t1 = v_other_t[j], v_other_t[j + 1]
            y0, y1 = v_other_y[j], v_other_y[j + 1]
            frac = (t - t0) / (t1 - t0)
            aligned.append(y0 + frac * (y1 - y0))

    return aligned, {
        "alignmentMethod": "linear_interpolation",
        "overlapStart": max(t_base[0], v_other_t[0]),
        "overlapEnd": min(t_base[-1], v_other_t[-1]),
        "extrapolated": False,
    }, None


def _parse_reference_csv(
    text: str,
    *,
    rel_path: str,
) -> tuple[dict[str, str], list[float] | None, list[float] | None, str | None, str | None]:
    """Parse reference CSV with comment unit metadata and time,displacement,force columns."""
    ref_units: dict[str, str] = {}
    data_lines: list[str] = []
    for raw_line in text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            for key, val in _UNIT_META_RE.findall(stripped):
                ref_units[key.lower()] = val.strip()
            continue
        data_lines.append(stripped)

    if len(data_lines) < 2:
        return ref_units, None, None, Outcome.UNKNOWN.value, f"Reference CSV '{rel_path}' has no data rows."

    reader = csv.DictReader(io.StringIO("\n".join(data_lines)))
    if not reader.fieldnames:
        return ref_units, None, None, Outcome.UNKNOWN.value, f"Reference CSV '{rel_path}' missing header row."

    norm_fields = {f.strip().lower(): f for f in reader.fieldnames if f}
    if "time" not in norm_fields or "force" not in norm_fields:
        return (
            ref_units,
            None,
            None,
            Outcome.FAIL.value,
            f"Reference CSV '{rel_path}' must contain 'time' and 'force' columns.",
        )

    times: list[float] = []
    forces: list[float] = []
    for row_idx, row in enumerate(reader, start=2):
        try:
            t_val = _parse_finite_float(row[norm_fields["time"]] or "")
            f_val = _parse_finite_float(row[norm_fields["force"]] or "")
        except ValueError as exc:
            return ref_units, None, None, Outcome.FAIL.value, f"Reference CSV row {row_idx}: {exc}"
        times.append(t_val)
        forces.append(f_val)

    ok, mono_err = _check_monotonic_times(times, label="Reference CSV")
    if not ok:
        return ref_units, None, None, Outcome.FAIL.value, mono_err

    return ref_units, times, forces, None, None


def _compute_error_metrics(
    times: list[float],
    sim_vals: list[float],
    ref_vals: list[float],
) -> dict[str, float]:
    n = len(sim_vals)
    diffs = [s - r for s, r in zip(sim_vals, ref_vals)]
    abs_diffs = [abs(d) for d in diffs]
    mae = sum(abs_diffs) / n
    rmse = math.sqrt(sum(d * d for d in diffs) / n)
    max_abs = max(abs_diffs)

    sim_peak_idx = max(range(n), key=lambda i: abs(sim_vals[i]))
    ref_peak_idx = max(range(n), key=lambda i: abs(ref_vals[i]))
    peak_diff = abs(sim_vals[sim_peak_idx] - ref_vals[ref_peak_idx])
    peak_time_diff = abs(times[sim_peak_idx] - times[ref_peak_idx])

    return {
        "rmse": rmse,
        "mae": mae,
        "maxAbsError": max_abs,
        "peakDiff": peak_diff,
        "peakTimeDiff": peak_time_diff,
    }


def _export_paired_csv(
    export_path: Path,
    *,
    units: dict[str, str],
    times: list[float],
    displacements: list[float],
    forces: list[float],
) -> None:
    lines = [
        "# Exported by lsdyna-evidence-check (deterministic paired force-displacement series)",
        (
            f"# unit_time={units.get('time', 'unspecified')} "
            f"unit_displacement={units.get('displacement', 'unspecified')} "
            f"unit_force={units.get('force', 'unspecified')}"
        ),
        "time,displacement,force",
    ]
    for t, u, f in zip(times, displacements, forces):
        lines.append(f"{t},{u},{f}")
    export_path.parent.mkdir(parents=True, exist_ok=True)
    export_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def check_results(
    run_dir: Path,
    *,
    spec: dict[str, Any],
    export_csv: Path | None = None,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
) -> dict[str, Any]:
    """Run read-only offline checks on LS-DYNA ASCII result files per user spec."""
    units: dict[str, str] = spec["units"]
    checked_files: list[str] = []
    inventory: list[dict[str, Any]] = []
    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    metrics: dict[str, Any] = {}
    remaining_bytes = [max_total_bytes]

    # 1. GLSTAT
    if "glstat" in spec:
        _evaluate_glstat(
            spec["glstat"],
            run_dir=run_dir,
            max_file_bytes=max_file_bytes,
            remaining_bytes=remaining_bytes,
            checked_files=checked_files,
            inventory=inventory,
            checks=checks,
            metrics=metrics,
        )

    # 2. NODOUT
    nod_times: list[float] | None = None
    nod_vals: list[float] | None = None
    nod_rel: str | None = None
    nod_sha: str | None = None
    if "nodout" in spec:
        nd = spec["nodout"]
        loaded = _read_scoped_file(
            run_dir,
            nd["file"],
            role="nodout",
            max_file_bytes=max_file_bytes,
            remaining_bytes=remaining_bytes,
            checked_files=checked_files,
            inventory=inventory,
            checks=checks,
        )
        if loaded is not None:
            nod_rel, nod_sha, text = loaded
            t, v, err_st, err_msg, err_ln, err_ex = _parse_tabular_series(
                text,
                kind="nodout",
                target_id=nd["nodeId"],
                channel=nd["channel"],
                rel_path=nod_rel,
            )
            if t is None or v is None:
                checks.append(
                    make_check(
                        "nodout_series",
                        err_st or Outcome.FAIL.value,
                        expected=f"node {nd['nodeId']} channel {nd['channel']}",
                        actual="PARSE_FAILED",
                        reason=err_msg or "Failed to parse NODOUT.",
                        evidence=[
                            make_evidence(
                                "nodout_parse_error",
                                relative_path=nod_rel,
                                sha256=nod_sha,
                                line=err_ln,
                                excerpt=err_ex,
                                actual_value="PARSE_FAILED",
                            )
                        ],
                    )
                )
            else:
                nod_times, nod_vals = t, v
                metrics["nodout"] = {
                    "relativePath": nod_rel,
                    "sha256": nod_sha,
                    "nodeId": nd["nodeId"],
                    "channel": _normalize_channel(nd["channel"]),
                    "times": t,
                    "values": v,
                }
                checks.append(
                    make_check(
                        "nodout_series",
                        Outcome.PASS.value,
                        expected=f"exact node ID {nd['nodeId']} channel {nd['channel']}",
                        actual=len(v),
                        reason=f"Parsed {len(v)} monotonic samples for exact node ID {nd['nodeId']}.",
                        evidence=[
                            make_evidence(
                                "nodout_series",
                                relative_path=nod_rel,
                                sha256=nod_sha,
                                actual_value=len(v),
                            )
                        ],
                    )
                )

    # 3. BNDOUT
    bnd_times: list[float] | None = None
    bnd_vals: list[float] | None = None
    bnd_rel: str | None = None
    bnd_sha: str | None = None
    if "bndout" in spec:
        bd = spec["bndout"]
        loaded = _read_scoped_file(
            run_dir,
            bd["file"],
            role="bndout",
            max_file_bytes=max_file_bytes,
            remaining_bytes=remaining_bytes,
            checked_files=checked_files,
            inventory=inventory,
            checks=checks,
        )
        if loaded is not None:
            bnd_rel, bnd_sha, text = loaded
            t, v, err_st, err_msg, err_ln, err_ex = _parse_tabular_series(
                text,
                kind="bndout",
                target_id=bd["boundaryId"],
                channel=bd["channel"],
                rel_path=bnd_rel,
            )
            if t is None or v is None:
                checks.append(
                    make_check(
                        "bndout_series",
                        err_st or Outcome.FAIL.value,
                        expected=f"boundary ID {bd['boundaryId']} channel {bd['channel']}",
                        actual="PARSE_FAILED",
                        reason=err_msg or "Failed to parse BNDOUT.",
                        evidence=[
                            make_evidence(
                                "bndout_parse_error",
                                relative_path=bnd_rel,
                                sha256=bnd_sha,
                                line=err_ln,
                                excerpt=err_ex,
                                actual_value="PARSE_FAILED",
                            )
                        ],
                    )
                )
            else:
                bnd_times, bnd_vals = t, v
                metrics["bndout"] = {
                    "relativePath": bnd_rel,
                    "sha256": bnd_sha,
                    "boundaryId": bd["boundaryId"],
                    "channel": _normalize_channel(bd["channel"]),
                    "times": t,
                    "values": v,
                }
                checks.append(
                    make_check(
                        "bndout_series",
                        Outcome.PASS.value,
                        expected=f"exact boundary ID {bd['boundaryId']} channel {bd['channel']}",
                        actual=len(v),
                        reason=f"Parsed {len(v)} monotonic samples for exact boundary ID {bd['boundaryId']}.",
                        evidence=[
                            make_evidence(
                                "bndout_series",
                                relative_path=bnd_rel,
                                sha256=bnd_sha,
                                actual_value=len(v),
                            )
                        ],
                    )
                )

    # 4. Pairing (force-displacement)
    paired_times: list[float] | None = None
    paired_disp: list[float] | None = None
    paired_force: list[float] | None = None
    pairing_method = spec.get("pairing", {}).get("alignmentMethod", "exact")
    if nod_times is not None and nod_vals is not None and bnd_times is not None and bnd_vals is not None:
        aligned_force, align_meta, align_err = _align_series(
            nod_times,
            bnd_times,
            bnd_vals,
            method=pairing_method,
        )
        if aligned_force is None or align_meta is None:
            checks.append(
                make_check(
                    "series_pairing",
                    Outcome.FAIL.value,
                    expected=f"aligned series using method={pairing_method}",
                    actual="ALIGNMENT_FAILED",
                    reason=align_err or "Failed to align series.",
                    evidence=[
                        make_evidence(
                            "alignment_error",
                            relative_path=bnd_rel,
                            sha256=bnd_sha,
                            actual_value="ALIGNMENT_FAILED",
                        )
                    ],
                )
            )
        else:
            paired_times = list(nod_times)
            paired_disp = list(nod_vals)
            paired_force = aligned_force
            metrics["pairing"] = {
                "alignmentMethod": align_meta["alignmentMethod"],
                "overlapStart": align_meta["overlapStart"],
                "overlapEnd": align_meta["overlapEnd"],
                "extrapolated": align_meta["extrapolated"],
                "pointCount": len(paired_times),
                "time": paired_times,
                "displacement": paired_disp,
                "force": paired_force,
                "units": {
                    "time": units.get("time"),
                    "displacement": units.get("displacement"),
                    "force": units.get("force"),
                },
            }
            checks.append(
                make_check(
                    "series_pairing",
                    Outcome.PASS.value,
                    expected=f"paired force-displacement series ({pairing_method}, no extrapolation)",
                    actual=len(paired_times),
                    reason=f"Paired {len(paired_times)} points via '{pairing_method}' within overlap support.",
                    evidence=[
                        make_evidence(
                            "series_pairing",
                            relative_path=nod_rel,
                            sha256=nod_sha,
                            actual_value=len(paired_times),
                        )
                    ],
                )
            )
            if export_csv is not None:
                _export_paired_csv(
                    export_csv,
                    units=units,
                    times=paired_times,
                    displacements=paired_disp,
                    forces=paired_force,
                )

    # 5. Reference CSV comparison
    if "reference" in spec:
        rf = spec["reference"]
        loaded = _read_scoped_file(
            run_dir,
            rf["file"],
            role="reference",
            max_file_bytes=max_file_bytes,
            remaining_bytes=remaining_bytes,
            checked_files=checked_files,
            inventory=inventory,
            checks=checks,
        )
        if loaded is not None:
            ref_rel, ref_sha, ref_text = loaded
            ref_units, ref_times, ref_forces, err_st, err_msg = _parse_reference_csv(ref_text, rel_path=ref_rel)
            if ref_times is None or ref_forces is None:
                checks.append(
                    make_check(
                        "reference_comparison",
                        err_st or Outcome.FAIL.value,
                        expected="valid reference CSV with explicit units",
                        actual="PARSE_FAILED",
                        reason=err_msg or "Failed to parse reference CSV.",
                        evidence=[
                            make_evidence(
                                "reference_parse_error",
                                relative_path=ref_rel,
                                sha256=ref_sha,
                                actual_value="PARSE_FAILED",
                            )
                        ],
                    )
                )
            else:
                missing_units: list[str] = []
                for dim in ("time", "force"):
                    if not str(units.get(dim, "")).strip():
                        missing_units.append(f"spec.units.{dim}")
                    if not str(ref_units.get(dim, "")).strip():
                        missing_units.append(f"reference.unit_{dim}")
                unit_mismatches: list[str] = []
                for dim in ("time", "displacement", "force"):
                    if dim in ref_units and dim in units and ref_units[dim] != units[dim]:
                        unit_mismatches.append(f"{dim}: spec={units[dim]!r} vs reference={ref_units[dim]!r}")
                if missing_units:
                    checks.append(
                        make_check(
                            "reference_units",
                            Outcome.UNKNOWN.value,
                            expected="explicit time and force units in both spec.units and reference CSV metadata",
                            actual="MISSING_UNITS",
                            reason="Missing required explicit unit declaration(s): " + ", ".join(missing_units),
                            evidence=[
                                make_evidence(
                                    "missing_units",
                                    relative_path=ref_rel,
                                    sha256=ref_sha,
                                    actual_value="MISSING_UNITS",
                                )
                            ],
                        )
                    )
                elif unit_mismatches:
                    checks.append(
                        make_check(
                            "reference_units",
                            Outcome.FAIL.value,
                            expected="exact matching explicit units (no silent conversion)",
                            actual="UNIT_MISMATCH",
                            reason="Unit mismatch between spec and reference CSV: " + "; ".join(unit_mismatches),
                            evidence=[
                                make_evidence(
                                    "unit_mismatch",
                                    relative_path=ref_rel,
                                    sha256=ref_sha,
                                    actual_value="UNIT_MISMATCH",
                                )
                            ],
                        )
                    )
                elif paired_times is None or paired_force is None:
                    checks.append(
                        make_check(
                            "reference_comparison",
                            Outcome.UNKNOWN.value,
                            expected="paired simulation force series for comparison",
                            actual="MISSING_SIM_SERIES",
                            reason="Simulation force series is unavailable for reference comparison.",
                            evidence=[
                                make_evidence(
                                    "reference_comparison_skipped",
                                    relative_path=ref_rel,
                                    sha256=ref_sha,
                                    actual_value="MISSING_SIM_SERIES",
                                )
                            ],
                        )
                    )
                else:
                    comp_method = rf.get("alignmentMethod", pairing_method)
                    aligned_ref, comp_meta, comp_err = _align_series(
                        paired_times,
                        ref_times,
                        ref_forces,
                        method=comp_method,
                    )
                    if aligned_ref is None or comp_meta is None:
                        checks.append(
                            make_check(
                                "reference_comparison",
                                Outcome.FAIL.value,
                                expected=f"aligned reference series ({comp_method})",
                                actual="ALIGNMENT_FAILED",
                                reason=comp_err or "Failed to align reference CSV.",
                                evidence=[
                                    make_evidence(
                                        "reference_alignment_error",
                                        relative_path=ref_rel,
                                        sha256=ref_sha,
                                        actual_value="ALIGNMENT_FAILED",
                                    )
                                ],
                            )
                        )
                    else:
                        err_metrics = _compute_error_metrics(paired_times, paired_force, aligned_ref)
                        metrics["comparison"] = {
                            "relativePath": ref_rel,
                            "sha256": ref_sha,
                            "method": "generic_error_metrics",
                            "alignmentMethod": comp_meta["alignmentMethod"],
                            "extrapolated": comp_meta["extrapolated"],
                            "provenance": COMPARISON_PROVENANCE,
                            **err_metrics,
                        }
                        tol_specs = [
                            ("maxRmse", "rmse"),
                            ("maxMae", "mae"),
                            ("maxAbsError", "maxAbsError"),
                            ("maxPeakDiff", "peakDiff"),
                            ("maxPeakTimeDiff", "peakTimeDiff"),
                        ]
                        provided_tols = [(sk, mk, _optional_float(rf, sk, context="reference")) for sk, mk in tol_specs]
                        active_tols = [(sk, mk, tv) for sk, mk, tv in provided_tols if tv is not None]
                        if not active_tols:
                            checks.append(
                                make_check(
                                    "reference_comparison",
                                    Outcome.NOT_RUN.value,
                                    expected="explicit reference tolerances (none supplied)",
                                    actual=err_metrics["rmse"],
                                    reason="Generic error metrics computed; no tolerance thresholds were supplied.",
                                    evidence=[
                                        make_evidence(
                                            "reference_metrics_observed",
                                            relative_path=ref_rel,
                                            sha256=ref_sha,
                                            actual_value=err_metrics["rmse"],
                                        )
                                    ],
                                )
                            )
                        else:
                            failures = [
                                f"{mk}={err_metrics[mk]:.6g} > {sk}={tv:.6g}"
                                for sk, mk, tv in active_tols
                                if err_metrics[mk] > tv
                            ]
                            if failures:
                                checks.append(
                                    make_check(
                                        "reference_comparison",
                                        Outcome.FAIL.value,
                                        expected="all explicit reference tolerances satisfied",
                                        actual=err_metrics["rmse"],
                                        reason="Reference tolerance exceeded: " + "; ".join(failures),
                                        evidence=[
                                            make_evidence(
                                                "reference_tolerance_exceeded",
                                                relative_path=ref_rel,
                                                sha256=ref_sha,
                                                actual_value=err_metrics["rmse"],
                                            )
                                        ],
                                    )
                                )
                            else:
                                checks.append(
                                    make_check(
                                        "reference_comparison",
                                        Outcome.PASS.value,
                                        expected="all explicit reference tolerances satisfied",
                                        actual=err_metrics["rmse"],
                                        reason="All explicit generic error tolerances satisfied (no ISO 18571 claim).",
                                        evidence=[
                                            make_evidence(
                                                "reference_tolerance_pass",
                                                relative_path=ref_rel,
                                                sha256=ref_sha,
                                                actual_value=err_metrics["rmse"],
                                            )
                                        ],
                                    )
                                )

    # Always include explicit physical_validation = NOT_RUN check
    checks.append(
        make_check(
            "physical_validation",
            Outcome.NOT_RUN.value,
            expected="NOT_RUN (physical validation requires separate engineering review)",
            actual="NOT_RUN",
            reason="Offline ASCII parsing and generic error metrics cannot establish physical validity or ISO compliance.",
            evidence=[make_evidence("physical_validation_scope", actual_value="NOT_RUN")],
        )
    )

    non_pv_statuses = [c["status"] for c in checks if c["id"] != "physical_validation"]
    if any(s == Outcome.FAIL.value for s in non_pv_statuses):
        overall = Outcome.FAIL.value
    elif any(s == Outcome.UNKNOWN.value for s in non_pv_statuses):
        overall = Outcome.UNKNOWN.value
    elif non_pv_statuses and all(s == Outcome.NOT_RUN.value for s in non_pv_statuses):
        overall = Outcome.NOT_RUN.value
    elif any(s == Outcome.PASS.value for s in non_pv_statuses):
        overall = Outcome.PASS.value
    else:
        overall = Outcome.UNKNOWN.value

    return build_result(
        command="results",
        workflow_stage="results_evidence_check",
        overall_status=overall,
        solver_status=Outcome.NOT_RUN.value,
        exit_code=exit_code_for_status(overall),
        checked_files=checked_files,
        checks=checks,
        warnings=warnings,
        result_inventory=inventory,
        metrics=metrics,
    )
