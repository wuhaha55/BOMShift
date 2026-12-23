# BOMShift 技术说明

## 从输入到决定

```mermaid
flowchart TD
  A[模式 A · 校验后的工程副本] --> B[导出 BOM / 网表 / 坐标]
  B --> C[模式 B · CSV 或 XLSX]
  C --> D[位号、单位、装配和字段来源]
  D --> E[逐位号 G01–G22]
  E --> F[拒绝与补证清单]
  E --> G[候选组合与采购需求]
  G --> H[Decimal 成本与批量扫描]
  H --> I[整组复核与可执行推荐]
  I --> J[报告 / L3 人工提案]
  I --> K[显式授权 L2 副本]
  K --> L[独立重开、差异检查与回滚]
  M[本地或兼容模型提议只读参数] --> N[回显与哈希确认]
  N --> C
  F --> J
```

[Project](../src/bomshift/report/analysis.py) 对 BOM、料库、约束、方案及可选网表计算 SHA-256。价格与规则另有快照指纹。金额按十进制字符串或整数输入，费用使用 Decimal 与 ROUND_HALF_UP。日期包含时区，以 constraints.eval_clock 为统一评估时钟。原始值与快照冲突时保留缺证信息，拒绝从商品描述推断器件参数。

| 层 | 入口与核对依据 |
|---|---|
| 文件 | [CSV](../src/bomshift/ingest/csv_parser.py) 与 [XLSX](../src/bomshift/ingest/xlsx.py) 共用表头映射。合并行按位号拆分，重复与歧义定位原行。 |
| 规格 | [单位解析](../src/bomshift/normalize/units.py) 与 [契约](../src/bomshift/schemas.py) 记录值、量纲和 field_provenance。未知值保持未知。 |
| 决定 | [门禁](../src/bomshift/gates/engine.py) 分电气、物理和供应链检查，按位号合并拒绝、缺证、人工复核与收益证据。具体编号见[策略](../rules/gate_policies.yaml)。 |
| 成本 | [TCO](../src/bomshift/pricing/tco.py) 汇总需求、损耗与采购支出。[优化器](../src/bomshift/pricing/optimizer.py) 连接相关候选，复核组合并比较整数批量。 |
| 报告 | [渲染](../src/bomshift/report/renderer.py) 输出 MD、HTML、JSON，核对展示金额。各批次推荐、候选判定、阶梯跳变和 ECO 分列保存。 |
| 工程 | [隔离](../src/bomshift/writeback/sandbox.py)、[写回](../src/bomshift/writeback/mode_a.py)、[复验](../src/bomshift/writeback/audit.py) 分离。 |
| Agent | [编排](../src/bomshift/agent/orchestrator.py) 只允许模型提议查询和选取证据。[工具](../src/bomshift/agent/tools.py) 控制计算、模板、追问与金额复核。 |

## 决策优先级与成本口径

1. REJECTED 优先。即使同一候选另有缺项，也不能抹去已经发现的硬冲突。
2. INSUFFICIENT_EVIDENCE 列出缺项和复核动作。CONDITIONAL_REVIEW 只供人工评审。缺少收益证据时允许内核先做比较，再用整组成本差复核 G21。
3. APPROVED_CANDIDATE 是候选资格。只有批次的 recommended_plan 包含实际入选的整组位号；每个入选位号还须具备对应的门禁记录。DNP 不参与需求。

对每个合并料号，需求为单板装配数乘批量。按规则快照确定损耗，将需求加损耗向上取整至 MPQ 倍数，再与 MOQ 取较大值。整盘采购还要按整盘量与 MPQ 的最小公倍数进位。新采购量可能改变阶梯单价，再次影响损耗，最多迭代五轮。歧义或缺少计费条件时不自动放行。换料费按合并料号收取。整板支出含工程、钢网、焊点、采购、换料、附加和改版费用，减去明确配置的余料回收价值。

三个比赛算例按可控子集比较，各方案相同的工程、钢网、焊点费用不计入差额。Case 3 的报告保留其他固定阻容，核对黄金例题 B 时应按相同料号范围比较。[黄金复算](../snapshots/README.md)给出独立入口。

共用原料号、目标料号或配对组的位号组成相关簇。相同条件的等价行可合并枚举。G20 重叠配对组全留或全换，组内可选的不同目标仍须逐一比较。对每个组合重新核对供货与门禁。复杂度仍取决于相关簇内的可行组合数。曲线对指定完整配置逐个整数批量扫描，strict_switches 记录严格最优方案变化，平手不算严格反转。曲线中的 ECO 参考方案不进入同封装推荐。

## 写回和复现

模式 A 先运行 doctor。只给客户端副本路径，固定脚本调用官方接口，Python 决定授权位号和每个字段的前值、后值。独立会话重开后逐项比较原理图、PCB、DNP、坐标、网表和规则问题多重集。检测到差异时隔离失败文件，校验备份并恢复。只有恢复后哈希一致才记 ROLLED_BACK。模式 B 的文件复验只适用于完整离线 BOM 与网表，明确跳过客户端 DRC。

[最终验收](../evals/final_acceptance.py) 先执行测试与变异，再构建报告、决策 JSON Schema、复验副本和模型评测记录。SHA256.json 覆盖证据目录中除清单自身外的文件。与时间、运行目录相关的字段不参与模型评分。
