# PyAnsys MCP projects / PyAnsys MCP 项目集合

本目录收录 6 个 Ansys 产品 MCP 和 1 个公共基础库。各子目录已同步至对应上游 `main` 分支在 2026-11-16 检查时的提交，具体版本由下表中的完整提交哈希固定。这些是开发分支源码快照，不代表已发布的稳定版本；未保留嵌套的 `.git` 历史。

This directory contains six Ansys product MCP servers and one shared foundation library. Each child directory is synchronized to the upstream `main` commit checked on 2026-11-16 and pinned by the full commit hash below. These are development-branch source snapshots, not necessarily stable releases. Nested `.git` history is intentionally excluded.

| Project / 项目 | Upstream / 上游仓库 | Imported commit / 导入提交 | License / 许可证 |
| --- | --- | --- | --- |
| `pyaedt-mcp` | <https://github.com/ansys/pyaedt-mcp> | `c289c5d8b025e8285bf0cb6ac461cad7e64484f0` | Apache-2.0 |
| `pyansys-common-mcp` | <https://github.com/ansys/pyansys-common-mcp> | `11a7cffa1842af02dd526030a2690046e5818744` | Apache-2.0 |
| `pycfx-mcp` | <https://github.com/ansys/pycfx-mcp> | `9d352d4fc3c8e3c563767fd6136bdaa498b8abe5` | Apache-2.0 |
| `pyfluent-mcp` | <https://github.com/ansys/pyfluent-mcp> | `5c50b4275782e08869395fa2460a955a83823ce8` | Apache-2.0 |
| `pylumerical-mcp` | <https://github.com/ansys/pylumerical-mcp> | `0d6f3735f9c840e82af8279d306e43f227df4d49` | Apache-2.0 |
| `pymapdl-mcp` | <https://github.com/ansys/pymapdl-mcp> | `84ea08077cfbf0eab498037187b7c6ca864b21de` | Apache-2.0 |
| `pymechanical-mcp` | <https://github.com/ansys/pymechanical-mcp> | `c06a5d4923d1fdc1526e1ee770d040c2c829cb41` | Apache-2.0 |

## 本次同步 / Update highlights

- **PyMAPDL**：长耗时工具支持 FastMCP 后台任务；支持禁用 Python 执行；Python 要求调整为 `>=3.12,<3.15`，新增 `fastmcp[tasks]>=4.0,<5` 依赖。
- **PyMechanical**：增加模型/结果摘要、分页发现和已安装 API 文档查询，修复版本选择、会话及导出行为。**不兼容变更**：`get_session_diagnostics` 被 `check_mechanical_status` 替换，依赖旧工具名的客户端流程需要调整。
- **PyFluent**：增加批量设置查询和远程会话求解器文件操作，改进连接恢复、会话所有权和供宿主嵌入的扩展接口；移除部分原有宿主专用代码。
- **PyAEDT**：增加桌面管理器、虚拟环境选择与校验、离线 wheelhouse 安装支持及 HTML 显示；改进本机绑定和安全设置。Python 要求提高为 `>=3.13,<3.15`。
- **公共库**：更新 FastMCP 兼容范围，增加 `http_path` 与 Python 执行无输出超时配置。**PyCFX / PyLumerical**：主要同步依赖、测试及 CI 维护更新。

- **PyMAPDL**: FastMCP background tasks for long-running tools, optional Python-execution disabling, Python `>=3.12,<3.15`, and the new `fastmcp[tasks]>=4.0,<5` dependency.
- **PyMechanical**: Model/result summaries, paged discovery, installed API documentation, and version/session/export fixes. **Breaking change**: `get_session_diagnostics` is replaced by `check_mechanical_status`; client workflows using the old name must be updated.
- **PyFluent**: Batch settings introspection, remote-session solver file hooks, connection recovery, session ownership, and public embedding extension points; some former host-specific code is removed.
- **PyAEDT**: Desktop manager, virtual-environment selection and validation, offline wheelhouse installation, HTML display, and local binding/security improvements. Python now requires `>=3.13,<3.15`.
- **Shared library**: Updated FastMCP compatibility plus `http_path` and Python no-output timeout options. **PyCFX / PyLumerical**: Mainly dependency, test, and CI maintenance updates.

## 安装与使用 / Installation and usage

各项目的安装、客户端配置、运行方式和完整许可证文本，请查看对应子目录中的 `README.md`、`pyproject.toml` 与 `LICENSE`。建议为各产品 MCP 使用独立 Python 环境，并以该项目当前依赖要求为准。同步源码不会自动更新已安装的 MCP 服务、客户端配置或正在运行的 Ansys 会话。

For installation, MCP client configuration, usage, and complete license text, see each project's `README.md`, `pyproject.toml`, and `LICENSE`. Use a separate Python environment for each product MCP and follow its current dependency requirements. Updating these snapshots does not automatically update installed MCP services, client configurations, or running Ansys sessions.

本次同步的文件完整性、离线测试结果及未通过项见 [SYNC_REPORT.md](SYNC_REPORT.md)。 / See [SYNC_REPORT.md](SYNC_REPORT.md) for snapshot integrity, offline test results, and known failures from this synchronization.
