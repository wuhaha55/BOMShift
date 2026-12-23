"""§8.5 只读 Agent 工具耗时。DEMO_SYNTHETIC，单一配对组、100 个候选位号。"""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter_ns

from bomshift.agent.tools import Query, invoke, render
from bomshift.pricing.optimizer import optimize
from bomshift.report.analysis import Project


def measure():
    source = Path(__file__).resolve().parents[2] / "examples/case1_passives_reversal"
    header, row, *_ = (source / "bom.csv").read_text("utf-8").splitlines()
    config = json.loads((source / "constraints.json").read_bytes())
    analysis = json.loads((source / "analysis.json").read_bytes())
    refs = [f"R{n}" for n in range(1, 101)]
    config["sites"] = {ref: config["sites"]["R1"] for ref in refs}
    target = analysis["plans"]["基础库"]["R1"]
    analysis.update(plans={"基础库": dict.fromkeys(refs, target)}, quantities=[5], scan_end=5)
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        rows = [header] + [row.replace("R1,", ref + ",", 1) for ref in refs]
        (root / "bom.csv").write_text("\n".join(rows) + "\n", encoding="utf-8")
        for name, data in (("constraints", config), ("analysis", analysis)):
            (root / f"{name}.json").write_text(json.dumps(data), encoding="utf-8")
        start = perf_counter_ns()
        project = Project(root / "bom.csv", snapshot=source / "catalog_demo_v1.json")
        result = invoke(project, Query(tool="quote", boards=(5,), refs=()))
        report = render(result)
        elapsed = perf_counter_ns() - start
        if not report or len(result["evidence"][0]["decisions"]) != 100:
            raise ValueError("未覆盖全部位号")
        check = optimize(project.gates, project.bom, {ref: (target,) for ref in refs}, project.cfg)
        if check.replacements != result["recommended_plan"]["B5"]:
            raise ValueError("完整优化与 Agent 工具结果不一致")
        return dict(source_type="DEMO_SYNTHETIC", refs=100, group_count=1, boards=5, evaluated=check.evaluated,
                    elapsed_ns=elapsed, under_2s=elapsed < 2_000_000_000)


if __name__ == "__main__":
    record = measure()
    print(json.dumps(record))
    raise SystemExit(0 if record["under_2s"] else 1)
