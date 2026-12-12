"""file_format 模块单元测试（无需 MxSim 安装）。"""
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from mxsim_mcp.file_format import (
    CantileverParams,
    cantilever_analytical,
    generate_cantilever_mx,
    write_mx_file,
)


def test_analytical_default():
    params = CantileverParams()
    result = cantilever_analytical(params)
    # I = 10×10³/12 = 833.33 mm⁴
    # δ = 1000×200³/(3×210000×833.33) ≈ 15.238 mm
    assert abs(result["tip_displacement_mm"] - 15.238) < 0.01
    assert abs(result["max_stress_MPa"] - 1200.0) < 1.0


def test_analytical_custom():
    p = CantileverParams(length=100, width=5, height=5, E=70000, tip_load=500)
    r = cantilever_analytical(p)
    I = 5 * 5**3 / 12
    delta_expected = 500 * 100**3 / (3 * 70000 * I)
    assert abs(r["tip_displacement_mm"] - delta_expected) < 1e-4


def test_generate_mx_has_keywords():
    content = generate_cantilever_mx()
    assert "*implicit_analysis" in content
    assert "*node" in content
    assert "*element" in content
    assert "*material" in content
    assert "*spc" in content
    assert "*end*" in content
    # 位移驱动：有固定端 + 端部位移两个 spc 定义
    assert content.count("*spc,") == 2


def test_generate_mx_node_count():
    params = CantileverParams(length=10, width=5, height=5, mesh_size=5)
    content = generate_cantilever_mx(params)
    # 确认节点行存在（格式：  id,  x,  y,  z）
    node_lines = [l for l in content.splitlines() if l.strip() and l.strip()[0].isdigit()]
    assert len(node_lines) > 0


def test_write_mx_file(tmp_path):
    content = generate_cantilever_mx()
    out = tmp_path / "test.mx"
    result = write_mx_file(content, str(out))
    assert Path(result).exists()
    text = Path(result).read_text(encoding="utf-8")
    assert "*implicit_analysis" in text


def test_write_mx_file_tempfile():
    content = generate_cantilever_mx()
    result = write_mx_file(content)  # None → 临时文件
    assert Path(result).exists()
    Path(result).unlink()


def test_mx_force_direction():
    """端部位移应为 Z 方向（DOF 3），且对应负方向（向下）。"""
    params = CantileverParams(tip_load=1000.0)
    content = generate_cantilever_mx(params)
    idx = content.find('name = "TIP_DISP"')
    assert idx != -1
    after = content[idx:]
    assert "3, -" in after
