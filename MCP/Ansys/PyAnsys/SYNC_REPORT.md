# PyAnsys upstream synchronization / 上游同步检查

Date / 日期：2026-11-16 (Asia/Shanghai)

## Scope / 范围

同步本目录现有的 7 个项目至各自官方上游 `main` 的锁定提交。完整提交哈希及功能与兼容性变化见 [README.md](README.md)。保留源码快照布局，不引入嵌套 Git 仓库。各产品子目录的内容与上游一致，没有额外修改上游实现或测试。

Synchronized the seven existing projects to pinned commits from their official upstream `main` branches. Full commit hashes and feature/compatibility changes are in [README.md](README.md). The source-snapshot layout is retained without nested Git repositories. Product-directory content matches upstream; no downstream implementation or test patches were added.

| Project / 项目 | Commit / 提交 | Added / 新增 | Modified / 修改 | Deleted / 删除 | Upstream files / 上游文件 |
| --- | --- | ---: | ---: | ---: | ---: |
| pyaedt-mcp | `c289c5d8b025` | 31 | 29 | 12 | 112 |
| pyansys-common-mcp | `11a7cffa1842` | 8 | 38 | 1 | 71 |
| pycfx-mcp | `9d352d4fc3c8` | 15 | 6 | 0 | 118 |
| pyfluent-mcp | `5c50b4275782` | 22 | 52 | 18 | 145 |
| pylumerical-mcp | `0d6f3735f9c8` | 7 | 3 | 0 | 98 |
| pymapdl-mcp | `84ea08077cfb` | 22 | 42 | 27 | 121 |
| pymechanical-mcp | `c06a5d4923d1` | 8 | 34 | 10 | 110 |
| **Total / 合计** | | **113** | **204** | **68** | **775** |

表中修改量只计算 7 个上游快照；集合层另更新 README，并增加本报告和 `.gitignore`。本地根目录的求解产物忽略规则会隐藏部分上游 `.rst` 文档和 `scripts/` 文件，因此集合内增加了定向例外，避免后续提交漏文件。

Change counts cover only the seven upstream snapshots. Collection-level changes also update the README and add this report and `.gitignore`. Scoped ignore exceptions prevent the hub's solver-artifact rules from hiding upstream `.rst` documentation and `scripts/` files during later staging.

## Integrity / 完整性

- 775 个上游文件的 Git blob 哈希全部匹配；Windows 工作区文本换行按 Git 的 LF 内容进行比对。
- 288 个 Python 文件语法解析通过，7 个 `pyproject.toml` 解析通过。
- 文件清单及 README 中的完整提交哈希均已核对；`git diff --check` 通过。
- 同步前后，目标目录外 1,562 个已跟踪文件的 SHA-256 保持一致。

- All 775 upstream files match their Git blob hashes, accounting for Git's LF text representation in the Windows worktree.
- All 288 Python files parse successfully; all seven `pyproject.toml` files parse successfully.
- File inventories and full README commit hashes were checked; `git diff --check` passes.
- SHA-256 fingerprints of 1,562 tracked files outside the target directory are unchanged.

## Offline tests / 离线测试

使用任务专用虚拟环境安装同步后的本地包。AEDT 使用 Python 3.13.2，其余使用 Python 3.12.14；未改动已有 MCP 服务环境。除下述质量门禁外，测试选择条件为 `-m "not integration"`。依赖按当前运行时约束解析，未对每个项目分别复现全部测试依赖精确锁定组合。

Tests use task-specific environments with the synchronized local packages: Python 3.13.2 for AEDT and Python 3.12.14 for the other projects. Existing MCP service environments were not changed. Test selection is `-m "not integration"`. Runtime dependencies were resolved within current constraints; every project's exact pinned test-dependency combination was not independently reproduced.

| Project / 项目 | Passed / 通过 | Failed / 失败 | Deselected / 未选中 |
| --- | ---: | ---: | ---: |
| pyansys-common-mcp | 222 | 0 | 29 |
| pycfx-mcp | 179 | 0 | 13 |
| pyfluent-mcp | 383 | 0 | 27 |
| pylumerical-mcp | 182 | 0 | 15 |
| pymapdl-mcp | 279 | 0 | 19 |
| pymechanical-mcp | 486 | 0 | 11 |
| pyaedt-mcp | 332 | 3 | 20 |
| **Total / 合计** | **2063** | **3** | **134** |

PyLumerical 按其 `AGENTS.md` 要求先在同一上游提交的隔离副本运行 `pre-commit run --all-files`：14 个钩子通过，JSON 检查因无匹配文件跳过。包括 Ruff 检查与格式、许可证、mypy、Bandit 和拼写检查；隔离副本检查后保持干净，再执行离线测试。

Following PyLumerical's `AGENTS.md`, `pre-commit run --all-files` ran first in an isolated copy of the same upstream commit: 14 hooks passed, and the JSON check skipped because no files matched. Checks included Ruff lint/format, license headers, mypy, Bandit, and spelling. The checked copy remained clean before offline tests ran.

AEDT 以下 3 项未通过，不能将该项目描述为全部测试通过。首次失败均发生在未做下游修改的上游快照中；本次只同步并记录，不修改实现以绕过断言，也未确定其根因：

The following three AEDT tests failed in the unmodified upstream snapshot. AEDT must not be described as fully passing. This synchronization records the failures without changing implementations to bypass assertions; their root causes remain undetermined:

1. `tests/desktop/test_authenticode.py::test_verified_publisher_matches_real_signed_executable`：本机 VS Code 可执行文件的发布者查询返回 `None`。 / Publisher lookup for the local VS Code executable returned `None`.
2. `tests/test_docker.py::TestProbeGrpcEndpoint::test_unresolvable_host`：预期不可达的主机返回 `reachable=True`。 / The expected-unreachable host returned `reachable=True`.
3. `tests/test_docker.py::TestProbeGrpcEndpoint::test_custom_timeout`：预期不可达的测试地址返回 `reachable=True`。 / The expected-unreachable test address returned `reachable=True`.

本报告仅证明源码同步完整性和上述离线检查结果，不代表已部署服务验证、求解器连接验证或工程算例验证。没有启动 Ansys 求解任务。

This report establishes snapshot integrity and the stated offline checks. It does not establish deployed-service readiness, solver connectivity, or engineering-case validation. No Ansys solve jobs were launched.
