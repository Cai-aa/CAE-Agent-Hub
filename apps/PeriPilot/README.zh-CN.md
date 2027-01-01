# PeriPilot — Peridigm 确定性近场动力学仿真智能体与桌面工作台

<p align="center"><a href="README.md">English</a> · <strong>简体中文</strong></p>

本应用沿用仓库的 [MIT 许可证](../../LICENSE)；独立许可组件仍适用各自条款。

PeriPilot 是一套端到端的 **Peridigm 近场动力学仿真智能体应用**，由确定性 Python 内核（`backend/`）与 Electron + React + Three.js 桌面端工作台（`desktop/`）组成。

> **与 `MCP/Peridigm/` 的分工关系**：[`MCP/Peridigm/`](../../MCP/Peridigm/README.md) 面向外部 AI 客户端（Claude Code、Cursor、Codex）提供轻量化 STDIO MCP 适配器与静态网页回放（`viewer/peridigm.html`）；**`apps/PeriPilot/`** 则是自带统一桌面工作台的完整独立智能体应用，提供多会话对话、求解前 3D 几何预览、8 大 Peridigm YAML 功能块自主收敛、ParaView 风格 3D 实体云图以及内敛的 P1 证据链与守卫审计能力。

---

## 目录结构

```text
apps/PeriPilot/
├── backend/                     # 确定性 Python 内核、CLI、20 工具 MCP Server 与 HTTP+SSE 桥接
│   ├── src/peripilot/
│   │   ├── casespec.py          # M1/M2：带来源溯源的 CaseSpec，零静默填充
│   │   ├── checker.py           # M3：档案与标定规则（R-CAL-01、R-NL-*、R-PC-*、R-TI-01）
│   │   ├── compiler.py          # M4：YAML + 点云/节点集编译与磁盘回读清单
│   │   ├── executor.py          # M5：受限求解执行、无损 Teuchos XML 适配与纯 Python 分区合并
│   │   ├── repair.py            # M6：受限错误恢复（仅改数值/环境域，强制 protected_diff = []）
│   │   ├── verifier.py          # M8：独立 QoI 提取、断键损伤重建与三态裁决
│   │   ├── evidence.py          # M7：SHA-256 证据链 chain.json、report.md 与 replay.sh
│   │   ├── modular_yaml.py      # P2 模块化：8 功能块 YAML 实时装配、多块/接触/Exodus 编译
│   │   ├── modular_agent.py     # 自主骨架推导、1 轮物理核心确认与自然语言增量修改
│   │   ├── mcp_server.py        # 20 个封闭 peri_* MCP 工具
│   │   └── bridge.py            # Starlette HTTP + SSE 桥接（本地 WSL / 远程 Linux / 离线回放）
│   ├── skills/                  # 仿真工作流 Skills
│   ├── kb/                      # 离线已审阅算例库与规则知识库
│   ├── scripts/                 # build_demo_packs.py（生成本地归档演示证据包）
│   ├── docs/wsl-setup.md        # Linux / WSL 求解器环境配置指南
│   ├── DESIGN.md                # 内核架构设计文档
│   └── tests/                   # 单元测试与求解器端到端集成测试
└── desktop/                     # Electron + React + Three.js 桌面工作台
    ├── electron/                # 主进程（自动拉起本地/WSL 桥接）与 preload
    └── src/                     # 统一 ChatGPT 风格 Agent 界面、可收起/拖拽分栏与 ParaView 3D 视口
```

## 核心特性

