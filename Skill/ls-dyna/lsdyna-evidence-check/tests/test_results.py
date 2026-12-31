"""Comprehensive M2 tests for LS-DYNA ASCII result parsing, alignment, and comparison.

All fixtures are explicitly labeled synthetic offline fixtures and do NOT
represent native Ansys LS-DYNA output or experimental validation data.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCHEMA_PATH = SKILL_ROOT / "references" / "evidence-schema.json"
SCRIPT_PATH = SKILL_ROOT / "scripts" / "check.py"
RESULTS_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "results"

ABSOLUTE_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"[A-Za-z]:/"),
    re.compile(r"/Users/"),
    re.compile(r"/home/"),
    re.compile(r"/tmp/"),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\"),
]


def _load_schema() -> dict[str, Any]:
    return json.loads(SCHEMA_PATH.read_text(encoding="utf-8"))


def _validate_ref(value: Any, schema_node: dict[str, Any], root: dict[str, Any], path: str) -> list[str]:
    """Minimal JSON Schema validator covering the constructs in evidence-schema.json."""
    errors: list[str] = []
    if "$ref" in schema_node:
        ref = schema_node["$ref"]
        assert ref.startswith("#/$defs/"), f"Unsupported $ref: {ref}"
        def_name = ref.split("/", 2)[2]
        return _validate_ref(value, root["$defs"][def_name], root, path)

    if "const" in schema_node:
        if value != schema_node["const"] or type(value) is not type(schema_node["const"]):
            if not (isinstance(value, list) and isinstance(schema_node["const"], list) and value == schema_node["const"]):
                errors.append(f"{path}: expected const {schema_node['const']!r}, got {value!r}")
        return errors

    if "enum" in schema_node:
        if value not in schema_node["enum"]:
            errors.append(f"{path}: value {value!r} not in enum {schema_node['enum']!r}")
        return errors

    if "anyOf" in schema_node:
        if not any(not _validate_ref(value, branch, root, path) for branch in schema_node["anyOf"]):
            errors.append(f"{path}: value {value!r} did not match anyOf")
        return errors

    expected_type = schema_node.get("type")
    if isinstance(expected_type, list):
        matched = False
        for t in expected_type:
            if not _check_type(value, t):
                matched = True
                break
        if not matched:
            errors.append(f"{path}: expected one of types {expected_type}, got {type(value).__name__}")
        return errors

    if expected_type is not None:
        type_err = _check_type(value, expected_type)
        if type_err:
            errors.append(f"{path}: {type_err}")
            return errors

    if expected_type == "object":
        required = schema_node.get("required", [])
        for key in required:
            if key not in value:
                errors.append(f"{path}: missing required key {key!r}")
        props = schema_node.get("properties", {})
        if schema_node.get("additionalProperties") is False:
            extra = set(value.keys()) - set(props.keys())
            if extra:
                errors.append(f"{path}: unexpected extra keys {sorted(extra)!r}")
        for key, prop_schema in props.items():
            if key in value:
                errors.extend(_validate_ref(value[key], prop_schema, root, f"{path}.{key}"))

    elif expected_type == "array":
        item_schema = schema_node.get("items")
        if item_schema is not None:
            for idx, item in enumerate(value):
                errors.extend(_validate_ref(item, item_schema, root, f"{path}[{idx}]"))
        if schema_node.get("uniqueItems"):
            serialized = [json.dumps(item, sort_keys=True) for item in value]
            if len(serialized) != len(set(serialized)):
                errors.append(f"{path}: array items must be unique")

    elif expected_type == "string":
        pattern = schema_node.get("pattern")
        if pattern and re.search(pattern, value) is None:
            errors.append(f"{path}: string {value!r} does not match pattern {pattern!r}")

    elif expected_type == "integer":
        minimum = schema_node.get("minimum")
        if minimum is not None and value < minimum:
            errors.append(f"{path}: integer {value} < minimum {minimum}")

    return errors


def _check_type(value: Any, expected: str) -> str | None:
    if expected == "object":
        return None if isinstance(value, dict) else f"expected object, got {type(value).__name__}"
    if expected == "array":
        return None if isinstance(value, list) else f"expected array, got {type(value).__name__}"
    if expected == "string":
        return None if isinstance(value, str) else f"expected string, got {type(value).__name__}"
    if expected == "integer":
        return None if (isinstance(value, int) and not isinstance(value, bool)) else f"expected integer, got {type(value).__name__}"
    if expected == "number":
        return None if (isinstance(value, (int, float)) and not isinstance(value, bool)) else f"expected number, got {type(value).__name__}"
    if expected == "boolean":
        return None if isinstance(value, bool) else f"expected boolean, got {type(value).__name__}"
    if expected == "null":
        return None if value is None else f"expected null, got {type(value).__name__}"
    return f"unsupported type {expected}"


def _assert_no_absolute_paths(payload_text: str, *paths: Path) -> list[str]:
    found: list[str] = []
    for pat in ABSOLUTE_PATH_PATTERNS:
        m = pat.search(payload_text)
        if m:
            found.append(f"matched {pat.pattern!r}: {m.group(0)!r}")
    for p in paths:
        for token in (str(p), p.as_posix(), str(p.parent), p.parent.as_posix()):
            if token and token in payload_text:
                found.append(f"leaked path token: {token!r}")
    return found


def _snapshot_tree(root: Path) -> dict[str, str]:
    snap: dict[str, str] = {}
    for entry in sorted(root.rglob("*")):
        rel = entry.relative_to(root).as_posix()
        if entry.is_dir():
            snap[rel] = "<DIR>"
        elif entry.is_file():
            snap[rel] = hashlib.sha256(entry.read_bytes()).hexdigest()
    return snap


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    cmd = [sys.executable, "-B", str(SCRIPT_PATH), *args]
    return subprocess.run(cmd, capture_output=True, text=True, check=False)


def _find_check(payload: dict[str, Any], check_id: str) -> dict[str, Any]:
    for item in payload["checks"]:
        if item["id"] == check_id:
            return item
    raise AssertionError(f"Check {check_id!r} not found in {[c['id'] for c in payload['checks']]}")


def _base_units() -> dict[str, str]:
    return {"time": "ms", "energy": "N*mm", "displacement": "mm", "force": "N"}


class ResultsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = _load_schema()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lsdyna_results_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))
        self.run_dir = self.temp_dir / "run"
        self.run_dir.mkdir()
        self.spec_path = self.temp_dir / "spec.json"

    def _copy_elastic_fixtures(self) -> None:
        for name in (
            "glstat_elastic.txt",
            "nodout_elastic.txt",
            "bndout_elastic.txt",
            "reference_force_disp.csv",
        ):
            shutil.copyfile(RESULTS_FIXTURES / name, self.run_dir / name)

    def _write_spec(self, spec: dict[str, Any]) -> Path:
        self.spec_path.write_text(json.dumps(spec, indent=2), encoding="utf-8")
        return self.spec_path

    def _invoke(self, spec: dict[str, Any], extra_args: list[str] | None = None) -> tuple[subprocess.CompletedProcess[str], dict[str, Any]]:
        self._write_spec(spec)
        args = ["results", "--run-dir", str(self.run_dir), "--spec", str(self.spec_path), "--json"]
        if extra_args:
            args.extend(extra_args)
        res = _run_cli(*args)
        self.assertTrue(res.stdout.strip(), f"Empty stdout, rc={res.returncode}, stderr={res.stderr!r}")
        payload = json.loads(res.stdout)
        return res, payload

    # ------------------------------------------------------------------
    # 1. Hand-calculated GLSTAT elastic fixture
    # ------------------------------------------------------------------
    def test_glstat_elastic_pass_with_explicit_thresholds(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_elastic.txt",
                "energyRatioMin": 0.99,
                "energyRatioMax": 1.01,
                "maxHourglassToInternalRatio": 0.02,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        self.assertEqual(payload["command"], "results")
        self.assertEqual(payload["workflowStage"], "results_evidence_check")
        self.assertEqual(payload["overallStatus"], "PASS")
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")
        self.assertEqual(payload["exitCode"], 0)

        errors = _validate_ref(payload, self.schema, self.schema, "$")
        self.assertEqual(errors, [], f"Schema errors: {errors}")

        energy_chk = _find_check(payload, "glstat_energy_ratio")
        self.assertEqual(energy_chk["status"], "PASS")
        self.assertAlmostEqual(float(energy_chk["actual"]), 1.0, places=9)

        hg_chk = _find_check(payload, "glstat_hourglass_ratio")
        self.assertEqual(hg_chk["status"], "PASS")
        self.assertAlmostEqual(float(hg_chk["actual"]), 0.01, places=9)

        pv_chk = _find_check(payload, "physical_validation")
        self.assertEqual(pv_chk["status"], "NOT_RUN")

        # Verify zero-denominator step at t=0 was separated from active t>0 steps
        metrics = payload["metrics"]["glstat"]
        self.assertEqual(metrics["stepCount"], 5)
        self.assertEqual(metrics["zeroDenominatorSteps"], 1)
        self.assertEqual(metrics["activeEnergyRatioSteps"], 4)
        self.assertAlmostEqual(metrics["energyRatioMin"], 1.0, places=9)
        self.assertAlmostEqual(metrics["energyRatioMax"], 1.0, places=9)
        self.assertAlmostEqual(metrics["maxHourglassToInternalRatio"], 0.01, places=9)
        self.assertIn("total_energy / (initial_total_energy + external_work)", metrics["energyRatioFormula"])

        leaks = _assert_no_absolute_paths(res.stdout + res.stderr, self.run_dir, self.spec_path)
        self.assertEqual(leaks, [], f"Absolute path leaks: {leaks}")

    # ------------------------------------------------------------------
    # 2. GLSTAT without user thresholds (no invented universal 5%/10%)
    # ------------------------------------------------------------------
    def test_glstat_without_thresholds_does_not_invent_pass_fail(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_elastic.txt",
            },
        }
        res, payload = self._invoke(spec)
        # No fabricated threshold pass/fail certification
        self.assertIn(res.returncode, (0, 3))
        energy_chk = _find_check(payload, "glstat_energy_ratio")
        self.assertEqual(energy_chk["status"], "NOT_RUN")
        hg_chk = _find_check(payload, "glstat_hourglass_ratio")
        self.assertEqual(hg_chk["status"], "NOT_RUN")
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")

        # Still reports exact observed values
        metrics = payload["metrics"]["glstat"]
        self.assertAlmostEqual(metrics["energyRatioMax"], 1.0, places=9)
        self.assertAlmostEqual(metrics["maxHourglassToInternalRatio"], 0.01, places=9)

    # ------------------------------------------------------------------
    # 3. GLSTAT negative cases
    # ------------------------------------------------------------------
    def test_glstat_missing_hourglass_field_when_requested_is_unknown(self) -> None:
        (self.run_dir / "glstat_no_hg.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   0.00000E+00\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   0.00000E+00\n"
            " time...........................   1.00000E+00\n"
            " internal energy................   1.00000E+02\n"
            " external work..................   1.00000E+02\n"
            " total energy...................   1.00000E+02\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_no_hg.txt",
                "maxHourglassToInternalRatio": 0.05,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")
        hg_chk = _find_check(payload, "glstat_hourglass_ratio")
        self.assertEqual(hg_chk["status"], "UNKNOWN")

    def test_glstat_all_zero_denominator_is_unknown_no_crash(self) -> None:
        (self.run_dir / "glstat_zero.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   0.00000E+00\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   0.00000E+00\n"
            " time...........................   1.00000E+00\n"
            " internal energy................   0.00000E+00\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   0.00000E+00\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_zero.txt",
                "energyRatioMin": 0.99,
                "energyRatioMax": 1.01,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")
        chk = _find_check(payload, "glstat_energy_ratio")
        self.assertEqual(chk["status"], "UNKNOWN")

    def test_glstat_negative_external_work_denominator_cancellation_is_unknown(self) -> None:
        (self.run_dir / "glstat_neg_w.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   1.00000E+02\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   1.00000E+02\n"
            " time...........................   1.00000E+00\n"
            " internal energy................   5.00000E+01\n"
            " external work..................  -1.00000E+02\n"
            " total energy...................   5.00000E+01\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_neg_w.txt",
                "energyRatioMin": 0.95,
                "energyRatioMax": 1.05,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")
        chk = _find_check(payload, "glstat_energy_ratio")
        self.assertEqual(chk["status"], "UNKNOWN")

    def test_glstat_energy_ratio_exceeds_threshold_fails(self) -> None:
        (self.run_dir / "glstat_bad_ratio.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   0.00000E+00\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   0.00000E+00\n"
            " time...........................   1.00000E+00\n"
            " internal energy................   1.20000E+02\n"
            " external work..................   1.00000E+02\n"
            " total energy...................   1.20000E+02\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "glstat": {
                "file": "glstat_bad_ratio.txt",
                "energyRatioMin": 0.98,
                "energyRatioMax": 1.02,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        chk = _find_check(payload, "glstat_energy_ratio")
        self.assertEqual(chk["status"], "FAIL")

    def test_glstat_nan_or_inf_fails(self) -> None:
        for bad_val in ("NaN", "Inf", "-Infinity"):
            with self.subTest(bad_val=bad_val):
                (self.run_dir / "glstat_nan.txt").write_text(
                    " time...........................   0.00000E+00\n"
                    f" internal energy................   {bad_val}\n"
                    " external work..................   0.00000E+00\n"
                    " total energy...................   0.00000E+00\n",
                    encoding="utf-8",
                )
                spec = {"units": _base_units(), "glstat": {"file": "glstat_nan.txt"}}
                res, payload = self._invoke(spec)
                self.assertEqual(res.returncode, 1, msg=res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")

    def test_glstat_non_monotonic_timestamps_fails(self) -> None:
        (self.run_dir / "glstat_dec.txt").write_text(
            " time...........................   0.50000E+00\n"
            " internal energy................   1.00000E+02\n"
            " external work..................   1.00000E+02\n"
            " total energy...................   1.00000E+02\n"
            " time...........................   0.25000E+00\n"
            " internal energy................   5.00000E+01\n"
            " external work..................   5.00000E+01\n"
            " total energy...................   5.00000E+01\n",
            encoding="utf-8",
        )
        spec = {"units": _base_units(), "glstat": {"file": "glstat_dec.txt"}}
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    def test_glstat_duplicate_timestamps_fails(self) -> None:
        (self.run_dir / "glstat_dup.txt").write_text(
            " time...........................   0.50000E+00\n"
            " internal energy................   1.00000E+02\n"
            " external work..................   1.00000E+02\n"
            " total energy...................   1.00000E+02\n"
            " time...........................   0.50000E+00\n"
            " internal energy................   1.00000E+02\n"
            " external work..................   1.00000E+02\n"
            " total energy...................   1.00000E+02\n",
            encoding="utf-8",
        )
        spec = {"units": _base_units(), "glstat": {"file": "glstat_dup.txt"}}
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    def test_glstat_missing_required_energy_column_is_unknown(self) -> None:
        (self.run_dir / "glstat_missing_col.txt").write_text(
            " time...........................   0.00000E+00\n"
            " kinetic energy.................   0.00000E+00\n"
            " time...........................   1.00000E+00\n"
            " kinetic energy.................   1.00000E+01\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "glstat": {"file": "glstat_missing_col.txt", "energyRatioMin": 0.99, "energyRatioMax": 1.01},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")

    def test_glstat_malformed_numeric_line_fails_closed(self) -> None:
        (self.run_dir / "glstat_bad_num.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   not_a_number\n"
            " external work..................   0.00000E+00\n"
            " total energy...................   0.00000E+00\n",
            encoding="utf-8",
        )
        spec = {"units": _base_units(), "glstat": {"file": "glstat_bad_num.txt"}}
        res, payload = self._invoke(spec)
        self.assertIn(res.returncode, (1, 3))
        self.assertNotEqual(payload["overallStatus"], "PASS")

    def test_binary_unrecognized_file_is_unknown_and_preserves_sha256(self) -> None:
        raw = b"\x00\x01\x02\x03BINOUT\xff\xfe\xfd"
        (self.run_dir / "binout").write_bytes(raw)
        expected_sha = hashlib.sha256(raw).hexdigest()
        spec = {"units": _base_units(), "glstat": {"file": "binout"}}
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")
        inv = [e for e in payload["resultInventory"] if e["relativePath"] == "binout"]
        self.assertEqual(len(inv), 1)
        self.assertEqual(inv[0]["sha256"], expected_sha)

    # ------------------------------------------------------------------
    # 4. NODOUT & BNDOUT exact ID matching + header-driven columns
    # ------------------------------------------------------------------
    def test_nodout_and_bndout_exact_id_matching(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "PASS")

        nod_metrics = payload["metrics"]["nodout"]
        self.assertEqual(nod_metrics["values"], [0.0, 0.5, 1.0, 1.5, 2.0])
        self.assertEqual(nod_metrics["nodeId"], 101)

        bnd_metrics = payload["metrics"]["bndout"]
        self.assertEqual(bnd_metrics["values"], [0.0, 500.0, 1000.0, 1500.0, 2000.0])
        self.assertEqual(bnd_metrics["boundaryId"], 1)

        # Also check node 10 returns 99.0 (NOT 101's value)
        spec_10 = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 10, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 11, "channel": "x_force"},
        }
        res_10, payload_10 = self._invoke(spec_10)
        self.assertEqual(res_10.returncode, 0, msg=res_10.stdout)
        self.assertEqual(payload_10["metrics"]["nodout"]["values"], [0.0, 99.0, 99.0, 99.0, 99.0])
        self.assertEqual(payload_10["metrics"]["bndout"]["values"], [0.0, 9999.0, 9999.0, 9999.0, 9999.0])

    def test_nodout_missing_node_id_fails(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 999, "channel": "x_disp"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    def test_bndout_missing_boundary_id_fails(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 99, "channel": "x_force"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    def test_nodout_missing_channel_column_fails_closed(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_vel"},
        }
        res, payload = self._invoke(spec)
        self.assertIn(res.returncode, (1, 3))
        self.assertNotEqual(payload["overallStatus"], "PASS")

    def test_nodout_shuffled_columns_parsed_by_header_name(self) -> None:
        (self.run_dir / "nodout_shuffled.txt").write_text(
            " nodal print out for time step 1 ( at time 0.00000E+00 )\n"
            "  nodal point   z-disp       y-disp       x-disp\n"
            "          101   9.00000E+00  8.00000E+00  0.00000E+00\n"
            " nodal print out for time step 2 ( at time 1.00000E+00 )\n"
            "  nodal point   z-disp       y-disp       x-disp\n"
            "          101   9.00000E+00  8.00000E+00  2.00000E+00\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_shuffled.txt", "nodeId": 101, "channel": "x_disp"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        self.assertEqual(payload["metrics"]["nodout"]["values"], [0.0, 2.0])

    def test_nodout_and_bndout_invalid_data_fails_closed(self) -> None:
        cases = {
            "non_monotonic": (
                " nodal print out for time step 1 ( at time 1.0 )\n"
                "  nodal point   x-disp\n"
                "          101   1.0\n"
                " nodal print out for time step 2 ( at time 0.5 )\n"
                "  nodal point   x-disp\n"
                "          101   0.5\n"
            ),
            "duplicate_time": (
                " nodal print out for time step 1 ( at time 0.5 )\n"
                "  nodal point   x-disp\n"
                "          101   0.5\n"
                " nodal print out for time step 2 ( at time 0.5 )\n"
                "  nodal point   x-disp\n"
                "          101   0.6\n"
            ),
            "nan_value": (
                " nodal print out for time step 1 ( at time 0.0 )\n"
                "  nodal point   x-disp\n"
                "          101   NaN\n"
            ),
            "malformed_row": (
                " nodal print out for time step 1 ( at time 0.0 )\n"
                "  nodal point   x-disp\n"
                "          101   bad_val\n"
            ),
        }
        for name, content in cases.items():
            with self.subTest(case=name):
                fname = f"nodout_{name}.txt"
                (self.run_dir / fname).write_text(content, encoding="utf-8")
                spec = {
                    "units": _base_units(),
                    "nodout": {"file": fname, "nodeId": 101, "channel": "x_disp"},
                }
                res, payload = self._invoke(spec)
                self.assertEqual(res.returncode, 1, msg=f"{name}: {res.stdout}")
                self.assertEqual(payload["overallStatus"], "FAIL")

    # ------------------------------------------------------------------
    # 5. Time alignment, linear interpolation, extrapolation refusal, units
    # ------------------------------------------------------------------
    def test_exact_timestamp_pairing_force_displacement(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "pairing": {"alignmentMethod": "exact"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        pair = payload["metrics"]["pairing"]
        self.assertEqual(pair["alignmentMethod"], "exact")
        self.assertEqual(pair["extrapolated"], False)
        self.assertEqual(pair["pointCount"], 5)
        self.assertEqual(pair["displacement"], [0.0, 0.5, 1.0, 1.5, 2.0])
        self.assertEqual(pair["force"], [0.0, 500.0, 1000.0, 1500.0, 2000.0])

    def test_timestamp_mismatch_without_interpolation_fails(self) -> None:
        self._copy_elastic_fixtures()
        (self.run_dir / "bndout_offset.txt").write_text(
            " boundary condition forces at time =  0.0\n"
            "  bc id         x-force\n"
            "            1   0.0\n"
            " boundary condition forces at time =  0.5\n"
            "  bc id         x-force\n"
            "            1   1000.0\n"
            " boundary condition forces at time =  1.0\n"
            "  bc id         x-force\n"
            "            1   2000.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_offset.txt", "boundaryId": 1, "channel": "x_force"},
            "pairing": {"alignmentMethod": "exact"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    def test_linear_interpolation_within_overlap_support(self) -> None:
        self._copy_elastic_fixtures()
        # bndout only has t = [0.0, 0.5, 1.0]; nodout has [0.0, 0.25, 0.5, 0.75, 1.0]
        # Linear interpolation gives exact F = [0, 500, 1000, 1500, 2000]
        (self.run_dir / "bndout_coarse.txt").write_text(
            " boundary condition forces at time =  0.0\n"
            "  bc id         x-force\n"
            "            1   0.0\n"
            " boundary condition forces at time =  0.5\n"
            "  bc id         x-force\n"
            "            1   1000.0\n"
            " boundary condition forces at time =  1.0\n"
            "  bc id         x-force\n"
            "            1   2000.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_coarse.txt", "boundaryId": 1, "channel": "x_force"},
            "pairing": {"alignmentMethod": "linear_interpolation"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        pair = payload["metrics"]["pairing"]
        self.assertEqual(pair["alignmentMethod"], "linear_interpolation")
        self.assertEqual(pair["extrapolated"], False)
        self.assertEqual(pair["overlapStart"], 0.0)
        self.assertEqual(pair["overlapEnd"], 1.0)
        self.assertEqual(pair["force"], [0.0, 500.0, 1000.0, 1500.0, 2000.0])

    def test_interpolation_refuses_extrapolation_outside_support(self) -> None:
        self._copy_elastic_fixtures()
        # bndout ends at t=0.5 while nodout runs to t=1.0 -> must refuse extrapolation
        (self.run_dir / "bndout_short.txt").write_text(
            " boundary condition forces at time =  0.0\n"
            "  bc id         x-force\n"
            "            1   0.0\n"
            " boundary condition forces at time =  0.5\n"
            "  bc id         x-force\n"
            "            1   1000.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_short.txt", "boundaryId": 1, "channel": "x_force"},
            "pairing": {"alignmentMethod": "linear_interpolation"},
        }
        res, payload = self._invoke(spec)
        self.assertIn(res.returncode, (1, 3))
        self.assertNotEqual(payload["overallStatus"], "PASS")

    def test_missing_units_in_spec_returns_exit_2(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "glstat": {"file": "glstat_elastic.txt"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 2, msg=res.stdout)
        self.assertEqual(payload["exitCode"], 2)
        leaks = _assert_no_absolute_paths(res.stdout + res.stderr, self.run_dir, self.spec_path)
        self.assertEqual(leaks, [], f"Absolute path leaks: {leaks}")

    def test_incompatible_reference_units_fails(self) -> None:
        self._copy_elastic_fixtures()
        (self.run_dir / "ref_kn.csv").write_text(
            "# unit_time=ms unit_displacement=mm unit_force=kN\n"
            "time,displacement,force\n"
            "0.0,0.0,0.0\n"
            "0.5,1.0,1.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "reference": {"file": "ref_kn.csv"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")

    # ------------------------------------------------------------------
    # 6. Reference comparison & optional CSV export
    # ------------------------------------------------------------------
    def test_reference_comparison_exact_match(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "reference": {
                "file": "reference_force_disp.csv",
                "maxRmse": 0.01,
                "maxMae": 0.01,
                "maxAbsError": 0.01,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 0, msg=res.stdout)
        comp = payload["metrics"]["comparison"]
        self.assertAlmostEqual(comp["rmse"], 0.0, places=9)
        self.assertAlmostEqual(comp["mae"], 0.0, places=9)
        self.assertAlmostEqual(comp["maxAbsError"], 0.0, places=9)
        self.assertAlmostEqual(comp["peakDiff"], 0.0, places=9)
        self.assertAlmostEqual(comp["peakTimeDiff"], 0.0, places=9)
        self.assertNotIn("iso18571", json.dumps(comp).lower())
        self.assertNotIn("iso 18571", comp.get("method", "").lower())

    def test_reference_comparison_perturbed_metrics_and_tolerance_fail(self) -> None:
        self._copy_elastic_fixtures()
        # Perturb ref force: [0, 500, 1010, 1500, 1980]
        # errors = [0, 0, -10, 0, +20]
        # MAE = (0+0+10+0+20)/5 = 6.0
        # RMSE = sqrt((0+0+100+0+400)/5) = sqrt(100) = 10.0
        # maxAbsError = 20.0
        # sim peak = 2000 at t=1.0; ref peak = 1980 at t=1.0 -> peakDiff = 20.0, peakTimeDiff = 0.0
        (self.run_dir / "ref_perturbed.csv").write_text(
            "# SYNTHETIC OFFLINE FIXTURE\n"
            "# unit_time=ms unit_displacement=mm unit_force=N\n"
            "time,displacement,force\n"
            "0.0,0.0,0.0\n"
            "0.25,0.5,500.0\n"
            "0.5,1.0,1010.0\n"
            "0.75,1.5,1500.0\n"
            "1.0,2.0,1980.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "reference": {
                "file": "ref_perturbed.csv",
                "maxRmse": 5.0,
                "maxMae": 10.0,
                "maxAbsError": 25.0,
            },
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        comp = payload["metrics"]["comparison"]
        self.assertAlmostEqual(comp["rmse"], 10.0, places=9)
        self.assertAlmostEqual(comp["mae"], 6.0, places=9)
        self.assertAlmostEqual(comp["maxAbsError"], 20.0, places=9)
        self.assertAlmostEqual(comp["peakDiff"], 20.0, places=9)
        self.assertAlmostEqual(comp["peakTimeDiff"], 0.0, places=9)
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")

    def test_optional_export_csv_and_read_only_without_flag(self) -> None:
        self._copy_elastic_fixtures()
        before = _snapshot_tree(self.run_dir)
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "pairing": {"alignmentMethod": "exact"},
        }
        res_ro, _ = self._invoke(spec)
        self.assertEqual(res_ro.returncode, 0, msg=res_ro.stdout)
        after = _snapshot_tree(self.run_dir)
        self.assertEqual(before, after, "Must not write inside run-dir when --export-csv is omitted")

        out_csv = self.temp_dir / "exported.csv"
        res_exp, payload_exp = self._invoke(spec, extra_args=["--export-csv", str(out_csv)])
        self.assertEqual(res_exp.returncode, 0, msg=res_exp.stdout)
        self.assertTrue(out_csv.exists())
        csv_text = out_csv.read_text(encoding="utf-8")
        self.assertIn("unit_time=ms", csv_text)
        self.assertIn("unit_displacement=mm", csv_text)
        self.assertIn("unit_force=N", csv_text)
        self.assertIn("time,displacement,force", csv_text)
        self.assertIn("1.0,2.0,2000.0", csv_text)
        leaks = _assert_no_absolute_paths(res_exp.stdout + res_exp.stderr, out_csv, self.run_dir, self.spec_path)
        self.assertEqual(leaks, [], f"Absolute path leaks with --export-csv: {leaks}")
        self.assertEqual(_snapshot_tree(self.run_dir), before)

    # ------------------------------------------------------------------
    # 7. Security & resource bounds
    # ------------------------------------------------------------------
    def test_path_traversal_in_spec_rejected(self) -> None:
        outside = self.temp_dir / "outside_glstat.txt"
        outside.write_text("time... 0.0\n", encoding="utf-8")
        spec = {
            "units": _base_units(),
            "glstat": {"file": "../outside_glstat.txt"},
        }
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        sec_checks = [c for c in payload["checks"] if "security" in c["id"]]
        self.assertTrue(sec_checks, f"Expected security_boundary check in {payload['checks']}")
        leaks = _assert_no_absolute_paths(res.stdout + res.stderr, self.run_dir, self.spec_path, outside)
        self.assertEqual(leaks, [], f"Absolute path leaks: {leaks}")

    def test_file_size_limit_returns_unknown(self) -> None:
        self._copy_elastic_fixtures()
        spec = {
            "units": _base_units(),
            "glstat": {"file": "glstat_elastic.txt"},
        }
        res, payload = self._invoke(spec, extra_args=["--max-file-bytes", "64"])
        self.assertEqual(res.returncode, 3, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "UNKNOWN")

    # ------------------------------------------------------------------
    # 8. Review hardening edge cases
    # ------------------------------------------------------------------
    def test_reference_missing_explicit_units_fails_closed(self) -> None:
        self._copy_elastic_fixtures()
        (self.run_dir / "ref_no_units.csv").write_text(
            "time,displacement,force\n"
            "0.0,0.0,0.0\n"
            "0.25,0.5,500.0\n"
            "0.5,1.0,1000.0\n"
            "0.75,1.5,1500.0\n"
            "1.0,2.0,2000.0\n",
            encoding="utf-8",
        )
        spec = {
            "units": _base_units(),
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "reference": {"file": "ref_no_units.csv", "maxRmse": 1.0},
        }
        res, payload = self._invoke(spec)
        self.assertIn(res.returncode, (1, 3), msg=res.stdout)
        self.assertNotEqual(payload["overallStatus"], "PASS")
        unit_chk = _find_check(payload, "reference_units")
        self.assertIn(unit_chk["status"], ("FAIL", "UNKNOWN"))

        # Also fail closed when spec.units omits 'force' or 'time'
        spec_missing_force = {
            "units": {"time": "ms", "displacement": "mm"},
            "nodout": {"file": "nodout_elastic.txt", "nodeId": 101, "channel": "x_disp"},
            "bndout": {"file": "bndout_elastic.txt", "boundaryId": 1, "channel": "x_force"},
            "reference": {"file": "reference_force_disp.csv", "maxRmse": 1.0},
        }
        res2, payload2 = self._invoke(spec_missing_force)
        self.assertIn(res2.returncode, (1, 3), msg=res2.stdout)
        self.assertNotEqual(payload2["overallStatus"], "PASS")
        unit_chk2 = _find_check(payload2, "reference_units")
        self.assertIn(unit_chk2["status"], ("FAIL", "UNKNOWN"))

    def test_glstat_malformed_multi_token_numeric_line_fails_closed(self) -> None:
        (self.run_dir / "glstat_extra_token.txt").write_text(
            " time...........................   0.00000E+00\n"
            " internal energy................   1.23 extra_junk\n"
            " external work..................   1.23\n"
            " total energy...................   1.23\n",
            encoding="utf-8",
        )
        spec = {"units": _base_units(), "glstat": {"file": "glstat_extra_token.txt"}}
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        chk = _find_check(payload, "glstat_parse")
        self.assertEqual(chk["status"], "FAIL")
        self.assertEqual(chk["evidence"][0]["line"], 2)
        self.assertIn("extra_junk", chk["evidence"][0]["excerpt"])

    def test_glstat_energy_before_first_time_fails_closed(self) -> None:
        (self.run_dir / "glstat_pre_time.txt").write_text(
            " internal energy................   1.23\n"
            " time...........................   0.00000E+00\n"
            " internal energy................   1.23\n"
            " external work..................   1.23\n"
            " total energy...................   1.23\n",
            encoding="utf-8",
        )
        spec = {"units": _base_units(), "glstat": {"file": "glstat_pre_time.txt"}}
        res, payload = self._invoke(spec)
        self.assertEqual(res.returncode, 1, msg=res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        chk = _find_check(payload, "glstat_parse")
        self.assertEqual(chk["status"], "FAIL")
        self.assertEqual(chk["evidence"][0]["line"], 1)

    def test_cli_results_invalid_flag_reports_command_results(self) -> None:
        res = _run_cli("results", "--bad-flag")
        self.assertEqual(res.returncode, 2, msg=res.stdout)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["command"], "results")
        self.assertEqual(payload["workflowStage"], "cli_argument_validation")
        self.assertEqual(payload["exitCode"], 2)
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")


if __name__ == "__main__":
    unittest.main()
