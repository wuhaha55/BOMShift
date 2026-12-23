# BOMShift 2.0 · 封版验收表

Python 3.11，**DEMO_SYNTHETIC**。本次测试计数与变异结果见参赛包的 `evidence/self-check.json`，复算结果见 `evidence/acceptance.json`。W6、W7 表示沿用的离线验收范围。三厂商结果重放 W6 原答，模式 A 实机记录和脱敏来源沿用 W7 归档，V2 重新复算公开样本。

| 验收项 | 对应测试或复算依据 | 本机结果 | 评委复核 |
|---|---|---|---|
| 工作台 | 双击模式与回环服务对照、四案例、费率、G10、导出及越权阻断 | 见 tests/test_v2_features.py 及工作台截图 | [ ] |
| 报价转换 | CSV 与 XLSX 原始十进制、缺证清单和快照来源 | PENDING_VERIFY | [ ] |
| 只读接入 | MCP 子进程、模拟兼容服务、交互确认及完整哈希 | 仅四个受控工具 | [ ] |
| 规格归一化与 CSV 冲突 | TC-01、TC-08，等值归一化，10M 与重复 R5 保留行号 | 通过 | [ ] |
| XLSX | 同一 Case 2 工作簿与 CSV 全批结果一致，公式、隐藏行和多表输入阻断 | 通过 | [ ] |
| 真实工程脱敏子集 | [来源](examples/field_board/README.md)，36 个位号双端匹配，公开 9 个电阻，缺项阻断 | 9 项待核，0 个推荐，无报价 | [ ] |
| G01–G22 与越权输入 | Case 2、TC-11，4 个硬拒绝、1 个缺证、8 个正常对照 | 5/5 拦截 | [ ] |
| TCO 与阶梯损耗 | 黄金 A/B/C、TC-03、TC-04、TC-05、TC-06，整包跳变、价格分档、大芯片、私有库 | 黄金表误差 0.00 元 | [ ] |
| 跨行去重与批量切换 | Case 1、TC-02，合计需求触发阶梯价，换料费只付一次 | 5 片省 60.43 元，581 片反转 | [ ] |
| DNP 与装配保留 | TC-07，J_DBG 和 R_OPT 不采购，副本重开后仍不装 | 通过 | [ ] |
| 快照与集中风险 | TC-09、TC-10，45 天快照待核，单厂商与 1.05 倍覆盖同时告警 | 通过 | [ ] |
| 离线降级 | TC-12，模拟找不到客户端，三种报告明确跳过写回和 DRC | 通过 | [ ] |
| 报告数值与来源 | test_render_integrity，三案例检查 JSON 往返、数字篡改、HTML 转义、禁止覆盖 | 通过 | [ ] |
| 同封装副本与 L3 提案 | Case 3，50/500 片仅改 U1 料号与 MPN，1000 片只出 ECO | 808 片反转 | [ ] |
| 异常回滚 | 分别篡改 R99 和网表，独立重开后哈希复原 | 两次 ROLLED_BACK | [ ] |
| 模式 A 实机写回 | 官方 eprj3-example 工程，校验 SHA-256 后仅改 R1 的料号与 MPN，重开核对全部位号、坐标和网表 | 12 个位号，未授权差异 0，原工程哈希不变 | [ ] |
| 规则复验 | 逐条比较问题，保留重复次数 | ERC 0 → 0，DRC 15 → 15，新增 0 | [ ] |
| Hypothesis | 500 组批量与跨行用量，核对合并幂等性、去重、采购数量与费用守恒 | 通过 | [ ] |
| M1～M6 | 逐项注入源码变异，检查预期断言失败和 M6 两个批量的回滚记录 | 6/6，100% | [ ] |
| Agent 权限与证据 | 提案回显确认、越权字段、500 条不可信回答、未授予写回权限 | 拒绝不被覆盖 | [ ] |
| 100 位号离线基准 | 5 片、100 个电阻、1 个全换或全留的配对组，含解析、门禁、成本和中文输出，不含模型 | 封版首次约 0.114 秒，2 个有效组合；当次见 benchmark.json | [ ] |
| 同快照交叉评测 | [三厂商 30 次实测](evals/llm_bench/README.md)，固定 10 题，双轮原答完整保留 | 模型两轮均正确 6/30，内核保留拒绝 9/9 | [ ] |

## 复核命令

```powershell
.\.venv\Scripts\python.exe -m pytest -v tests/test_mvp.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\python.exe -X utf8 evals/llm_bench/benchmark.py
.\.venv\Scripts\python.exe -X utf8 evals/llm_bench/run.py --replay evals/llm_bench/records
.\.venv\Scripts\bomshift.exe self-check
.\.venv\Scripts\python.exe -X utf8 evals/final_acceptance.py --out "out/final-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

[输入、输出和示例复算](README.md) · [验收断言](tests/test_mvp.py) · [黄金例题](tests/test_golden_tco.py)

手册 §8.2 对 Case 2 的小计与逐项要求不一致。本表按 G01、G04、G15、G18 四个独立冲突及 G21 缺证项验收。Case 3 的 R99 故障记录在 copy-check/M6-R99，客户端独立验证见[公开示例实测摘要](docs/client-run.json)。原有 15 条 DRC 问题仍须工程人员处理。模型原始表现与系统保护效果分别见[结果表](README.md)。
