# BOMShift v4.5 · 数据手册抽参器（MVP）补充规范

> 对 `ai_handoff` 任务单 v4.5 的补充：提示词、输出结构、锚点校验、评测口径。转发给反重力/Codex 即可。
> 基线：v4.4.1（a8e98c9，566 passed，feat/v3-polish）。已选方案 B：允许 `[extract]` 可选依赖 `pypdf`；
> 允许从镜像里的公开官方链接下载 10 份 R/C/L/D/LED 手册到 `out/datasheets/`（PDF 不入仓，只留路径 + SHA-256）；
> 真实板反馈与准确率表后补，不得预填假数据。

## 1. 抽参提示词（放入 `datasheet_prompt.py`，`PROMPT_VERSION = "ds-extract-v1"`）

```text
SYSTEM:
你是电子元器件参数抽取器。只从给定文档原文抄数字，不计算、不推断、不补全。
输入会给出器件提示（LCSC / MPN / 类目）与分页文本（每页以 === PAGE n === 开头）。
只输出一个 JSON 对象，不要解释、不要 markdown 代码块：
{"fields": {...}, "conflicts": [...], "notes": "..."}

只允许下面这些字段。每个字段的值是
{"value":"十进制字符串","unit":"规范单位","page":整数,"quote":"原文子串"}，或 null。
- resistor:    value_base(Ω)、tolerance_pct(%)、power_rating_w(W)、tempco_ppm(ppm/℃)、
               temp_min_c(℃)、temp_max_c(℃)、voltage_rating_v(V)
- mlcc_cap:    value_base(F)、voltage_rating_v(V)、dielectric(如 X7R)、tolerance_pct(%)、
               temp_min_c(℃)、temp_max_c(℃)
- inductor:    value_base(H)、saturation_current_a(A)、current_rating_a(A)、dcr_ohm(Ω)
- diode / led: forward_voltage_v(V)、current_rating_a(A)、voltage_rating_v(V)、power_rating_w(W)

硬规则：
1. quote 必须在该 page 的原文里连续出现（可截取，≤200 字符）；找不到原文就写 null。
2. 只抄与你拿到的 MPN / LCSC 对应的那个型号；文档覆盖多个型号又分不清 → 该字段 null，并在 notes 说明。
3. 同一字段在不同页/表格里冲突 → 不选，写 null，并把候选值记进 conflicts：
   [{"field":"...", "values":[{"value":"...","unit":"...","page":n,"quote":"..."}]}]
4. 只在原文给出换算或标准前缀时换算（1kΩ=1000Ω、100nF=1e-7F）；不得从型号或描述推断参数。
5. 原文没有的字段一律 null；不要把 Typical 当作 Min/Max，除非原文明确标注该额定值。
6. 只输出 JSON 对象本身。

USER（模板）:
器件：LCSC={lcsc} MPN={mpn} 类目={category}
以下为数据手册文本（分页）：
=== PAGE 1 ===
...
=== PAGE 2 ===
...
```

## 2. 草稿结构（`out/parts/<lcsc>.draft.json`）

```json
{
  "schema": "bomshift.datasheet_draft.v1",
  "lcsc": "C25804", "mpn": "...", "category": "resistor",
  "source_file": "out/datasheets/C25804.pdf", "source_sha256": "…",
  "model": "...", "prompt_version": "ds-extract-v1", "extracted_at": "ISO8601",
  "param_confidence": "DATASHEET_AI_DRAFT",
  "fields": {
    "value_base": {"value": "10000", "unit": "Ω", "page": 2, "quote": "…", "verified": true}
  },
  "conflicts": [],
  "rejected": [{"field": "…", "reason": "ANCHOR_NOT_FOUND"}],
  "notes": ""
}
```

## 3. 锚点校验（纯确定性，在 `datasheet_extract.py`，不依赖模型）

- 归一：NFKC、空白折叠、破折号/引号统一；page 从 1 开始。
- 每条非空字段必须同时通过：
  1) page 在 1..N；quote 归一后是该页文本的连续子串（≤200 字符）；
  2) quote 中出现 value 数字（或等价科学计数写法）；
  3) value/unit 能被现有 `units.py` 解析，且符合字段类型与范围（`Specs` 约束）。
- 任一不通过 → 字段置 null，记 `rejected[{field, reason}]`，reason 取：
  `ANCHOR_NOT_FOUND` / `VALUE_NOT_IN_QUOTE` / `UNIT_INVALID` / `OUT_OF_RANGE`。
- 模型返回非法 JSON → 重试 1 次（temperature=0）；再失败命令非零退出，不产草稿。
- 与镜像 `basic_ref_parts.csv` 或报价冲突 → 标 `CONFLICT`，保留人工裁决，不静默覆盖。

## 4. 人签核

- `bomshift accept-part --draft <draft.json> --out <part.json> --yes`
  - 校验 draft sha 未变、schema / prompt_version、字段 `verified=true`；
  - 产出 CatalogPart JSON（`param_confidence` 用 `DATASHEET_AI_ACCEPTED`）；
  - 不自动合并进已有 catalog，不覆盖已有文件；未签核草稿不得被 `run` / `scan` / `import-catalog` 自动读取。

## 5. 评测（`evals/extract/`）

- 10 份手册：R / C / L / D / LED 各 2 份，优先镜像里带官方 Datasheet 链接的真实料号；
  PDF 放 `out/datasheets/`，不入仓，只留路径 + SHA-256。
- 真值表：每份手册、每个字段的人工核对值或 null（人工填，不许预填假数据）。
- 指标：anchor 通过率（必须 100%）、字段正确率、误填数（人工判定的错误非空值，目标 0）、
  召回（有值字段中被正确抽出的比例）。
- 输出：`evals/extract/results.json` + Markdown 表（`docs/datasheet_eval.md`）。

## 6. 验收

1. `python -m pytest -q` 全绿（566 + 新增），CI 不联网（mock / 录制响应）。
2. `extract-part` 对 1 份真实手册出 draft：verified 字段带 page + quote；把 quote 改成假字后校验必须置 null。
3. `accept-part` 产出的 CatalogPart 能被 `run` 当 catalog 使用（至少 1 个位号走到判定）。
4. 10 份评测表（真实手册下载后实跑）；未跑之前写“待实跑”，不得预填。

## 7. 不做

OCR 扫描版 PDF（本轮无文本层即 `NO_TEXT_LAYER`）、自动签核、自动写回、爬虫/实时价、
改 G01–G22 或 TCO、批量历史、exe/插件。
