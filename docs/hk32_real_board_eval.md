# HK32F103C8T6 真实板端到端实测报告（v4.6）

**测试对象**：`W:\桌面\BOMShift_real_board_HK32\BOMShift_BOM.csv`（29 个装配位号、18 个唯一 LCSC 料号）  
**报价来源**：`W:\桌面\BOMShift_real_board_HK32\BOMShift_报价_18料号.csv`（人民币真实报价 + `atta.szlcsc.com` 数据手册链接）  
**执行链路**：下载 8 份 R/C/LED 数据手册 PDF → `bomshift extract-part`（DeepSeek `ds-extract-v4`）→ `bomshift accept-part --yes` → `bomshift run --specs ... --quote ... --boards 5`

---

## 一、可抽参器件 PDF 下载与抽取情况（B1 / B2）

| LCSC | 型号 | 类目 | PDF SHA-256 前 12 位 | 抽参结果（`ds-extract-v4`） | `accept-part` |
|---|---|---|---|---|---|
| `C21190` | `0603WAF1001T5E` | `resistor` | `11cd644d5d8a` | `power_rating_w=0.1`、`voltage_rating_v=75`、`-55~155℃` | 签核通过 |
| `C25804` | `0603WAF1002T5E` | `resistor` | `11cd644d5d8a` | `power_rating_w=0.1`、`voltage_rating_v=75`、`-55~155℃` | 签核通过 |
| `C14663` | `CC0603KRX7R9BB104` | `mlcc_cap` | `61a606825ab3` | `dielectric=X7R`、`-55~125℃` | 签核通过 |
| `C84263` | `NCD0603R1` | `led` | `3da25270eef2` | `current_rating_a=0.025`、`voltage_rating_v=5`、`power_rating_w=0.065`、`-30~85℃` | 未达最小要求（缺 `forward_voltage_v`） |
| `C1642` | `0603CG120J500NT` | `mlcc_cap` | `705023d3be04` | 系列多型号表未定位专属行（`{}`） | 未签核 |
| `C30926` | `0603B104K500NT` | `mlcc_cap` | `705023d3be04` | 系列多型号表未定位专属行（`{}`） | 未签核 |
| `C59302` | `0603B105K250NT` | `mlcc_cap` | `705023d3be04` | 系列多型号表未定位专属行（`{}`） | 未签核 |
| `C38523` | `CL10C120JB8NNNC` | `mlcc_cap` | `96baebe4bd0c` | 系列多型号表未定位专属行（`{}`） | 未签核 |
| `C72041` | `19-217/BHC-ZL1M2RY/3T` | `led` | — | 报价中无数据手册链接，且已停产/库存 0 | 跳过 |

> 其余 10 颗器件为 `mcu`（`HK32F103C8T6`）、`ldo`（`ME6211C33M5G-N`）、`crystal`（`32.768kHz` / `8MHz`）、`switch`（`TS-1101-B-W`）与 `connector`（`H1–H4`、`USB1`），按覆盖范围表属 Tier 2 `manual` 人工核对类，不参与自动抽参或自动替换。

---

## 二、真实板可解释结论（B3）

运行 `bomshift run --bom BOMShift_BOM.csv --quote BOMShift_报价_18料号.csv --specs out/hk32_specs --boards 5 --json` 后得到以下确定性结论：

1. **已对齐基础库（3 颗）**：`R1`、`R2`（`C21190`）与 `R3`（`C25804`）已属基础库，无需换料。
2. **发现可省换料费候选（8 颗 / 1 种物料 `C30926 → C14663`）**：
   - 扫雷阶段将 `C2, C4–C9, C14`（原扩展库 `C30926`，100nF 0603）匹配到基础库候选 **`C14663`（`CC0603KRX7R9BB104`）**，预估可避开 **¥20 换料费**（单价 `0.0104 → 0.0118` 元，5 片共 40 颗仅增物料费 `0.056` 元，净省约 `19.94` 元）。
   - **严格门禁为什么暂停（`INSUFFICIENT_EVIDENCE`）**：`missing_evidence_checklist.md` 精确列出了缺失字段：
     - `eol_status`、`exposed_pad`、`internal_shorts`（**抽参字段中无此三项**：`eol_status` 需由报价/商城状态或人工核对提供；`exposed_pad`/`internal_shorts` 对 2 脚无极性片式阻容由 `STD_DEFAULT` 或人工确认）。
     - 源件 `C30926` 的 `temp_min_c`、`temp_max_c`、`pin_count`、`pin_map`（因 `C30926.pdf` 为系列总表未能自动抽得温度区间，需由报价参数列或人工核对补充）。
3. **明确不可换 / 停产零库存预警**：
   - **`U1`（`C482563` `HK32F103C8T6`）** 与 **`LED2`（`C72041`）**：报价显示**库存 = 0 且停产**，`Supply_Risk = bad`（高风险阻断）。
   - **`C10–C13`（`C1642` 12pF 0603）**：基础库候选 `C38523` 报价库存为 `0`，因此扫雷不予推荐（`NO_BASIC_MATCH`）。
   - **连接器 / 晶振 / 按键 / IC（18 颗）**：全部标 `MANUAL_REVIEW`，仅查库别、库存与数据手册，不误入自动替换。
