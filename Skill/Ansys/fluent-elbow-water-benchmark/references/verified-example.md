# 2026-10-18 已完成案例与最终报告

这是历史案例，不是后续运行的默认结论或参数授权。最终总结是在真实Fluent中重新读取两级保存解、检查日志、补取原生力报告后形成的；使用此版本，不使用较早“26项检查通过”来替代完整平衡判断。

- [最终Word总结](../assets/verified-run-20261018/summary/Fluent90度弯管仿真总结与复核报告.docx)
- [最终Markdown总结](../assets/verified-run-20261018/summary/Fluent90度弯管仿真总结与复核报告.md)（相对配图已一并打包）
- [软件/日志/文件哈希审计](../assets/verified-run-20261018/evidence/summary_audit.json)
- [原生力与不完整动量收支](../assets/verified-run-20261018/evidence/native_balance_audit.json)
- [两级网格比较](../assets/verified-run-20261018/evidence/comparison.json)
- [STEP单位和网格来源复核](../assets/verified-run-20261018/evidence/geometry_revalidation.json)

该报告与Word原件完整打包，未把发现的问题改写为通过。历史结论：61,440/207,360单元；161/157步收敛；全管压降2.940696/2.933810 Pa；弯管截面压差0.311906/0.302625 Pa；峰值剪切变化6.037%。未含开口黏性牵引的动量收支差为0.6512%/0.4095%，不代表完整动量闭合。Reference Values回读发现空气默认值；温度方程未启用。

报告中提及的case/data、逐步监视器和完整CSV体积较大，未嵌入Skill。历史原件位于此工作区的 `runs/elbow90_water_20261018/`，最终报告源目录为其 `audit_20261018/`。这些是来源索引，不是对其他机器上文件存在性的承诺；无原件时只能回顾已打包报告，不能声称重现或实时核验其解。新运行不依赖这些路径。

下一步基线：统一算例版本与参考量、补齐完整动量审计、约70–72万单元第三级网格、单独的出口长度敏感性和独立物理基准；这些在历史案例中尚未执行。

## 打包时的后续文件变化

独立前向验证发现，原运行目录的fine/solved.dat.h5已与15:16历史审计哈希不同（文件修改时间15:32）；fine/final.cas.h5及final.dat.h5仍与历史审计一致。未恢复、覆盖或重新求解这些文件。原Word与Markdown总结保持字节一致，保留其当时的结论；它们不证明后来修改的solved.data仍相同。详见[打包时来源核对](../assets/verified-run-20261018/evidence/packaging-integrity.json)。后续需要解场时，明确选择成对的final或solved版本并重新核验，不混用。

## Skill脚本的验证范围

见[打包验证记录](../assets/package-validation.json)。默认两级网格已在独立临时目录实际生成，网格哈希与历史基准一致，全部Gauss点Jacobian为正；离线复核正例、质量不守恒负例、防覆盖、解文件哈希变化检测、Markdown/Word输出和内部链接均已检查，另经独立代理离线调用验证。生成的12段MCP配方通过语法检查；本次制作Skill没有重新启动求解器执行这些新封装的配方，后续仍须现场探测当前API/活动状态/枚举并保留真实求解证据。
