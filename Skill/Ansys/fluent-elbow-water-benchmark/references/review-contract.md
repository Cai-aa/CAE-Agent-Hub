# 输出约定与可重复复核

review_run.py是离线数值检查器，不连接Fluent、不重跑求解、不修改输入文件。输出目录必须是新的独立目录，不能位于被审计的源运行目录内部。它可重算本算例已验证的质量、残差、压降监视器、网格质量与场趋势；完整动量/能量和软件实时状态由代理另外回读，报告明确保留缺口。

## 输入目录

根目录：已确认的job_spec.json。geometry/physics/meshes/acceptance字段见assets/job-spec.example.json。此解析器只支持稳态层流的continuity与三个速度方程。

coarse和fine各有：

- elbow90.msh及mesh_manifest.json（含其SHA-256、单元数、截面积和网格参数）。
- fluent.trn：本级独立的英文Fluent原生日志，含残差行与“solution is converged”。不要把别的网格迭代混到同一transcript。
- integral-monitors.out：Fluent逐迭代报告文件；第三行列名，与配方中12个报告定义一致。
- midplane.csv、walls.csv、ports.csv：Fluent file.export.ascii，comma、cell-center；包含坐标与配方列出的物理字段。
- volume_maximums.txt：按cell-equiangle-skew、aspect-ratio、velocity-magnitude、pressure顺序的四个原生Net值。
- volume_minimums.txt：按orthogonal-quality、cell-volume、pressure顺序的三个原生Net值。
- wall_shear_integrals.txt：按x-wall-shear、y-wall-shear、z-wall-shear、wall-shear顺序的四个原生Net面积积分值。前3项为向量分量，第4项为剪切应力模的面积积分，不能当成向量合力模。

case/data、设置回读、代码/工具响应、Reference Values、原生压力/黏性力与补充动量审计也应保留；自动检查器不以这些文件名存在来判断当前软件状态或完整工程验证通过。

## 输出与退出

输出各级重算的results.json、残差历史、四幅图、validation.json、SUMMARY.md；加--docx输出SUMMARY.docx；缺少python-docx会在创建输出目录前明确报错，可选择已有的兼容依赖运行时，或去掉--docx只生成Markdown。Word以黑体标题、宋体中文正文、Times New Roman数字/英文排版。缺少真实原始文件、列或无法解析时直接报错，不填造结果。数值检查失败、已提供的case/data与file_manifest.json哈希不符或缺少配对文件时，仍生成带失败项的报告并返回2；不覆盖输入文件或原清单。0仅表示列明的自动检查通过，未提供case/data/原清单时保存解一致性仍为未完全核验，不能由CSV检查推出解版本一致。

阈值从当前job_spec.acceptance读取：scaled_residual_target、mass_imbalance_percent、dp_monitor_change_percent、min_orthogonal_quality、max_skewness。检查还包括正体积、网格哈希、所查日志异常关键词、出口采样逆流、正压降/损失以及弯管外侧压力/峰值速度趋势。几何或流动类型不同可能不满足这套趋势约束，应先调整任务范围和证据要求，而不是删掉失败结果。

## 解释结果时的限制

- 质量通量以原生报告为准。CSV的ρu·A重构不等同于求解器离散质量通量。
- 自动检查未覆盖开口黏性牵引等完整动量项，不能把numeric_checks_passed扩展为完整平衡通过。
- 两级相对变化分母为细网格值；该数值不是GCI或真实误差上限。
- 热方程关闭时不输出热平衡结论。机械损失正值不是完整机械能收支。
- 历史报告是参考成果；每次调用都要保存本次真实求解或回读证据，区分原会话状态与独立重开保存解的审计状态。

方法依据按需查阅官方来源（跨版本接口以现场探测为准）：
- Ansys 2026 R1 Force Report：https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/flu_th/flu_th_sec_report_force_moment.html
- Ansys 2026 R1 原生通量：https://ansyshelp.ansys.com/public/Views/Secured/corp/v261/en/flu_ug/flu_ug_FluxReport.html
- NASA网格收敛：https://www.grc.nasa.gov/www/wind/valid/tutorial/spatconv.html
