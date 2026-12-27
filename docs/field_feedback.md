# 真实板首测反馈（HK32F103C8T6）

## 样本

- **真实板**：嘉立创 EDA 官方《【核心板】HK32F103C8T6 最小系统》项目开发手册第 8 页 BOM，共 **29 个位号 / 16 个料号**。
- **报价**：立创商城（szlcsc.com）商品页抓取，共 **18 个料号**（16 个 BOM 料号 + 扫雷候选 C38523、C14663）。
- **本地文件**：`W:\桌面\BOMShift_real_board_HK32\`
  - `bom.csv`
  - `quotes_with_candidates_for_bomshift.csv`
  - `BOMShift_真实板_HK32F103C8T6.xlsx`

## BOMShift v4.4.1 实测（5 片）

### scan

- 装配位号：**29**
- 已用基础库：**3**
- 可参考平替：**1**
- 人工核对：**18**
- 换料费上限：**20 元（参考）**

### run

- **18 个候选全部返回 `INSUFFICIENT_EVIDENCE`**
- `recommended_plan={}`
- `savings=null`

## 5 个卡点

1. **品牌名写法差异导致 overlay 报错**
   - 报错文案：“型号、品牌或类别与工程快照不符”。
   - 已观察到的差异：
     - `UNI-ROYAL(厚声)` vs `UNI ROYAL Uniroyal Elec`
     - `SAMSUNG(三星)` vs `Samsung Electro Mechanics`
     - `YAGEO(国巨)` vs `YAGEO`
2. **扫雷候选不在用户报价里**
   - 缺少 `candidate.price_tiers` / `moq` / `mpq` / `library_tier` / `eol_status`。
3. **真实商品页没有生命周期 / 温区**
   - 首次指派仍缺 `candidate.eol_status` / `temp_min_c` / `temp_max_c` / `exposed_pad` 等字段。
4. **LED0603 封装名解析失败**
   - 落为 `G22`。
5. **C38523（12pF 候选）被过滤为 `NO_BASIC_MATCH`**
   - 原因是报价库存为 **0**（`stock=0`），**不是合并 bug**。

## 复现命令

```bash
bomshift scan --bom W:\桌面\BOMShift_real_board_HK32\bom.csv --quote W:\桌面\BOMShift_real_board_HK32\quotes_with_candidates_for_bomshift.csv --boards 5 --out out/real_hk32/scan --json

bomshift run --bom W:\桌面\BOMShift_real_board_HK32\bom.csv --quote W:\桌面\BOMShift_real_board_HK32\quotes_with_candidates_for_bomshift.csv --boards 5 --out out/real_hk32/run --json
```

## 数据口径

- 价格取**页面展示价 / 阶梯价**，不是阶梯结算价。
- 库存为**页面显示值**。

## 状态表

| 项目 | 状态 |
| --- | --- |
| 品牌别名归一 | 进行中 |
| LED0603 封装 | 进行中 |
| 候选未报价提示 | 待做 |
| AI 抽参补证据 | 待实跑 |
| 页面库存字段 | 待查 |
