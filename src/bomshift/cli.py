"""BOMShift W4 离线命令。"""
import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from xml.etree import ElementTree

from bomshift.report.analysis import Project
from bomshift.report.renderer import export
from bomshift.writeback.offline import verify_copy


def _quantities(text):
    try:
        sizes = [int(n) for n in text.split(",")]
        if min(sizes) > 0:
            return sizes
    except ValueError:
        pass
    raise argparse.ArgumentTypeError("批量应为逗号分隔的正整数")


def self_check():
    root = Path.cwd()
    if not (root / "tests/test_mvp.py").is_file():
        raise ValueError("请在包含 tests/test_mvp.py 的 BOMShift 源码根目录验收")
    with tempfile.TemporaryDirectory() as directory:
        report = Path(directory) / "summary.xml"
        run = subprocess.run(
            [sys.executable, "-m", "pytest", "-q", "tests", "--tb=short", f"--junitxml={report}"],
            stdout=sys.stderr, check=False)
        if not report.is_file():
            return 1
        suite = ElementTree.parse(report)
        cases = suite.findall(".//testcase")
        passed = [t.attrib["name"] for t in cases if all(t.find(k) is None for k in ("error", "failure", "skipped"))]
        checks = [f"tc{i:02d}" for i in range(1, 13)] + ["case1", "case2", "case3"]
        coverage = {k: any(s.startswith("test_" + k + "_") for s in passed) for k in checks}
        ok = run.returncode == 0 and len(passed) == len(cases) and all(coverage.values())
        print(json.dumps({"scope": "W4_MODE_B", "ok": ok, "tests": len(cases),
                          "passed": len(passed), "coverage": coverage}, indent=2))
        return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(prog="bomshift")
    sub = parser.add_subparsers(dest="command", required=True)
    analyze = sub.add_parser("analyze", help="生成离线报告")
    analyze.add_argument("--bom", type=Path, required=True)
    analyze.add_argument("--snapshot", type=Path)
    analyze.add_argument("--constraints", type=Path)
    analyze.add_argument("--spec", type=Path)
    analyze.add_argument("--rules", type=Path)
    analyze.add_argument("--qty", type=_quantities)
    analyze.add_argument("--out", type=Path, required=True)
    verify = sub.add_parser("verify-writeback", help="只复验离线 BOM 与网表副本")
    verify.add_argument("--project", type=Path, required=True)
    verify.add_argument("--qty", type=int, required=True)
    verify.add_argument("--apply", action="store_true", required=True)
    verify.add_argument("--copy-dir", type=Path, required=True)
    sub.add_parser("self-check", help="运行 W4 离线 MVP 验收")
    args = parser.parse_args(argv)
    try:
        if args.command == "self-check":
            return self_check()
        if args.command == "verify-writeback":
            if not args.project.is_dir():
                raise ValueError("仅接受离线工程目录，禁止修改原工程")
            record = verify_copy(Project(args.project / "bom.csv"), args.qty, args.copy_dir, apply=args.apply)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0 if record["status"] == "VERIFIED" else 1
        project = Project(args.bom, snapshot=args.snapshot, rules=args.rules,
                          constraints=args.constraints, spec=args.spec)
        data = project.analyze(args.qty)
        export(data, args.out)
        print(json.dumps({"report": str(args.out / "report.html"), "mode": "B",
                          "status": data["status"]}, ensure_ascii=False))
        return 0
    except (ValueError, OSError, ArithmeticError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    sys.exit(main())
