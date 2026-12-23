# 第 5 章成本验算

## 从用户授权的报价导出开始

1. 把立创商城价格导出保存在私有目录。价格表和带位号的工程 BOM 用途不同，不要把报价 CSV 直接传给 `--bom`。
2. 参照 [Case 1 快照](../examples/case1_passives_reversal/catalog_demo_v1.json)，按料号整理出一份独立 JSON。将导出中的立创编号映射到 lcsc，制造商型号映射到 mpn，库存映射到 stock，起购量和包装倍数映射到 moq 与 mpq。每档起始数量和含税人民币单价写入 price_tiers 的 min_qty 和 unit_price。单价用十进制字符串，数量用正整数。按起始量递增排序，同一料号不能拆成多条候选记录。
3. 保留有时区的实际采集时间 captured_at、唯一 snapshot_id、币种 CNY 和真实 source_type。来自用户 CSV 的快照可用 USER_EXPORT_CSV。必须同时覆盖在用物料和候选物料。采购数据无法证明引脚或电气兼容，另行核验数据手册、pin_map、封装及生命周期信息。缺项留空待核，不沿用案例默认数值。
4. 用自己评估时刻的 constraints.json 和授权费率文件复算。将以下路径换成整理好的私有数据路径。

```powershell
.\.venv\Scripts\bomshift.exe analyze --bom private/bom.csv --snapshot private/catalog.json --constraints private/constraints.json --spec private/analysis.json --rules private/rules --out out/private-review
```

该流程需要人工整理报价列并核验，不提供自动登录、爬取和任意表格智能映射。严禁提交私有文件和报告。

**DEMO_SYNTHETIC**。golden_abc.json 中的价格、料号与改版预算只用于例题，不能当作实时报价、电气证据或换料许可。制造费率和损耗表读取 rules/jlc_smt_rules_2026_12.yaml。

## 在项目根目录复算

已有虚拟环境时直接运行测试。新环境可先运行 `uv venv --python 3.11` 和 `uv pip install -e ".[test]"`。

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_golden_tco.py tests/test_pricing.py
.\.venv\Scripts\python.exe -m pytest -q
```

以下 PowerShell 代码打印逐批总额和 1 至 5000 片的完整切换点。

```powershell
@'
import json
from pathlib import Path
import yaml
from bomshift.pricing.tco import CostPlan, TCOEngine
from bomshift.pricing.optimizer import scan_frontier
from bomshift.schemas import CatalogSnapshot, PricingRuleSnapshot

data = json.loads(Path("snapshots/golden_abc.json").read_bytes())
catalog = CatalogSnapshot.model_validate(data["catalog"])
rules = PricingRuleSnapshot.model_validate(yaml.safe_load(Path("rules/jlc_smt_rules_2026_12.yaml").read_bytes()))
engine = TCOEngine(catalog, rules)
print(catalog.source_type, catalog.snapshot_id, rules.snapshot_id)
batches = {"A": [5, 50, 500, 580, 581, 1000], "B": [5, 50, 500, 807, 808],
           "C": [20, 264, 265, 495, 496, 4455, 4496, 4788, 4996]}
for key, sizes in batches.items():
    plans = tuple(CostPlan.model_validate(p) for p in data["examples"][key])
    for n in sizes:
        print(key, n, {p.name: str(engine.quote(p, n).total_cny) for p in plans})
    curve = scan_frontier(engine, plans, 1, 5000)
    print(key, "switches", curve.switches, "strict", curve.strict_switches)
    if key == "C":
        print([e for e in curve.events if e.plan == "cross" and e.boards == 496])
'@ | .\.venv\Scripts\python.exe -X utf8 -
```

## 计费与准入边界

- `TCOEngine.quote` 按立创料号汇总同单用量，排除 DNP。按净需求所在价档开始，最多五轮重算损耗、采购数量和价档。遇多解时按手册配套验算器的起点估算，标记 MULTIPLE_LOSS_FIXED_POINTS。无收敛或缺报价时抛出 PricingError。门禁不允许多解自动通过。
- 单价保留快照精度。每个唯一料号的采购额、残值分别按 ROUND_HALF_UP 结算到分。cash_cny 是本单实际支出，total_cny 再扣显式声明的余料残值，默认折价率 alpha 为零。excess_cny 是沉淀金额。整盘模式要求显式启用、提供 reel_qty 和 loss_tier，分摊单价按用完整盘并分摊本次换料费计算。
- subset 对应例题的局部口径，排除共同工程费、钢网费与焊点费。board 要求每板焊点数，按订单总焊点阶梯计费。改版费用可提交已确认的总预算或完整五项分解，跨封装漏填时阻断。extra_fixed_cny 和 extra_per_board_cny 分别表示整单与每板附加工艺费。
- `scan_frontier` 比较传入的完整方案，逐片记录价格、损耗与整包跳变。switches 按平局保留原方案，strict_switches 记录严格胜者改变的首片。A 比较三组全部保留与三组全部切换。B、C 的跨封装方案只作 L3 ECO 成本参考。例题不提供引脚或库存证据，成本排序不构成推荐。
- `optimize(gates, bom, candidates, constraints, *, alpha, joints_per_board)` 接收阶段二的 GateEngine、ParsedBom、位号到候选料号序列的映射及 Constraints。alpha 和 joints_per_board 可省略。自动推荐仅限通过全部门禁并节省成本的同封装组合。按共享料号和配对组划分独立簇，锁定件、缺证、过期或人工复核项不得进入推荐。等价位号只枚举分配数量。每个独立簇精确枚举，非等价位号密集共享候选时，最坏计算量随簇大小指数增长。
