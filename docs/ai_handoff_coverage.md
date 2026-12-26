# BOMShift 下一轮任务（v3）：扩大扫雷覆盖范围 —— 从 R/C 到常用器件

> 转发给 AI 即可，自包含。**等 v2（真实 BOM 首次指派）做完再做这一轮，不要和它混在一起。**

## 0. 现状（先核实）

- 仓库 `E:\画图工具\bomshift`，分支 `feat/v3-polish`；基线 `python -m pytest -q` 应 ≥ 521 passed。
- 已确认的覆盖缺口：
  - `basic_matcher.attributes()` 只解析 Resistance / Capacitance；`candidates()` 只放行位号 `[RC][0-9]+`（单颗电阻 / MLCC）；
  - `normalize/categories.py` 只认 resistor / capacitor / mlcc_cap / inductor / ldo / buck / mcu / diode / esd / tvs；
    LED、MOSFET、三极管、连接器/端子、晶振、光耦、按键/开关 → 目前落到 unknown / 人工核对；
  - 镜像 `src/bomshift/data/basic_ref_parts.csv` 仅 1,560 个料号（352 基础 + 1,234 优选），不含端子/连接器等扩展料；
  - 报价导入与 `run` 已有，不改它们。
- 本轮**不改数据源**（暂不引入 jlcparts 全量/官方 API）；镜像里没有的类别，只做“识别 + 库别 + 人工核对”，不编造候选。

## 1. 目标

让任意真实 BOM 的每一行至少有一个明确、诚实的结论：
**能自动匹配 / 能识别但只能人工核对 / 未覆盖（带 reason code）**。
分三档：

| 档 | 类别 | 期望行为 |
|---|---|---|
| Tier 1 自动匹配 | 电阻、电容、电感、二极管、LED、三极管/MOSFET、ESD/TVS、磁珠 | 参数 + 同封装匹配，能进入门禁；无命中给 NO_BASIC_MATCH |
| Tier 2 识别+人工核对 | 连接器/端子、晶振、按键/开关、光耦、IC | 识别类别、查库别/手册、标 MANUAL_REVIEW；不做自动替换 |
| Tier 3 未覆盖 | 其它 | 明确 reason code（如 UNSUPPORTED_CATEGORY），并说明原因 |

## 2. 任务（S 必做，A 视时间，B 收尾）

### S1 类别归一扩展（`normalize/categories.py`）
- 增加映射：led、mosfet、transistor/bjt、connector（端子/排针/排母/XH/JST）、crystal/oscillator、
  optocoupler、switch、ferrite_bead、diode 家族（schottky/zener/rectifier）；
- 来源：位号前缀（Q=三极管/MOSFET，J/CN/P=连接器，Y/X=晶振，U=IC，LED 单独）以及 BOM 的“分类”列；
- 归一后 `unknown` 只留给确实识别不了的器件；不要把连接器/晶振误判成阻容。

### S2 attributes 解析扩展（`ingest/basic_matcher.py`）
- 对镜像里带结构化 attributes 的类别写解析器：
  - 电感：Inductance / Current Rating / Saturation Current / DC Resistance；
  - 二极管/LED：Forward Voltage / Current / Power / Voltage；
  - 三极管/MOSFET：Vds / Id / Rds(on) / Vgs 等；
  - 磁珠：Impedance@频率 / Current / DCR；
- 解析出来的值进 `specs()`/候选桶；解析不了的字段留空并写原因，不猜测。

### S3 候选匹配分档（`ingest/basic_matcher.py`）
- `candidates()` 白名单从 R/C 扩到 Tier 1 类别（L、二极管、LED、三极管/MOSFET、ESD/TVS、磁珠）；
- 匹配条件：同类别 + 同封装 + 关键参数不降级（耐压/电流/功率/精度等方向按类别定义）；
- Tier 2 类别（连接器/晶振/IC 等）**不进自动候选**，只查库别/手册，状态 `MANUAL_REVIEW`；
- 输出增加 `match_scope`（auto / manual / unsupported）与 `reason_code`。

### S4 输出与文档
- `scan.csv` / `scan.json`：每行给出 `category`、`match_scope`、`reason_code`；
- README 增加“覆盖范围表”（三档 + 不支持的类别清单）；
- `skills/bomshift/SKILL.md` 的“自动匹配只覆盖单颗电阻/MLCC”改为引用覆盖表。

### S5 验收（新增测试 `tests/test_coverage.py`）
- 新增 fixture：含 R / C / L / D / LED / Q(MOSFET) / 连接器 / 晶振 / 按键 / IC 的 BOM（可用 tests/fixtures/jlc_raw_messy_bom.csv 扩展）；
- 断言：
  - Tier 1：能出候选或 `NO_BASIC_MATCH`，不能是 `CATEGORY_NOT_COVERED` 或 `UNSUPPORTED`；
  - Tier 2（连接器/晶振/IC）：`MANUAL_REVIEW`，不再落 unknown；
  - 不误报（连接器不能配成电阻候选）；不改 G01–G22 语义；不放宽门禁；
  - `python -m pytest -q` 全绿（≥ 521+）。

### A（可选）数据源扩展
- 若时间允许：允许 `sync-basic-db` 额外拉取全量部件库（jlcparts 每日数据），让“端子/连接器/IC”至少能查库别与手册；
- 只做只读解析与来源标注，不碰报价；不引爬虫。

## 3. 硬约束
- 不改 G01–G22 判定语义、不放宽阈值、不新增门禁号；不改 TCO 口径；
- 不编造候选/库存/价格；镜像没有的类别只做“识别 + 人工核对”；
- 不引入爬虫；不新增写回接口；
- 先写失败测试再修；完成后跑全量 pytest。

## 4. 验收命令（贴实际输出）

```bash
python -m pytest -q
bomshift scan --bom tests/fixtures/coverage_bom.csv --out out/coverage-check --json
```

期望：
- pytest 全绿；scan 输出里 Tier 1 类别有候选或 NO_BASIC_MATCH，Tier 2 为 MANUAL_REVIEW，无 unknown 类别（除非确实无法识别）；
- `match_scope` 与 `reason_code` 每行都有值。

## 5. 提交
- 一个提交完成本轮；信息参考：`feat(coverage): scan inductors, diodes, LEDs, transistors and mark manual-only categories`
- 输出：改动文件、测试结果、两条验收命令输出、仍不支持类别清单。
