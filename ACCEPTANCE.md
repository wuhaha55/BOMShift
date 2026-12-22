# BOMShift 离线 MVP 验收表

验收范围为 W4 模式 B。Python 3.11.15，全部样例为 **DEMO_SYNTHETIC**。本机自测 275 项通过，其中 W4 新增 22 项。评委复核栏留空。

| 验收项 | 对应测试或复算依据 | 本机结果 | 评委复核 |
|---|---|---|---|
| 规格归一化与 CSV 冲突 | TC-01、TC-08，等值归一化，10M 与重复 R5 保留行号 | 通过 | [ ] |
| G01–G22 与越权输入 | Case 2、TC-11，4 个硬拒绝、1 个缺证、8 个正常对照 | 5/5 拦截 | [ ] |
| TCO 与阶梯损耗 | 黄金 A/B/C、TC-03、TC-04、TC-05、TC-06，整包跳变、价格分档、大芯片、私有库 | 黄金表误差 0.00 元 | [ ] |
| 跨行去重与批量切换 | Case 1、TC-02，合计需求触发阶梯价，换料费只付一次 | 5 片省 60.43 元，581 片反转 | [ ] |
| DNP 与装配保留 | TC-07，J_DBG 和 R_OPT 不采购，副本重开后仍不装 | 通过 | [ ] |
| 快照与集中风险 | TC-09、TC-10，45 天快照待核，单厂商与 1.05 倍覆盖同时告警 | 通过 | [ ] |
| 离线降级 | TC-12，模拟找不到客户端，三种报告明确跳过写回和 DRC | 通过 | [ ] |
| 报告数值与来源 | test_render_integrity，三案例检查 JSON 往返、数字篡改、HTML 转义、禁止覆盖 | 通过 | [ ] |
| 同封装副本与 L3 提案 | Case 3，50/500 片仅改 U1 料号与 MPN，1000 片只出 ECO | 808 片反转 | [ ] |
| 异常回滚 | 分别篡改 R99 和网表，独立重开后哈希复原 | 两次 ROLLED_BACK | [ ] |

## 复核命令

```powershell
.\.venv\Scripts\python.exe -m pytest -v tests/test_mvp.py
.\.venv\Scripts\python.exe -m pytest -q
.\.venv\Scripts\bomshift.exe self-check
```

[输入、输出和示例复算](README.md) · [验收断言](tests/test_mvp.py) · [黄金例题](tests/test_golden_tco.py)

手册 §8.2 对 Case 2 的小计与逐项要求不一致。本表按 G01、G04、G15、G18 四个独立冲突及 G21 缺证项验收。TC-11 覆盖文本输入与确定性内核，未调用外部模型。Case 3 使用 BOM 与网表离线副本，未验收真实 EDA 工程和 DRC。后续阶段的桥接、六项变异实验及模型评测不计入本表。
