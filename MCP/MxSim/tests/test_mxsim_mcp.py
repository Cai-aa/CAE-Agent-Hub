"""
MxSim MCP 单元测试

测试范围：
  - 环境检测
  - 文件验证
  - 网格生成（若 gmsh 可用）
  - 结果解析
"""

import sys
import tempfile
from pathlib import Path

# 添加 src 到 path
sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

from mxsim_mcp.environment import detect_mxsim
from mxsim_mcp.file_format import generate_cantilever_mx, write_mx_file, CantileverParams
from mxsim_mcp.postprocessing import parse_msg_file, extract_results


def test_detect_mxsim():
    """测试 MxSim 环境检测"""
    print("\n[TEST] 检测 MxSim 安装...")
    result = detect_mxsim()

    assert isinstance(result, dict), "返回值应为 dict"
    assert "found" in result, "缺少 'found' 字段"

    if result["found"]:
        print(f"  ✓ 找到 MxSim：{result['root']}")
        print(f"    版本：{result['version']}")
        print(f"    许可证：{result['license_days']} 天")
    else:
        print("  ⚠ 未找到 MxSim.Mechanical（继续其他测试）")


def test_generate_cantilever():
    """测试悬臂梁 .mx 文件生成"""
    print("\n[TEST] 生成悬臂梁模型...")

    with tempfile.TemporaryDirectory() as tmpdir:
        mx_path = Path(tmpdir) / "test_cantilever.mx"

        params = CantileverParams(
            length=200.0,
            width=10.0,
            height=10.0,
            E=210000.0,
            nu=0.3,
            rho=7.85e-9,
            tip_load=1000.0,
            mesh_size=5.0,  # 粗网格用于快速测试
        )

        content = generate_cantilever_mx(params)
        write_mx_file(content, str(mx_path))

        assert mx_path.exists(), ".mx 文件未生成"
        content = mx_path.read_text()

        # 验证关键关键字
        assert "*implicit_analysis" in content, "缺失 *implicit_analysis"
        assert "*node" in content, "缺失 *node"
        assert "*element" in content, "缺失 *element"
        assert "*material" in content, "缺失 *material"
        assert "*spc" in content, "缺失 *spc"

        print(f"  ✓ 生成 .mx 文件：{mx_path.stat().st_size} 字节")
        print(f"    包含关键字：*implicit_analysis, *node, *element, *material, *spc")


def _validate_mx_file(mx_path):
    """本地验证函数（不依赖 MCP 服务器）"""
    mx_path = Path(mx_path).resolve()

    errors = []
    warnings = []
    info = {
        "has_implicit_analysis": False,
        "has_eigrl": False,
        "eigrl_v2_value": None,
        "analysis_type": None,
        "element_types": set(),
        "node_count": 0,
        "element_count": 0,
        "has_spc": False,
        "has_cload": False,
    }

    content = mx_path.read_text(encoding="utf-8", errors="replace")
    lines = content.splitlines()

    # 检查 *implicit_analysis
    if "*implicit_analysis" not in content:
        errors.append("缺失 *implicit_analysis 关键字")
    else:
        info["has_implicit_analysis"] = True

    # 检查 *analysis 和分析类型
    for line in lines:
        if "*analysis" in line.lower():
            info["analysis_type"] = line
            if "type = modes" in line.lower() or "type=modes" in line.lower():
                info["has_eigrl"] = True

    # 检查 eigrl V2 参数
    if info["has_eigrl"]:
        for i, line in enumerate(lines):
            if "*eigrl" in line.lower():
                for j in range(i + 1, min(i + 5, len(lines))):
                    data_line = lines[j].strip()
                    if data_line and not data_line.startswith("*"):
                        parts = data_line.split(",")
                        if len(parts) >= 2:
                            try:
                                v2 = float(parts[1].strip())
                                info["eigrl_v2_value"] = v2
                                if v2 == 0:
                                    errors.append("*eigrl 的 V2（频率上界）为 0（陷阱）")
                            except ValueError:
                                pass
                        break

    # 统计单元和节点
    for line in lines:
        if "*element" in line.lower():
            if "d3t4" in line.lower():
                info["element_types"].add("D3T4")
            elif "d3t10" in line.lower():
                info["element_types"].add("D3T10")

    info["has_spc"] = "*spc" in content.lower()
    info["has_cload"] = "*cload" in content.lower()
    info["element_types"] = list(info["element_types"])

    return {
        "success": len(errors) == 0,
        "errors": errors,
        "warnings": warnings,
        "info": info,
    }


