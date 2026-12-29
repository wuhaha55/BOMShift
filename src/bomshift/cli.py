"""BOMShift 工程、离线与只读 Agent 命令。"""
import argparse
import csv
from datetime import date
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
        mutations = None
        if ok:
            result = subprocess.run([sys.executable, "-X", "utf8", "evals/run_mutations.py"],
                                    stdout=subprocess.PIPE, check=False)
            mutations = json.loads(result.stdout) if result.stdout else None
            ok = bool(result.returncode == 0 and mutations and mutations["killed"] == mutations["total"] == 6)
        print(json.dumps({"scope": "W6_OFFLINE", "ok": ok, "tests": len(cases),
                          "passed": len(passed), "coverage": coverage, "mutation_suite": mutations}, indent=2))
        return 0 if ok else 1


def _approve(query, token):
    operation = {"quote": "BOM 分析", "compare": "批量对比", "inspect": "位号核查"}[query.tool]
    print(f"只读模式 B · {operation} · 不写回工程", file=sys.stderr)
    print("批量（片） " + "、".join(map(str, query.boards)), file=sys.stderr)
    print("位号 " + ("、".join(query.refs) or "全部"), file=sys.stderr)
    print("输入与查询 SHA-256 " + token, file=sys.stderr)
    print("确认执行以上查询？[y/n] ", end="", file=sys.stderr, flush=True)
    try:
        return input().strip().lower() == "y"
    except (EOFError, KeyboardInterrupt):
        return False


class CLIParser(argparse.ArgumentParser):
    def error(self, message):
        from bomshift.ingest.errors import diagnostic
        self.exit(2, json.dumps(diagnostic(ValueError(message)), ensure_ascii=False) + "\n")


def load_quote(path, captured_at):
    from bomshift.ingest.price_provider import FileSnapshotProvider
    from bomshift.schemas import CatalogSnapshot

    if path.suffix.lower() == ".json":
        if captured_at is not None:
            raise ValueError("--captured-at 仅用于 CSV/XLSX 报价")
        data = json.loads(path.read_bytes())
        if isinstance(data, dict) and (data.get("schema") == "bomshift.datasheet_draft.v1"
                                      or data.get("param_confidence") == "DATASHEET_AI_DRAFT"):
            raise ValueError("未签核草稿不能用作报价")
        snapshot = CatalogSnapshot.model_validate(data)
        if any(p.param_confidence == "DATASHEET_AI_DRAFT" for p in snapshot.parts):
            raise ValueError("报价中包含未签核草稿")
        return snapshot
    if path.suffix.lower() not in (".csv", ".xlsx"):
        raise ValueError("报价应为 CSV、XLSX 或 catalog.json")
    return FileSnapshotProvider(path, captured_at).snapshot()


def _merge_specs(catalog, path):
    from bomshift.ingest.datasheet_extract import SCHEMA, _json
    from bomshift.ingest.passive_defaults import confidence, default_fields
    from bomshift.ingest.price_provider import overlay_prices
    from bomshift.schemas import CatalogPart, CatalogSnapshot

    files = sorted(path.glob("*.json")) if path.is_dir() else [path]
    if not files:
        raise ValueError("--specs 目录中没有签核 JSON")
    parts = {}
    for file in files:
        data = _json(file.read_bytes())
        if (not isinstance(data, dict) or data.get("schema") == SCHEMA
                or data.get("param_confidence") != "DATASHEET_AI_ACCEPTED"):
            raise ValueError(f"--specs 仅接受已签核的 CatalogPart JSON：{file}")
        part = CatalogPart.model_validate(data)
        if part.lcsc in parts:
            raise ValueError(f"--specs 料号重复：{part.lcsc}")
        # 保留签核的工程证据和生命周期，价格、库存和采购量仍由独立报价提供。
        parts[part.lcsc] = CatalogPart.model_validate(part.model_dump(include={
            "lcsc", "mpn", "manufacturer", "category", "footprint", "specs", "param_confidence",
            "datasheet_ref", "eol_status", "eol_source", "pin_count", "pin_map", "pin1_mark",
            "exposed_pad", "internal_shorts", "default_mux", "pads", "tape_rotation_deg", "tape_length_mm"}))
    signed = CatalogSnapshot(snapshot_id="SIGNED_SPECS", captured_at=catalog.captured_at,
                             source_type=catalog.source_type, currency="CNY", parts=tuple(parts.values()))
    merged = overlay_prices(catalog, signed, allow_unpriced=parts)
    rows = []
    for row in merged.parts:
        if row.lcsc in parts:
            signed_part = parts[row.lcsc]
            mark = confidence(signed_part, default_fields(row))
            row = row.model_copy(update={"param_confidence": mark, "manufacturer": signed_part.manufacturer,
                                         "datasheet_ref": signed_part.datasheet_ref or row.datasheet_ref})
        rows.append(row)
    return merged.model_copy(update={"parts": tuple(rows)})


