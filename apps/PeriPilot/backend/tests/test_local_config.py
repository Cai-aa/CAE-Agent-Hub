import json
import os
from pathlib import Path
import subprocess
import sys

from peripilot import config, executor


def test_explicit_tool_overrides_win(tmp_path):
    names = {"PERIDIGM_BIN": str(tmp_path / "solver"), "PERIDIGM_SOURCE_ENV": str(tmp_path / "env"),
             "PERIDIGM_PVBATCH": str(tmp_path / "pvbatch")}
    proc = subprocess.run([sys.executable, "-c", "from peripilot import config as c; import json; "
                           "print(json.dumps([str(c.PERIDIGM_BIN), str(c.SOURCE_ENV), str(c.PVBATCH)]))"],
                          env={**os.environ, **names}, capture_output=True, text=True, check=True)
    assert json.loads(proc.stdout) == list(names.values())


def test_local_wrapper_forces_single_blas_thread():
    wrapper = Path(config.__file__).with_name("local-env.sh")
    proc = subprocess.run(["bash", str(wrapper), sys.executable, "-c", "import os; print(os.environ['OPENBLAS_NUM_THREADS'])"],
                          env={**os.environ, "OPENBLAS_NUM_THREADS": "32"}, capture_output=True, text=True, check=True)
    assert proc.stdout.strip() == "1"


def test_timing_table_uses_final_solver_total():
    text = "Wallclock Time (seconds):\n  Total 0.003\nWallclock Time (seconds):\n Min Max Ave\n Internal Force 1 2 1.5\n Total 3 4 3.5\n"
    assert executor.parse_log(text)["peridigm_wallclock_s"] == 4


def test_xml_retry_classifies_only_the_final_attempt():
    text = "Error, YAML reader not available. yaml-cpp\nWallclock Time (seconds):\n Total 0.003\n"
    text += "\n### YAML unavailable; typed XML adapter: solver input.xml\nUTILITIES17constructFrameSet\n"
    assert executor.classify(text, 139)["class"] == "E1"
    assert "peridigm_wallclock_s" not in executor.parse_log(text)
