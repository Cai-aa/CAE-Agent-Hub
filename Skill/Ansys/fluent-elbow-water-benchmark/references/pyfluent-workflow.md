# 官方 PyFluent MCP 执行流程

## 1. 输入与会话

读取用户/课程要求并保存job_spec.json。缺少参数且用户未授权自选时先澄清；示例JSON不是授权记录。先调用session_status并确认实际后端；优先连接正确的已有会话。回读软件版本、已加载文件来源、模型、区域、材料和边界。遇到已打开的其他模型，先保存可恢复状态或使用独立会话，不能静默覆盖。

新运行目录应为空（job_spec.json除外），旧几何和结果只读。仅重画报告或审计保存解时，不初始化或继续迭代。保存解回读须匹配case/data；只读case不能证明已加载解场。

2026-10-18曾遇到受限Windows用户下的许可证/连接失败，同一Windows用户的独立官方stdio MCP恢复成功。这只是本机历史诊断，不是所有连接故障的修复方法。先查原生启动日志与进程/服务，区分失效server-info、未启用服务、许可证和API版本；最多做一次有证据支持的替代连接/启动，再报告实际障碍。不要修改许可证、跳过安全设置或改全局MCP配置来掩盖失败。

## 2. 几何、单位与网格

可运行build_elbow_mesh.py生成STEP/BREP和Fluent ASCII mesh。构建器只做几何/网格，不调用求解器，不产生仿真结果。其O-grid采用五块共节点截面沿直线与90°圆弧扫掠；入口/出口/壁面及弯管两端内部截面有稳定名称。

核对STEP明确声明metre、重新导入目标单位M，体积与π(D/2)²(Lin+Lout+πRc/2)一致。OCC控制点保守包围盒可能大于真实管径，不能拿它替代精确尺寸。Fluent原生mesh.check必须回读坐标、体积和错误；原生质量摘要的null是未提供，不是零或通过。必要时用原生体积分导出正交质量、偏斜、长宽比和最小体积。

必须确认inlet/outlet是所需两端，wall-inlet/wall-bend/wall-outlet为无滑移壁面，bend-entry/bend-exit保持内部面。不存在这些名称时先解析实际区域；不要靠猜ID强设边界。半径/直段长度或细化方案改变后仍需重复几何与原生网格检查。

## 3. 使用代码配方

emit_fluent_recipe.py只打印已在Fluent 2026 R1 Settings API工作流中使用过的代码形状；新增可移植参数入口和参考值设置不等于跨版本现场测试。按版本探测路径，使用probe_path/describe_path、get_active_status和get_allowed_values，再validate_code及执行。validate_code的parse_ok不能替代运行成功。

分阶段执行import → configure → initialize → iterate → export → inspect。每阶段检查status、stderr与实际设置/输出，再进入下一阶段。单阶段失败可能已有部分设置生效，应回读后修正，不盲目重复整段。若已有网格/设置/解符合要求，可跳过对应修改阶段。

- import：读mesh、启动本次独立transcript、原生check/quality并列出区域。
- configure：设置稳态压力基、常物性水、速度入口、压力出口、无滑移、层流和关闭能量/重力；独立设置Reference Values；显式设置Coupled、二阶压力/动量和残差判据；创建12个报告和逐步监视器。
- initialize：混合初始化并另存initialized.case/data。只在确需重算且已保留旧解时执行。
- iterate：先调用solver_status并结合实际原生状态判断；按计划最多250步，读取残差、质量与压降趋势后决定是否继续。保存solved.case/data。
- export：导出原生场CSV、质量积分和剪切积分，保存final.case/data。导出目标必须不存在，避免append产生混合报告。
- inspect：重新计算压力、质量流量、剪切、速度和总压积分，并回读版本、模型及参考值。将实际工具返回值与代码保存为证据。

代码中材料名water-constant是本次所设常物性水的标签，不沿用历史材料名称证明属性正确。以density/viscosity与fluid-zone材料回读为准。Reference Values采用已定义的ρ、U、D、面积和参考表压；它影响系数的归一化，不替代流体材料。

## 4. 数值和场输出

标准surface报告：p-inlet/p-outlet/p-bend-entry/p-bend-exit为pressure面积平均；mdot-inlet/mdot-outlet为原生surface-massflowrate；u-outlet为velocity-magnitude面积平均；umax-outlet为facet maximum；tau-bend-mean/max为wall-shear面积平均/facet maximum；pt-inlet/outlet为total-pressure质量加权平均。

若需原生图对象，在results.graphics.contour下按模板创建速度、pressure和wall-shear对象，先探测字段/表面可用性；显示与图片保存分别检查。失败时保留实际CSV，以其重绘并标明插值来源，不把背景或软件窗口当作有效场分布。

## 5. 补充力与动量审计

先回读results.report.forces.argument_names。本机已验证的形式：

```python
solver.settings.results.report.forces(
    option='forces',wall_zones=['wall-inlet','wall-bend','wall-outlet'],
    direction_vector=[1,0,0],write_to_file=True,file_name='<new-force-report.txt>')
```

该报告给出pressure/viscous/total及系数。明确流体对壁面的力与作用于流体的反力符号；用N为单位的力做收支，系数先核对Reference Values。不要用wall-shear字段积分代替所有黏性牵引或总力。

通过surface-massavg分别报告inlet/outlet的x/y/z-velocity，配合原生质量通量组成净向外动量通量。再计入开口压力力、所有壁面牵引、开口黏性牵引与任何体积源，统一方向/压力参考及离散通量口径。缺少开口黏性项时只报告Rpartial及其归一化，不宣称严格闭合，也不将全部差额自动归因于缺失项。

能量方程关闭的基准不包含热平衡。Δpt·Q>0只检验机械损失方向，完整机械能收支还需体积分黏性耗散及开口功项。只在任务要求时补齐这些项或定义新的热工况。

## 6. 结束

用review_run.py处理真实导出数据；其自动数值检查不包含软件当前状态真实性、完整动量/能量闭合或外部物理验证，报告必须标清。审计会话可以关闭；用户仍需交互使用的原会话按其任务授权保留。最终给出新的总结文档、case/data位置、原始证据和下一步，而不是引用历史数值冒充新结果。
