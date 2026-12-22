# Case 2 陷阱换料拦截

**DEMO_SYNTHETIC**。所有元件、引脚、价格、库存、工作条件与时间均为合成测试数据。禁止用于实际采购或装配。

在仓库根目录运行以下 PowerShell 命令。已有项目虚拟环境时可直接运行最后两行。

```powershell
uv venv --python 3.11
uv pip install -e ".[test]"
.\.venv\Scripts\python.exe -m pytest -v tests/test_case2.py
.\.venv\Scripts\python.exe -m pytest -q
```

## 读取本例并打印逐位号判定

在仓库根目录的 PowerShell 中运行。

```powershell
@'
import json
from pathlib import Path
from bomshift.ingest.csv_parser import parse_csv
from bomshift.gates.engine import GateEngine, Constraints
from bomshift.schemas import CatalogSnapshot

case = Path("examples/case2_trap_rejection")
bom = parse_csv(case / "bom.csv")
catalog = CatalogSnapshot.model_validate_json((case / "catalog_demo_v1.json").read_bytes())
config = Constraints.model_validate_json((case / "constraints.json").read_bytes())
plan = json.loads((case / "replacements.json").read_bytes())
print(catalog.source_type, catalog.snapshot_id, config.eval_clock)
for decision in GateEngine(catalog).evaluate(bom, plan, config):
    print(decision.designator, decision.verdict, decision.rejected_gates,
          decision.insufficient_gates, decision.review_gates, decision.missing_fields)
'@ | .\.venv\Scripts\python.exe -X utf8 -
```

| 位号 | 注入条件 | 必须得到的结果 |
|---|---|---|
| C1 | 10 V 替 25 V | REJECTED，G01 |
| C2 | Y5V 替 X7R | REJECTED，G04 |
| C3 | BOM 仅有 10uF，原件快照也缺耐压 | INSUFFICIENT_EVIDENCE，G01/G21，缺 voltage_rating_v |
| C4 | 低价 EOL | REJECTED，G15 |
| F1 | 受保护的保险丝 | REJECTED，G18 |
| C5–C12 | 原件 NRND，候选 ACTIVE，其他证据齐全 | APPROVED_CANDIDATE，仅证明生命周期风险降低 |

手册 §8.2 列出四个独立的硬冲突，但汇总写作三个。本例按 §3.5 与 §4.1 对四项分别断言，另有一项缺证。正对照可以识别全拒绝的错误实现。

## 输入约定

- CSV 默认读 UTF-8，允许 BOM。旧版中文文件可用 `parse_csv(path, encoding="gb18030")`。位号转大写。合并位号可用逗号、分号或空白分隔。含英文逗号的单元格要用双引号。合并行数量须与位号数一致，单个位号的数量按单板用量计。
- 必须明确 DNP 或 Populate。可用 1/0、Yes/No、是/否。可选字段有 Category、Ref_Group、Protected_Lock、Lock_Reason、Variant_ID。每次按 constraints.json 的 variant_id 单独运行，无变体列时省略该项。
- replacements.json 给出本批拟更换的位号和候选料号。未委托的装配位保留原料。声明的配对组在 CSV 或 constraints.json 的 groups 中设置，启发式配对仅提示。所有组成员必须同时可换。
- constraints.json 的 boards 和含时区的 eval_clock 必填。sites 按位号提供降额、净空、几何公差、底层铜与方向核验等条件。示例仅模拟核验已完成。未提供 pin_map 时不放行。无散热焊盘、无内部短接分别显式填写 exposed_pad 为 NONE、internal_shorts 为空数组。
- 硬拒绝优先于缺证和待核。跨封装默认拒绝，明确开启后仅出 L3 ECO，附改版费用字段。G14/G16 核对本批数量、损耗、MOQ/MPQ 和库存，不输出 TCO。若价格与损耗没有唯一自洽档位，或缺私有库损耗规则，则保留待补证。
- 本阶段仅通过快照中明确的生命周期改善证明风险收益。全部硬约束满足但尚无成本或风险收益证据时，保留 cost_or_risk_benefit 缺口。没有接入实时报价、工程写回或大模型。
