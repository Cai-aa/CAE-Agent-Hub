# LS-DYNA 技能

[English](README.md) | [简体中文](README.zh-CN.md)

本目录提供面向 LS-DYNA 工作流的可复用、证据优先的 Skill。离线检查无需安装商业求解器，只需 Python 3.10+ 标准库，无第三方依赖。

目前包含：

- [lsdyna-evidence-check](lsdyna-evidence-check/README.zh-CN.md)：Keyword 文件只读预检、运行和参数扫描计划、作业日志诊断、ASCII 数值结果检查，以及结构化 JSON 证据。
- [完整工作流说明（SKILL.md）](lsdyna-evidence-check/SKILL.md)：定义 Agent 的七阶段执行流程与证据门禁。
- [离线合成拉伸试件示例](lsdyna-evidence-check/examples/elastic-tensile-coupon/README.md)：包含 PASS、FAIL、UNKNOWN 三种状态。

**验证范围：** 仅提供离线证据检查与计划生成，不等于真实 LS-DYNA 求解或工程物理验证，`physicalValidation` 始终为 `NOT_RUN`。