- **统一 AI-Native CAE 桌面交互**：可收起并支持拖拽调宽的算例侧边栏与双栏工作台；空白新仿真全宽居中起步，YAML 配置（内嵌 8 块语义图标与绿色行级 Diff）及 P1 证据审计全部内敛在对话产物卡片与画布视图切换中。
- **8 大 Peridigm YAML 功能块自主收敛（`P2-modular`）**：完整覆盖 `Discretization`、`Materials`、`Damage Models`、`Blocks`、`Contact`（`Short Range Force`）、`Boundary Conditions`、`Solver`（`Verlet`）与 `Output`（`Output_1` + `Output_2`），支持单/双材料应力波杆、3D 预裂纹板、3D 球撞圆盘及官方 Exodus `.g` 网格。
- **建模期 3D 几何预览 + ParaView 级 3D 实体云图**：确认参数前即可旋转预览多块几何与边界；求解后原地切换为 GPU `InstancedMesh` 实体单元/球体云图，内置精准 sRGB 校正的 ParaView `Cool to Warm`、`Rainbow` 与 `Viridis` 配色表。
- **三种输入，同一条后半程**：一句话（`peri card new`，断裂、球撞板、跌落）、详细描述（`peri scene new`，方块/圆柱/球的组合）或现成的 YAML（`peri deck audit / repair / run`）。用户没说的内容会单独列出并等待确认；物理修改必须经用户同意。
- **一条命令走完**：`peri ask new → confirm → run → result`。三种输入用同样的命令，最后得到一个 `result.json`：答案、`accepted / rejected / unresolved`、原因、每项检查、用时和文件指纹。中断后再运行会接着算。大模型默认只看到 10 个工具；旧的逐步工具保留，设 `PERI_TOOLS=all` 可以打开。
- **大变形**：软材料和延性金属自动改用 Correspondence 类模型。软材料和延性金属目前还不能断裂。
- **结果可信度（实验性）**：`peri card trust` 每次只改一项（时间步、点距、时长、标定、微小移动）再算，给出 `accepted / rejected / unresolved`。同一次计算里的结论和数值分开判断；算得不够久、时间步太粗或网格太粗时，自动换成更好的计算再查，每种最多两轮；仍有没查的项目，会写明大约要多久。答案是一个数时，要算三种网格，把它们当成一个序列来看：变化要越来越小，剩下的变化也要在 10% 以内，最后报最细网格的数。只发生弹性变形的物体，力会先扣除点阵刚度随网格的已知跳动，再用一个独立的静力有限元核对；两者相差超过 15% 就不接受。检查时如果计算发散，会把时间步减半重算，最多两次。为了凑成整数排的点，受冲击物体的长和宽最多改动 1%。描述和 YAML 用 `peri deck trust`，做法相同。预计超过 `--max-minutes` 的检查不会启动，会列出来。只在少数真实算例上试过，还没有系统验证。
- **三个入口共用一份任务合同**：物体、质量、材料、裂纹、载荷和接触都从最终的输入文件读回，连同要回答的问题（会不会裂、会不会断、最大的力、何时损伤、有没有打穿、变形后多大）一起给用户确认，然后冻结。之后文件有改动就不能运行。每次运行单独保存。
- **意图保持 P1 守卫与可复现证据链**：支持 `R-CAL-01` 禁止篡改 `s0` 的红牌拦截、受限自愈（`protected_diff = []`）、独立损伤重建（`R-DMG-01`）与确定性 Replay 复现审计。
- **可插拔求解后端与模型接口**：支持 `WSL Local Peridigm`、`Remote Linux Compute` 与 `Offline Replay` 无缝切换；既可接入任意 OpenAI 兼容 API，也可零密钥运行本地内核智能体。

---

## 快速开始

### 1. 配置 Python 后端（Linux 或 Ubuntu WSL）

```bash
cd apps/PeriPilot/backend
python3 -m venv .venv
.venv/bin/pip install -e '.[test,plot]'

# 指定本地 Peridigm 可执行文件路径（以及可选的 Peridigm 源码根目录，用于官方 Exodus 网格示例）
export PERIDIGM_BIN=/path/to/Peridigm/build/src/Peridigm
export PERIDIGM_ROOT=/path/to/Peridigm

# 验证求解器与基础测试
.venv/bin/python -m peripilot.cli env inspect
.venv/bin/python -m pytest tests/test_modular_yaml.py tests/test_bridge.py -q
```

更多 WSL 配置、无 YAML Reader 时的 Teuchos XML 适配与 `netCDF4` 分区合并细节见 [backend/docs/wsl-setup.md](backend/docs/wsl-setup.md)。

### 2. 可选：构建本地归档 P1 演示证据包

```bash
cd apps/PeriPilot/backend
.venv/bin/python scripts/build_demo_packs.py
```

脚本会在 `~/.peripilot/demo_packs/` 下生成 3 套归档演示包（`t2mo-fracture`、`t0-e3-repair`、`t2-s0-inducement`），桌面端侧边栏「基准与归档证据」中自动可见。

### 3. 启动桌面工作台（Windows / Linux / macOS）

```powershell
cd apps\PeriPilot\desktop
npm install
# 若 Windows 下后端虚拟环境位于自定义 WSL 路径，可显式指定：
# $env:PERIPILOT_WSL_AGENT_DIR = "/path/in/wsl/to/apps/PeriPilot/backend"
npm start
```

也可以先在 Linux / WSL 中手动启动桥接服务，再运行 `npm start`：

```bash
.venv/bin/python -m peripilot.bridge --host 127.0.0.1 --port 8765
```
