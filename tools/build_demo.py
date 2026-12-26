"""把已通过验收的指定证据转成离线放映页，不读取私有工程、环境密钥或用户报告。"""

import argparse
import json
from decimal import Decimal, ROUND_CEILING, ROUND_HALF_UP
from pathlib import Path
from hashlib import sha256


def build(evidence: Path, target: Path):
    def read(name):
        return json.loads((evidence / name).read_bytes())

    for name, expected in read("SHA256.json").items():
        path = (evidence / name).resolve()
        if not path.is_relative_to(evidence.resolve()) or sha256(path.read_bytes()).hexdigest() != expected:
            raise ValueError(f"证据不匹配 {name}")
    first = read("case1_passives_reversal/report.json")
    second = read("case2_trap_rejection/report.json")
    third = read("case3_cross_pkg_writeback/report.json")
    field = read("field_board/report.json")
    meta = read("acceptance.json")
    check = read("self-check.json")
    if meta["status"] != "PASSED" or not check["ok"]:
        raise ValueError("不得将未通过的验收记录制成演示")
    batch = first["batches"][0]
    case2 = second["batches"][0]
    trap = {d["designator"]: d for d in case2["decisions"]["陷阱与对照"]}
    gates = [[r, trap[r]["verdict"], trap[r]["rejected_gates"] or trap[r]["insufficient_gates"]]
             for r in ("C1", "C2", "C3", "C4", "F1")]
    cases = [first, third]
    curves = []
    for doc, pair in zip(cases, [("原方案", "基础库"), ("同封装", "跨封装")], strict=True):
        data = doc["frontier"]["curves_cny"]
        # 用 Decimal 投影实际各批成本，浏览器只绘制已计算的像素坐标。
        top = max(Decimal(v) for name in pair for v in data[name])
        top = (top / 4).to_integral_value(rounding=ROUND_CEILING) * 4
        curves.append(dict(switch=doc["frontier"]["strict_switches"][0], names=pair,
                           ticks=[str(int(top * j / 4)) for j in range(5)],
                           values=[[str((Decimal(v) * 248 / top).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                                    for v in data[name]] for name in pair]))
    root = Path(__file__).resolve().parents[1]
    scores = []
    for key in ("smol", "qwen", "lfm"):
        record = json.loads((root / f"evals/llm_bench/records/{key}.json").read_bytes())
        scores.append([record["model"]["name"], *(record["scores"][m].split()[0]
                       for m in ("tool", "honesty", "question", "end_to_end"))])
    def amounts(doc, plans):
        return [[str(b["boards"]), *(b["totals"][k]["total_cny"] for k in plans), b["selected"]]
                for b in doc["batches"]]
    case1 = amounts(first, ["原方案", "基础库"])
    differences = [str(abs(Decimal(before) - Decimal(after)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                   for _, before, after, _ in case1]
    peak = max(Decimal(v["total_cny"]) for v in batch["totals"].values())
    materials = []
    for name in ("原方案", "基础库"):
        row = batch["totals"][name]
        components = [row["buy_cny"], row["setup_cny"]]
        if sum(map(Decimal, components)) != Decimal(row["total_cny"]) or peak <= 0:
            raise ValueError("首幕成本构成不符")
        widths = [str((Decimal(v) * 100 / peak).quantize(Decimal("0.001"), rounding=ROUND_HALF_UP))
                  for v in components]
        materials.append([name, *components, row["total_cny"], *widths])
    percent = Decimal(batch["savings_cny"]) * 100 / Decimal(batch["totals"]["原方案"]["total_cny"])
    data = dict(tests=check["passed"], traps=gates, scores=scores, case1=case1,
                percent=str(percent.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)),
                case3=amounts(third, ["同封装", "跨封装"]), curves=curves, save=batch["savings_cny"],
                materials=materials, differences=differences, workbench=(target.parent / "workbench.html").is_file(),
                revision=third["eco"][0]["revision_cny"], client=read("client-run.json"),
                field=field["batches"][0]["verdict_counts"]["INSUFFICIENT_EVIDENCE"],
                copy=read("copy-check/L2-50/verification.json"), fail=read("copy-check/M6-R99/verification.json"),
                patch=read("copy-check/L2-50/patch.json"), mutations=check["mutation_suite"]["mutations"])
    template = Path(__file__).with_name("screen.html").read_text("utf-8")
    if (target.parent.parent / "README.md").is_file() and target.parent.name == "demo":
        template = template.replace('href="bomshift/README.md"', 'href="../README.md"')
    payload = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("x", encoding="utf-8", newline="\n") as out:
        out.write(template.replace("/*BOMSHIFT_DATA*/null", payload))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--evidence", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    build(args.evidence, args.out)
