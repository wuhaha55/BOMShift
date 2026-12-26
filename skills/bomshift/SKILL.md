---
name: bomshift-bom-review
description: 用 BOMShift 给一块电路板做离线 BOM 体检：基础库扫雷、换料风险、批量成本反转、可落地替换清单。用户给出 BOM CSV/XLSX，或问“哪些料能换基础库 / 换完省多少 / 多少片开始反转 / 有没有风险”时使用。
---

# BOMShift BOM 体检技能

## 何时用
- 用户给出嘉立创 EDA 导出的 BOM（CSV/XLSX，含 位号/值/封装/LCSC/DNP 列）
- 用户问：哪些位号能换基础库、换完能省多少、做多少片开始不划算、换料有什么风险

## 工作流程（按顺序，不许跳步）
1. 看数据日期：运行 `python tools/update_basic_db.py --check`
   - 返回 2（镜像超过 7 天）→ 运行 `bomshift sync-basic-db` 刷新；刷新失败则继续，但回答里必须写明 as_of 与“数据可能过期”。
2. 扫雷：
   `bomshift scan --bom <BOM路径> --boards <批量> --out out/<标签> --json`
   有报价时 `scan` 也一并传 `--quote <报价>`（支持 CSV/XLSX 或 `import-catalog` 生成的 `catalog.json`）。
   读 `summary`（已用基础库 / 优选库 / 可参考平替 / 人工核对 / 换料费上限）、
   `rows[].status` 与 `reason_code`、`rows[].suggested_lcsc`、`supply_health`（参考 grade/score/as_of）。
3. 用户给了报价（粘贴的表格或 CSV/XLSX）：
   `bomshift run --bom <BOM> --quote <报价> --boards <批量> --out out/<标签> --json`
   读 `recommended_plan`、`savings_cny`、`status`、`report`、`optimized_bom`、`scan_csv`、`catalog_json`。
4. 没有报价：只给扫雷结论，并明确说“没有人民币报价，不能给金额结论”。
5. 回答：用下面的输出模板；所有数字必须来自命令输出。

## 硬规则
- 不编造价格、库存、料号、MPN；不把“参考库存 / 国际站美元价”当国内人民币结算价。
- 不建议放宽 G01–G22 门禁；不解锁安全件（fuse / TVS / 保险丝等）。
- 缺字段只报缺字段 + 补证动作；状态是 INSUFFICIENT_EVIDENCE 时不准说“推荐”。
- 每条回答必须带 `as_of` 与来源（BASIC_REF_DB / USER_EXPORT_CSV）；报价过期或超过 TTL 要标 STALE。
- 依据 [README.md 三档覆盖范围表](../../README.md#覆盖范围表) 解读 `match_scope`：`auto` 仅给参考候选，`manual` 只查库别并标“人工核对”，`unsupported` 标“未覆盖”；TVS 仍保持 G18 锁定。
- 不改用户文件、不写回原工程；`run` 只读输入，输出到新目录。

## 输出模板
结论：<一句话：N 个位号可换基础库，约省 ¥X（参考价，需人工确认）/ 或 无法给金额的原因>
| 位号 | 原值 | 原料号 | 候选 | 结论 | 依据 / 缺项 |
|---|---|---|---|---|---|
| ... |
数据来源：<BASIC_REF_DB 或 USER_EXPORT_CSV> · as_of=<日期>
下一步：<补报价 / 补字段 / 人工核对 / 导出 optimized_bom.csv>
