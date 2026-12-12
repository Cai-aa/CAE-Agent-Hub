# MxSim.Mechanical MCP

**语言：** [English](README.md) | 中文

面向 [MxSim.Mechanical](https://www.mxsim.com) 隐式有限元求解器（v2.0.3.0+）的 MCP 服务器。  
可将 Codex、Claude Code、Claude Desktop、Cursor 等 AI 客户端连接到 MxSim 的无头命令行求解器，兼容 MCP v1 与 v2 SDK。

---

## 架构概览

```
AI Client (Codex / Claude Code)
        │  MCP stdio
        ▼
  mcp_server.py  (FastMCP / MCPServer)
        │
        ├── environment.py    – 检测 MxSim 安装目录与许可证状态
        ├── launcher.py       – 调用 MxSim.exe / DISATrans.exe
        ├── file_format.py    – 生成 .mx 输入文件与解析解基准
        ├── geometry.py       – STEP 导入与 gmsh TET10 网格划分（含中节点顺序修正）
        ├── postprocessing.py – 解析 .msg / .sta / .mxdat 结果
        ├── result_parsing.py – 读取 .mxdb 文件头与 Nastran .pch 文件
        └── project.py        – 保存与加载 .mxproj 工程记录

        │  subprocess
        ▼
  <MXSIM_ROOT>\Application\mxlibi\MxSim.exe
        │
        ├── <job>.mxdat   – 求解器日志与硬件/汇总信息
        ├── <job>.msg     – 收敛报告、最大位移、模态频率表 ★ 主要文本结果来源
        ├── <job>.sta     – 增量步汇总表
        └── <job>_<sub>_<inc>.mxdb  – 二进制结果数据库
```

**MxSim 输入格式**（`.mx`）：类似 Abaqus `.inp` 的纯文本 `*keyword` 格式。  
**求解方式**：纯命令行无头求解（`MxSim.exe <model.mx>`），无需启动 GUI。

---

## 安装

需要 Python 3.10+：

```powershell
py -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .[dev]
```

如需使用 STEP 导入与 TET10 网格划分（`mxsim_import_geometry`），可额外安装可选依赖 `gmsh`：

```powershell
.\.venv\Scripts\python.exe -m pip install gmsh
```

复制 `.env.example` 为 `.env` 并修改为本机路径：

```powershell
Copy-Item .env.example .env
```

主要环境变量：

```dotenv
MXSIM_ROOT=E:\MxSim.Mechanical
MXSIM_MCP_RUNS_DIR=E:\mxsim_runs
MXSIM_MCP_TIMEOUT=3600
```

---

## 快速开始

### 1. 验证环境安装

```powershell
.\.venv\Scripts\python.exe -c "
from mxsim_mcp.environment import detect_mxsim
import json; print(json.dumps(detect_mxsim(), indent=2, ensure_ascii=False))
"
```

### 2. 运行悬臂梁端到端演示

```powershell
.\.venv\Scripts\python.exe examples\cantilever_demo.py
```

### 3. 在 Claude Code / Claude Desktop 中注册

添加到 `claude_desktop_config.json` 或 `.claude/mcp.json`：

```json
{
  "mxsim": {
    "command": "C:\\path\\to\\MCP\\MxSim\\.venv\\Scripts\\python.exe",
    "args": ["-m", "mxsim_mcp"],
    "cwd": "C:\\path\\to\\MCP\\MxSim",
    "env": {
      "MXSIM_ROOT": "E:\\MxSim.Mechanical",
      "MXSIM_MCP_RUNS_DIR": "E:\\mxsim_runs"
    }
  }
}
```

### 4. 在 Codex 中注册

添加到 `~/.codex/config.toml`：

```toml
[mcp_servers.mxsim]
command = "C:\\path\\to\\MCP\\MxSim\\.venv\\Scripts\\python.exe"
args = ["-m", "mxsim_mcp"]
cwd = "C:\\path\\to\\MCP\\MxSim"
env = { MXSIM_ROOT = "E:\\MxSim.Mechanical" }
```

---

## MCP 工具列表

**会话与环境**

| 工具 | 说明 |
|------|------|
| `mxsim_detect` | 检测安装目录、版本与许可证状态 |
| `mxsim_check_prerequisites` | 检查 MxSim 安装与可选依赖（如 `gmsh`） |
| `mxsim_session_status` | 查看当前会话状态与工作目录 |
| `mxsim_set_workdir` | 设置会话工作目录（请使用纯 ASCII 路径） |

**前处理**

| 工具 | 说明 |
|------|------|
| `mxsim_import_geometry` | 用 gmsh 将 STEP 模型划分为 TET10 二阶四面体网格并返回统计信息（不直接写出 `.mx`） |
| `mxsim_write_cantilever_model` | 生成悬臂梁静力分析 `.mx` 输入文件（D3T4 四节点四面体） |
| `mxsim_analytical_solution` | 计算悬臂梁 Euler-Bernoulli 解析解（不调用求解器） |
| `mxsim_validate_mx_file` | 求解前检查 `.mx` 已知陷阱：`*implicit_analysis`、`*eigrl` V2=0、单元类型、`*spc`、规模统计 |
| `mxsim_run_distrans` | 通过 `DISATrans.exe` 将前处理文件转换为 `.mx` |

**求解与后处理**

| 工具 | 说明 |
|------|------|
| `mxsim_run_solver` | 运行 `MxSim.exe` 求解 `.mx` 文件（异步线程池包装，等待求解完成） |
| `mxsim_inspect_job_files` | 读取 `.mxdat` / `.msg` 日志与诊断信息 |
| `mxsim_extract_results` | 解析 `.msg` / `.sta` / `.mxdat` 结果；模态分析自动返回频率表并检测 `modal_zero` |
| `mxsim_parse_log` | 解析单个 `.mxdat` 日志文件 |
| `mxsim_read_mxdb_header` | 读取 `.mxdb` 二进制结果数据库文件头 |
| `mxsim_read_pch_frequencies` | 从 Nastran PUNCH（`.pch`）文件快速提取频率表 |
| `mxsim_read_pch_displacements` | 从 `.pch` 文件解析各阶模态振型位移向量 |

**工程记录**

| 工具 | 说明 |
|------|------|
| `mxsim_save_project` | 保存 `.mxproj` JSON 工程记录（配置、文件清单、结果摘要） |
| `mxsim_load_project` | 加载 `.mxproj` 工程记录 |

### 典型工作流

```text
1. mxsim_detect / mxsim_check_prerequisites → 确认本地安装与许可
2. mxsim_set_workdir                        → 切换到纯 ASCII 工作目录
3. mxsim_write_cantilever_model             → 生成 .mx 文件（或准备自定义 .mx）
4. mxsim_validate_mx_file                   → 求解前检查常见陷阱
5. mxsim_run_solver                         → 提交无头求解
6. mxsim_inspect_job_files                  → 失败时查看日志与错误
7. mxsim_extract_results                    → 提取位移、耗时与模态频率
8. mxsim_save_project                       → 保存 .mxproj 工程记录
```

### 模态分析要点

- **`*eigrl` 的 `V2` 必须大于 `V1`**。若写为 `0, 0, 10`，求解器会静默退化为静态求解（退出码为 0、无报错，但无特征值表）。求解前请用 `mxsim_validate_mx_file` 检查，求解后 `mxsim_extract_results` 会将无特征值表的模态作业标记为 `status = "modal_zero"`。
- 求解器只返回落在 `[V1, V2]` 范围内的模态，实际返回阶数可能少于 `ND`。
- 频率表输出在 `<job>.msg` 中；添加 `*output, type = pch, punch = real` 可输出 `<job>_mx.pch` 振型文件。
- `.mx` 文件首行必须包含 `*implicit_analysis`。

---

## 测试

```powershell
.\.venv\Scripts\python.exe -m pytest tests/ -v
```

测试覆盖环境检测、`.mx` 生成、解析解对比、日志与结果解析以及模态检查。本机未安装 MxSim 时，依赖真实求解器的测试会自动跳过。

---

## 已知限制

1. **集中力加载**：MxSim v2.0.3.0 命令行求解器暂未确认 `*cload` / `*force` 关键字，悬臂梁示例使用 `*spc` 等效位移加载。
2. **单元类型**：已验证 `D3T4` 与 `D3T10`（`geometry.py` 会自动修正 gmsh 与 MxSim/Abaqus 的 TET10 中节点顺序差异）；`D3H8` 待确认。
3. **`.mxdb` 解析**：目前仅提供文件头探测，完整场量解析待后续完善；最大位移和模态频率从 `.msg` 提取，振型从 `.pch` 提取。
4. **纯 ASCII 路径**：`.mx` 与工作目录路径包含非 ASCII（如中文）字符时 `MxSim.exe` 可能失败，提交前会自动校验。
5. **Windows 11 `wmic` 提示**：求解器每次运行会在 stderr 输出 `'wmic' is not recognized`，属于无害信息，`launcher.py` 已自动过滤。

---

## 仓库规则

请勿提交：
- MxSim 软件二进制文件或本地许可证文件
- 求解输出文件（`.mxdat`、`.msg`、`.sta`、`.echo`、`.mxdb`、`.pch`、生成的 `.mx`）
- 虚拟环境（`.venv/`）与本地 `.env` 文件
