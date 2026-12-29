"""End-to-end demo, workflow router, link integrity, and hygiene tests (M4)."""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

SKILL_ROOT = Path(__file__).resolve().parents[1]
LS_DYNA_ROOT = SKILL_ROOT.parent
SKILL_TOP_ROOT = LS_DYNA_ROOT.parent
SCRIPT_PATH = SKILL_ROOT / "scripts" / "check.py"
DEMO_ROOT = SKILL_ROOT / "examples" / "elastic-tensile-coupon"
TESTS_DIR = Path(__file__).resolve().parent

if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_evidence_contract import _load_schema, _validate_ref  # noqa: E402

ABSOLUTE_PATH_PATTERNS = [
    re.compile(r"[A-Za-z]:\\"),
    re.compile(r"[A-Za-z]:/"),
    re.compile(r"/Users/"),
    re.compile(r"/home/"),
    re.compile(r"/tmp/"),
    re.compile(r"\\\\[A-Za-z0-9_.-]+\\"),
]

PERSONAL_HOST_PATTERNS = [
    re.compile(r"[Cc]:\\[Uu]sers\\"),
    re.compile(r"[Cc]:/[Uu]sers/"),
    re.compile(r"/Users/"),
    re.compile(r"/home/"),
]

MD_LINK_RE = re.compile(r"\[[^\]]+\]\(([^)#]+)(?:#[^)]*)?\)")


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


def _find_absolute_paths(text: str, run_dir: Path | None = None) -> list[str]:
    found: list[str] = []
    for pat in ABSOLUTE_PATH_PATTERNS:
        m = pat.search(text)
        if m:
            found.append(f"matched {pat.pattern!r}: {m.group(0)!r}")
    if run_dir is not None:
        for token in (str(run_dir), run_dir.as_posix(), str(run_dir.parent), run_dir.parent.as_posix()):
            if token and token in text:
                found.append(f"leaked path token: {token!r}")
    return found


def _parse_frontmatter(md_text: str) -> dict[str, str]:
    if not md_text.startswith("---"):
        return {}
    parts = md_text.split("---", 2)
    if len(parts) < 3:
        return {}
    data: dict[str, str] = {}
    for line in parts[1].splitlines():
        line = line.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        k, v = line.split(":", 1)
        data[k.strip()] = v.strip().strip("'\"")
    return data


def _extract_relative_links(md_text: str) -> list[str]:
    links: list[str] = []
    for match in MD_LINK_RE.finditer(md_text):
        target = match.group(1).strip()
        if not target or target.startswith(("http://", "https://", "mailto:", "file://")):
            continue
        links.append(target)
    return links


class EndToEndDemoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.schema = _load_schema()

    def _assert_schema_valid(self, payload: dict[str, Any]) -> None:
        errors = _validate_ref(payload, self.schema, self.schema, "$")
        self.assertEqual(errors, [], msg=f"Schema validation errors: {errors}")

    def test_pass_run_end_to_end_and_readonly(self) -> None:
        self.assertTrue(DEMO_ROOT.is_dir(), f"Missing demo directory: {DEMO_ROOT}")
        pass_dir = DEMO_ROOT / "pass_run"
        self.assertTrue(pass_dir.is_dir(), f"Missing pass_run directory: {pass_dir}")

        before = _snapshot_tree(DEMO_ROOT)

        # 1. deck preflight (twice for determinism)
        r_deck_1 = _run_cli(
            "deck",
            "--run-dir",
            str(pass_dir),
            "--input",
            "main.k",
            "--spec",
            str(pass_dir / "deck_spec.json"),
            "--json",
        )
        r_deck_2 = _run_cli(
            "deck",
            "--run-dir",
            str(pass_dir),
            "--input",
            "main.k",
            "--spec",
            str(pass_dir / "deck_spec.json"),
            "--json",
        )
        self.assertEqual(r_deck_1.returncode, 0, msg=r_deck_1.stdout + r_deck_1.stderr)
        self.assertEqual(r_deck_1.stdout, r_deck_2.stdout, "deck output must be deterministic")
        self.assertEqual(_find_absolute_paths(r_deck_1.stdout + r_deck_1.stderr, pass_dir), [])
        deck_payload = json.loads(r_deck_1.stdout)
        self._assert_schema_valid(deck_payload)
        self.assertEqual(deck_payload["overallStatus"], "PASS")
        self.assertEqual(deck_payload["physicalValidation"], "NOT_RUN")

        # 2. run-plan (unavailable solver -> dryRun, shell: false, NOT_RUN, exit 0)
        r_plan = _run_cli(
            "run-plan",
            "--run-dir",
            str(pass_dir),
            "--input",
            "main.k",
            "--solver",
            "ls-dyna-not-installed",
            "--ncpus",
            "1",
            "--memory",
            "200m",
            "--json",
        )
        self.assertEqual(r_plan.returncode, 0, msg=r_plan.stdout + r_plan.stderr)
        self.assertEqual(_find_absolute_paths(r_plan.stdout + r_plan.stderr, pass_dir), [])
        plan_payload = json.loads(r_plan.stdout)
        self._assert_schema_valid(plan_payload)
        self.assertEqual(plan_payload["overallStatus"], "NOT_RUN")
        self.assertEqual(plan_payload["solverStatus"], "NOT_RUN")
        self.assertEqual(plan_payload["physicalValidation"], "NOT_RUN")
        self.assertIs(plan_payload["metrics"]["dryRun"], True)
        self.assertIs(plan_payload["metrics"]["shell"], False)
        self.assertEqual(plan_payload["metrics"]["solverAvailability"], "UNAVAILABLE")

        # 3. sweep-plan (reproducible matrix, NOT_RUN, exit 0)
        r_sweep_1 = _run_cli("sweep-plan", "--spec", str(pass_dir / "sweep_spec.json"), "--json")
        r_sweep_2 = _run_cli("sweep-plan", "--spec", str(pass_dir / "sweep_spec.json"), "--json")
        self.assertEqual(r_sweep_1.returncode, 0, msg=r_sweep_1.stdout + r_sweep_1.stderr)
        self.assertEqual(r_sweep_1.stdout, r_sweep_2.stdout, "sweep-plan output must be deterministic")
        self.assertEqual(_find_absolute_paths(r_sweep_1.stdout + r_sweep_1.stderr, pass_dir), [])
        sweep_payload = json.loads(r_sweep_1.stdout)
        self._assert_schema_valid(sweep_payload)
        self.assertEqual(sweep_payload["overallStatus"], "NOT_RUN")
        self.assertEqual(sweep_payload["physicalValidation"], "NOT_RUN")
        self.assertGreater(len(sweep_payload["metrics"]["matrix"]), 0)

        # 4. job evidence gate
        r_job = _run_cli("job", "--run-dir", str(pass_dir), "--json")
        self.assertEqual(r_job.returncode, 0, msg=r_job.stdout + r_job.stderr)
        self.assertEqual(_find_absolute_paths(r_job.stdout + r_job.stderr, pass_dir), [])
        job_payload = json.loads(r_job.stdout)
        self._assert_schema_valid(job_payload)
        self.assertEqual(job_payload["overallStatus"], "PASS")
        self.assertEqual(job_payload["solverStatus"], "NORMAL_TERMINATION")
        self.assertEqual(job_payload["physicalValidation"], "NOT_RUN")

        # 5. results numerical check (exact hand-calc checks)
        r_res = _run_cli(
            "results",
            "--run-dir",
            str(pass_dir),
            "--spec",
            str(pass_dir / "results_spec.json"),
            "--json",
        )
        self.assertEqual(r_res.returncode, 0, msg=r_res.stdout + r_res.stderr)
        self.assertEqual(_find_absolute_paths(r_res.stdout + r_res.stderr, pass_dir), [])
        res_payload = json.loads(r_res.stdout)
        self._assert_schema_valid(res_payload)
        self.assertEqual(res_payload["overallStatus"], "PASS")
        self.assertEqual(res_payload["physicalValidation"], "NOT_RUN")

        metrics = res_payload["metrics"]
        self.assertAlmostEqual(metrics["glstat"]["energyRatioMin"], 1.0, places=9)
        self.assertAlmostEqual(metrics["glstat"]["energyRatioMax"], 1.0, places=9)
        self.assertAlmostEqual(metrics["glstat"]["maxHourglassToInternalRatio"], 0.01, places=9)
        self.assertAlmostEqual(metrics["comparison"]["rmse"], 0.0, places=9)

        # Verify strict read-only guarantee across entire demo directory
        after = _snapshot_tree(DEMO_ROOT)
        self.assertEqual(before, after, "All 5 CLI commands must leave examples/elastic-tensile-coupon untouched")

    def test_fail_run_end_to_end(self) -> None:
        fail_dir = DEMO_ROOT / "fail_run"
        self.assertTrue(fail_dir.is_dir(), f"Missing fail_run directory: {fail_dir}")

        r_job = _run_cli("job", "--run-dir", str(fail_dir), "--json")
        self.assertEqual(r_job.returncode, 1, msg=r_job.stdout + r_job.stderr)
        self.assertEqual(_find_absolute_paths(r_job.stdout + r_job.stderr, fail_dir), [])
        job_payload = json.loads(r_job.stdout)
        self._assert_schema_valid(job_payload)
        self.assertEqual(job_payload["overallStatus"], "FAIL")
        self.assertEqual(job_payload["solverStatus"], "ERROR_TERMINATION")
        self.assertEqual(job_payload["physicalValidation"], "NOT_RUN")

        r_res = _run_cli(
            "results",
            "--run-dir",
            str(fail_dir),
            "--spec",
            str(fail_dir / "results_spec.json"),
            "--json",
        )
        self.assertEqual(r_res.returncode, 1, msg=r_res.stdout + r_res.stderr)
        self.assertEqual(_find_absolute_paths(r_res.stdout + r_res.stderr, fail_dir), [])
        res_payload = json.loads(r_res.stdout)
        self._assert_schema_valid(res_payload)
        self.assertEqual(res_payload["overallStatus"], "FAIL")
        self.assertEqual(res_payload["physicalValidation"], "NOT_RUN")

    def test_unknown_run_end_to_end(self) -> None:
        unk_dir = DEMO_ROOT / "unknown_run"
        self.assertTrue(unk_dir.is_dir(), f"Missing unknown_run directory: {unk_dir}")

        r_job = _run_cli("job", "--run-dir", str(unk_dir), "--json")
        self.assertEqual(r_job.returncode, 3, msg=r_job.stdout + r_job.stderr)
        self.assertEqual(_find_absolute_paths(r_job.stdout + r_job.stderr, unk_dir), [])
        job_payload = json.loads(r_job.stdout)
        self._assert_schema_valid(job_payload)
        self.assertEqual(job_payload["overallStatus"], "UNKNOWN")
        self.assertEqual(job_payload["solverStatus"], "INCOMPLETE")
        self.assertEqual(job_payload["physicalValidation"], "NOT_RUN")

        r_res = _run_cli(
            "results",
            "--run-dir",
            str(unk_dir),
            "--spec",
            str(unk_dir / "results_spec.json"),
            "--json",
        )
        self.assertEqual(r_res.returncode, 3, msg=r_res.stdout + r_res.stderr)
        self.assertEqual(_find_absolute_paths(r_res.stdout + r_res.stderr, unk_dir), [])
        res_payload = json.loads(r_res.stdout)
        self._assert_schema_valid(res_payload)
        self.assertEqual(res_payload["overallStatus"], "UNKNOWN")
        self.assertEqual(res_payload["physicalValidation"], "NOT_RUN")

    def test_skill_frontmatter_and_router_structure(self) -> None:
        skill_md = (SKILL_ROOT / "SKILL.md").read_text(encoding="utf-8")
        fm = _parse_frontmatter(skill_md)
        self.assertEqual(fm.get("name"), "lsdyna-evidence-check")
        self.assertTrue(fm.get("description"), "SKILL.md description must be non-empty")

        required_terms = [
            "deck",
            "run-plan",
            "sweep-plan",
            "job",
            "results",
            "NOT_RUN",
            "physicalValidation",
            "Material_Model",
            "arTIco",
            "MIT",
        ]
        for term in required_terms:
            with self.subTest(term=term):
                self.assertIn(term, skill_md, f"SKILL.md must reference {term!r}")

        lowered = skill_md.lower()
        self.assertIn("not installed", lowered, "SKILL.md must include guidance when LS-DYNA is not installed")
        self.assertIn("never", lowered, "SKILL.md must state guardrails (e.g. never silently modify/repair physics)")
        self.assertIn("user-confirm", lowered.replace("user confirm", "user-confirm"), "SKILL.md must document user-confirmed setup")

    def test_markdown_relative_links_resolve(self) -> None:
        docs_to_check = [
            LS_DYNA_ROOT / "README.md",
            SKILL_ROOT / "SKILL.md",
            SKILL_ROOT / "README.md",
            DEMO_ROOT / "README.md",
        ]
        broken: list[str] = []
        for doc in docs_to_check:
            self.assertTrue(doc.is_file(), f"Expected documentation file missing: {doc}")
            text = doc.read_text(encoding="utf-8")
            for rel in _extract_relative_links(text):
                target = (doc.parent / rel).resolve()
                if not target.exists():
                    broken.append(f"{doc.relative_to(SKILL_TOP_ROOT).as_posix()} -> {rel}")

        # Check LS-DYNA entries in Skill/README.md and Skill/README.zh-CN.md
        for index_name in ("README.md", "README.zh-CN.md"):
            index_doc = SKILL_TOP_ROOT / index_name
            text = index_doc.read_text(encoding="utf-8")
            for rel in _extract_relative_links(text):
                if "ls-dyna" in rel:
                    target = (index_doc.parent / rel).resolve()
                    if not target.exists():
                        broken.append(f"{index_name} -> {rel}")

        self.assertEqual(broken, [], msg=f"Broken relative markdown links: {broken}")

    def test_no_personal_or_host_absolute_paths_in_ls_dyna_tree(self) -> None:
        hits: list[str] = []
        for entry in sorted(LS_DYNA_ROOT.rglob("*")):
            if not entry.is_file():
                continue
            # Exclude test scripts that intentionally embed synthetic negative patterns.
            if entry.parent == TESTS_DIR and entry.suffix == ".py":
                continue
            if entry.suffix not in {".py", ".md", ".json", ".txt", ".csv", ".k"} and entry.name not in {"d3hsp", "messag", "glstat", "nodout", "bndout"}:
                continue
            try:
                content = entry.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                continue
            for pat in PERSONAL_HOST_PATTERNS:
                m = pat.search(content)
                if m:
                    rel = entry.relative_to(LS_DYNA_ROOT).as_posix()
                    hits.append(f"{rel}: matched {pat.pattern!r} ({m.group(0)!r})")
        self.assertEqual(hits, [], msg=f"Found personal/host absolute paths: {hits}")


if __name__ == "__main__":
    unittest.main()
