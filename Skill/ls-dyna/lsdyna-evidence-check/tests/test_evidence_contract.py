"""Contract and CLI interface tests for lsdyna-evidence-check (M1)."""

from __future__ import annotations

import hashlib
import json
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
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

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
    """Minimal JSON Schema validator covering the exact constructs in evidence-schema.json."""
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


def _assert_no_absolute_paths(payload_text: str, run_dir: Path | None = None) -> list[str]:
    found: list[str] = []
    for pat in ABSOLUTE_PATH_PATTERNS:
        m = pat.search(payload_text)
        if m:
            found.append(f"matched {pat.pattern!r}: {m.group(0)!r}")
    if run_dir is not None:
        raw = str(run_dir)
        posix = run_dir.as_posix()
        name_parent = str(run_dir.parent)
        for token in (raw, posix, name_parent, run_dir.parent.as_posix()):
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


class EvidenceContractTests(unittest.TestCase):
    def setUp(self) -> None:
        self.schema = _load_schema()
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lsdyna_contract_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))

    def _populate_normal(self, target: Path) -> None:
        target.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(FIXTURES_DIR / "normal.txt", target / "d3hsp")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", target / "messag")

    def test_schema_conformance_and_determinism(self) -> None:
        run_dir = self.temp_dir / "run_ok"
        self._populate_normal(run_dir)

        res1 = _run_cli("job", "--run-dir", str(run_dir), "--json")
        res2 = _run_cli("job", "--run-dir", str(run_dir), "--json")

        self.assertEqual(res1.returncode, 0, msg=res1.stderr)
        self.assertEqual(res2.returncode, 0, msg=res2.stderr)
        self.assertEqual(res1.stdout, res2.stdout, "Output JSON must be byte-for-byte deterministic")
        self.assertEqual(res1.stderr, "")

        payload = json.loads(res1.stdout)
        errors = _validate_ref(payload, self.schema, self.schema, "$")
        self.assertEqual(errors, [], f"Schema validation errors: {errors}")

        leaks = _assert_no_absolute_paths(res1.stdout + res1.stderr, run_dir)
        self.assertEqual(leaks, [], f"Absolute path leaks: {leaks}")

    def test_no_absolute_paths_in_excerpt_from_log_line(self) -> None:
        run_dir = self.temp_dir / "run_abs_excerpt"
        run_dir.mkdir()
        (run_dir / "messag").write_text(
            "*** WARNING 30131 (INI+131) reading C:\\Users\\alice\\secret\\mesh.k and /home/alice/run.k\n"
            "  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        res = _run_cli("job", "--run-dir", str(run_dir), "--json")
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        leaks = _assert_no_absolute_paths(res.stdout + res.stderr, run_dir)
        self.assertEqual(leaks, [], f"Absolute path leaks in log excerpt: {leaks}")
        self.assertNotIn("alice", res.stdout)

        payload = json.loads(res.stdout)
        errors = _validate_ref(payload, self.schema, self.schema, "$")
        self.assertEqual(errors, [], f"Schema validation errors: {errors}")

    def test_read_only_guarantee(self) -> None:
        run_dir = self.temp_dir / "run_ro"
        self._populate_normal(run_dir)
        before = _snapshot_tree(run_dir)

        res = _run_cli("job", "--run-dir", str(run_dir), "--json")
        self.assertEqual(res.returncode, 0, msg=res.stderr)

        after = _snapshot_tree(run_dir)
        self.assertEqual(before, after, "Checker must never modify or create files inside run-dir")

    def test_cli_help_exit_zero(self) -> None:
        res = _run_cli("--help")
        self.assertEqual(res.returncode, 0)
        self.assertIn("job", res.stdout)

        res_job = _run_cli("job", "--help")
        self.assertEqual(res_job.returncode, 0)
        self.assertIn("--run-dir", res_job.stdout)
        self.assertIn("--expected-mpp-ranks", res_job.stdout)
        self.assertIn("--required-log", res_job.stdout)
        self.assertIn("--expected-output", res_job.stdout)

    def test_cli_usage_errors_return_exit_2_and_safe_json(self) -> None:
        missing_dir = self.temp_dir / "does_not_exist"
        cases = [
            ("job", "--json"),
            ("job", "--run-dir", str(missing_dir), "--json"),
            ("job", "--run-dir", str(self.temp_dir), "--expected-mpp-ranks", "0", "--json"),
            ("job", "--run-dir", str(self.temp_dir), "--expected-mpp-ranks", "-1", "--json"),
            ("job", "--run-dir", str(self.temp_dir), "--unknown-flag", "--json"),
        ]
        for args in cases:
            with self.subTest(args=args):
                res = _run_cli(*args)
                self.assertEqual(res.returncode, 2, msg=f"stdout={res.stdout!r} stderr={res.stderr!r}")
                raw = res.stdout.strip()
                self.assertTrue(raw, f"Expected JSON on stdout for {args}, stderr={res.stderr!r}")
                payload = json.loads(raw)
                self.assertEqual(payload["schemaVersion"], "1.0.0")
                self.assertEqual(payload["tool"], "lsdyna-evidence-check")
                self.assertEqual(payload["workflowStage"], "cli_argument_validation")
                self.assertEqual(payload["solverStatus"], "NOT_RUN")
                self.assertEqual(payload["physicalValidation"], "NOT_RUN")
                self.assertEqual(payload["exitCode"], 2)
                leaks = _assert_no_absolute_paths(res.stdout + res.stderr, missing_dir)
                self.assertEqual(leaks, [], f"Absolute path leaks on exit 2: {leaks}")

    def test_default_output_is_json_even_without_json_flag(self) -> None:
        run_dir = self.temp_dir / "run_default_fmt"
        self._populate_normal(run_dir)
        res = _run_cli("job", "--run-dir", str(run_dir))
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["overallStatus"], "PASS")
        self.assertEqual(payload["exitCode"], 0)

    def test_check_py_runs_directly_without_pythonpath(self) -> None:
        run_dir = self.temp_dir / "run_direct"
        self._populate_normal(run_dir)
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        res = subprocess.run(
            [sys.executable, "-B", str(SCRIPT_PATH), "job", "--run-dir", str(run_dir), "--json"],
            capture_output=True,
            text=True,
            env=env,
            cwd=str(self.temp_dir),
            check=False,
        )
        self.assertEqual(res.returncode, 0, msg=res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["overallStatus"], "PASS")


if __name__ == "__main__":
    unittest.main()
