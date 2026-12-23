"""在独立临时工作树执行基线和六个真实源码变异。只计预定断言失败。"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[1]
MATRIX = json.loads((ROOT / "evals/mutations/matrix.json").read_bytes())


def run_suite(work, targets, key):
    xml = work / f"{key}.xml"
    tests = sorted({f"tests/{file}.py::{name}" for name in targets for file in [
        "test_golden_tco" if name in ("test_a", "test_b", "test_c") else
        "test_pricing" if "conservation" in name else "test_mvp"]})
    env = dict(os.environ, PYTEST_DISABLE_PLUGIN_AUTOLOAD="1", PYTEST_ADDOPTS="")
    result = subprocess.run(
        [sys.executable, "-I", "-B", "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "--tb=short", f"--junitxml={xml}", f"--basetemp={work / (key + '-tmp')}", *tests],
        cwd=work, env=env, capture_output=True, timeout=180)
    if result.returncode not in (0, 1) or not xml.exists():
        raise RuntimeError(f"{key} 测试进程异常 " + result.stdout.decode("utf-8", "replace")[-1000:])
    cases = ElementTree.parse(xml).findall(".//testcase")
    failed, seen = [], set()
    for case in cases:
        test = case.get("name")
        seen.add(test.split("[")[0])
        if case.find("error") is not None or case.find("skipped") is not None:
            raise RuntimeError(f"{key} 初始化异常或跳过 {test}")
        failure = case.find("failure")
        if failure is not None:
            message = failure.get("message", "")
            if not message.startswith(("assert ", "AssertionError", "Failed: DID NOT RAISE")):
                raise RuntimeError(f"{key} 非预期错误 {test}: {message[:200]}")
            failed.append(test)
    if seen != set(targets):
        raise RuntimeError(f"{key} 未完整收集目标断言")
    return result.returncode, failed, len(cases)


def measure():
    if [m["id"] for m in MATRIX] != [f"M{i}" for i in range(1, 7)]:
        raise ValueError("变异矩阵不完整")
    with tempfile.TemporaryDirectory(prefix="bomshift-mutations-") as tmp:
        work = Path(tmp).resolve()
        for name in ("src", "tests", "examples", "rules", "snapshots"):
            shutil.copytree(ROOT / name, work / name,
                            ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "*.egg-info"))
        shutil.copyfile(ROOT / "pyproject.toml", work / "pyproject.toml")
        targets = sorted({t for m in MATRIX for t in m["tests"]})
        code, failures, count = run_suite(work, targets, "baseline")
        if code or failures:
            raise RuntimeError(f"原始测试未通过，不能计算变异分数 {failures}")
        results = []
        for mutation in MATRIX:
            key = mutation["id"]
            path = (work / "src/bomshift" / mutation["file"]).resolve()
            if not path.is_relative_to(work / "src/bomshift"):
                raise ValueError("非法变异路径")
            original = path.read_bytes()
            src = original.decode("utf-8").replace("\r\n", "\n")
            if src.count(mutation["find"]) != 1:
                raise ValueError(f"{key} 无法唯一定位故障注入点")
            mutated = src.replace(mutation["find"], mutation["replace"])
            compile(mutated, str(path), "exec")
            try:
                path.write_text(mutated, encoding="utf-8", newline="\n")
                code, failed, ran = run_suite(work, mutation["tests"], key)
            finally:
                path.write_bytes(original)
            killed = code == 1 and set(mutation["tests"]) == {t.split("[")[0] for t in failed}
            evidence = {}
            if key == "M6":
                records = [json.loads(p.read_bytes()) for p in (work / "M6-tmp").rglob("verification.json")]
                for r in records:
                    ok = r["status"] == "ROLLED_BACK" and all(
                        r["source_sha256"][f] == r["copy_sha256"][f] for f in ("bom", "netlist"))
                    evidence[str(r["boards"])] = "ROLLED_BACK" if ok else "UNVERIFIED"
                killed &= evidence == {"50": "ROLLED_BACK", "500": "ROLLED_BACK"}
            results.append(dict(id=key, killed=killed, executed=ran, failed=failed,
                                mutation_sha256=hashlib.sha256(mutated.encode()).hexdigest(),
                                rollback=evidence))
            print(key, "KILLED" if killed else "SURVIVED", file=sys.stderr, flush=True)
        killed = sum(item["killed"] for item in results)
        return dict(baseline_passed=count, killed=killed, total=len(results),
                    score=f"{killed * 100 // len(results)}%", mutations=results)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    summary = measure()
    payload = json.dumps(summary, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(exist_ok=True, parents=True)
        with args.out.open("x", encoding="utf-8") as f:
            f.write(payload + "\n")
    print(payload)
    sys.exit(0 if summary["killed"] == 6 else 1)
