# HK32F103C8T6 真实板端到端实测报告（v4.7 任务）

**2026-12-30 复测结论**　C2、C4–C9、C14 的 8 项缺证全部补齐。8 个位号均为 `CONDITIONAL_REVIEW`，当前保持 C30926，暂不自动替换为 C14663。整板无法计算净节省。软件版本仍为 4.6.0。

原板有 29 个装配位号、16 个唯一 LCSC 料号。报价另含 C14663 和 C38523 两个候选，共 18 行，采集于 2026-12-27 23:36:49 +08:00。BOM 和报价的 SHA-256 前 12 位分别为 `9c50ec33aea7` 和 `c4d4bebb2f16`。

---

## 一、v4.6 首次抽取记录（保留作对照）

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

另有 10 个位号涉及 MCU、LDO、晶振、开关和连接器。其中 H3、H4 共用 C429964。

---

## 二、两种 100 nF 电容的证据

原始清单 `out/hk32_run/missing_evidence_checklist.md` 对 8 个位号各列出相同的 8 项缺证。复测沿用 G01–G22 和现有 TCO 算法。

| 原缺证 | 复测值 | 证据与适用范围 |
|---|---|---|
| `source.pin_count`、`source.pin_map` | 2、`{"1":"PASSIVE","2":"PASSIVE"}` | 源件为 0603 MLCC，候选镜像有两个焊点。两端等价，使用同一映射 |
| `exposed_pad`、`internal_shorts` | 双方均为 `"NONE"`、`[]` | 标准两端无极性片式电阻、MLCC 和电感无独立散热焊盘，两端无内部短接脚组。G09 读取文本和空元组，JSON 中空元组为 `[]`，空值 `null` 表示未知 |
| `source.eol_status`、`candidate.eol_status` | 双方均为 `ACTIVE` | 核对[立创 C30926](https://item.szlcsc.com/31683.html) 与[立创 C14663](https://item.szlcsc.com/15331.html) 的商品编号、型号和 `productRecord.productCycle=normal`，核对时间分别为 00:02:39、00:02:42 +08:00。这是商城状态，不能保证原厂未来供货 |
| `temp_min_c`、`temp_max_c` | −55 ℃、125 ℃ | 风华 PDF 第 5 页（印刷页 3）温度特性表 X7R 行，国巨 PDF 第 14 页表 12 工作温度范围。两份 PDF、草稿哈希和引文均已复核 |

`STD_DEFAULT` 在合并镜像、签核和报价时标记推定项。0402、0603、0805、1206 仅按同封装参考，显式多脚、极性、特殊焊盘或短接信息不能被默认值覆盖。几何和编带参考值仍要求有标称值。原始报价单独导入时只保留表内证据。

用本地 `.env.deepseek` 配置重跑 DeepSeek `ds-extract-v4`。报价给出与 C30926 型号一致的介质 X7R，只用于定位行。原文 `X7R 25°C ±15% -55℃～125℃` 中 25 ℃ 是参考温度，±15% 是温度特性。提取结果的介质和两个端点均为 `verified=true`，`rejected=[]`、`conflicts=[]`。未按订货码推算温度。报价中明确标注的工作温度区间也可导入，储存温度和温循测试条件不适用。

两个签核文件在 `out/hk32_specs/`。`datasheet_ref` 含 PDF 路径和 SHA-256，`eol_source` 记录核对时间、链接、型号和商品状态。手工签核需要同时传入 `--eol-status` 与 `--eol-source`。可用状态为 `ACTIVE / NRND / LAST_TIME_BUY / EOL / OBSOLETE / UNKNOWN`。仅有库存或价格不推定在售。描述或商品名中的停产、停售标记按 EOL 处理。报价为 UNKNOWN 时保留签核值，已知状态冲突则报错。

## 三、复测命令与输出

以下抽取和签核命令使用新输出路径执行。已有草稿、签核文件或运行目录时，请为复现实验另选空路径。实际 C14663 签核先写入新文件，核对后替换旧签核，保留了旧版备份。

```powershell
$q = 'W:\桌面\BOMShift_real_board_HK32\BOMShift_报价_18料号.csv'
.\.venv\Scripts\bomshift.exe extract-part --part C30926 --category mlcc_cap --datasheet out/hk32_datasheets/C30926.pdf --quote $q --out out/hk32_drafts/C30926-v47.json
.\.venv\Scripts\bomshift.exe accept-part --draft out/hk32_drafts/C30926-v47.json --out out/hk32_specs/C30926.json --yes --eol-status ACTIVE --eol-source "2026-12-30T00:02:39+08:00 https://item.szlcsc.com/31683.html productRecord.productCode=C30926 productModel=0603B104K500NT productCycle=normal"
.\.venv\Scripts\bomshift.exe accept-part --draft out/hk32_drafts/C14663.json --out out/hk32_specs/C14663.json --yes --eol-status ACTIVE --eol-source "2026-12-30T00:02:42+08:00 https://item.szlcsc.com/15331.html productRecord.productCode=C14663 productModel=CC0603KRX7R9BB104 productCycle=normal"
.\.venv\Scripts\bomshift.exe run --bom W:\桌面\BOMShift_real_board_HK32\BOMShift_BOM.csv --quote W:\桌面\BOMShift_real_board_HK32\BOMShift_报价_18料号.csv --specs out\hk32_specs --boards 5 --out out\hk32_run2 --json
```

命令输出节选如下。

```json
{
  "scan_summary": {
    "populated_lines": 29, "already_basic_lines": 3, "already_preferred_lines": 0,
    "replaceable_unique_parts": 1, "est_feeder_saving_cny": 20, "manual_review_lines": 18
  },
  "recommended_plan": {},
  "verdict_counts": {"CONDITIONAL_REVIEW": 8},
  "missing_prices": ["pin_count"],
  "savings_cny": null,
  "status": "INSUFFICIENT_EVIDENCE",
  "price_basis": "UNKNOWN",
  "eol_warnings": [
    {"lcsc": "C482563", "description": "HK32F103C8T6", "eol_status": "EOL"},
    {"lcsc": "C72041", "description": "19-217/BHC-ZL1M2RY/3T", "eol_status": "EOL"}
  ]
}
```

## 四、为什么暂不换料

`out/hk32_run2/report.json` 中 8 个位号均为 `evidence_complete=true`，`missing_fields`、`insufficient_gates` 和 `rejected_gates` 均为空。下列三项需人工复核。`optimized_bom.csv` 已逐行确认保留 C30926。

| 门禁 | 复核人 | 所需证据 |
|---|---|---|
| G04 | 硬件设计 | 风华换国巨，核对实际工作电压下的有效电容及直流偏压曲线 |
| G09 | PCB 设计 | 核对板上底层铜和焊盘图。器件无 EPAD 不代表已核实 PCB |
| G16 | 采购与贴片厂 | 确认能否拆盘及实际起订量、包装倍数和成交价。报价中两料的 MOQ 均为 1、MPQ 均为 4000 |

**成本边界**　扫雷的 ¥20 仅为换料费估计。单个位号初审按 5 颗计算，G16 提示多购 3995 颗。将 8 个位号合计为 40 颗，用现有 `solve_purchase` 分别核验，原件损耗 10、候选损耗 0，均需买 4000 颗。按输入价计算物料金额分别为 ¥41.60、¥47.20。此前按 40 颗估算的 ¥19.94 忽略了包装倍数，撤回该估算。报价未注明价格口径，不能据此承诺净节省。

**整板计价**　整板 `status` 与 8 个候选的判定分开看。以下 11 个扩展库料号仍缺 `pin_count`，无法选择损耗档。请硬件工程师按原厂封装图核对，由物料库维护人将引脚数写入报价的 `pin_count` 列，再重跑整板。

| 类别 | 位号与料号 |
|---|---|
| 晶振、开关 | X1 C16320、X2 C21263、SW1 C500065 |
| 连接器 | USB1 C2848624、H1 C2935929、H2 C492420、H3/H4 C429964 |
| MCU、LDO | U1 C482563、U2 C82942 |
| LED | LED1 C84263、LED2 C72041 |

U1 与 LED2 在输入报价中均为停产且零库存，需采购另寻替代。C10–C13 的候选 C38523 报价库存为零，仍为 `NO_BASIC_MATCH`。R1–R3 已在基础库。
