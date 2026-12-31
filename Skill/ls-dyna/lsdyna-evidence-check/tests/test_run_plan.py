"""Offline tests for LS-DYNA run planner, guarded execution adapter, and sweep planner (M3)."""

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
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
SCRIPT_PATH = SCRIPTS_DIR / "check.py"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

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


class RunPlanAndSweepTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lsdyna_runplan_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))
        self.run_dir = self.temp_dir / "run_case"
        self.run_dir.mkdir()
        (self.run_dir / "main.k").write_text("*KEYWORD\n*END\n", encoding="utf-8")

    def test_run_plan_dry_run_missing_solver_is_not_run_exit_0(self) -> None:
        before = _snapshot_tree(self.run_dir)
        res = _run_cli(
            "run-plan",
            "--run-dir",
            str(self.run_dir),
            "--input",
            "main.k",
            "--solver",
            "ls-dyna-definitely-missing",
            "--ncpus",
            "4",
            "--memory",
            "200m",
            "--json",
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        self.assertEqual(before, _snapshot_tree(self.run_dir), "run-plan must be strictly read-only")
        self.assertEqual(_assert_no_absolute_paths(res.stdout + res.stderr, self.run_dir), [])

        payload = json.loads(res.stdout)
        self.assertEqual(payload["command"], "run-plan")
        self.assertEqual(payload["workflowStage"], "run_plan")
        self.assertEqual(payload["overallStatus"], "NOT_RUN")
        self.assertEqual(payload["solverStatus"], "NOT_RUN")
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")
        self.assertEqual(payload["exitCode"], 0)

        plan = payload["metrics"]
        self.assertTrue(plan["dryRun"])
        self.assertIs(plan["shell"], False)
        self.assertIsInstance(plan["argv"], list)
        self.assertNotIn("commandString", plan)
        self.assertEqual(plan["solverAvailability"], "UNAVAILABLE")
        self.assertEqual(plan["cwd"], ".")
        self.assertIn("d3hsp", plan["expectedLogs"])
        for rank in range(4):
            self.assertIn(f"mes{rank:04d}", plan["expectedLogs"])

    def test_run_plan_smp_single_cpu_expects_messag(self) -> None:
        res = _run_cli(
            "run-plan",
            "--run-dir",
            str(self.run_dir),
            "--input",
            "main.k",
            "--solver",
            "ls-dyna-missing",
            "--ncpus",
            "1",
            "--json",
        )
        self.assertEqual(res.returncode, 0, msg=res.stdout + res.stderr)
        plan = json.loads(res.stdout)["metrics"]
        self.assertIn("d3hsp", plan["expectedLogs"])
        self.assertIn("messag", plan["expectedLogs"])
        self.assertNotIn("mes0000", plan["expectedLogs"])

    def test_run_plan_rejects_invalid_ncpus(self) -> None:
        for bad_ncpus in ("0", "-2", "99999"):
            with self.subTest(ncpus=bad_ncpus):
                res = _run_cli(
                    "run-plan",
                    "--run-dir",
                    str(self.run_dir),
                    "--input",
                    "main.k",
                    "--solver",
                    "ls-dyna-missing",
                    "--ncpus",
                    bad_ncpus,
                    "--json",
                )
                self.assertEqual(res.returncode, 2, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["command"], "run-plan")
                self.assertEqual(payload["exitCode"], 2)

    def test_run_plan_rejects_traversal_and_symlink_input(self) -> None:
        res = _run_cli(
            "run-plan",
            "--run-dir",
            str(self.run_dir),
            "--input",
            "../evil.k",
            "--solver",
            "ls-dyna-missing",
            "--ncpus",
            "2",
            "--json",
        )
        self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
        payload = json.loads(res.stdout)
        self.assertEqual(payload["overallStatus"], "FAIL")
        self.assertTrue(any(c["id"].startswith("security_boundary") for c in payload["checks"]))
        self.assertEqual(_assert_no_absolute_paths(res.stdout, self.run_dir), [])

        outside = self.temp_dir / "outside.k"
        outside.write_text("*KEYWORD\n*END\n", encoding="utf-8")
        link_path = self.run_dir / "link.k"
        try:
            os.symlink(outside, link_path)
        except OSError:
            return
        res_sym = _run_cli(
            "run-plan",
            "--run-dir",
            str(self.run_dir),
            "--input",
            "link.k",
            "--solver",
            "ls-dyna-missing",
            "--ncpus",
            "2",
            "--json",
        )
        self.assertEqual(res_sym.returncode, 1, msg=res_sym.stdout + res_sym.stderr)
        self.assertTrue(any(c["id"].startswith("security_boundary") for c in json.loads(res_sym.stdout)["checks"]))

    def test_run_plan_rejects_injection_tokens(self) -> None:
        bad_cases = [
            ("--input", "main.k;whoami"),
            ("--input", "-i=other.k"),
            ("--input", "main.k|cat"),
            ("--memory", "200m$(id)"),
            ("--memory", "-evil"),
            ("--solver", "lsdyna;rm -rf /"),
            ("--solver", "lsdyna`id`"),
            ("--solver", "lsdyna&calc"),
            ("--solver", "lsdyna\nevil"),
        ]
        for flag, value in bad_cases:
            with self.subTest(flag=flag, value=value):
                base = {
                    "--input": "main.k",
                    "--memory": "200m",
                    "--solver": "ls-dyna-missing",
                }
                base[flag] = value
                res = _run_cli(
                    "run-plan",
                    "--run-dir",
                    str(self.run_dir),
                    "--input",
                    base["--input"],
                    "--solver",
                    base["--solver"],
                    "--ncpus",
                    "2",
                    "--memory",
                    base["--memory"],
                    "--json",
                )
                self.assertIn(res.returncode, (1, 2), msg=f"stdout={res.stdout!r} stderr={res.stderr!r}")

    def test_guarded_adapter_refuses_without_authorization(self) -> None:
        from run_plan import execute_guarded_run

        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("not really executable", encoding="utf-8")
        out_root = self.temp_dir / "out_unauth"
        runner = mock.Mock()

        result = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_root,
            authorized=False,
            runner=runner,
        )
        runner.assert_not_called()
        self.assertIn(result["overallStatus"], ("NOT_RUN", "FAIL"))
        self.assertEqual(result["physicalValidation"], "NOT_RUN")

    def test_guarded_adapter_refuses_missing_solver(self) -> None:
        from run_plan import execute_guarded_run

        out_root = self.temp_dir / "out_nosolver"
        runner = mock.Mock()

        result = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver="ls-dyna-missing-xyz-999",
            ncpus=1,
            output_root=out_root,
            authorized=True,
            runner=runner,
        )
        runner.assert_not_called()
        self.assertEqual(result["overallStatus"], "NOT_RUN")
        self.assertEqual(result["solverStatus"], "NOT_RUN")

    def test_guarded_adapter_refuses_bad_input_path(self) -> None:
        from run_plan import execute_guarded_run

        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("not really executable", encoding="utf-8")
        out_root = self.temp_dir / "out_bad_input"
        runner = mock.Mock()

        result = execute_guarded_run(
            self.run_dir,
            input_file="../evil.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_root,
            authorized=True,
            runner=runner,
        )
        runner.assert_not_called()
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["exitCode"], 1)

    def test_guarded_adapter_nonzero_exit_and_timeout(self) -> None:
        from run_plan import execute_guarded_run

        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("stub", encoding="utf-8")

        out_nz = self.temp_dir / "out_nz"
        runner_nz = mock.Mock(return_value=subprocess.CompletedProcess(args=[], returncode=127, stdout="", stderr="err"))
        res_nz = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_nz,
            authorized=True,
            timeout_seconds=42,
            runner=runner_nz,
        )
        runner_nz.assert_called_once()
        _, kwargs = runner_nz.call_args
        self.assertIs(kwargs.get("shell"), False)
        self.assertEqual(kwargs.get("timeout"), 42)
        self.assertEqual(res_nz["overallStatus"], "FAIL")
        self.assertEqual(res_nz["exitCode"], 1)

        out_to = self.temp_dir / "out_to"
        runner_to = mock.Mock(side_effect=subprocess.TimeoutExpired(cmd=["fake"], timeout=5))
        res_to = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_to,
            authorized=True,
            timeout_seconds=5,
            runner=runner_to,
        )
        self.assertEqual(res_to["overallStatus"], "FAIL")
        self.assertEqual(res_to["solverStatus"], "TIMED_OUT")
        self.assertEqual(res_to["exitCode"], 1)

    def test_guarded_adapter_post_run_recheck_catches_misleading_exit_zero(self) -> None:
        from run_plan import execute_guarded_run

        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("stub", encoding="utf-8")

        # Case 1: exit code 0 WITH Error termination log -> FAIL
        out_err = self.temp_dir / "out_err"
        out_err.mkdir()
        (out_err / "messag").write_text(" E r r o r   t e r m i n a t i o n\n", encoding="utf-8")
        res_err = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_err,
            authorized=True,
            runner=mock.Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")),
        )
        self.assertEqual(res_err["overallStatus"], "FAIL")
        self.assertEqual(res_err["exitCode"], 1)

        # Case 2: exit code 0 WITH missing log/output -> UNKNOWN
        out_empty = self.temp_dir / "out_empty"
        out_empty.mkdir()
        res_unk = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_empty,
            authorized=True,
            expected_outputs=("d3plot",),
            runner=mock.Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")),
        )
        self.assertEqual(res_unk["overallStatus"], "UNKNOWN")
        self.assertEqual(res_unk["exitCode"], 3)

        # Case 3: exit code 0 WITH normal termination log + non-empty expected output -> PASS
        out_ok = self.temp_dir / "out_ok"
        out_ok.mkdir()
        (out_ok / "d3hsp").write_text(" N o r m a l   t e r m i n a t i o n\n", encoding="utf-8")
        (out_ok / "messag").write_text(" N o r m a l   t e r m i n a t i o n\n", encoding="utf-8")
        (out_ok / "d3plot").write_bytes(b"synthetic-binary-bytes")
        res_ok = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_ok,
            authorized=True,
            expected_outputs=("d3plot",),
            runner=mock.Mock(return_value=subprocess.CompletedProcess(args=[], returncode=0, stdout="", stderr="")),
        )
        self.assertEqual(res_ok["overallStatus"], "PASS")
        self.assertEqual(res_ok["exitCode"], 0)
        self.assertEqual(res_ok["physicalValidation"], "NOT_RUN")

    def test_sweep_plan_reproducible_and_bounded(self) -> None:
        spec = {
            "seed": 42,
            "units": {"force": "N", "displacement": "mm", "time": "ms"},
            "maxRuns": 10,
            "parameters": [
                {"name": "thickness", "unit": "mm", "min": 1.0, "max": 3.0, "values": [1.0, 2.0]},
                {"name": "speed", "unit": "mm/ms", "min": 0.5, "max": 2.0, "steps": 3},
            ],
        }
        spec_path = self.temp_dir / "sweep.json"
        spec_path.write_text(json.dumps(spec), encoding="utf-8")

        res1 = _run_cli("sweep-plan", "--spec", str(spec_path), "--json")
        res2 = _run_cli("sweep-plan", "--spec", str(spec_path), "--json")

        self.assertEqual(res1.returncode, 0, msg=res1.stdout + res1.stderr)
        self.assertEqual(res1.stdout, res2.stdout, "Sweep plan must be deterministic for the same seed")
        self.assertEqual(_assert_no_absolute_paths(res1.stdout + res1.stderr, self.temp_dir), [])

        payload = json.loads(res1.stdout)
        self.assertEqual(payload["command"], "sweep-plan")
        self.assertEqual(payload["workflowStage"], "sweep_plan")
        self.assertEqual(payload["overallStatus"], "NOT_RUN")
        self.assertEqual(payload["solverStatus"], "NOT_RUN")
        self.assertEqual(payload["physicalValidation"], "NOT_RUN")
        self.assertEqual(payload["exitCode"], 0)

        metrics = payload["metrics"]
        self.assertEqual(metrics["seed"], 42)
        self.assertEqual(metrics["specSha256"], hashlib.sha256(spec_path.read_bytes()).hexdigest())
        self.assertEqual(len(metrics["matrix"]), 6)

    def test_sweep_plan_rejects_invalid_specs(self) -> None:
        bad_specs = [
            {"seed": 1, "maxRuns": 5, "parameters": [{"name": "a", "unit": "mm", "min": 0, "max": 1, "values": [0]}]},  # missing units
            {"units": {"length": "mm"}, "maxRuns": 5, "parameters": [{"name": "a", "unit": "mm", "min": 0, "max": 1, "values": [0]}]},  # missing seed
            {"seed": 1, "units": {"length": "mm"}, "maxRuns": 5, "parameters": [{"name": "a", "unit": "mm", "min": 5, "max": 1, "values": [2]}]},  # inverted min > max
            {"seed": 1, "units": {"length": "mm"}, "maxRuns": 5, "parameters": [{"name": "a", "unit": "mm", "min": 0, "max": 1, "values": [2.0]}]},  # out of bounds
            {"seed": 1, "units": {"length": "mm"}, "maxRuns": 2, "parameters": [{"name": "a", "unit": "mm", "min": 0, "max": 5, "steps": 4}]},  # exceeds maxRuns
        ]
        for idx, bad in enumerate(bad_specs):
            with self.subTest(case=idx):
                p = self.temp_dir / f"bad_sweep_{idx}.json"
                p.write_text(json.dumps(bad), encoding="utf-8")
                res = _run_cli("sweep-plan", "--spec", str(p), "--json")
                self.assertIn(res.returncode, (1, 2), msg=res.stdout + res.stderr)

    def test_cli_help_for_run_plan_and_sweep_plan(self) -> None:
        r1 = _run_cli("run-plan", "--help")
        self.assertEqual(r1.returncode, 0)
        self.assertIn("--solver", r1.stdout)
        self.assertIn("--ncpus", r1.stdout)

        r2 = _run_cli("sweep-plan", "--help")
        self.assertEqual(r2.returncode, 0)
        self.assertIn("--spec", r2.stdout)

    def test_run_plan_rejects_unsafe_expected_output_and_output_root(self) -> None:
        from run_plan import execute_guarded_run

        unsafe_outputs = [
            "../escape.bin",
            "C:\\Windows\\secret.bin",
            "/etc/shadow",
            "d3plot;whoami",
            "-flag.bin",
        ]
        for bad_out in unsafe_outputs:
            with self.subTest(expected_output=bad_out):
                res = _run_cli(
                    "run-plan",
                    "--run-dir",
                    str(self.run_dir),
                    "--input",
                    "main.k",
                    "--solver",
                    "ls-dyna-missing",
                    "--ncpus",
                    "2",
                    f"--expected-output={bad_out}",
                    "--json",
                )
                self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")
                self.assertTrue(any(c["id"].startswith("security_boundary") for c in payload["checks"]))
                self.assertNotIn(bad_out, json.dumps(payload["metrics"].get("expectedOutputs", [])))
                self.assertEqual(_assert_no_absolute_paths(res.stdout, self.run_dir), [])

        # Unsafe --output-root in build_run_plan
        unsafe_roots = ["../outside_out", "C:\\temp\\out", "/tmp/out", "out;id"]
        for bad_root in unsafe_roots:
            with self.subTest(output_root=bad_root):
                res = _run_cli(
                    "run-plan",
                    "--run-dir",
                    str(self.run_dir),
                    "--input",
                    "main.k",
                    "--solver",
                    "ls-dyna-missing",
                    "--ncpus",
                    "2",
                    "--output-root",
                    bad_root,
                    "--json",
                )
                self.assertEqual(res.returncode, 1, msg=res.stdout + res.stderr)
                payload = json.loads(res.stdout)
                self.assertEqual(payload["overallStatus"], "FAIL")
                self.assertTrue(any(c["id"].startswith("security_boundary") for c in payload["checks"]))
                self.assertEqual(_assert_no_absolute_paths(res.stdout, self.run_dir), [])

        # Guarded adapter rejects unsafe expected_outputs without calling runner
        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("stub", encoding="utf-8")
        out_root = self.temp_dir / "isolated_out"
        runner = mock.Mock()
        res_guarded = execute_guarded_run(
            self.run_dir,
            input_file="main.k",
            solver=str(fake_solver),
            ncpus=1,
            output_root=out_root,
            authorized=True,
            expected_outputs=("../escape.bin",),
            runner=runner,
        )
        runner.assert_not_called()
        self.assertEqual(res_guarded["overallStatus"], "FAIL")
        self.assertEqual(res_guarded["exitCode"], 1)

    def test_guarded_adapter_rejects_symlink_output_root(self) -> None:
        from run_plan import execute_guarded_run

        fake_solver = self.temp_dir / "fake_dyna.exe"
        fake_solver.write_text("stub", encoding="utf-8")
        real_target = self.temp_dir / "real_target_dir"
        real_target.mkdir()
        link_out = self.temp_dir / "link_out_dir"
        created = False
        try:
            os.symlink(real_target, link_out, target_is_directory=True)
            created = True
        except (OSError, NotImplementedError):
            if os.name == "nt":
                try:
                    import _winapi

                    _winapi.CreateJunction(str(real_target), str(link_out))
                    created = True
                except (OSError, AttributeError):
                    pass

        runner = mock.Mock()
        if created:
            res = execute_guarded_run(
                self.run_dir,
                input_file="main.k",
                solver=str(fake_solver),
                ncpus=1,
                output_root=link_out,
                authorized=True,
                runner=runner,
            )
        else:
            with mock.patch("evidence.os.path.islink", return_value=True):
                res = execute_guarded_run(
                    self.run_dir,
                    input_file="main.k",
                    solver=str(fake_solver),
                    ncpus=1,
                    output_root=real_target,
                    authorized=True,
                    runner=runner,
                )
        runner.assert_not_called()
        self.assertEqual(res["overallStatus"], "FAIL")
        self.assertEqual(res["exitCode"], 1)
        self.assertTrue(any(c["id"].startswith("security_boundary") for c in res["checks"]))

    def test_load_sweep_spec_uses_bounded_read(self) -> None:
        from run_plan import SweepSpecValidationError, load_sweep_spec

        spec_path = self.temp_dir / "oversized_sweep.json"
        spec_path.write_text('{"seed": 1, "units": {"a": "mm"}, "maxRuns": 1, "parameters": []}', encoding="utf-8")
        with self.assertRaises(SweepSpecValidationError):
            load_sweep_spec(spec_path, max_file_bytes=8)


if __name__ == "__main__":
    unittest.main()
