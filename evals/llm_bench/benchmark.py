"""DEMO_SYNTHETIC：分开计时固定工具路径和真实组合搜索。"""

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
        return dict(name="固定 2 组合解析与渲染开销", combinations_evaluated=check.evaluated,
                    elapsed_s=elapsed / 1e9, source_type="DEMO_SYNTHETIC", refs=100, group_count=1, boards=5, evaluated=check.evaluated,
                    elapsed_ns=elapsed, under_2s=elapsed < 2_000_000_000)


def measure_search():
    """七个非配对位号共享采购料号，净空不同，不能按可互换位号合并。"""
    project = Project(Path(__file__).resolve().parents[2] / "examples/case1_passives_reversal/bom.csv")
    seed = project.bom.parts[0]
    refs = [f"R{i}" for i in range(1, 8)]
    parts = tuple(seed.model_copy(update={"designator": ref, "ref_group": None}) for ref in refs)
    bom = project.bom.model_copy(update={"parts": parts, "group_members": ()})
    sites = {ref: dict(bottom_copper_verified=True, orientation_verified=True, max_height_mm=f"1.{i}")
             for i, ref in enumerate(refs)}
    cfg = type(project.cfg).model_validate({**project.cfg.model_dump(), "sites": sites, "groups": {}, "boards": 10})
    choices = {ref: ("C95004",) for ref in refs}
    start = perf_counter_ns()
    result = optimize(project.gates, bom, choices, cfg)
    elapsed = perf_counter_ns() - start
    if result.evaluated != 2 ** len(refs) or not result.replacements:
        raise ValueError("未完整搜索原件与候选的组合或没有通过门禁的替换")
    return dict(name="非配对组合搜索", source_type="DEMO_SYNTHETIC", refs=len(refs), boards=cfg.boards,
                options_per_ref=2, combinations_evaluated=result.evaluated, elapsed_s=elapsed / 1e9)


if __name__ == "__main__":
    record = measure()
    print(json.dumps(record, ensure_ascii=False))
    print(json.dumps(measure_search(), ensure_ascii=False))
    raise SystemExit(0 if record["under_2s"] else 1)
