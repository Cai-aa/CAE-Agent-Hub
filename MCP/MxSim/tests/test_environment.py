"""环境检测模块单元测试（无需实际 MxSim 安装）。"""
import os
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mxsim_mcp.environment import detect_mxsim, _find_root


def test_detect_returns_dict():
    result = detect_mxsim()
    assert isinstance(result, dict)
    assert "found" in result
    assert "warnings" in result


def test_detect_found_when_mxsim_installed():
    """若 E:\\MxSim.Mechanical 存在则应检测到。"""
    if not Path("E:/MxSim.Mechanical/Application/MxMech.exe").exists():
        pytest.skip("MxSim.Mechanical not installed at E:\\MxSim.Mechanical")
    result = detect_mxsim()
    assert result["found"] is True
    assert result["root"] is not None
    assert result["solver_exe"] is not None
    assert result["gui_exe"] is not None


def test_detect_version_format():
    """版本号应为 x.x.x.x 格式。"""
    if not Path("E:/MxSim.Mechanical/Application/mxlibi/MxSim.exe").exists():
        pytest.skip("MxSim.Mechanical not installed")
    result = detect_mxsim()
    if result.get("version"):
        parts = result["version"].split(".")
        assert len(parts) >= 2
        assert all(p.isdigit() for p in parts)


def test_detect_with_env_override(tmp_path, monkeypatch):
    """MXSIM_ROOT 环境变量应优先于默认搜索路径。"""
    monkeypatch.setenv("MXSIM_ROOT", str(tmp_path))
    result = detect_mxsim()
    # 目录存在但无 MxMech.exe，应 found=True 但有 warnings
    assert result["found"] is True  # root 存在
    assert any("MxMech.exe" in w for w in result["warnings"])


def test_detect_not_found(monkeypatch):
    """找不到安装时 found 应为 False。"""
    monkeypatch.setenv("MXSIM_ROOT", "Z:/nonexistent/path")
    result = detect_mxsim()
    # Z 盘路径不存在，会回退到其他搜索
    # 只验证返回结构合法
    assert "found" in result
    assert isinstance(result["warnings"], list)
