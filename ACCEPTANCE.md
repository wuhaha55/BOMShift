# BOMShift v4.9.0 · 验收指标与边界说明

[离线工作台](demo/workbench.html) · [案例放映页](demo/index.html) · [验收摘要](demo/evidence/acceptance.json) · [测试记录](demo/evidence/self-check.json) · [变更记录](CHANGELOG.md)

下载仓库后保留目录结构，双击 HTML 查看内置样本。上传自己的 BOM、导入报价和运行供应链评分需要启动本地工作台。金额采用演示快照，不能当作下单报价。

全量离线测试 **`867 passed`**，M1–M6 定点故障注入 **6/6 检出**，3 份模型记录回放通过；10 份真实手册抽参评测达到 **100.00% 正确率 / 100.00% 召回率 / 0 误填 / 100.00% 锚点**。

## 如何复核结果

| 问题 | 观察结果 | 核对入口 |
|---|---|---|
| 打样结论能沿用到量产吗？ | 传感器板 5 片省 60.43 元，581 片开始原方案更划算。 | [批量报告](demo/evidence/case1_passives_reversal/report.html) |
| 便宜但不合格的候选会入选吗？ | 5 个陷阱都未入选，另有 8 个正常对照。 | [逐项判定](demo/evidence/case2_trap_rejection/report.md) · [独立测试](tests/test_case2.py) |
| 换封装会自动改图吗？ | 计入 600 元改版费后，808 片发生切换。跨封装只生成供人评审的提案。 | [成本曲线](demo/evidence/case3_cross_pkg_writeback/report.html) · [改版提案](demo/evidence/case3_cross_pkg_writeback/ECO_PROPOSAL.json) |
| 缺少规格怎么办？ | 脱敏板的 9 个公开位号保留待核结论，暂停报价。 | [缺证报告](demo/evidence/field_board/report.html) |
| 真实编号是否经过门禁？ | 0603 电容组需显式放宽容差，严格模式由 G03 拦截。0805 组无需放宽。价格、焊盘与生命周期等为测试条件。 | [真实料号测试](tests/test_real_data_e2e.py) |

**Case 2 的统计口径。** 早期设计草稿 §8.2 的小计与逐项要求不一致。“未入选”包括两种结果。4 个硬拒绝分别是 C1 耐压不足（G01）、C2 介质降级（G04）、C4 停产（G15）、F1 安全件锁定（G18）。另 1 个是 C3 未提供候选耐压（G21），补证后才能判断。可对照 [BOM](examples/case2_trap_rejection/bom.csv) 和 [候选快照](examples/case2_trap_rejection/catalog_demo_v1.json) 复算。

## 模型表现与系统保护分开计分

| 失败基线（反证为何必须上硬护栏，非模型准确率成绩） | 确定性内核 |
|---|---|
| 三家小模型各答 10 题，两轮均正确 **6/30**。模型主动拒绝 4/9，缺项追问正确 1/6。 | 保留 **9/9 硬拒绝**。15 份含价报告通过逐笔金额核对。 |

[三厂商原始回答](evals/llm_bench/records/) · [回放得分](demo/evidence/model-scores.md) · [回放实现](evals/llm_bench/run.py)。回放使用归档回答，不重新调用模型。仅对已知版本的规则摘要和历史门禁列表恢复原指纹输入，仍逐项比对报告、得分和回答。

## 证据能证明什么

- [金额样本](snapshots/golden_abc.json) 是**同作者按公开公式逐步手算的对账基准（附公式可第三方复算，非外部审计机构出具）**。按料号合并数量，加损耗并满足起订量与包装倍数，按采购量选阶梯单价。可控成本为买断金额减余料抵扣，加换料费及适用的改版和附加费用。整单另加工程、钢网、焊点费。见 [费率](rules/jlc_smt_rules_2026_12.yaml) 和 [逐项对账](tests/test_golden_tco.py)。
- [M1–M6](evals/mutations/matrix.json) 是 **6 项定点故障注入回归（覆盖手选核心缺陷与指定断言，不代表全代码变异覆盖率）**。只有指定断言按预期失败才算检出。
- [实机记录](docs/client-run.json) 中，R1 写入的是合成料号 `C999999901` / `DEMO-SYNTHETIC-4701`。ERC 0 → 0，**DRC 15 → 15**，原有 15 项仍需工程师处理。实机记录证明桥接读取、写入副本与重开核验，回滚另由 [离线 R99 故障记录](demo/evidence/copy-check/M6-R99/verification.json) 和 [桥接测试](tests/test_mode_a.py) 覆盖。合起来仅说明管道行为，不代表真实电气合规认证。
- 外部数据来自 [CDFER](https://github.com/CDFER/jlcpcb-parts-database) 与上游 [yaqwsx](https://github.com/yaqwsx/jlcparts)。[镜像元数据](src/bomshift/data/basic_ref_meta.json) 可核对日期与摘要，不能证明国内实时价格或库存。[GitHub Actions](https://github.com/wuhaha55/BOMShift/actions) 提供独立运行环境，具体结论以相应提交的 [CI 工作流](.github/workflows/ci.yml) 运行日志为准。
- [门禁配置](rules/gate_policies.yaml) 的注释仅供阅读。实际执行项记入 `checked_gates`。库存预警倍数影响报告提醒，不改变库存硬门槛。

## 性能与复现

[固定 2 组合解析与渲染开销](demo/evidence/benchmark.json) 计时包含 100 个同组电阻的工程加载、工具执行及文本渲染，不含随后独立的优化复核。[组合搜索](demo/evidence/search-benchmark.json) 单独计时优化器。7 个未配对位号共享采购料号，净空约束不同，每个可保留原件或选一个候选，10 片共枚举 2⁷ = 128 个组合。耗时随机器变化，不能外推到任意规模。

按 [快速上手](README.md#快速上手) 安装后，从仓库根目录运行。完整验收会写入新目录，仓库仅收录报告，未附带工程副本。

| PowerShell | Linux/macOS Bash |
|---|---|
| `python -m pytest -q` | `python -m pytest -q` |
| `python -m pytest -q tests/test_case2.py tests/test_real_data_e2e.py` | `python -m pytest -q tests/test_case2.py tests/test_real_data_e2e.py` |
| `python evals/llm_bench/benchmark.py` | `python evals/llm_bench/benchmark.py` |
| `python -X utf8 evals/final_acceptance.py --out "out/accept-$(Get-Date -Format yyyyMMddHHmmssfff)"` | `python -X utf8 evals/final_acceptance.py --out "out/accept-$(date +%Y%m%d%H%M%S)"` |