def test_validate_mx_file():
    """测试 .mx 文件验证"""
    print("\n[TEST] 验证 .mx 文件...")

    with tempfile.TemporaryDirectory() as tmpdir:
        mx_path = Path(tmpdir) / "test.mx"

        # 生成测试文件
        params = CantileverParams(mesh_size=5.0)
        content = generate_cantilever_mx(params)
        write_mx_file(content, str(mx_path))

        # 测试验证函数
        result = _validate_mx_file(str(mx_path))

        assert result["success"], "验证失败：" + str(result.get("errors"))
        print(f"  ✓ 验证通过")
        print(f"    *implicit_analysis: {result['info']['has_implicit_analysis']}")
        print(f"    Element types: {result['info']['element_types']}")


def test_validate_modal_zero():
    """测试 eigrl V2=0 检测"""
    print("\n[TEST] 检测 eigrl V2=0 陷阱...")

    with tempfile.TemporaryDirectory() as tmpdir:
        mx_path = Path(tmpdir) / "test_modal_bad.mx"

        # 创建包含 eigrl V2=0 的测试文件
        bad_content = """*implicit_analysis
*subcase, name = "Case_1"
*analysis, type = modes, solver = blocklanczos
*eigrl, normalization = displacement
0, 0, 10
*spc
"FIX_TOP"
*output
displacement
"""
        mx_path.write_text(bad_content)

        result = _validate_mx_file(str(mx_path))

        assert not result["success"], "应检测到 eigrl V2=0 错误"
        assert any("V2" in e for e in result["errors"]), "错误消息应提及 V2"
        print(f"  ✓ 检测到 eigrl V2=0 陷阱")
        print(f"    错误: {result['errors'][0][:60]}...")


def test_gmsh_availability():
    """测试 gmsh 依赖"""
    print("\n[TEST] 检查 gmsh 依赖...")

    try:
        import gmsh
        print(f"  ✓ gmsh 已安装")
    except ImportError:
        print(f"  ⚠ gmsh 未安装（可选）")
        print(f"    安装: pip install gmsh")


def test_geometry_import():
    """测试几何导入（若 gmsh 可用）"""
    print("\n[TEST] 测试几何导入...")

    try:
        import gmsh
    except ImportError:
        print("  ⊘ 跳过（gmsh 未安装）")
        return

    print("  ✓ gmsh 可用（实际导入测试需要 STEP 文件）")


def test_postprocessing():
    """测试结果后处理"""
    print("\n[TEST] 测试结果后处理...")

    with tempfile.TemporaryDirectory() as tmpdir:
        # 创建测试 .msg 文件（英文格式避免编码问题）
        msg_path = Path(tmpdir) / "test.msg"
        msg_content = "Test message file for postprocessing"
        msg_path.write_text(msg_content, encoding="utf-8")

        # 测试解析
        result = parse_msg_file(str(msg_path))
        assert isinstance(result, dict), "应返回 dict"

        print(f"  ✓ 后处理解析通过")
        print(f"    返回字段: {list(result.keys())[:5]}...")

        # 测试结果提取
        results = extract_results(tmpdir, "test")
        assert results["status"] in ["completed", "unknown", "failed"], "状态异常"
        print(f"    提取状态: {results['status']}")


def test_server_validate_mx_missing_analysis():
    """回归测试：.mx 缺少 *analysis 行时，mxsim_validate_mx_file 不应抛出 TypeError。"""
    try:
        from mxsim_mcp.server import mxsim_validate_mx_file
    except RuntimeError:
        return  # mcp 未安装时跳过

    with tempfile.TemporaryDirectory() as tmpdir:
        mx_path = Path(tmpdir) / "no_analysis.mx"
        mx_path.write_text(
            "*implicit_analysis\n"
            '*element, type = D3T4, part = "BEAM-1", section = "Property_1"\n'
            "  1, 1, 2, 3, 4\n"
            "*end*\n",
            encoding="utf-8",
        )
        result = mxsim_validate_mx_file(str(mx_path))
        assert result["success"] is True
        assert result["info"]["analysis_type"] is None
        assert "D3T4" in result["info"]["element_types"]


def run_all_tests():
    """运行所有测试"""
    print("=" * 70)
    print("MxSim MCP Unit Test Suite")
    print("=" * 70)

    tests = [
        ("Environment Detection", test_detect_mxsim),
        ("Cantilever Generation", test_generate_cantilever),
        ("File Validation", test_validate_mx_file),
        ("eigrl V2 Detection", test_validate_modal_zero),
        ("gmsh Check", test_gmsh_availability),
        ("Geometry Import", test_geometry_import),
        ("Postprocessing", test_postprocessing),
    ]

    passed = 0
    failed = 0

    for name, test_func in tests:
        try:
            test_func()
            passed += 1
        except AssertionError as e:
            print(f"  ✗ Assertion failed: {e}")
            failed += 1
        except Exception as e:
            print(f"  ✗ Exception: {type(e).__name__}: {e}")
            failed += 1

    print("\n" + "=" * 70)
    print(f"Test Results: {passed} passed, {failed} failed")
    print("=" * 70)

    return failed == 0


if __name__ == "__main__":
    success = run_all_tests()
    sys.exit(0 if success else 1)
