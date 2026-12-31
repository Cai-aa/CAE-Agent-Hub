"""Offline tests for LS-DYNA keyword deck preflight checker (M3)."""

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
DECK_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "deck"

ABSOLUTE_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"[A-Za-z]:/"),
    re.compile(r"/Users/"),
    re.compile(r"/home/"),
    re.compile(r"/tmp/"),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\"),
]


def _assert_no_absolute_paths(payload_text: str, run_dir: Path | None = None) -> list[str]:
    found: list[str] = []
    for pat in ABSOLUTE_PATH_PATTERNS:
        m = pat.search(payload_text)
        if m:
            found.append(f"matched {pat.pattern!r}: {m.group(0)!r}")
    if run_dir is not None:
        for token in (str(run_dir), run_dir.as_posix(), str(run_dir.parent), run_dir.parent.as_posix()):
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


class DeckPreflightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lsdyna_deck_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))

    def _copy_fixtures(self, dest: Path) -> None:
        shutil.copytree(DECK_FIXTURES_DIR, dest, dirs_exist_ok=True)

    def test_valid_main_deck_with_nested_include(self) -> None:
        run_dir = self.temp_dir / "valid_deck"
        self._copy_fixtures(run_dir)
        before = _snapshot_tree(run_dir)

        res1 = _run_cli("deck", "--run-dir", str(run_dir), "--input", "main.k", "--json")
        res2 = _run_cli("deck", "--run-dir", str(run_dir), "--input", "main.k", "--json")

        self.assertEqual(res1.returncode, 0, msg=res1.stdout + res1.stderr)
        self.assertEqual(res1.stdout, res2.stdout, "Deck preflight output must be deterministic")
        self.assertEqual(before, _snapshot_tree(run_dir), "Deck preflight must be strictly read-only")
        self.assertEqual(_assert_no_absolute_paths(res1.stdout + res1.stderr, run_dir), [])

        payload = json.loads(res1.stdout)
        self.assertEqual(payload["schemaVersion"], "1.0.0")
        self.assertEqual(payload["tool"], "lsdyna-evidence-check")
        self.assertEqual(payload["command"], "deck")
        self.assertEqual(payload["workflowStage"], "deck_preflight")
        self.assertEqual(payload["overallStatus"], "PASS")
        self.assertEqual(payload["solverStatus"], "NOT_RUN")
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")
        self.assertEqual(payload["exitCode"], 0)

        # Scope & checkedFiles include both main.k and parts/material.k
        self.assertIn("main.k", payload["scope"]["checkedFiles"])
        self.assertIn("parts/material.k", payload["scope"]["checkedFiles"])

        metrics = payload["metrics"]
        self.assertIn("notVerified", metrics)
        not_verified_joined = " ".join(metrics["notVerified"]).lower()
        for expected_term in ("schema", "mesh", "contact", "physic"):
            self.assertIn(expected_term, not_verified_joined)

        # Include tree records relative POSIX paths + SHA256
        include_tree = metrics["includeTree"]
        self.assertEqual(include_tree["relativePath"], "main.k")
        self.assertEqual(
            include_tree["sha256"],
            hashlib.sha256((run_dir / "main.k").read_bytes()).hexdigest(),
        )
        self.assertEqual(len(include_tree["includes"]), 1)
        child = include_tree["includes"][0]
        self.assertEqual(child["relativePath"], "parts/material.k")
        self.assertEqual(
            child["sha256"],
            hashlib.sha256((run_dir / "parts" / "material.k").read_bytes()).hexdigest(),
        )

        # Card inventory
        card_names = {entry["keyword"] for entry in metrics["cardInventory"]}
        for required_kw in (
            "*KEYWORD",
            "*TITLE",
            "*CONTROL_TERMINATION",
            "*CONTROL_ENERGY",
            "*DATABASE_GLSTAT",
            "*MAT_ELASTIC",
            "*END",
        ):
            self.assertIn(required_kw, card_names)

        # Material card inventory preserves raw parameter lines verbatim without altering values
        materials = metrics["materialInventory"]
        self.assertEqual(len(materials), 1)
        mat = materials[0]
        self.assertEqual(mat["keyword"], "*MAT_ELASTIC")
        self.assertEqual(mat["relativePath"], "parts/material.k")
        self.assertIsInstance(mat["line"], int)
        self.assertTrue(any("210000.0" in line and "7.85E-09" in line for line in mat["rawLines"]))

    def test_missing_keyword_or_end_fails(self) -> None:
        run_dir = self.temp_dir / "envelope_bad"
        run_dir.mkdir()
        (run_dir / "no_keyword.k").write_text(
            "$ Synthetic fixture\n*TITLE\nTest\n*END\n",
            encoding="utf-8",
        )
        (run_dir / "no_end.k").write_text(
            "$ Synthetic fixture\n*KEYWORD\n*TITLE\nTest\n",
            encoding="utf-8",
        )

        for name in ("no_keyword.k", "no_end.k"):
            with self.subTest(deck=name):
                res = _run_cli("deck", "--run-dir", str(run_dir), "--input", name, "--json")
                self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")
                self.assertEqual(payload["physicalValidation"], "NOT_RUN")

    def test_missing_include_fails_with_relative_path_and_line(self) -> None:
        run_dir = self.temp_dir / "missing_inc"
        self._copy_fixtures(run_dir)

        res = _run_cli("deck", "--run-dir", str(run_dir), "--input", "missing_include.k", "--json")
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        self.assertEqual(_assert_no_absolute_paths(res.stdout, run_dir), [])

        missing_checks = [c for c in payload["checks"] if c["status"] == "FAIL" and "include" in c["id"]]
        self.assertTrue(missing_checks, f"Expected failing include check: {payload['checks']}")
        ev = missing_checks[0]["evidence"][0]
        self.assertEqual(ev["relativePath"], "missing_include.k")
        self.assertEqual(ev["line"], 4)
        self.assertIn("parts/does_not_exist.k", str(ev["excerpt"]))

    def test_mutual_and_direct_include_cycles_fail_without_recursion(self) -> None:
        run_dir = self.temp_dir / "cycles"
        self._copy_fixtures(run_dir)
        (run_dir / "self_cycle.k").write_text(
            "$ Synthetic fixture\n*KEYWORD\n*INCLUDE\nself_cycle.k\n*END\n",
            encoding="utf-8",
        )

        for name in ("cycle_a.k", "self_cycle.k"):
            with self.subTest(deck=name):
                res = _run_cli("deck", "--run-dir", str(run_dir), "--input", name, "--json")
                self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")
                self.assertTrue(
                    any("cycle" in c["reason"].lower() or "cycle" in c["id"].lower() for c in payload["checks"])
                )

    def test_include_nesting_depth_limit(self) -> None:
        run_dir = self.temp_dir / "depth_limit"
        run_dir.mkdir()
        (run_dir / "d0.k").write_text("*KEYWORD\n*INCLUDE\nd1.k\n*END\n", encoding="utf-8")
        (run_dir / "d1.k").write_text("*KEYWORD\n*INCLUDE\nd2.k\n*END\n", encoding="utf-8")
        (run_dir / "d2.k").write_text("*KEYWORD\n*INCLUDE\nd3.k\n*END\n", encoding="utf-8")
        (run_dir / "d3.k").write_text("*KEYWORD\n*END\n", encoding="utf-8")

        res = _run_cli(
            "deck",
            "--run-dir",
            str(run_dir),
            "--input",
            "d0.k",
            "--max-include-depth",
            "2",
            "--json",
        )
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        self.assertTrue(any("depth" in c["reason"].lower() or "depth" in c["id"].lower() for c in payload["checks"]))

    def test_quoted_include_and_malformed_include(self) -> None:
        run_dir = self.temp_dir / "quoted"
        self._copy_fixtures(run_dir)

        res_double = _run_cli("deck", "--run-dir", str(run_dir), "--input", "quoted_include.k", "--json")
        self.assertEqual(res_double.returncode, 0, msg=res_double.stdout + res_double.stderr)
        payload_double = json.loads(res_double.stdout)
        self.assertIn("parts/material.k", payload_double["scope"]["checkedFiles"])

        (run_dir / "single_quoted.k").write_text(
            "*KEYWORD\n*INCLUDE\n'parts/material.k'\n*END\n",
            encoding="utf-8",
        )
        res_single = _run_cli("deck", "--run-dir", str(run_dir), "--input", "single_quoted.k", "--json")
        self.assertEqual(res_single.returncode, 0, msg=res_single.stdout + res_single.stderr)

        (run_dir / "unclosed_quote.k").write_text(
            '*KEYWORD\n*INCLUDE\n"parts/material.k\n*END\n',
            encoding="utf-8",
        )
        res_bad = _run_cli("deck", "--run-dir", str(run_dir), "--input", "unclosed_quote.k", "--json")
        self.assertEqual(res_bad.returncode, 1, msg=res_bad.stdout + res_bad.stderr)
        self.assertEqual(json.loads(res_bad.stdout)["overallStatus"], "FAIL")

        (run_dir / "empty_include.k").write_text(
            "*KEYWORD\n*INCLUDE\n*END\n",
            encoding="utf-8",
        )
        res_empty = _run_cli("deck", "--run-dir", str(run_dir), "--input", "empty_include.k", "--json")
        self.assertEqual(res_empty.returncode, 1, msg=res_empty.stdout + res_empty.stderr)
        self.assertEqual(json.loads(res_empty.stdout)["overallStatus"], "FAIL")

    def test_unsupported_include_variants_return_unknown(self) -> None:
        run_dir = self.temp_dir / "unsupported_inc"
        self._copy_fixtures(run_dir)
        (run_dir / "include_path.k").write_text(
            "*KEYWORD\n*INCLUDE_PATH\nparts\n*END\n",
            encoding="utf-8",
        )

        for name in ("unsupported_include.k", "include_path.k"):
            with self.subTest(deck=name):
                res = _run_cli("deck", "--run-dir", str(run_dir), "--input", name, "--json")
                self.assertEqual(res.returncode, 3, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "UNKNOWN")
                self.assertEqual(payload["exitCode"], 3)
                self.assertNotIn("parts/material.k", payload["scope"]["checkedFiles"])

    def test_security_boundaries_reject_traversal_absolute_and_symlink(self) -> None:
        run_dir = self.temp_dir / "sec_run"
        run_dir.mkdir()
        outside = self.temp_dir / "outside.k"
        outside.write_text("*KEYWORD\n$ SECRET_CANARY_OUTSIDE\n*END\n", encoding="utf-8")

        cases = [
            ("traversal.k", "../outside.k"),
            ("abs_win.k", "C:\\Windows\\System32\\drivers\\etc\\hosts"),
            ("abs_posix.k", "/etc/passwd"),
        ]
        for fname, target in cases:
            with self.subTest(case=fname):
                (run_dir / fname).write_text(f"*KEYWORD\n*INCLUDE\n{target}\n*END\n", encoding="utf-8")
                res = _run_cli("deck", "--run-dir", str(run_dir), "--input", fname, "--json")
                self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
                self.assertNotIn("SECRET_CANARY_OUTSIDE", res.stdout)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")
                self.assertTrue(any(c["id"].startswith("security_boundary") for c in payload["checks"]))
                self.assertEqual(_assert_no_absolute_paths(res.stdout, run_dir), [])

        # Symlink test (skip cleanly if OS disallows symlink creation without privilege)
        link_path = run_dir / "linked.k"
        try:
            os.symlink(outside, link_path)
        except OSError:
            return
        (run_dir / "symlink_inc.k").write_text("*KEYWORD\n*INCLUDE\nlinked.k\n*END\n", encoding="utf-8")
        res = _run_cli("deck", "--run-dir", str(run_dir), "--input", "symlink_inc.k", "--json")
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        self.assertNotIn("SECRET_CANARY_OUTSIDE", res.stdout)
        payload = json.loads(res.stdout)
        self.assertTrue(any(c["id"].startswith("security_boundary") for c in payload["checks"]))

    def test_embedded_shell_text_is_inert(self) -> None:
        run_dir = self.temp_dir / "shell_inert"
        run_dir.mkdir()
        canary = self.temp_dir / "should_not_exist.txt"
        (run_dir / "inert.k").write_text(
            f"$ Synthetic fixture $(whoami); touch {canary.name}\n"
            "*KEYWORD\n"
            "*TITLE\n"
            "$(whoami); rm -rf / | echo injected `id`\n"
            "*END\n",
            encoding="utf-8",
        )
        res = _run_cli("deck", "--run-dir", str(run_dir), "--input", "inert.k", "--json")
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        self.assertFalse(canary.exists())

    def test_spec_validation_required_cards_and_materials(self) -> None:
        run_dir = self.temp_dir / "spec_test"
        self._copy_fixtures(run_dir)

        ok_spec = self.temp_dir / "ok_spec.json"
        ok_spec.write_text(
            json.dumps(
                {
                    "requiredCards": ["*CONTROL_TERMINATION", "*CONTROL_ENERGY", "*DATABASE_GLSTAT"],
                    "expectedMaterials": ["*MAT_ELASTIC"],
                    "requiredParameters": [
                        {"card": "*CONTROL_TERMINATION", "contains": "1.000"},
                        {"card": "*MAT_ELASTIC", "contains": "210000.0"},
                    ],
                }
            ),
            encoding="utf-8",
        )
        res_ok = _run_cli(
            "deck",
            "--run-dir",
            str(run_dir),
            "--input",
            "main.k",
            "--spec",
            str(ok_spec),
            "--json",
        )
        self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
        self.assertEqual(json.loads(res_ok.stdout)["overallStatus"], "PASS")

        fail_spec = self.temp_dir / "fail_spec.json"
        fail_spec.write_text(
            json.dumps(
                {
                    "requiredCards": ["*CONTROL_TERMINATION", "*CONTACT_AUTOMATIC_SURFACE_TO_SURFACE"],
                    "expectedMaterials": ["*MAT_PIECEWISE_LINEAR_PLASTICITY"],
                }
            ),
            encoding="utf-8",
        )
        res_fail = _run_cli(
            "deck",
            "--run-dir",
            str(run_dir),
            "--input",
            "main.k",
            "--spec",
            str(fail_spec),
            "--json",
        )
        self.assertEqual(res_fail.returncode, 1, msg=res_fail.stdout + res_fail.stderr)
        self.assertEqual(json.loads(res_fail.stdout)["overallStatus"], "FAIL")

    def test_resource_bounds_and_invalid_utf8_return_unknown(self) -> None:
        run_dir = self.temp_dir / "bounds"
        self._copy_fixtures(run_dir)

        res_small = _run_cli(
            "deck",
            "--run-dir",
            str(run_dir),
            "--input",
            "main.k",
            "--max-file-bytes",
            "32",
            "--json",
        )
        self.assertEqual(res_small.returncode, 3, msg=res_small.stdout + res_small.stderr)
        self.assertEqual(json.loads(res_small.stdout)["overallStatus"], "UNKNOWN")

        res_total = _run_cli(
            "deck",
            "--run-dir",
            str(run_dir),
            "--input",
            "main.k",
            "--max-total-bytes",
            "450",
            "--json",
        )
        self.assertEqual(res_total.returncode, 3, msg=res_total.stdout + res_total.stderr)
        self.assertEqual(json.loads(res_total.stdout)["overallStatus"], "UNKNOWN")

        (run_dir / "bad_utf8.k").write_bytes(b"*KEYWORD\n*TITLE\n\xff\xfe\n*END\n")
        res_utf8 = _run_cli("deck", "--run-dir", str(run_dir), "--input", "bad_utf8.k", "--json")
        self.assertEqual(res_utf8.returncode, 3, msg=res_utf8.stdout + res_utf8.stderr)
        self.assertEqual(json.loads(res_utf8.stdout)["overallStatus"], "UNKNOWN")

    def test_cli_help_and_invalid_args_exit_2(self) -> None:
        res_help = _run_cli("deck", "--help")
        self.assertEqual(res_help.returncode, 0)
        self.assertIn("--input", res_help.stdout)
        self.assertIn("--max-include-depth", res_help.stdout)

        res_missing = _run_cli("deck", "--run-dir", str(self.temp_dir), "--json")
        self.assertEqual(res_missing.returncode, 2)
        payload = json.loads(res_missing.stdout)
        self.assertEqual(payload["command"], "deck")
        self.assertEqual(payload["exitCode"], 2)
        self.assertEqual(payload["workflowStage"], "cli_argument_validation")
        self.assertEqual(_assert_no_absolute_paths(res_missing.stdout, self.temp_dir), [])

    def test_multiline_include_card_resolves_and_checks_all_entries(self) -> None:
        run_dir = self.temp_dir / "multiline_inc"
        run_dir.mkdir()
        (run_dir / "part_a.k").write_text("*KEYWORD\n*MAT_ELASTIC\n1,7.8e-9,2.1e5,0.3\n*END\n", encoding="utf-8")
        (run_dir / "part_b.k").write_text("*KEYWORD\n*CONTROL_TERMINATION\n1.0\n*END\n", encoding="utf-8")
        (run_dir / "main_ok.k").write_text(
            "*KEYWORD\n"
            "*INCLUDE\n"
            "part_a.k\n"
            "$ comment between include paths\n"
            "part_b.k\n"
            "*END\n",
            encoding="utf-8",
        )
        res_ok = _run_cli("deck", "--run-dir", str(run_dir), "--input", "main_ok.k", "--json")
        self.assertEqual(res_ok.returncode, 0, msg=res_ok.stdout + res_ok.stderr)
        payload_ok = json.loads(res_ok.stdout)
        self.assertEqual(payload_ok["overallStatus"], "PASS")
        self.assertIn("part_a.k", payload_ok["scope"]["checkedFiles"])
        self.assertIn("part_b.k", payload_ok["scope"]["checkedFiles"])

        # Missing or unsafe 2nd include under the same *INCLUDE card must fail closed.
        (run_dir / "main_missing_second.k").write_text(
            "*KEYWORD\n"
            "*INCLUDE\n"
            "part_a.k\n"
            "missing_second.k\n"
            "*END\n",
            encoding="utf-8",
        )
        res_bad = _run_cli("deck", "--run-dir", str(run_dir), "--input", "main_missing_second.k", "--json")
        self.assertEqual(res_bad.returncode, 1, msg=res_bad.stdout + res_bad.stderr)
        payload_bad = json.loads(res_bad.stdout)
        self.assertEqual(payload_bad["overallStatus"], "FAIL")

    def test_load_deck_spec_uses_bounded_read(self) -> None:
        SCRIPTS_DIR = SKILL_ROOT / "scripts"
        if str(SCRIPTS_DIR) not in sys.path:
            sys.path.insert(0, str(SCRIPTS_DIR))
        from deck import DeckSpecValidationError, load_deck_spec

        spec_path = self.temp_dir / "oversized_deck_spec.json"
        spec_path.write_text('{"requiredCards": ["*KEYWORD"]}', encoding="utf-8")
        with self.assertRaises(DeckSpecValidationError):
            load_deck_spec(spec_path, max_file_bytes=8)


if __name__ == "__main__":
    unittest.main()
