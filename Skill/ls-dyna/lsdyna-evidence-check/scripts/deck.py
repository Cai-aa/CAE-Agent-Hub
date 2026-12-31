"""Offline read-only LS-DYNA keyword deck preflight checker (M3)."""

from __future__ import annotations

import json
import os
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
    is_safe_relative_posix,
    make_check,
    make_evidence,
    make_inventory_entry,
    read_file_bounded,
    resolve_scoped_relative_path,
)

DECK_NOT_VERIFIED: tuple[str, ...] = (
    "full_keyword_schema",
    "mesh_quality_and_convergence",
    "contact_stability",
    "physical_accuracy_and_calibration",
    "live_solver_execution",
)

_KEYWORD_RE = re.compile(r"^\s*(\*[A-Za-z][A-Za-z0-9_]*)\b", re.ASCII)
_UNSUPPORTED_INCLUDE_PREFIX = "*INCLUDE_"


class DeckSpecValidationError(ValueError):
    """Raised when a deck preflight spec JSON file is invalid."""


def load_deck_spec(spec_path: Path, *, max_file_bytes: int = DEFAULT_MAX_FILE_BYTES) -> dict[str, Any]:
    """Load and validate an optional JSON deck preflight spec within byte bounds."""
    try:
        raw_bytes, _, _ = read_file_bounded(
            spec_path,
            max_file_bytes=max_file_bytes,
            remaining_total_bytes=max_file_bytes,
        )
    except FileSizeLimitError as exc:
        raise DeckSpecValidationError(str(exc)) from exc
    except OSError as exc:
        raise DeckSpecValidationError(f"Could not read deck spec file: {type(exc).__name__}") from exc

    try:
        data = json.loads(raw_bytes.decode("utf-8", errors="strict"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DeckSpecValidationError(f"Invalid UTF-8 or JSON in deck spec: {type(exc).__name__}") from exc

    if not isinstance(data, dict):
        raise DeckSpecValidationError("Deck spec root must be a JSON object.")

    for key in ("requiredCards", "expectedMaterials"):
        if key in data:
            val = data[key]
            if not isinstance(val, list) or not all(isinstance(item, str) and item.strip() for item in val):
                raise DeckSpecValidationError(f"Deck spec field '{key}' must be a list of non-empty strings.")

    if "requiredParameters" in data:
        params = data["requiredParameters"]
        if not isinstance(params, list):
            raise DeckSpecValidationError("Deck spec field 'requiredParameters' must be a list.")
        for idx, item in enumerate(params):
            if (
                not isinstance(item, dict)
                or not isinstance(item.get("card"), str)
                or not item["card"].strip()
                or not isinstance(item.get("contains"), str)
                or not item["contains"]
            ):
                raise DeckSpecValidationError(
                    f"Deck spec requiredParameters[{idx}] must have non-empty string 'card' and 'contains'."
                )

    return data


def _is_comment_or_blank(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("$")


def _parse_include_target(raw_line: str) -> tuple[str | None, str | None]:
    """Parse a single *INCLUDE path line (optionally single- or double-quoted).

    Returns (target_path, error_message).
    """
    stripped = raw_line.strip()
    if not stripped:
        return None, "Empty *INCLUDE path line."

    if stripped[0] in ('"', "'"):
        quote = stripped[0]
        end_idx = stripped.find(quote, 1)
        if end_idx == -1:
            return None, f"Unclosed {quote} quote in *INCLUDE directive."
        trailing = stripped[end_idx + 1 :].strip()
        if trailing and not trailing.startswith("$"):
            return None, "Unexpected trailing tokens after quoted *INCLUDE path."
        inner = stripped[1:end_idx].strip()
        if not inner:
            return None, "Quoted *INCLUDE path is empty."
        return inner, None

    if '"' in stripped or "'" in stripped:
        return None, "Malformed quote character in *INCLUDE path."

    return stripped, None


def _norm_key(rel_posix: str) -> str:
    return rel_posix.lower() if os.name == "nt" else rel_posix


def _safe_id_suffix(raw: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.-]+", "_", raw.replace("\\", "/")).strip("_") or "invalid"


def check_deck(
    run_dir: Path | str,
    *,
    input_file: str,
    spec: dict[str, Any] | None = None,
    max_include_depth: int = 16,
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES,
    max_total_bytes: int = DEFAULT_MAX_TOTAL_BYTES,
) -> dict[str, Any]:
    """Run offline read-only preflight check on an LS-DYNA keyword deck."""
    root = Path(run_dir)
    if not root.exists() or not root.is_dir():
        raise FileNotFoundError("run-dir does not exist or is not a directory.")

    checks: list[dict[str, Any]] = []
    warnings: list[dict[str, Any]] = []
    inventory: list[dict[str, Any]] = []
    checked_files: list[str] = []
    card_inventory: list[dict[str, Any]] = []
    material_inventory: list[dict[str, Any]] = []
    card_raw_lines: dict[str, list[str]] = {}
    remaining_total = max_total_bytes

    def _visit(
        raw_path: str,
        *,
        depth: int,
        ancestors: tuple[str, ...],
        role: str,
        parent_rel: str | None = None,
        parent_line: int | None = None,
        parent_excerpt: str | None = None,
    ) -> dict[str, Any] | None:
        nonlocal remaining_total

        try:
            target, rel_posix = resolve_scoped_relative_path(root, raw_path)
        except SecurityBoundaryError as exc:
            suffix = _safe_id_suffix(raw_path)
            checks.append(
                make_check(
                    f"security_boundary.{suffix}",
                    Outcome.FAIL.value,
                    expected="relative path strictly inside run-dir without symlinks or junctions",
                    actual="REJECTED",
                    reason=str(exc),
                    evidence=[
                        make_evidence(
                            "security_boundary",
                            relative_path=parent_rel,
                            line=parent_line,
                            excerpt=parent_excerpt,
                            actual_value="REJECTED",
                        )
                    ],
                )
            )
            return None

        key = _norm_key(rel_posix)
        if key in {_norm_key(a) for a in ancestors}:
            cycle_chain = " -> ".join([*ancestors, rel_posix])
            checks.append(
                make_check(
                    f"include_cycle.{_safe_id_suffix(rel_posix)}",
                    Outcome.FAIL.value,
                    expected="acyclic *INCLUDE graph",
                    actual="CYCLE_DETECTED",
                    reason=f"Detected *INCLUDE cycle: {cycle_chain}.",
                    evidence=[
                        make_evidence(
                            "include_cycle",
                            relative_path=parent_rel or rel_posix,
                            line=parent_line,
                            excerpt=parent_excerpt or rel_posix,
                            actual_value="CYCLE",
                        )
                    ],
                )
            )
            return {"relativePath": rel_posix, "sha256": None, "depth": depth, "cycle": True, "includes": []}

        if depth > max_include_depth:
            checks.append(
                make_check(
                    f"include_depth.{_safe_id_suffix(rel_posix)}",
                    Outcome.FAIL.value,
                    expected=f"include depth <= {max_include_depth}",
                    actual=depth,
                    reason=f"*INCLUDE nesting depth {depth} exceeds limit ({max_include_depth}).",
                    evidence=[
                        make_evidence(
                            "include_depth_exceeded",
                            relative_path=parent_rel or rel_posix,
                            line=parent_line,
                            excerpt=parent_excerpt or rel_posix,
                            actual_value=depth,
                        )
                    ],
                )
            )
            return {"relativePath": rel_posix, "sha256": None, "depth": depth, "depthExceeded": True, "includes": []}

        if not target.exists():
            inventory.append(
                make_inventory_entry(
                    relative_path=rel_posix,
                    role=role,
                    exists=False,
                    non_empty=None,
                    size_bytes=None,
                    sha256=None,
                    note="Deck or *INCLUDE target file is missing.",
                )
            )
            checks.append(
                make_check(
                    f"include_missing.{_safe_id_suffix(rel_posix)}" if parent_rel else f"deck_missing.{_safe_id_suffix(rel_posix)}",
                    Outcome.FAIL.value,
                    expected="present regular keyword file",
                    actual="missing",
                    reason=f"Referenced keyword file '{rel_posix}' does not exist.",
                    evidence=[
                        make_evidence(
                            "missing_include" if parent_rel else "missing_deck",
                            relative_path=parent_rel or rel_posix,
                            line=parent_line,
                            excerpt=parent_excerpt or rel_posix,
                            actual_value="MISSING",
                        )
                    ],
                )
            )
            return None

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
                    role=role,
                    exists=True,
                    non_empty=(exc.size_bytes > 0) if exc.size_bytes is not None else None,
                    size_bytes=exc.size_bytes,
                    sha256=None,
                    note="Keyword file exceeded read budget and was not truncated.",
                )
            )
            checks.append(
                make_check(
                    f"deck_read_budget.{_safe_id_suffix(rel_posix)}",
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
            return None
        except OSError as exc:
            checks.append(
                make_check(
                    f"deck_read_error.{_safe_id_suffix(rel_posix)}",
                    Outcome.UNKNOWN.value,
                    expected="readable regular file",
                    actual="read_error",
                    reason=f"Could not read keyword file: {type(exc).__name__}",
                    evidence=[make_evidence("parse_error", relative_path=rel_posix, actual_value="READ_ERROR")],
                )
            )
            return None

        checked_files.append(rel_posix)
        inventory.append(
            make_inventory_entry(
                relative_path=rel_posix,
                role=role,
                exists=True,
                non_empty=file_size > 0,
                size_bytes=file_size,
                sha256=file_sha,
                note="Keyword file read offline for bounded preflight only.",
            )
        )

        try:
            text = raw_bytes.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            checks.append(
                make_check(
                    f"deck_encoding.{_safe_id_suffix(rel_posix)}",
                    Outcome.UNKNOWN.value,
                    expected="valid UTF-8 text",
                    actual="invalid_utf8",
                    reason=f"Keyword file is not valid UTF-8 (byte offset {exc.start}).",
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
            return {"relativePath": rel_posix, "sha256": file_sha, "depth": depth, "includes": []}

        lines = text.splitlines()
        has_keyword = False
        has_end = False
        child_nodes: list[dict[str, Any]] = []

        current_card: str | None = None
        current_mat_entry: dict[str, Any] | None = None

        idx = 0
        while idx < len(lines):
            raw_line = lines[idx]
            line_no = idx + 1
            kw_match = _KEYWORD_RE.match(raw_line)
            if kw_match:
                keyword = kw_match.group(1).upper()
                card_inventory.append({"keyword": keyword, "relativePath": rel_posix, "line": line_no})
                card_raw_lines.setdefault(keyword, [])
                current_card = keyword

                if keyword == "*KEYWORD":
                    has_keyword = True
                    current_mat_entry = None
                elif keyword == "*END":
                    has_end = True
                    current_mat_entry = None
                elif keyword.startswith("*MAT_"):
                    current_mat_entry = {
                        "keyword": keyword,
                        "relativePath": rel_posix,
                        "line": line_no,
                        "rawLines": [],
                    }
                    material_inventory.append(current_mat_entry)
                elif keyword == "*INCLUDE":
                    current_mat_entry = None
                    # Standard LS-DYNA *INCLUDE cards may list multiple file paths on
                    # consecutive non-comment lines until the next '*' keyword.
                    scan = idx + 1
                    found_target = False
                    while scan < len(lines):
                        if _is_comment_or_blank(lines[scan]):
                            scan += 1
                            continue
                        if _KEYWORD_RE.match(lines[scan]):
                            break
                        found_target = True
                        inc_line_no = scan + 1
                        inc_raw_line = lines[scan]
                        inc_target, inc_err = _parse_include_target(inc_raw_line)
                        if inc_err is not None or inc_target is None:
                            checks.append(
                                make_check(
                                    f"include_malformed.{_safe_id_suffix(rel_posix)}.L{inc_line_no}",
                                    Outcome.FAIL.value,
                                    expected="valid relative include path (optionally quoted)",
                                    actual="MALFORMED",
                                    reason=inc_err or "Malformed *INCLUDE directive.",
                                    evidence=[
                                        make_evidence(
                                            "malformed_include",
                                            relative_path=rel_posix,
                                            sha256=file_sha,
                                            line=inc_line_no,
                                            excerpt=inc_raw_line.strip(),
                                            actual_value="MALFORMED",
                                        )
                                    ],
                                )
                            )
                        else:
                            child = _visit(
                                inc_target,
                                depth=depth + 1,
                                ancestors=(*ancestors, rel_posix),
                                role="include",
                                parent_rel=rel_posix,
                                parent_line=inc_line_no,
                                parent_excerpt=inc_raw_line.strip(),
                            )
                            if child is not None:
                                child_nodes.append(child)
                        scan += 1

                    if not found_target:
                        checks.append(
                            make_check(
                                f"include_malformed.{_safe_id_suffix(rel_posix)}.L{line_no}",
                                Outcome.FAIL.value,
                                expected="relative include file path after *INCLUDE",
                                actual="MISSING_PATH",
                                reason="*INCLUDE directive has no target path line.",
                                evidence=[
                                    make_evidence(
                                        "malformed_include",
                                        relative_path=rel_posix,
                                        sha256=file_sha,
                                        line=line_no,
                                        excerpt=raw_line.strip(),
                                        actual_value="MISSING_PATH",
                                    )
                                ],
                            )
                        )
                    idx = scan
                    continue
                elif keyword.startswith(_UNSUPPORTED_INCLUDE_PREFIX):
                    current_mat_entry = None
                    checks.append(
                        make_check(
                            f"include_unsupported.{_safe_id_suffix(keyword)}.L{line_no}",
                            Outcome.UNKNOWN.value,
                            expected="plain *INCLUDE directive",
                            actual=keyword,
                            reason=f"Unsupported include variant '{keyword}' was not resolved or verified.",
                            evidence=[
                                make_evidence(
                                    "unsupported_include",
                                    relative_path=rel_posix,
                                    sha256=file_sha,
                                    line=line_no,
                                    excerpt=raw_line.strip(),
                                    actual_value=keyword,
                                )
                            ],
                        )
                    )
                else:
                    current_mat_entry = None
            else:
                if not _is_comment_or_blank(raw_line) and current_card is not None:
                    card_raw_lines[current_card].append(raw_line)
                    if current_mat_entry is not None:
                        current_mat_entry["rawLines"].append(raw_line)

            idx += 1

        if depth == 0:
            if not has_keyword:
                checks.append(
                    make_check(
                        "deck_envelope.keyword",
                        Outcome.FAIL.value,
                        expected="*KEYWORD marker present",
                        actual="missing",
                        reason="Root deck is missing required *KEYWORD envelope marker.",
                        evidence=[
                            make_evidence(
                                "missing_keyword_marker",
                                relative_path=rel_posix,
                                sha256=file_sha,
                                actual_value="MISSING",
                            )
                        ],
                    )
                )
            if not has_end:
                checks.append(
                    make_check(
                        "deck_envelope.end",
                        Outcome.FAIL.value,
                        expected="*END marker present",
                        actual="missing",
                        reason="Root deck is missing required *END envelope marker.",
                        evidence=[
                            make_evidence(
                                "missing_end_marker",
                                relative_path=rel_posix,
                                sha256=file_sha,
                                actual_value="MISSING",
                            )
                        ],
                    )
                )
            if has_keyword and has_end:
                checks.append(
                    make_check(
                        "deck_envelope",
                        Outcome.PASS.value,
                        expected="*KEYWORD and *END markers present",
                        actual="PRESENT",
                        reason="Root deck contains *KEYWORD and *END envelope markers.",
                        evidence=[
                            make_evidence(
                                "deck_envelope_ok",
                                relative_path=rel_posix,
                                sha256=file_sha,
                                actual_value="PRESENT",
                            )
                        ],
                    )
                )

        return {
            "relativePath": rel_posix,
            "sha256": file_sha,
            "depth": depth,
            "includes": child_nodes,
        }

    include_tree = _visit(input_file, depth=0, ancestors=(), role="deck")

    # Optional --spec checks.
    if spec is not None:
        present_cards = {entry["keyword"] for entry in card_inventory}
        present_materials = {entry["keyword"] for entry in material_inventory}

        for req_card in spec.get("requiredCards", []):
            norm_card = req_card.strip().upper()
            if norm_card in present_cards:
                checks.append(
                    make_check(
                        f"spec_required_card.{_safe_id_suffix(norm_card)}",
                        Outcome.PASS.value,
                        expected=f"{norm_card} present",
                        actual="PRESENT",
                        reason=f"Required card '{norm_card}' found in resolved deck.",
                        evidence=[make_evidence("spec_card_present", actual_value=norm_card)],
                    )
                )
            else:
                checks.append(
                    make_check(
                        f"spec_required_card.{_safe_id_suffix(norm_card)}",
                        Outcome.FAIL.value,
                        expected=f"{norm_card} present",
                        actual="MISSING",
                        reason=f"Required card '{norm_card}' was not found in resolved deck.",
                        evidence=[make_evidence("spec_card_missing", actual_value=norm_card)],
                    )
                )

        for req_mat in spec.get("expectedMaterials", []):
            norm_mat = req_mat.strip().upper()
            if norm_mat in present_materials:
                checks.append(
                    make_check(
                        f"spec_expected_material.{_safe_id_suffix(norm_mat)}",
                        Outcome.PASS.value,
                        expected=f"{norm_mat} present",
                        actual="PRESENT",
                        reason=f"Expected material card '{norm_mat}' found in resolved deck.",
                        evidence=[make_evidence("spec_material_present", actual_value=norm_mat)],
                    )
                )
            else:
                checks.append(
                    make_check(
                        f"spec_expected_material.{_safe_id_suffix(norm_mat)}",
                        Outcome.FAIL.value,
                        expected=f"{norm_mat} present",
                        actual="MISSING",
                        reason=f"Expected material card '{norm_mat}' was not found in resolved deck.",
                        evidence=[make_evidence("spec_material_missing", actual_value=norm_mat)],
                    )
                )

        for req_param in spec.get("requiredParameters", []):
            norm_card = req_param["card"].strip().upper()
            needle = req_param["contains"]
            lines_for_card = card_raw_lines.get(norm_card, [])
            if any(needle in line for line in lines_for_card):
                checks.append(
                    make_check(
                        f"spec_required_param.{_safe_id_suffix(norm_card)}.{_safe_id_suffix(needle)}",
                        Outcome.PASS.value,
                        expected=f"{norm_card} contains '{needle}'",
                        actual="PRESENT",
                        reason=f"Required parameter token '{needle}' found under '{norm_card}'.",
                        evidence=[make_evidence("spec_param_present", actual_value=needle)],
                    )
                )
            else:
                checks.append(
                    make_check(
                        f"spec_required_param.{_safe_id_suffix(norm_card)}.{_safe_id_suffix(needle)}",
                        Outcome.FAIL.value,
                        expected=f"{norm_card} contains '{needle}'",
                        actual="MISSING",
                        reason=f"Required parameter token '{needle}' not found under '{norm_card}'.",
                        evidence=[make_evidence("spec_param_missing", actual_value=needle)],
                    )
                )

    checks.append(
        make_check(
            "physical_validation",
            Outcome.NOT_RUN.value,
            expected="separate engineering/physics validation outside deck-preflight scope",
            actual=Outcome.NOT_RUN.value,
            reason="Offline deck preflight does not verify full keyword schema, mesh quality, contact, or physics.",
            evidence=[make_evidence("physical_validation_not_run", actual_value=Outcome.NOT_RUN.value)],
        )
    )

    statuses = {chk["status"] for chk in checks}
    if Outcome.FAIL.value in statuses:
        overall_status = Outcome.FAIL.value
    elif Outcome.UNKNOWN.value in statuses:
        overall_status = Outcome.UNKNOWN.value
    else:
        overall_status = Outcome.PASS.value

    metrics = {
        "includeTree": include_tree,
        "cardInventory": card_inventory,
        "materialInventory": material_inventory,
        "notVerified": list(DECK_NOT_VERIFIED),
    }

    return build_result(
        command="deck",
        workflow_stage="deck_preflight",
        overall_status=overall_status,
        solver_status=Outcome.NOT_RUN.value,
        exit_code=exit_code_for_status(overall_status),
        checked_files=[p for p in checked_files if is_safe_relative_posix(p)],
        checks=checks,
        warnings=warnings,
        result_inventory=inventory,
        metrics=metrics,
    )
