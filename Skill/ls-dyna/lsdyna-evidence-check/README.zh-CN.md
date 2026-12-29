# LS-DYNA 工作流与证据检查

[English](README.md) | [简体中文](README.zh-CN.md)

`lsdyna-evidence-check` 是一个面向 LS-DYNA 工作流的证据优先 Skill 与 Python CLI。只需 Python 3.10+ 标准库，无第三方依赖，也不需要安装 LS-DYNA 即可使用离线功能。

它将输入文件、执行计划、日志及数值证据连接起来，帮助 Agent 区分“准备就绪”“求解器正常结束”和“物理结果正确”这三个不同的概念。输出采用受限 ASCII 语法 `lsdyna-ascii-restricted-v1`，并符合 [JSON 证据 Schema](references/evidence-schema.json)。

## 主要功能

1. **Keyword 预检（`deck`）**：检查 `*KEYWORD`、`*END`，解析限定目录内的 `*INCLUDE` 引用及循环/深度限制，记录卡片及 `*MAT_*`。可指定必需卡片、材料及参数；不支持的变体返回 UNKNOWN。
2. **运行计划（`run-plan`）**：生成结构化参数列表、预期日志与求解器可用状态。CLI 只生成 dry-run，不启动求解器。
3. **参数扫描计划（`sweep-plan`）**：依据显式 JSON 参数范围、随机种子、单位和运行预算，生成确定且有界的参数组合。
4. **作业日志检查（`job`）**：检查 `d3hsp`、`messag`、`mes*` 中的结束状态、错误、警告、MPP rank 和预期输出，返回证据文件、行号及 SHA-256。
5. **数值结果检查（`results`）**：从受限 ASCII 格式的 `glstat`、`nodout`、`bndout` 提取能量、位移和力等信息；依据用户明确给定的单位、阈值及参考数据进行检查，可导出 CSV。

完整七阶段路由和安全边界见 [SKILL.md](SKILL.md)。

## 快速开始：无需安装 LS-DYNA

从仓库根目录运行以下命令，使用已有的合成弹性拉伸试件示例：

```bash
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir Skill/ls-dyna/lsdyna-evidence-check/examples/elastic-tensile-coupon/pass_run --json
```

预期返回 `overallStatus: "PASS"`、`solverStatus: "NORMAL_TERMINATION"` 及 `physicalValidation: "NOT_RUN"`。这是合成日志解析结果，不是真实求解器执行记录。

另有 [完整示例](examples/elastic-tensile-coupon/README.md)，包含正常、失败和证据不充分三类输入。

## CLI 用法

在仓库根目录执行：

```text
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py job --run-dir <path> [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py results --run-dir <path> --spec <spec.json> [--export-csv <out.csv>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py deck --run-dir <path> --input <main.k> [--spec <spec.json>] [--max-include-depth <N>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py run-plan --run-dir <path> --input <main.k> --solver <solver> --ncpus <N> [--memory <mem>] [options]
python -B Skill/ls-dyna/lsdyna-evidence-check/scripts/check.py sweep-plan --spec <sweep.json> [--json]
```

### 作业日志参数

| 参数 | 说明 |
| --- | --- |
| `--run-dir <path>` | 必需；只读检查的运行目录。 |
| `--required-log <rel>` | 运行目录内必须存在并正常结束的相对日志路径；可重复指定。 |
| `--expected-output <rel>` | 应存在且非空的输出文件相对路径；可重复指定。 |
| `--expected-mpp-ranks <N>` | 明确指定 MPP rank 数，检查从 `mes0000` 到 `mes{N-1}` 的文件；最少四位数字。 |
| `--max-file-bytes <N>` | 单文件读取上限，默认 16 MiB。 |
| `--max-total-bytes <N>` | 累计读取上限，默认 128 MiB。 |
| `--json` | 输出结构化 JSON（默认行为）。 |

### 状态与退出码

