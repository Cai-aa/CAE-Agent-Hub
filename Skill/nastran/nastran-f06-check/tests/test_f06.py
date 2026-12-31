"""All examples are hand-written. No solver installation is needed."""

import json
from pathlib import Path
import subprocess
import sys

import pytest

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "scripts" / "check_f06.py"


def run(path, code):
    proc = subprocess.run(
        [sys.executable, "-I", "-S", str(SCRIPT), str(path)],
        capture_output=True, text=True, check=False,
    )
    assert proc.returncode == code, proc.stderr
    assert not proc.stderr
    return json.loads(proc.stdout)


@pytest.mark.parametrize("kind", ["USER", "SYSTEM"])
def test_fatal_wins(tmp_path, kind):
    content = (HERE / "fatal.f06").read_bytes().replace(b"USER", kind.encode())
    path = tmp_path / "job.f06"
    path.write_bytes(content)
    result = run(path, 1)
    assert result["status"] == "fail"
    assert result["fatal"] == {"kind": kind, "line": 2}
    assert result["end_line"] == 3
    assert path.read_bytes() == content
    assert list(tmp_path.iterdir()) == [path]


def test_log_only():
    result = run(HERE / "normal.f06", 0)
    assert result["status"] == "pass"
    assert result["fatal"] is None
    assert result["end_line"] == 2
    assert "Log check only" in result["action"]


def test_incomplete():
    result = run(HERE / "truncated.f06", 2)
    assert result["status"] == "unknown"
    assert result["fatal"] is result["end_line"] is None
    assert "job status" in result["action"]


def test_missing(tmp_path):
    assert run(tmp_path / "missing.f06", 2)["status"] == "unknown"


@pytest.mark.parametrize("content, code", [
    (b"END OF JOB\r\n0 *** system  fatal message 123\r\n", 1),
    (b"\xff\r\nUSER FATAL MESSAGE", 1),
    (b"TITLE = END OF JOB\n$ USER FATAL MESSAGE\n", 2),
    (b"", 2),
])
def test_marker_boundaries(tmp_path, content, code):
    path = tmp_path / "input.f06"
    path.write_bytes(content)
    run(path, code)
