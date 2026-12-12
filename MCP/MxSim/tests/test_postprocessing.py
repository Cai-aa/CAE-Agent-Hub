"""postprocessing 模块单元测试。"""
import os
import sys
import tempfile
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mxsim_mcp.postprocessing import (
    parse_mxdat_log,
    parse_msg_file,
    parse_sta_file,
    find_result_files,
    extract_results,
    format_result_summary,
)


def _find_real_run_msg() -> Path | None:
    """按环境变量或系统临时目录查找实际悬臂梁求解产生的 .msg 文件。"""
    env_msg = os.environ.get("MXSIM_TEST_CANTILEVER_MSG", "").strip()
    if env_msg:
        p = Path(env_msg)
        return p if p.exists() else None
    temp_dir = Path(tempfile.gettempdir())
    cands = sorted(temp_dir.glob("mxsim_cantilever_*/cantilever.msg"))
    return cands[-1] if cands else None


REAL_RUN_MSG = _find_real_run_msg()


def test_parse_mxdat_log_real(tmp_path):
    """测试使用实际 MxSim 生成的 .mxdat 日志文件。"""
    real_log = Path(__file__).resolve().parents[3] / "--help.mxdat"
    if not real_log.exists():
        pytest.skip(f"Real .mxdat not found at {real_log}")

    result = parse_mxdat_log(real_log)
    assert isinstance(result, dict)
    assert result.get("version") is not None, "应能提取版本号"
    assert "2.0.3" in result["version"]


def test_parse_msg_real():
    """使用实际悬臂梁求解产生的 .msg 文件测试。"""
    if REAL_RUN_MSG is None or not REAL_RUN_MSG.exists():
        pytest.skip("No cantilever .msg file found in temp dir")
    result = parse_msg_file(REAL_RUN_MSG)
    assert result.get("converged") is True
    assert result.get("max_displacement_mm") is not None
    # 解析解是 15.238mm，FEM 结果应在合理范围内
    disp = result["max_displacement_mm"]
    assert 10.0 < disp < 20.0, f"Displacement {disp} out of expected range"
    assert result.get("solve_time_seconds") is not None


def test_parse_msg_synthetic(tmp_path):
    """合成 .msg 内容测试。"""
    msg = tmp_path / "test.msg"
    msg.write_text(
        'MxSim.Mechanical  2026-12-01\n'
        '"Case_1"    分    析    工     况\n'
        '    节点平均内力            5.876E+01    节点平均内力率         5.876E+01\n'
        '    最大余量力              0.000E+00    出现在节点     895 自由度       3\n'
        '    载荷步中的最大增量位移    1.501E+01\n'
        '    该迭代步中最大增量位移    1.501E+01    出现在节点    3332 自由度       3\n'
        '==== 已收敛 ====\n'
        '总的迭代步数为.............................:1\n'
        '总求解时间为..........................: 0:00:00(0.271 sec)\n'
        '"Case_1"    工    况    成     功\n',
        encoding="utf-8",
    )
    result = parse_msg_file(msg)
    assert result["converged"] is True
    assert abs(result["max_displacement_mm"] - 15.01) < 0.01
    assert result["max_disp_node"] == 3332
    assert result["max_disp_dof"] == 3
    assert result["iterations_total"] == 1
    assert abs(result["solve_time_seconds"] - 0.271) < 0.001


def test_parse_sta_synthetic(tmp_path):
    sta = tmp_path / "test.sta"
    sta.write_text(
        "=====     Summary of Interation Information       =====\n"
        "    STEP     INC     ATT     INRS      TOTAL_TIME        STEP_TIME         INC_TIME\n"
        "       1       1       1        1    1.000000e+00     1.000000e+00     1.000000e+00\n",
        encoding="utf-8",
    )
    result = parse_sta_file(sta)
    assert result["total_steps"] == 1
    assert result["steps"][0]["step"] == 1
    assert abs(result["steps"][0]["total_time"] - 1.0) < 1e-6


def test_parse_mxdat_synthetic(tmp_path):
    """测试合成日志解析（含分析总结块）。"""
    log = tmp_path / "test.mxdat"
    log.write_text(
        "**  version  2.0.3.0  **\n"
        "许可剩余时间: 210 天\n"
        "处理器核数：16\n"
        "SUBCASE 1 LINEAR STATIC\n"
        " STEP 1 LOAD FACTOR = 1.000\n"
        "分析总结\n"
        "  错误信息   0\n",
        encoding="utf-8",
    )
    result = parse_mxdat_log(log)
    assert result["version"] == "2.0.3.0"
    assert result["license_days"] == 210
    assert result["hardware"]["cpu_cores"] == 16
    assert result["analysis_summary_seen"] is True
    assert result["error_count"] == 0
    assert result["completed"] is True
    assert result["errors"] == []


def test_parse_mxdat_summary_nonzero_errors(tmp_path):
    """分析总结块错误信息非零时，不应标记为 completed。"""
    log = tmp_path / "err_summary.mxdat"
    log.write_text(
        "**  version  2.0.3.0  **\n"
        "分析总结\n"
        "  错误信息   2\n",
        encoding="utf-8",
    )
    result = parse_mxdat_log(log)
    assert result["analysis_summary_seen"] is True
    assert result["error_count"] == 2
    assert result["completed"] is False


def test_parse_mxdat_with_error(tmp_path):
    log = tmp_path / "err.mxdat"
    log.write_text(
        "**  version  2.0.3.0  **\n"
        " ***ERROR: 输入文件打开失败\n",
        encoding="utf-8",
    )
    result = parse_mxdat_log(log)
    assert len(result["errors"]) == 1
    assert "输入文件打开失败" in result["errors"][0]
    assert result["completed"] is False


def test_parse_mxdat_not_found(tmp_path):
    result = parse_mxdat_log(tmp_path / "nonexistent.mxdat")
    assert "error" in result


def test_find_result_files(tmp_path):
    (tmp_path / "job1.mxdat").write_text("log", encoding="utf-8")
    (tmp_path / "job1.msg").write_text("msg", encoding="utf-8")
    (tmp_path / "job1.sta").write_text("sta", encoding="utf-8")
    (tmp_path / "job1_Case_1_1.mxdb").write_bytes(b"\x00")
    files = find_result_files(tmp_path, "job1")
    assert files["mxdat"] is not None
    assert files["msg"] is not None
    assert files["sta"] is not None
    assert len(files["mxdb_files"]) == 1


def test_extract_results_no_files(tmp_path):
    result = extract_results(tmp_path, "nonexistent_job")
    assert result["status"] == "unknown"
    assert "note" in result


def test_format_result_summary():
    result = {
        "job_name": "test_job",
        "status": "completed",
        "log_summary": {"version": "2.0.3.0", "solve_time_str": "CPU TIME: 1.23s"},
        "msg_summary": {"solve_time_seconds": 0.271, "iterations_total": 1, "errors": []},
        "sta_summary": {"total_steps": 1},
        "displacement": {"max_mm": 15.01, "node": 3332, "dof": 3, "dof_label": "Z"},
        "stress": None,
        "note": "",
    }
    summary = format_result_summary(result)
    assert "test_job" in summary
    assert "completed" in summary
    assert "15.0100" in summary
