"""Unit tests for LS-DYNA job log evidence checker (M1)."""

from __future__ import annotations

import hashlib
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL_ROOT = Path(__file__).resolve().parents[1]
SCRIPTS_DIR = SKILL_ROOT / "scripts"
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _create_dir_link(link_path: Path, target_dir: Path) -> bool:
    """Create a symlink or Windows junction pointing to target_dir. Returns True on success."""
    try:
        link_path.symlink_to(target_dir, target_is_directory=True)
        return True
    except (OSError, NotImplementedError):
        pass
    if os.name == "nt":
        try:
            import _winapi

            _winapi.CreateJunction(str(target_dir), str(link_path))
            return True
        except (OSError, AttributeError):
            pass
    return False


class JobLogCheckerTests(unittest.TestCase):
    def setUp(self) -> None:
        from job_log import check_job  # noqa: PLC0415

        self.check_job = check_job
        self.temp_dir = Path(tempfile.mkdtemp(prefix="lsdyna_job_"))
        self.addCleanup(lambda: shutil.rmtree(self.temp_dir, ignore_errors=True))

    def _run_dir(self, name: str = "run") -> Path:
        p = self.temp_dir / name
        p.mkdir(parents=True, exist_ok=True)
        return p

    def test_normal_termination_d3hsp_and_messag(self) -> None:
        run_dir = self._run_dir("normal")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "d3hsp")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["solverStatus"], "NORMAL_TERMINATION")
        self.assertEqual(result["physicalValidation"], "NOT_RUN")
        self.assertEqual(result["exitCode"], 0)
        self.assertEqual(result["scope"]["checkedFiles"], ["d3hsp", "messag"])
        self.assertEqual(result["warnings"], [])

        expected_sha = _sha256_file(run_dir / "messag")
        ev_items = [ev for chk in result["checks"] for ev in chk["evidence"] if ev["relativePath"] == "messag"]
        self.assertTrue(any(ev["line"] == 2 and ev["sha256"] == expected_sha and "N o r m a l" in (ev["excerpt"] or "") for ev in ev_items))

    def test_error_termination_fixture(self) -> None:
        run_dir = self._run_dir("error")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_dir / "messag")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["solverStatus"], "ERROR_TERMINATION")
        self.assertEqual(result["exitCode"], 1)

        ev_items = [ev for chk in result["checks"] for ev in chk["evidence"] if ev["relativePath"] == "messag"]
        self.assertTrue(any(ev["evidenceType"] == "error_diagnostic" and ev["line"] == 2 for ev in ev_items))
        self.assertTrue(any(ev["evidenceType"] == "error_termination" and ev["line"] == 3 for ev in ev_items))

    def test_fatal_error_before_normal_banner_fails(self) -> None:
        run_dir = self._run_dir("fatal_before_normal")
        (run_dir / "messag").write_text(
            "*** Error 40509 (SOL+509) fatal before normal\n"
            "  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertIn(result["solverStatus"], ("CONFLICTING", "ERROR_TERMINATION"))
        self.assertEqual(result["exitCode"], 1)

    def test_normal_before_error_and_error_before_normal_fail(self) -> None:
        run_a = self._run_dir("normal_then_error")
        (run_a / "messag").write_text(
            "  N o r m a l    t e r m i n a t i o n\n"
            " E r r o r    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        res_a = self.check_job(run_a)
        self.assertEqual(res_a["overallStatus"], "FAIL")
        self.assertEqual(res_a["solverStatus"], "CONFLICTING")
        self.assertEqual(res_a["exitCode"], 1)

        run_b = self._run_dir("error_then_normal")
        (run_b / "messag").write_text(
            " E r r o r    t e r m i n a t i o n\n"
            "  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        res_b = self.check_job(run_b)
        self.assertEqual(res_b["overallStatus"], "FAIL")
        self.assertEqual(res_b["solverStatus"], "CONFLICTING")
        self.assertEqual(res_b["exitCode"], 1)

    def test_stale_multi_run_duplicate_normal_banners_conflict(self) -> None:
        run_dir = self._run_dir("stale_multi")
        (run_dir / "messag").write_text(
            "  N o r m a l    t e r m i n a t i o n\n"
            "cycle 1\n"
            "  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["solverStatus"], "CONFLICTING")
        self.assertEqual(result["exitCode"], 1)

    def test_truncated_log_without_banner_is_unknown(self) -> None:
        run_dir = self._run_dir("truncated")
        shutil.copyfile(FIXTURES_DIR / "truncated.txt", run_dir / "messag")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["solverStatus"], "INCOMPLETE")
        self.assertEqual(result["exitCode"], 3)

    def test_absent_logs_empty_run_dir(self) -> None:
        run_dir = self._run_dir("empty")
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["solverStatus"], "UNKNOWN")
        self.assertEqual(result["exitCode"], 3)
        self.assertEqual(result["scope"]["checkedFiles"], [])

    def test_warning_with_normal_termination_passes_and_records_warning(self) -> None:
        run_dir = self._run_dir("warn_ok")
        warning_text = (FIXTURES_DIR / "warning.txt").read_text(encoding="utf-8")
        (run_dir / "messag").write_text(
            warning_text + "\n  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        expected_sha = _sha256_file(run_dir / "messag")
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["solverStatus"], "NORMAL_TERMINATION")
        self.assertEqual(result["exitCode"], 0)
        self.assertEqual(len(result["warnings"]), 1)
        w = result["warnings"][0]
        self.assertEqual(w["relativePath"], "messag")
        self.assertEqual(w["sha256"], expected_sha)
        self.assertEqual(w["line"], 2)
        self.assertEqual(w["code"], "30131")
        self.assertIn("WARNING 30131", w["excerpt"])

    def test_warning_without_termination_banner_is_unknown(self) -> None:
        run_dir = self._run_dir("warn_only")
        shutil.copyfile(FIXTURES_DIR / "warning.txt", run_dir / "messag")
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["solverStatus"], "INCOMPLETE")
        self.assertEqual(result["exitCode"], 3)
        self.assertEqual(len(result["warnings"]), 1)
        self.assertEqual(result["warnings"][0]["code"], "30131")

    def test_prose_not_misclassified(self) -> None:
        run_dir = self._run_dir("prose_alone")
        shutil.copyfile(FIXTURES_DIR / "prose.txt", run_dir / "messag")
        res_alone = self.check_job(run_dir)
        self.assertEqual(res_alone["overallStatus"], "UNKNOWN")
        self.assertEqual(res_alone["exitCode"], 3)
        self.assertEqual(res_alone["warnings"], [])

        run_with_normal = self._run_dir("prose_with_normal")
        prose_text = (FIXTURES_DIR / "prose.txt").read_text(encoding="utf-8")
        (run_with_normal / "messag").write_text(
            prose_text + "\n  N o r m a l    t e r m i n a t i o n\n",
            encoding="utf-8",
        )
        res_ok = self.check_job(run_with_normal)
        self.assertEqual(res_ok["overallStatus"], "PASS")
        self.assertEqual(res_ok["solverStatus"], "NORMAL_TERMINATION")
        self.assertEqual(res_ok["exitCode"], 0)

    def test_unrecognized_non_lsdyna_text_is_unknown(self) -> None:
        run_dir = self._run_dir("unrecognized")
        (run_dir / "messag").write_text("hello world\njust some generic output\n", encoding="utf-8")
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["exitCode"], 3)

    def test_mpp_expected_ranks_all_normal(self) -> None:
        run_dir = self._run_dir("mpp_ok")
        for idx in range(4):
            shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / f"mes{idx:04d}")
        result = self.check_job(run_dir, expected_mpp_ranks=4)
        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["solverStatus"], "NORMAL_TERMINATION")
        self.assertEqual(result["exitCode"], 0)

    def test_mpp_expected_ranks_missing_shard_fails(self) -> None:
        run_dir = self._run_dir("mpp_missing")
        for idx in (0, 1, 3):
            shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / f"mes{idx:04d}")
        result = self.check_job(run_dir, expected_mpp_ranks=4)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["exitCode"], 1)

    def test_mpp_auto_gap_detection_fails(self) -> None:
        run_dir = self._run_dir("mpp_gap")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "mes0000")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "mes0002")
        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["exitCode"], 1)

    def test_mpp_one_shard_error_or_truncated_fails_or_unknown(self) -> None:
        run_err = self._run_dir("mpp_one_err")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_err / "mes0000")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_err / "mes0001")
        res_err = self.check_job(run_err, expected_mpp_ranks=2)
        self.assertEqual(res_err["overallStatus"], "FAIL")
        self.assertEqual(res_err["solverStatus"], "ERROR_TERMINATION")
        self.assertEqual(res_err["exitCode"], 1)

        run_trunc = self._run_dir("mpp_one_trunc")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_trunc / "mes0000")
        shutil.copyfile(FIXTURES_DIR / "truncated.txt", run_trunc / "mes0001")
        res_trunc = self.check_job(run_trunc, expected_mpp_ranks=2)
        self.assertEqual(res_trunc["overallStatus"], "UNKNOWN")
        self.assertEqual(res_trunc["solverStatus"], "INCOMPLETE")
        self.assertEqual(res_trunc["exitCode"], 3)

    def test_mixed_logs_precedence(self) -> None:
        run_trunc = self._run_dir("mixed_trunc")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_trunc / "d3hsp")
        shutil.copyfile(FIXTURES_DIR / "truncated.txt", run_trunc / "messag")
        res_trunc = self.check_job(run_trunc)
        self.assertEqual(res_trunc["overallStatus"], "UNKNOWN")
        self.assertEqual(res_trunc["exitCode"], 3)

        run_err = self._run_dir("mixed_err")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_err / "d3hsp")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_err / "messag")
        res_err = self.check_job(run_err)
        self.assertEqual(res_err["overallStatus"], "FAIL")
        self.assertEqual(res_err["solverStatus"], "ERROR_TERMINATION")
        self.assertEqual(res_err["exitCode"], 1)

    def test_security_boundary_path_traversal_and_absolute_paths(self) -> None:
        run_dir = self._run_dir("sec_traversal")
        outside = self.temp_dir / "outside.log"
        shutil.copyfile(FIXTURES_DIR / "normal.txt", outside)
        outside_sha = _sha256_file(outside)

        bad_inputs = [
            "../outside.log",
            "sub/../../outside.log",
            str(outside),
            "/etc/passwd",
            "C:\\Windows\\System32\\drivers\\etc\\hosts",
        ]
        for bad in bad_inputs:
            with self.subTest(required_log=bad):
                res = self.check_job(run_dir, required_logs=(bad,))
                self.assertEqual(res["overallStatus"], "FAIL")
                self.assertEqual(res["exitCode"], 1)
                self.assertNotIn(outside_sha, str(res))
                ev_types = [ev["evidenceType"] for chk in res["checks"] for ev in chk["evidence"]]
                self.assertIn("security_boundary", ev_types)

            with self.subTest(expected_output=bad):
                res = self.check_job(run_dir, expected_outputs=(bad,))
                self.assertEqual(res["overallStatus"], "FAIL")
                self.assertEqual(res["exitCode"], 1)
                self.assertNotIn(outside_sha, str(res))
                ev_types = [ev["evidenceType"] for chk in res["checks"] for ev in chk["evidence"]]
                self.assertIn("security_boundary", ev_types)

    def test_security_boundary_link_or_junction_outside_run_dir(self) -> None:
        run_dir = self._run_dir("sec_link")
        outside_dir = self._run_dir("outside_target")
        secret_file = outside_dir / "messag"
        shutil.copyfile(FIXTURES_DIR / "normal.txt", secret_file)
        secret_sha = _sha256_file(secret_file)

        linked_sub = run_dir / "linked"
        created = _create_dir_link(linked_sub, outside_dir)
        if created:
            res = self.check_job(run_dir, required_logs=("linked/messag",))
            self.assertEqual(res["overallStatus"], "FAIL")
            self.assertEqual(res["exitCode"], 1)
            self.assertNotIn(secret_sha, str(res))
            ev_items = [ev for chk in res["checks"] for ev in chk["evidence"]]
            self.assertTrue(any(ev["evidenceType"] == "security_boundary" and ev["sha256"] is None for ev in ev_items))
        else:
            # Fallback if environment disallows creating both symlinks and junctions.
            (run_dir / "messag").write_text("placeholder\n", encoding="utf-8")
            with mock.patch("evidence.os.path.islink", return_value=True):
                res = self.check_job(run_dir, required_logs=("messag",))
            self.assertEqual(res["overallStatus"], "FAIL")
            self.assertEqual(res["exitCode"], 1)
            ev_items = [ev for chk in res["checks"] for ev in chk["evidence"]]
            self.assertTrue(any(ev["evidenceType"] == "security_boundary" and ev["sha256"] is None for ev in ev_items))

    def test_resource_bounds_per_file_and_total(self) -> None:
        run_dir = self._run_dir("bounds")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "d3hsp")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")
        file_size = (run_dir / "messag").stat().st_size

        res_file = self.check_job(run_dir, max_file_bytes=file_size - 1)
        self.assertEqual(res_file["overallStatus"], "UNKNOWN")
        self.assertEqual(res_file["exitCode"], 3)

        res_total = self.check_job(run_dir, max_file_bytes=file_size + 10, max_total_bytes=file_size + 1)
        self.assertEqual(res_total["overallStatus"], "UNKNOWN")
        self.assertEqual(res_total["exitCode"], 3)

    def test_invalid_utf8_preserves_sha256_and_returns_unknown(self) -> None:
        run_dir = self._run_dir("bad_utf8")
        raw = b"bad bytes \xff\xfe\x80\n  N o r m a l    t e r m i n a t i o n\n"
        (run_dir / "messag").write_bytes(raw)
        expected_sha = hashlib.sha256(raw).hexdigest()

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["exitCode"], 3)
        ev_items = [ev for chk in result["checks"] for ev in chk["evidence"] if ev["relativePath"] == "messag"]
        self.assertTrue(any(ev["evidenceType"] == "parse_error" and ev["sha256"] == expected_sha for ev in ev_items))

    def test_required_log_missing_and_present_with_dedup(self) -> None:
        run_dir = self._run_dir("req_log")
        sub = run_dir / "solver"
        sub.mkdir()
        shutil.copyfile(FIXTURES_DIR / "normal.txt", sub / "custom.log")

        res_ok = self.check_job(run_dir, required_logs=("solver/custom.log", "solver/custom.log"))
        self.assertEqual(res_ok["overallStatus"], "PASS")
        self.assertEqual(res_ok["exitCode"], 0)
        self.assertEqual(res_ok["scope"]["checkedFiles"], ["solver/custom.log"])

        res_missing = self.check_job(run_dir, required_logs=("missing.log",))
        self.assertEqual(res_missing["overallStatus"], "FAIL")
        self.assertEqual(res_missing["exitCode"], 1)

    def test_expected_output_missing_empty_nonempty_and_fail_precedence(self) -> None:
        run_dir = self._run_dir("exp_out")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")

        res_missing = self.check_job(run_dir, expected_outputs=("d3plot",))
        self.assertEqual(res_missing["overallStatus"], "UNKNOWN")
        self.assertEqual(res_missing["exitCode"], 3)

        (run_dir / "d3plot").write_bytes(b"")
        res_empty = self.check_job(run_dir, expected_outputs=("d3plot",))
        self.assertEqual(res_empty["overallStatus"], "UNKNOWN")
        self.assertEqual(res_empty["exitCode"], 3)

        (run_dir / "d3plot").write_bytes(b"synthetic-binary-placeholder")
        res_ok = self.check_job(run_dir, expected_outputs=("d3plot",))
        self.assertEqual(res_ok["overallStatus"], "PASS")
        self.assertEqual(res_ok["exitCode"], 0)
        inv = [item for item in res_ok["resultInventory"] if item["relativePath"] == "d3plot"]
        self.assertEqual(len(inv), 1)
        self.assertTrue(inv[0]["nonEmpty"])
        self.assertIn("validity", inv[0]["note"].lower())

        # When log itself FAILs and expected output is missing, FAIL (exit 1) wins over UNKNOWN.
        run_fail = self._run_dir("exp_out_with_fail")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_fail / "messag")
        res_fail = self.check_job(run_fail, expected_outputs=("d3plot",))
        self.assertEqual(res_fail["overallStatus"], "FAIL")
        self.assertEqual(res_fail["exitCode"], 1)

    def test_auto_discovery_allowlist(self) -> None:
        run_dir = self._run_dir("allowlist")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_dir / "mesh.k")
        shutil.copyfile(FIXTURES_DIR / "error.txt", run_dir / "message.txt")
        sub = run_dir / "sub"
        sub.mkdir()
        shutil.copyfile(FIXTURES_DIR / "error.txt", sub / "messag")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["exitCode"], 0)
        self.assertEqual(result["scope"]["checkedFiles"], ["messag"])

    def test_explicit_physical_validation_not_run_check(self) -> None:
        run_dir = self._run_dir("phys_not_run")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["exitCode"], 0)
        phys_checks = [chk for chk in result["checks"] if chk["id"] == "physical_validation"]
        self.assertEqual(len(phys_checks), 1)
        chk = phys_checks[0]
        self.assertEqual(chk["status"], "NOT_RUN")
        self.assertEqual(chk["actual"], "NOT_RUN")
        self.assertTrue(any(ev["evidenceType"] == "physical_validation_not_run" for ev in chk["evidence"]))

    def test_mpp_missing_rank_zero_without_expected_count_fails(self) -> None:
        run_dir = self._run_dir("mpp_no_rank0")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "mes0001")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "mes0002")

        result = self.check_job(run_dir)
        self.assertEqual(result["overallStatus"], "FAIL")
        self.assertEqual(result["exitCode"], 1)
        mpp_checks = [chk for chk in result["checks"] if chk["id"] == "mpp_rank_completeness"]
        self.assertEqual(len(mpp_checks), 1)
        self.assertEqual(mpp_checks[0]["status"], "FAIL")
        self.assertIn("0", mpp_checks[0]["actual"])

    def test_expected_output_directory_is_unknown_not_pass(self) -> None:
        run_dir = self._run_dir("exp_out_dir")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "messag")
        (run_dir / "d3plot").mkdir()

        result = self.check_job(run_dir, expected_outputs=("d3plot",))
        self.assertEqual(result["overallStatus"], "UNKNOWN")
        self.assertEqual(result["exitCode"], 3)
        inv = [item for item in result["resultInventory"] if item["relativePath"] == "d3plot"]
        self.assertEqual(len(inv), 1)
        self.assertTrue(inv[0]["exists"])
        self.assertIsNone(inv[0]["nonEmpty"])
        self.assertIsNone(inv[0]["sizeBytes"])
        self.assertIsNone(inv[0]["sha256"])
        out_checks = [chk for chk in result["checks"] if chk["id"] == "expected_output.d3plot"]
        self.assertEqual(len(out_checks), 1)
        self.assertEqual(out_checks[0]["status"], "UNKNOWN")
        self.assertEqual(out_checks[0]["actual"], "not_regular_file")

    def test_required_log_case_insensitive_dedup_on_windows(self) -> None:
        run_dir = self._run_dir("win_case_dedup")
        shutil.copyfile(FIXTURES_DIR / "normal.txt", run_dir / "D3HSP")

        if os.name == "nt":
            result = self.check_job(run_dir, required_logs=("d3hsp",))
        else:
            # Patch only this module's OS view, not the global os module
            # used by pathlib. Use the existing spelling first so this
            # tests deduplication even on a case-sensitive filesystem.
            with mock.patch("job_log.os", wraps=os) as job_os:
                job_os.name = "nt"
                result = self.check_job(run_dir, required_logs=("D3HSP", "d3hsp"))

        self.assertEqual(result["overallStatus"], "PASS")
        self.assertEqual(result["exitCode"], 0)
        log_checks = [chk for chk in result["checks"] if chk["id"].startswith("log_termination.")]
        self.assertEqual(len(log_checks), 1, f"Expected single deduplicated log check, got {log_checks}")
        self.assertEqual(len(result["scope"]["checkedFiles"]), 1)



if __name__ == "__main__":
    unittest.main()