def _price_book_parser(sub):
    book = sub.add_parser("price-book", help="本地行情库与限速补库")
    commands = book.add_subparsers(dest="action", required=True)
    commands.add_parser("show").add_argument("lcsc")
    commands.add_parser("import").add_argument("csv", type=Path)
    export = commands.add_parser("export")
    export.add_argument("--out", type=Path, required=True)
    export.add_argument("--max-age-hours", type=float)
    refresh = commands.add_parser("refresh")
    refresh.add_argument("--limit", type=int, default=10)
    refresh.add_argument("--delay", type=float, default=3.)
    refresh.add_argument("--jitter", type=float, default=2.)
    refresh.add_argument("--timeout", type=float, default=30.)
    refresh.add_argument("--no-ladder", dest="ladder", action="store_const", const=False, default="auto")
    for cmd in (commands.add_parser("stats"), refresh):
        cmd.add_argument("--seed", choices=["common"], default="common")
        cmd.add_argument("--max-age-hours", type=float, default=72)
        cmd.add_argument("--json", action="store_true")


def _price_book(args):
    from bomshift.ingest import price_book as book

    status = 0
    if args.action == "show":
        result = book.get_part(args.lcsc)
        if not result:
            result = dict(error="BOOK_MISS", lcsc=args.lcsc.upper(), message="本地无记录，请导入 CSV 或补库")
            status = 2
    elif args.action == "import":
        count = book.import_csv(args.csv)
        result = dict(imported=count, **book.stats())
    elif args.action == "export":
        count = book.export_csv(args.out, max_age_hours=args.max_age_hours)
        result = dict(exported=count, out=str(args.out))
    elif args.action == "stats":
        result = book.stats(args.max_age_hours, args.seed)
        if not args.json:
            print("总数 {total} · 有价 {priced} · 静态回退 {static_fallback} · 新鲜 {fresh} · "
                  "过期 {stale} · 失败 {failed} · 种子覆盖 {seed_covered}/{seed_total} ({coverage_pct}%)".format(**result))
            return 0
    else:
        result = book.refresh(limit=args.limit, delay=args.delay, jitter=args.jitter,
                              max_age_hours=args.max_age_hours, seed=args.seed,
                              ladder=args.ladder, timeout=args.timeout)
        if result["stopped_reason"] or (result["failed"] and not result["ok"]):
            status = 2
    print(json.dumps(result, ensure_ascii=False))
    return status


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    parser = CLIParser(prog="bomshift")
    sub = parser.add_subparsers(dest="command", required=True)
    _price_book_parser(sub)
    ui = sub.add_parser("ui", help="启动仅监听 127.0.0.1 的本地工作台")
    ui.add_argument("--port", type=int, default=8765)
    ui.add_argument("--no-browser", action="store_true", help="仅显示本地地址")
    analyze = sub.add_parser("analyze", help="生成离线报告")
    analyze.add_argument("--bom", type=Path, required=True)
    analyze.add_argument("--quote", type=Path, help="叠加人民币报价 CSV/XLSX")
    analyze.add_argument("--captured-at", help="报价采集时间，表中已提供时可省略")
    analyze.add_argument("--snapshot", type=Path)
    analyze.add_argument("--constraints", type=Path)
    analyze.add_argument("--spec", type=Path)
    analyze.add_argument("--rules", type=Path)
    analyze.add_argument("--qty", type=_quantities)
    analyze.add_argument("--out", type=Path, required=True)
    analyze.add_argument("--split-curves", action="store_true", help="逐片成本曲线和事件单独保存到 curves.json")
    verify = sub.add_parser("verify-writeback", help="写回并独立复验工程副本")
    read = sub.add_parser("export-project", help="从工程副本导出 BOM、网表和坐标")
    for command in (verify, read):
        command.add_argument("--project", type=Path, required=True)
        command.add_argument("--copy-dir", type=Path, required=True)
        command.add_argument("--desktop-pipe", action="store_true", help=argparse.SUPPRESS)
    selection = verify.add_mutually_exclusive_group(required=True)
    selection.add_argument("--qty", type=int)
    selection.add_argument("--plan", type=Path)
    verify.add_argument("--apply", action="store_true", required=True)
    catalog = sub.add_parser("import-catalog", help="转换人民币 CSV/XLSX 报价并生成补证清单")
    catalog.add_argument("--input", type=Path, required=True)
    catalog.add_argument("--out", type=Path, required=True, help="空目录，写入 catalog.json 和补证清单")
    catalog.add_argument("--captured-at", help="实际报价采集时间，须含时区。表中已提供时可省略")
    mcp = sub.add_parser("mcp", help="启动只读 stdio MCP，源码目录下默认绑定演示 Case 1")
    mcp.add_argument("--catalog", type=Path, help="预绑定可转换报价文件，不替换分析快照")
    mcp.add_argument("--captured-at", help="预绑定报价采集时间，须含时区")
    ask = sub.add_parser("agent", help="模型只读查询，首次只回显参数")
    for command in (ask, mcp):
        command.add_argument("--bom", type=Path, required=command is ask)
        for key in ("snapshot", "constraints", "spec", "rules"):
            command.add_argument("--" + key, type=Path)
    ask.add_argument("--model", required=True)
    ask.add_argument("--provider", choices=("local", "openai"), default="local")
    ask.add_argument("--port", type=int, help="仅 local 使用的回环端口")
    ask.add_argument("--base-url", help="兼容服务 API 根地址，含版本前缀。提示词在确认前即发送")
    ask.add_argument("--api-key-env", help="API 密钥环境变量名，默认 OPENAI_API_KEY")
    ask.add_argument("--allow-lan-http", action="store_true", help="允许向指定的局域网兼容服务明文发送请求及密钥")
    ask.add_argument("--prompt", required=True)
    consent = ask.add_mutually_exclusive_group()
    consent.add_argument("--confirm")
    consent.add_argument("--interactive", action="store_true", help="核对批量和位号，再用 y/n 确认")
    sub.add_parser("self-check", help="运行 W6 离线测试、评测记录复核和变异验收")
    scan = sub.add_parser("scan", help="离线查基础库，导出待核验候选")
    run = sub.add_parser("run", help="扫雷、复核候选并生成离线报告")
    for command in (scan, run):
        command.add_argument("--bom", type=Path, required=True)
        command.add_argument("--boards", type=int, default=5)
        command.add_argument("--market", choices=["normal", "peak", "shortage"], default="normal")
        command.add_argument("--json", action="store_true", help="仅输出 UTF-8 JSON")
        command.add_argument("--eval-date", help="评估日期 YYYY-MM-DD，默认镜像日期")
        command.add_argument("--notices", type=Path, help="外部公告 JSON 数组")
    for command in (scan, run):
        command.add_argument("--quote", type=Path, help="人民币报价 CSV/XLSX 或 catalog.json")
        command.add_argument("--captured-at", help="CSV/XLSX 报价采集时间，须含时区")
    run.add_argument("--rules", type=Path)
    run.add_argument("--out", type=Path, default=Path("out/run"))
    run.set_defaults(apply_suggested=False, split_curves=False)
    scan.add_argument("--out", type=Path, default=Path("out/scan"))
    scan.add_argument("--apply-suggested", action="store_true", help="确认已核对候选，另加 Applied_LCSC 列")
    status = sub.add_parser("data-status", help="离线核对随包镜像日期和 SHA-256")
    status.add_argument("--json", action="store_true")
    status.add_argument("--max-age-days", type=int, default=7)
    fetch = sub.add_parser("fetch-quotes", help="可选：抓取立创商城公开商品页展示价，生成报价 CSV（联网）")
    fetch.add_argument("--bom", type=Path, help="BOM CSV/XLSX；与 --codes / --search 可任选其一")
    fetch.add_argument("--codes", help="直接按立创料号抓取，逗号分隔，如 C25804,C14663")
    fetch.add_argument("--search", help="按关键词/型号检索后再抓取（取前 --limit 个）")
    fetch.add_argument("--limit", type=int, default=10, help="--search 取前 N 个料号（1..50）")
    fetch.add_argument("--out", type=Path, required=True)
    fetch.add_argument("--include-candidates", action="store_true", help="把扫雷候选料号也抓取")
    fetch.add_argument("--boards", type=int, default=5)
    run.add_argument("--fetch-quotes", action="store_true", help="联网抓取 BOM 与候选报价后分析")
    run.add_argument("--specs", type=Path, help="accept-part 已签核的 JSON 文件或目录")
    run.add_argument("--book-only", action="store_true", help="仅用本地新鲜行情，禁止联网")
    run.add_argument("--fetch-limit", type=int, help="最多补抓多少个缺失或过期料号")
    for command in (run, fetch):
        command.add_argument("--cache-hours", type=float, default=24.0)
        command.add_argument("--refresh", action="store_true", help="忽略缓存重新抓取")
        command.add_argument("--delay", type=float, default=2.0, help="请求间隔秒数，至少 1.5")
        command.add_argument("--timeout", type=float, default=30.0)
        mode = command.add_mutually_exclusive_group()
        mode.add_argument("--ladder", action="store_const", const=True, default="auto",
                          help="要求 playwright + Edge 可用（默认自动检测）")
        mode.add_argument("--no-ladder", dest="ladder", action="store_const", const=False,
                          help="仅静态最后一档展示价，非起订价")
        command.add_argument("--sources", type=Path, help="另存每料号来源、采集时间与失败原因")
    fetch.add_argument("--json", action="store_true")
    sync = sub.add_parser("sync-basic-db", help="更新本地静态选型镜像")
    sync.add_argument("--url", help="GitHub Pages 静态 CSV")
    sync.add_argument("--out", type=Path)
    sync.add_argument("--sha256", help="可选，核对发布方提供的摘要")
    extract = sub.add_parser("extract-part", help="从文本 PDF 抽取待核规格，发送分页文本至配置的模型")
    extract.add_argument("--part", required=True)
    extract.add_argument("--category", required=True, choices=("resistor", "mlcc_cap", "inductor", "diode", "led"))
    extract.add_argument("--datasheet", type=Path, required=True)
    extract.add_argument("--out", type=Path, required=True)
    extract.add_argument("--mpn")
    extract.add_argument("--footprint")
    extract.add_argument("--quote", type=Path)
    extract.add_argument("--timeout", type=int, default=120, help="单次抽参请求超时秒数（默认 120）")
    accept = sub.add_parser("accept-part", help="人工签核规格草稿")
    accept.add_argument("--draft", type=Path, required=True)
    accept.add_argument("--out", type=Path, required=True)
    accept.add_argument("--yes", action="store_true")
    accept.add_argument("--manufacturer", help="补全草稿缺失的制造商")
    accept.add_argument("--eol-status", help="人工核对的生命周期，使用 CatalogPart 枚举值")
    accept.add_argument("--eol-source", help="生命周期核对来源，建议注明链接、字段和日期")
    args = parser.parse_args(argv)
    source = getattr(args, "bom", None) or getattr(args, "input", None)
    try:
        if args.command == "price-book":
            return _price_book(args)
        if args.command == "extract-part":
            from bomshift.ingest.datasheet_extract import extract_part
            source = args.quote
            quote = load_quote(source, None) if source else None
            source = args.datasheet
            draft = extract_part(args.part, args.category, source, args.out, mpn=args.mpn,
                                 footprint=args.footprint, quote=quote, timeout=args.timeout)
            print(json.dumps(dict(draft=str(args.out), rejected=draft["rejected"],
                                  conflicts=draft["conflicts"]), ensure_ascii=False))
            return 0
        if args.command == "accept-part":
            from bomshift.ingest.datasheet_extract import accept_draft
            source = args.draft
            approved = args.yes
            if not approved:
                print(f"已人工核对 {source} 的规格与原文，确认签核？[y/n]", file=sys.stderr)
                try:
                    approved = input().strip().lower() == "y"
                except (EOFError, KeyboardInterrupt):
                    approved = False
            part = accept_draft(source, args.out, approved=approved, manufacturer=args.manufacturer,
                                eol_status=args.eol_status, eol_source=args.eol_source)
            print(json.dumps(dict(part=str(args.out), lcsc=part.lcsc), ensure_ascii=False))
            return 0
        if args.command == "data-status":
            from bomshift.ingest.basic_matcher import data_status
            print(json.dumps(data_status(args.max_age_days), ensure_ascii=False, indent=None if args.json else 2))
            return 0
        if args.command == "sync-basic-db":
            from bomshift.ingest.basic_matcher import CACHE, META, sync
            print(json.dumps(sync(args.url or META["source_url"], args.out or CACHE, args.sha256)))
            return 0
        if args.command == "fetch-quotes":
            from bomshift.ingest.quote_fetch import fetch_quotes
            if not (args.bom or args.codes or args.search):
                raise ValueError("fetch-quotes 需要 --bom、--codes 或 --search 之一")
            source = args.bom
            pick = [c for c in (args.codes or "").split(",") if c.strip()]
            summary = fetch_quotes(args.bom, out=args.out, include_candidates=args.include_candidates,
                                   codes=pick, search=args.search, limit=args.limit,
                                   boards=args.boards, cache_hours=args.cache_hours, refresh=args.refresh,
                                   delay=args.delay, timeout=args.timeout, ladder=args.ladder,
                                   sources=args.sources)
            print(json.dumps(summary, ensure_ascii=False, indent=None if args.json else 2))
            return 2 if summary["failed"] else 0
        fetched_files = ()
        fetch_summary = None
        reference_prices = {}
        quote_meta = None
        fallback_codes = set()
        if args.command in ("scan", "run"):
            from bomshift.ingest.basic_matcher import index, merge_quote, scan_basic, scan_catalog
            from bomshift.ingest.catalog_importer import checklist
            from bomshift.ingest.quote_util import STATIC, UNKNOWN, summarize_basis
            if args.eval_date is not None:
                try:
                    if date.fromisoformat(args.eval_date).isoformat() != args.eval_date:
                        raise ValueError
                except ValueError as exc:
                    raise ValueError("--eval-date 需要有效日期 YYYY-MM-DD") from exc
            notices = []
            if args.notices:
                source = args.notices
                if args.notices.stat().st_size > 262144:
                    raise ValueError("公告超过 256 KiB")
                notices = json.loads(args.notices.read_text("utf-8-sig"))
                if not isinstance(notices, list):
                    raise ValueError("公告须为 JSON 数组")
            if args.captured_at is not None and not args.quote:
                raise ValueError("--captured-at 需要 --quote")
            if args.command == "run" and args.out.exists() and any(args.out.iterdir()):
                raise ValueError("请提供新的空报告目录，避免覆盖已有文件")
            if args.command == "run" and (args.fetch_quotes or args.book_only):
                if args.quote:
                    print("已提供 --quote，已忽略 --fetch-quotes", file=sys.stderr)
                else:
                    from bomshift.ingest.quote_fetch import fetch_quotes
                    args.out.mkdir(parents=True, exist_ok=True)
                    args.quote = args.out / "quotes.csv"
                    sources = args.sources or args.out / "fetch-sources.csv"
                    if sources.resolve() in (args.bom.resolve(), args.quote.resolve()) or sources.exists():
                        raise ValueError("--sources 需要新的来源文件路径")
                    summary = fetch_quotes(args.bom, out=args.quote, include_candidates=True,
                                           book_only=args.book_only, fetch_limit=args.fetch_limit, for_run=True,
                                           boards=args.boards, cache_hours=args.cache_hours, refresh=args.refresh,
                                           delay=args.delay, timeout=args.timeout, ladder=args.ladder, sources=sources)
                    reference_prices = summary.get("reference_prices", {})
                    if args.book_only and not summary["ok"] and not reference_prices:
                        summary["message"] = "无可用本地记录，请先导入 CSV 或补库"
                    if summary["failed"] or not summary["ok"]:
                        print(json.dumps(summary, ensure_ascii=False), file=sys.stderr)
                    fetch_summary = summary
                    fetched_files = (args.quote, sources)
                    if not summary["ok"]:
                        if not reference_prices:
                            return 2
                        args.quote = None  # Header-only CSV cannot supply a CNY snapshot.
            source = args.quote
            if args.quote and args.quote.suffix.lower() == ".csv" and args.quote.is_file():
                with args.quote.open("r", encoding="utf-8-sig", newline="") as stream:
                    reader = csv.DictReader(stream)
                    if reader.fieldnames and "价格口径" in reader.fieldnames:
                        found = set()
                        warns = {}
                        eol_warnings = []
                        for r in reader:
                            b = (r.get("价格口径") or "").strip()
                            if b:
                                found.add(b)
                            code = (r.get("商品编号") or "").strip().upper()
                            if code and (r.get("生命周期") or "").strip().upper() == "EOL":
                                eol_warnings.append(dict(lcsc=code, description=r.get("描述") or "", eol_status="EOL"))
                            if b == STATIC and code:
                                fallback_codes.add(code)
                                warns[code] = STATIC
                        if found:
                            quote_meta = {"price_basis": summarize_basis(found),
                                          "warnings": warns, "failed": [], "eol_warnings": eol_warnings}
            if fetch_summary is not None:
                quote_meta = {
                    "price_basis": fetch_summary.get("price_basis") or (quote_meta["price_basis"] if quote_meta else UNKNOWN),
                    "warnings": dict(fetch_summary.get("warnings") or (quote_meta["warnings"] if quote_meta else {})),
                    "failed": list(fetch_summary.get("failed") or []),
                    "second_stage_candidates": fetch_summary.get("second_stage_candidates", []),
                    "second_stage_sources": fetch_summary.get("second_stage_sources", []),
                    "eol_warnings": fetch_summary.get("eol_warnings", []),
                }
            # accept-part 输出单个 CatalogPart，历史签核快照仍按原路径加载。
            if (args.command == "run" and not args.specs and args.quote
                    and args.quote.suffix.lower() == ".json" and args.captured_at is None):
                data = json.loads(args.quote.read_bytes())
                if (isinstance(data, dict) and data.get("param_confidence") == "DATASHEET_AI_ACCEPTED"
                        and not data.get("price_tiers")):
                    args.specs, args.quote = args.quote, None
            quote = load_quote(args.quote, args.captured_at) if args.quote else None
            # 已签核的纯规格快照只用于判定，不作为价格源或扫描候选。
            signed_specs = None
            if args.command == "run" and not args.specs and quote and quote.parts and all(
                p.param_confidence == "DATASHEET_AI_ACCEPTED" and not p.price_tiers for p in quote.parts
            ):
                signed_specs, quote = quote, None
            db = merge_quote(index(), quote, allow_unpriced=fallback_codes) if quote else None
            source = args.bom
            result = scan_basic(args.bom.read_bytes(), db=db, xlsx=args.bom.suffix.lower() == ".xlsx",
                                apply_suggested=args.apply_suggested, boards=args.boards,
                                market=args.market, notices=notices, eval_date=args.eval_date)
            scan_dir = args.out / "scan" if args.command == "run" else args.out
            scan_dir.mkdir(parents=True, exist_ok=args.command == "scan")
            csv_path = scan_dir / "scan.csv"
            json_path = scan_dir / "scan.json"
            catalog_path = scan_dir / "catalog.json"
            missing_path = scan_dir / "missing_evidence_checklist.md"
            outputs = {p.resolve() for p in (csv_path, json_path, catalog_path, missing_path)}
            if args.bom.resolve() in outputs or (args.quote and args.quote.resolve() in outputs):
                raise ValueError("请另选输出目录，避免覆盖输入")
            if catalog_path.exists() and json.loads(catalog_path.read_bytes()).get("source_type") != "BASIC_REF_DB":
                raise ValueError("目录中已有其他来源 catalog.json，请另选输出目录")
            catalog = scan_catalog(result)
            if args.command == "run" and args.specs:
                source = args.specs
                catalog = _merge_specs(catalog, args.specs)
            if quote and args.command == "scan":
                from bomshift.ingest.price_provider import overlay_prices
                catalog = overlay_prices(catalog, quote, allow_unpriced=fallback_codes)
            catalog_path.write_text(catalog.model_dump_json(indent=2), encoding="utf8")
            missing_path.write_text(checklist(catalog) + "\n国际站参考库存仅见 scan.json，不作国内 G14 库存。\n", encoding="utf8")
            csv_path.write_text(result.pop("csv"), encoding="utf-8-sig", newline="")
            json_path.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")
            if args.command == "scan":
                if args.json:
                    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
                    return 0
                health = result["supply_health"]
                print("供应链健康 · 参考", health["grade"], health["score"], health["scenario_label"], health["boards"], "片")
                print(json.dumps(result["summary"]), result["note"])
                return 0
        if args.command == "ui":
            from bomshift.ui.server import run
            return run(args.port, open_browser=not args.no_browser)
        if args.command == "self-check":
            return self_check()
        if args.command == "import-catalog":
            from bomshift.ingest.catalog_importer import export_catalog
            from bomshift.ingest.price_provider import FileSnapshotProvider
            if args.input.suffix.lower() == ".json":
                raise ValueError("import-catalog 仅接收 CSV/XLSX，不接收 JSON 草稿")
            snapshot = FileSnapshotProvider(args.input, args.captured_at).snapshot()
            export_catalog(snapshot, args.out)
            levels = {p.param_confidence for p in snapshot.parts}
            print(json.dumps(dict(snapshot=str(args.out / "catalog.json"), source_type=snapshot.source_type,
                                  parts=len(snapshot.parts), param_confidence=levels.pop() if len(levels) == 1 else "MIXED",
                                  checklist=str(args.out / "missing_evidence_checklist.md")), ensure_ascii=False))
            return 0
        if args.command == "export-project" or (args.command == "verify-writeback" and args.plan):
            from bomshift.ingest.lceda_bridge import LcedaBridge, desktop_pipe
            from bomshift.writeback.mode_a import execute
            record = execute(args.project, args.copy_dir, plan=getattr(args, "plan", None),
                             apply=getattr(args, "apply", False),
                             bridge=LcedaBridge(desktop_pipe) if args.desktop_pipe else None)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0 if record["status"] in ("VERIFIED", "EXPORTED") else 1
        if args.command == "verify-writeback":
            if not args.project.is_dir():
                raise ValueError("仅接受离线工程目录，禁止修改原工程")
            record = verify_copy(Project(args.project / "bom.csv"), args.qty, args.copy_dir, apply=args.apply)
            print(json.dumps(record, ensure_ascii=False, indent=2))
            return 0 if record["status"] == "VERIFIED" else 1
        if args.command == "mcp" and not args.bom:
            from bomshift.ui.presets import EXAMPLES
            args.bom = EXAMPLES / "case1_passives_reversal/bom.csv"
            if not args.bom.is_file():
                raise ValueError("未安装演示样本，请用 --bom 显式绑定工程")
        if args.command == "run":
            source = csv_path
            args.qty = [args.boards]
            project = Project(csv_path, snapshot=args.quote if signed_specs else catalog_path,
                              rules=args.rules, scan_boards=args.boards)
        else:
            project = Project(args.bom, snapshot=args.snapshot, rules=args.rules,
                              constraints=args.constraints, spec=args.spec,
                              scan_boards=(args.qty or [5])[0] if args.command == "analyze" else None)
        if args.command == "mcp":
            from bomshift.agent.mcp_server import serve
            from bomshift.ingest.price_provider import FileSnapshotProvider
            if args.captured_at and not args.catalog:
                raise ValueError("--captured-at 仅用于 --catalog")
            bound = FileSnapshotProvider(args.catalog, args.captured_at).snapshot() if args.catalog else None
            return serve(project, bound)
        if args.command == "agent":
            from bomshift.agent.orchestrator import LocalModel, OpenAICompatModel, agent
            if args.provider == "local":
                if args.port is None or args.base_url is not None or args.api_key_env is not None or args.allow_lan_http:
                    raise ValueError("local 需要 --port，且不接受远程服务配置")
                model = LocalModel(args.model, args.port)
            else:
                if args.port is not None or not args.base_url:
                    raise ValueError("openai 需要 --base-url，且不接受 --port")
                model = OpenAICompatModel(args.model, args.base_url, args.api_key_env or "OPENAI_API_KEY",
                                          allow_lan_http=args.allow_lan_http)
            result = agent(project, args.prompt, model, args.confirm, approval=_approve if args.interactive else None)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            # 硬拒绝本身是有效分析结果，只有模型协议或证据校验失败才报错。
            return int(result["status"] == "MODEL_BLOCKED")
        from bomshift.ui.custom import export_selection
        from bomshift.ingest.catalog_importer import checklist
        if args.quote and not (args.command == "run" and signed_specs):
            from bomshift.ingest.price_provider import overlay_prices
            source = args.quote
            if args.command != "run":
                quote = load_quote(args.quote, args.captured_at)
            project = project.with_catalog(
                overlay_prices(project.gates.catalog, quote, eval_clock=project.cfg.eval_clock,
                               allow_unpriced=fallback_codes))
            if args.command == "run":
                # 旧导出表没有“价格口径”或“生命周期”列，仍应报告描述中明确的停产信号。
                warnings = list((quote_meta or {}).get("eol_warnings", []))
                known = {w["lcsc"] for w in warnings}
                for part in project.gates.catalog.parts:
                    if part.eol_status in ("EOL", "OBSOLETE") and part.lcsc not in known:
                        warnings.append(dict(lcsc=part.lcsc, description=part.mpn, eol_status=part.eol_status))
                if warnings:
                    quote_meta = quote_meta or dict(price_basis=UNKNOWN, warnings={}, failed=[])
                    quote_meta["eol_warnings"] = warnings
        elif args.captured_at:
            raise ValueError("--captured-at 需要 --quote")
        data = project.analyze(args.qty)
        if args.command == "run":
            data = data | {"reference_prices": reference_prices}
        if quote_meta is not None:
            data = data | {"quote_fetch": quote_meta}
        target = args.out / "optimized_bom.csv"
        export(data, args.out, split_curves=args.split_curves, with_scan=args.command == "run",
               fetched_files=fetched_files)
        if args.quote or project.gates.catalog.source_type == "BASIC_REF_DB":
            notes = checklist(project.gates.catalog)
            for batch in data["batches"]:
                # 混合方案初审可能尚缺收益。仅扣除优化器已用相同位号和料号复核通过的项。
                approved = {(d["designator"], d["candidate_lcsc"]) for d in batch["evidence"]
                            if d["verdict"] == "APPROVED_CANDIDATE"}
                for decisions in batch["decisions"].values():
                    for decision in decisions:
                        if (decision["designator"], decision["candidate_lcsc"]) in approved:
                            continue
                        if decision["missing_fields"]:
                            notes += f"\n- {decision['designator']}：{'、'.join(decision['missing_fields'])}\n"
            (args.out / "missing_evidence_checklist.md").write_text(notes, encoding="utf8")
        with target.open("x", encoding="utf-8", newline="") as stream:
            stream.write(export_selection(project, data["batches"][0]))
        if args.command == "run":
            batch = data["batches"][0]
            first = batch.get("first_assignments", {})
            status = batch["selected"] if batch["totals"] else "INSUFFICIENT_EVIDENCE"
            if not batch["totals"] and "first_assignments" in batch and not (
                    {"INSUFFICIENT_EVIDENCE", "REJECTED"} & batch["verdict_counts"].keys()):
                status = "FIRST_ASSIGN" if first else "FIRST_ASSIGN_REVIEW"
            summary = dict(scan_summary=result["summary"], recommended_plan=batch["recommended_plan"],
                           verdict_counts=batch["verdict_counts"], missing_prices=batch.get("missing_prices", []),
                           reference_prices=reference_prices,
                           savings_cny=batch["savings_cny"], report=str(args.out / "report.html"),
                           optimized_bom=str(target), scan_csv=str(csv_path), catalog_json=str(catalog_path),
                           first_assignments=first, status=status,
                           avoidable_feeder_fee_upper_bound_cny=batch.get("avoidable_feeder_fee_upper_bound_cny"))
            if quote_meta is not None:
                summary["price_basis"] = quote_meta["price_basis"]
                summary["warnings"] = quote_meta["warnings"]
            for key in ("second_stage_candidates", "second_stage_sources", "eol_warnings"):
                summary[key] = (quote_meta or {}).get(key, [])
            if args.json:
                print(json.dumps(summary, ensure_ascii=False, allow_nan=False))
            else:
                print("扫雷候选位号", sum(r["status"] == "CANDIDATE_FOUND" for r in result["rows"]))
                print("复核结果", summary["status"], "· 推荐", len(batch["recommended_plan"]), "项")
                if quote_meta is not None:
                    print("价格口径", quote_meta["price_basis"], "· 警告", len(quote_meta["warnings"]), "项")
                if batch["savings_cny"] is not None:
                    print("节省", batch["savings_cny"], "元")
                print("报告", summary["report"], "· BOM", target)
            return 0
        print(json.dumps({"report": str(args.out / "report.html"), "mode": "B",
                          "status": data["status"]}, ensure_ascii=False))
        return 0
    except (ValueError, OSError, ArithmeticError, csv.Error) as exc:
        from bomshift.ingest.errors import diagnostic
        parser.exit(2, json.dumps(diagnostic(exc, source), ensure_ascii=False) + "\n")


if __name__ == "__main__":
    sys.exit(main())
