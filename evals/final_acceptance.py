"""从源码根目录运行。验收封版输入，输出可公开的离线报告与复核记录。"""

import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bomshift.report.analysis import Project, digest
from bomshift.report.renderer import export
from bomshift.schemas import DecisionEnvelope
from bomshift.writeback import offline
from llm_bench.benchmark import measure, measure_search
from llm_bench.run import controls, replay_all, table


ROOT = Path(__file__).resolve().parents[1]
CASES = ("case1_passives_reversal", "case2_trap_rejection", "case3_cross_pkg_writeback", "field_board")


def save(path, data):
    with path.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(data, stream, indent=2, ensure_ascii=False, allow_nan=False)
        stream.write("\n")


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def writeback(project, folder):
    folder.mkdir()
    write = offline._write_copy

    def tamper(path, columns, rows):
        target = next(r for r in rows if r["Designator"] == "R99")
        target["Value"] = "1K"
        write(path, columns, rows)

    for n, inject in ((50, False), (500, False), (500, True)):
        with TemporaryDirectory() as temp, patch.object(offline, "_write_copy", tamper if inject else write):
            record = offline.verify_copy(project, n, Path(temp), apply=True)
            expected = "ROLLED_BACK" if inject else "VERIFIED"
            require(record["status"] == expected, f"副本状态不符 {n} {expected}")
            run = Path(record.pop("directory"))
            dest = folder / ("M6-R99" if inject else f"L2-{n}")
            dest.mkdir()
            for name in ("patch.json", "copy", "failed_bom.csv", "failed_netlist.json"):
                src = run / name
                if src.is_dir():
                    shutil.copytree(src, dest / name)
                elif src.is_file():
                    shutil.copyfile(src, dest / name)
            if inject:
                require((dest / "failed_bom.csv").is_file(), "缺少失败现场")
                for key in ("bom", "netlist"):
                    require(record["copy_sha256"][key] == record["source_sha256"][key], "回滚哈希不一致")
            save(dest / "verification.json", record)
    project.check_inputs()


def build(out):
    out.mkdir(parents=True, exist_ok=False)
    proc = subprocess.run([sys.executable, "-X", "utf8", "-m", "bomshift.cli", "self-check"],
                          cwd=ROOT, stdout=subprocess.PIPE, check=True)
    check = json.loads(proc.stdout)
    require(check["ok"] and check["mutation_suite"]["killed"] == 6, "测试或变异验收失败")
    save(out / "self-check.json", check)
    perf = measure()
    save(out / "benchmark.json", perf)
    save(out / "search-benchmark.json", measure_search())
    require(perf["under_2s"], "百位号基准超过 2 秒")
    save(out / "DecisionEnvelope.schema.json", DecisionEnvelope.model_json_schema())
    reports = {}
    for case in CASES:
        project = Project(ROOT / "examples" / case / "bom.csv")
        data = project.analyze()
        require(data == project.analyze(), "相同输入复算不一致")
        export(data, out / case)
        decisions = [DecisionEnvelope.model_validate(d)
                     for batch in data["batches"] for ds in batch["decisions"].values() for d in ds]
        require(decisions and all(d.snapshot_ids and d.checked_gates and d.policy_id for d in decisions),
                "结论缺失快照或规则来源")
        for batch in data["batches"]:
            denied = {(d["designator"], d["candidate_lcsc"]) for ds in batch["decisions"].values()
                      for d in ds if d["verdict"] == "REJECTED"}
            require(denied.isdisjoint(batch["recommended_plan"].items()), "硬拒绝候选混入推荐")
        reports[case] = dict(decisions=len(decisions), switches=(data["frontier"] or {}).get("strict_switches", []),
                             batches=[dict(boards=b["boards"], selected=b["selected"],
                                           verdicts=b["verdict_counts"]) for b in data["batches"]])
        if case == CASES[2]:
            writeback(project, out / "copy-check")
    control = controls()
    save(out / "tool-results.json", control)
    results = replay_all(ROOT / "evals/llm_bench/records", control)
    (out / "model-scores.md").write_text(table(results) + "\n", encoding="utf-8", newline="\n")
    shutil.copyfile(ROOT / "docs/client-run.json", out / "client-run.json")
    save(out / "acceptance.json", dict(status="PASSED", scope="W7_OFFLINE", tests=check["passed"],
                                      mutations=check["mutation_suite"]["score"], reports=reports,
                                      model_replay=len(results), live_client="ARCHIVED_W7_RUN"))
    hashes = {p.relative_to(out).as_posix(): digest(p) for p in sorted(out.rglob("*")) if p.is_file()}
    save(out / "SHA256.json", hashes)
    print(f"PASSED — {check['passed']} tests, 6/6 mutations, {len(results)} model replays, {len(hashes)} files")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    build(parser.parse_args().out.resolve())