- **PASS / 0**：在本地规则范围内，日志结束状态和必需证据满足要求；对于 dry-run 计划，退出码 0 仅表示计划生成成功，状态为 NOT_RUN。
- **FAIL / 1**：已发现明确的错误、冲突、必需日志缺失、MPP rank 缺失或安全边界违反；不得声称求解成功。
- **UNKNOWN / 2**：CLI 参数或用法错误。
- **UNKNOWN / 3**：无足够可验证的证据，包括未识别、截断、编码错误、超预算或缺失/空输出。
- **NOT_RUN**：尚未执行相应验证或求解步骤。

### 数值检查配置

用户必须确认单位、分析类型与接受标准。以下示例仅展示参数结构，不代表所有工程分析通用的阈值。

```json
{
  "units": {
    "time": "ms",
    "energy": "N*mm",
    "displacement": "mm",
    "force": "N"
  },
  "glstat": {
    "file": "glstat_elastic.txt",
    "energyRatioMin": 0.99,
    "energyRatioMax": 1.01,
    "maxHourglassToInternalRatio": 0.02
  },
  "nodout": {
    "file": "nodout_elastic.txt",
    "nodeId": 101,
    "channel": "x_disp"
  },
  "bndout": {
    "file": "bndout_elastic.txt",
    "boundaryId": 1,
    "channel": "x_force"
  },
  "pairing": {
    "alignmentMethod": "exact"
  },
  "reference": {
    "file": "reference_force_disp.csv",
    "maxRmse": 1.0,
    "maxMae": 1.0,
    "maxAbsError": 2.0
  }
}
```

## 对 Agent 的价值

- 将 CLI 返回的状态和可追溯证据作为下一步决策依据，而不是仅根据自然语言判断任务是否成功。
- 通过日志检查、显式阈值、时间对齐和参考曲线比较，区分执行失败、输入问题、证据缺失和数值不符合要求。
- 可接入后续的工程数据处理、代理模型或逆向参数识别流程；本 Skill 并不包含模型训练或材料标定功能。

## 安全与验证边界

- 预检、日志及结果读取在指定目录范围内进行，拒绝越界路径、符号链接和 Windows junction；读取受字节预算限制，不静默截断。
- `run-plan`、`sweep-plan` 不启动实际求解。库级受控执行适配器需要已安装且授权使用的求解器、显式执行授权、超时、隔离输出以及执行后日志检查。
- 结果 CSV 仅在明确指定导出路径时生成。非空结果文件不证明二进制完整性。
- 所有离线测试使用**合成数据**验证程序契约，不是 LS-DYNA 原生求解器实测。
- `physicalValidation` 始终为 `NOT_RUN`。正常结束或 ASCII 指标通过不等于网格收敛、接触稳定、材料标定、物理准确或求解器版本兼容。
- 具体受限语法、未验证事项以及来源详见 [Sources and grammar](references/sources-and-grammar.md)。

## 测试

```bash
python -B -m unittest discover -s Skill/ls-dyna/lsdyna-evidence-check/tests -p 'test_*.py'
```

## 参考与归属

主要参考 [Ansys Implicit Analysis Guide](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/lsdi_cc_analyses.html)、
[Solution message files（11.1）](https://ansyshelp.ansys.com/public/Views/Secured/corp/v251/en/lsdyna_imp_an/ch11s01.html)、
[Solution message files（11.2）](https://ansyshelp.ansys.com/public/Views/Secured/corp/v252/en/lsdyna_imp_an/ch11s02.html) 与
[LS-DYNA Keyword User's Manual, Volume I, R13](https://lsdyna.ansys.com/wp-content/uploads/2025/02/LS-DYNA_Manual_Volume_I_R13.pdf)。

工作流设计也参考了公开的 [Material_Model](https://github.com/Kevoyuan/Material_Model)（MIT，Zhengxuan Yuan，2023）及 [arTIco](https://github.com/Kevoyuan/arTIco)（MIT，IDIADA/THI，2023）。未导入这些项目的源码、私有数据或原生求解器输出。
