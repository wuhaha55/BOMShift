# BOMShift

#嘉立创EDA AI生态热身赛 · 09 降本换料

BOMShift 读取离线 BOM、候选清单和版本化快照，先检查 G01–G22，再计算当前批量下的成本。报告可追踪到位号、采购档位、规则编号和输入 SHA-256。

**W4 离线 MVP。演示数据均为 DEMO_SYNTHETIC。** 示例料号、价格、库存、器件参数与网表仅供验证。实际下单前请重新核对供应商数据、器件手册和工艺条件。

## 安装与一键验收

使用 Python 3.11 或更高版本。在源码根目录打开 PowerShell。已有可用环境时，可从安装项目这行开始。

```powershell
uv venv --python 3.11
uv pip install -e ".[test]"
.\.venv\Scripts\bomshift.exe self-check
```

也可使用 `python -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install -e ".[test]"`。安装后演示及验收均可离线完成，无需大模型或 EDA 客户端。验收摘要输出 JSON，测试详情写到标准错误流。检查结果中的 `scope` 和 `ok`，详见 [MVP 验收表](ACCEPTANCE.md)。

## 生成报告

以下命令从三个独立的示例目录读取配置。每次运行生成新目录，保护已有报告与输入文件。

```powershell
$run = Join-Path "out" (Get-Date -Format "yyyyMMdd-HHmmss-fff")
foreach ($case in Get-ChildItem -LiteralPath examples -Directory) {
    .\.venv\Scripts\bomshift.exe analyze --bom (Join-Path $case.FullName "bom.csv") --out (Join-Path $run $case.Name)
}
```

| 案例 | 复核重点 |
|---|---|
| [Case 1 传感器板](examples/case1_passives_reversal) | 12 个位号按示例声明的 SENSOR_SET 同进同退。4 个电阻共用一个目标料号。5 片省 60.43 元，581 片原方案反超。独立换料时须按实际项目重设组约束。 |
| [Case 2 陷阱拦截](examples/case2_trap_rejection) | 4 个硬拒绝、1 个缺耐压待补证、8 个正常对照。对照组成本相同，依据 NRND 到 ACTIVE 的风险改善通过。 |
| [Case 3 电源板](examples/case3_cross_pkg_writeback) | 50 和 500 片选同封装。跨封装计入 600 元改版预算，在 808 片反超。1000 片提供 L3 提案，需人工签核。板上其他已装元件共同计入，因此整组金额包含例题 B 之外的阻容。 |

**从哪里读结论**

- `report.html` 可以直接用浏览器打开。先看批量决策和成本曲线，再展开逐料号明细。曲线仅比较所列完整方案，未对每个扫描点授予换料许可。
- `report.md` 给出同一批金额、拒绝原因、缺项与复核动作。渲染器反查两份报告的金额是否来自结构化结果。
- `report.json` 保留成本分项、原始与推荐料号、各门禁证据、快照时钟、输入哈希、逐片曲线及采购量跳变。金额采用十进制字符串。只有 `batches[].recommended_plan` 中的组合可作为同封装建议。
- `ECO_PROPOSAL.json` 只在跨封装参考方案更省且预算已知时生成。报告的原方案与可执行方案使用相同的可控子集口径，不含共同工程、钢网和焊点费用。整板核算 API 见 [成本说明](snapshots/README.md)。

## 替换输入和费率

```powershell
$d = "examples/case1_passives_reversal"
.\.venv\Scripts\bomshift.exe analyze --bom "$d/bom.csv" --snapshot "$d/catalog_demo_v1.json" --constraints "$d/constraints.json" --spec "$d/analysis.json" --rules "rules/jlc_smt_rules_2026_12.yaml" --qty 5,50,500,1000 --out "out/custom-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

1. BOM 采用 UTF-8 CSV，列名与变体约定见 [CSV 说明](examples/case2_trap_rejection/README.md)。同一变体内重复位号会被隔离。无效行将阻断整组成本结论。
2. `catalog_demo_v1.json` 使用 [CatalogSnapshot](src/bomshift/schemas.py) 契约。请同时提供原料与候选的规格、封装、引脚图、库存及阶梯价。替换真实数据时准确填写来源与带时区的采集时刻。
3. `constraints.json` 设置评估时钟、批量、配对组与各位号的核验条件。请勿照抄示例中已核验的声明。分析会标明相对评估时钟的天数，超期快照只供参考。
4. `analysis.json` 的 plans 按方案名给出位号到候选料号的映射，quantities 为默认批量，scan_end 设置扫描终点。跨封装还需提供 revision_profile。没有该文件时可使用单一 replacements.json。命令行 --qty 优先。
5. --rules 可以指向可替换的费率 YAML 或包含两份规则文件的目录。费率文件同目录有 gate_policies.yaml 时同时读取该策略。G14 的 warn_below 是可配置的库存覆盖提醒阈值，独立于用户声明的硬库存要求。

## Case 3 副本复验

仅对完整的离线示例目录操作，要求英文标准表头、单变体、每行一个位号及 netlist.json。以下命令明确授权在新副本上执行。普通 analyze 只读。

```powershell
.\.venv\Scripts\bomshift.exe verify-writeback --project examples/case3_cross_pkg_writeback --qty 50 --apply --copy-dir out/offline
```

检查 `out/offline/.bomshift_work` 下的 patch.json、verification.json 和 copy 目录。工具重新分析门禁，仅更新同封装候选的料号与 MPN，独立重开 BOM 和网表。复验异常会保存失败文件并用原始字节回滚副本。1000 片存在 L3 提案时拒绝写回。

**当前边界**　仅支持模式 B 的 CSV 以及 Case 3 的 JSON 网表复验。未连接客户端、未操作 .eprj3、未运行 ERC/DRC。没有实施六项变异实验或多模型评测。
