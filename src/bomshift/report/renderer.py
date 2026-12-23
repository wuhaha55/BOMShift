"""同一结构化结果渲染三种格式，反查可见金额。"""
import json
import re
from collections import Counter
from decimal import Decimal, localcontext
from hashlib import sha256
from html import escape, unescape
from pathlib import Path

from bomshift.pricing.tco import MONEY_CONTEXT

_LABELS = {"APPROVED_CANDIDATE": "通过", "CONDITIONAL_REVIEW": "人工复核",
           "REJECTED": "拒绝", "INSUFFICIENT_EVIDENCE": "缺证"}
_MONEY = re.compile(r"¥(-?\d+(?:\.\d+)?)|(?<![\d.])(-?\d+(?:\.\d+)?)\s*元")
_CSS = """
*{box-sizing:border-box}body{margin:0;color:#142f42;background:#edf3f5;
font:15px/1.65 'Microsoft YaHei',system-ui,sans-serif;font-variant-numeric:tabular-nums}
main{margin:auto;max-width:1240px;background:white;padding:0 4% 48px}
header{margin:0 -4.35% 20px;padding:16px 4% 18px;background:#073d45;color:white;border-top:6px solid #1ca697}
header p{margin:5px 0;color:#d5e9ec}header strong{color:#ffdc9b}h1{font-size:clamp(25px,4vw,37px);margin:8px 0}
h2{font-size:21px;margin:28px 0 10px}h3{font-size:16px;margin:22px 0 6px}
p{overflow-wrap:anywhere;margin:8px 0}a{color:#00695f}nav{display:flex;gap:20px;flex-wrap:wrap}
.wrap{overflow:auto;margin-bottom:14px}table{width:100%;border-collapse:collapse;font-size:14px}
th,td{padding:10px 12px;text-align:left;white-space:nowrap;border-bottom:1px solid #dbe5e8}
th{background:#e7f0f2;font-weight:600}.num{text-align:right}
td.long{min-width:270px;white-space:normal;overflow-wrap:anywhere}td.cash{color:#00695f;font-weight:700}
tr.pick{background:#e7f7f2}tr.stop{background:#fff0ec;color:#902c1a}tr.check{background:#fff6e4;color:#784200}
summary{cursor:pointer;font-weight:600;padding:12px 0}details{border-bottom:1px solid #c8dce1}
:focus-visible{outline:3px solid #b35621;outline-offset:-3px}
section{margin:34px 0;border-top:3px solid #123447}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));gap:12px;margin:18px 0}
.kpis div{background:#eff6f5;border:1px solid #d8e6e4;border-radius:10px;padding:13px 16px;color:#355659}
.kpis b{display:block;font-size:clamp(21px,2.5vw,32px);line-height:1.4;color:#073d45;overflow-wrap:anywhere}
.kpis div:first-child{background:#00695f;color:#e0fff8}.kpis div:first-child b{color:white}
.notice{margin:14px 0;border-left:5px solid #b56808;background:#fff2d7;color:#723c00;padding:10px 18px}
.stale{border-color:#bd392e;color:#912418;background:#ffebe5}
.badge{display:inline-block;border-radius:20px;background:#d7f4e5;color:#005e49;padding:2px 11px;font-weight:700}
.stop .badge{background:#ab3024;color:#fff}.check .badge{background:#ffdb88;color:#653500}
.costs{margin:15px 0;padding:16px;background:#f3f7f8;border-radius:10px;break-inside:avoid}
.costs figcaption{display:flex;flex-wrap:wrap;gap:6px 16px;margin-bottom:10px;font-size:14px}
.costs i{display:inline-block;width:12px;height:12px;margin-right:6px;border-radius:3px}
.costs div{display:grid;grid-template-columns:20% 1fr;gap:10px;align-items:center;overflow-wrap:anywhere;margin:7px 0}
.costs svg{background:#e0eaed;border-radius:3px}
@media(max-width:760px){.kpis{grid-template-columns:repeat(2,minmax(0,1fr))}}
@media(max-width:680px){td,th{padding:8px}header{padding-top:16px}main{padding-bottom:22px}}
@media print{body{background:white;font-size:10pt}main{padding:0}header{margin:0;color:#142f42;background:white}
header p,header strong{color:#142f42}nav{display:none}table{font-size:8pt}td,th{white-space:normal;padding:4px}
.wrap{overflow:visible}tr{break-inside:avoid}details::details-content{display:block;content-visibility:visible}}
"""


def _md(value):
    text = escape(str(value), quote=False).replace("\n", " ").replace("\r", " ")
    return re.sub(r"([\\|*\x60\[\]])", r"\\\1", text)


def _money(text):
    return [a or b for a, b in _MONEY.findall(text)]


def _financial_values(obj):
    if isinstance(obj, dict):
        for k, v in obj.items():
            if (k.endswith("_cny") or k == "unit_price") and isinstance(v, str):
                yield str(v)
            else:
                yield from _financial_values(v)
    elif isinstance(obj, list):
        for item in obj:
            yield from _financial_values(item)


def verify_amounts(data, markdown, html):
    md = Counter(_money(markdown))
    web = Counter(_money(unescape(re.sub(r"<[^>]*>", " ", html))))
    if md != web or set(md) - set(_financial_values(data)):
        raise ValueError("报告金额与结构化结果不一致")
    for batch in data["batches"]:
        for estimate in batch["totals"].values():
            if not md[estimate["total_cny"]]:
                raise ValueError("缺少总额")


def _overview(data):
    batch = data["batches"][0]
    stale = "STALE_SNAPSHOT" in data["status"]
    counts = batch["verdict_counts"]
    switches = (data["frontier"] or {}).get("strict_switches", [])
    cards = [
        (f'{batch["boards"]} 片 · 同封装决策', "待更新" if stale else batch["selected"]),
        ("建议换料位号", len(batch["recommended_plan"])),
        ("拒绝 / 缺证 / 复核", " / ".join(str(counts.get(key, 0)) for key in (
            "REJECTED", "INSUFFICIENT_EVIDENCE", "CONDITIONAL_REVIEW"))),
        ("首个成本切换点 N*", f"{switches[0]} 片" if switches else "—"),
    ]
    html = '<div class="kpis">' + "".join(
        f'<div>{label}<b>{escape(str(value))}</b></div>' for label, value in cards) + '</div>'
    if stale:
        html += '<div class="notice stale"><strong>STALE_SNAPSHOT</strong>　快照过期，请更新后重新评估。金额仅供参考。</div>'
    if data["eco"]:
        html += '<div class="notice"><strong>L3 ECO</strong>　跨封装方案仅供人工评审，禁止自动改板。</div>'
    return html


class Views:
    def __init__(self, data):
        title = "BOMShift · " + data["title"]
        self.md = ["# " + _md(title)]
        self.web = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
                    '<meta name="viewport" content="width=device-width, initial-scale=1">',
                    '<title>' + escape(title) + '</title><style>' + _CSS + '</style></head>',
                    '<body><main><header><h1>' + escape(title) + '</h1>']
        for s in data["sources"]:
            line = f"{s['source_type']}  /  {s['id']}  /  距评估时钟 {s['age_days']} 天"
            self.md.append("**" + _md(line) + "**")
            self.web.append("<p><strong>" + escape(line) + "</strong></p>")
        self.text(f"评估时钟 {data['eval_clock']}，时效阈值 {data['snapshot_max_age_days']} 天。"
                  + data["status"])
        if any(s["source_type"] == "DEMO_SYNTHETIC" for s in data["sources"]):
            self.text("包含合成演示数据，仅供算法验算。请勿用于采购或生产。")
        self.web.append("</header>" + _overview(data) + "<nav>" + "".join(
            f'<a href="#lot-{b["boards"]}">{b["boards"]} 片明细</a>' for b in data["batches"]) +
            '<a href="#audit">来源核对</a></nav>')

    def text(self, text, level=0):
        self.md.append(("#" * level + " " if level else "") + _md(text))
        tag = f"h{level}" if level else "p"
        self.web.append(f"<{tag}>" + escape(text) + f"</{tag}>")

    def table(self, headers, rows, numeric=(), long=()):
        def md_row(row):
            return "| " + " | ".join(_md(cell) for cell in row) + " |"
        lines = [md_row(headers), md_row(["---:" if i in numeric else "---" for i in range(len(headers))])]
        self.web.append('<div class="wrap" tabindex="0"><table><thead><tr>')
        for i, col in enumerate(headers):
            cls = "num" if i in numeric else ""
            self.web.append(f'<th scope="col" class="{cls}">{escape(col)}</th>')
        self.web.append("</tr></thead><tbody>")
        for style, row in rows:
            lines.append(md_row(row))
            self.web.append(f'<tr class="{style}">')
            for i, cell in enumerate(row):
                cls = "long" if i in long else "num" if i in numeric else ""
                if str(cell).startswith("¥"):
                    cls += " cash"
                content = escape(str(cell))
                if headers[i] == "判定":
                    content = f'<span class="badge">{content}</span>'
                self.web.append(f'<td class="{cls}">{content}</td>')
            self.web.append("</tr>")
        self.md.append("\n".join(lines))
        self.web.append("</tbody></table></div>")


def _cash(value):
    return "—" if value is None else "¥" + str(value)


def _chart(v, frontier):
    """仅绘制曾达到最低成本的方案，金额来自逐片扫描数据。"""
    names = list(dict.fromkeys(s["winner"] for s in frontier["segments"]))
    if len(names) < 2:
        return
    values = {name: list(map(Decimal, frontier["curves_cny"][name])) for name in names}
    high = max(max(series) for series in values.values())
    end = frontier["end"]
    colors = ("#00695f", "#ad4519", "#394fad", "#794190")
    v.web.append('<figure style="margin:12px 0"><figcaption>各批量最低成本方案的净成本趋势（人民币）</figcaption>')
    for i, name in enumerate(names):
        v.web.append(f'<strong style="color:{colors[i % len(colors)]}">━ {escape(name)}　</strong>')
    v.web.append('<svg viewBox="0 0 960 216" width="100%" role="img" aria-label="随批量变化的成本曲线">'
                 '<path d="M86 14V182H918 M86 98H918 M86 14H918" stroke="#b5cbd1" fill="none"/>')
    with localcontext(MONEY_CONTEXT):
        step = Decimal(832) / (end - 1)
        for y, value in ((19, high), (103, high / 2), (186, 0)):
            v.web.append(f'<text x="78" y="{y}" text-anchor="end" font-size="14">{value:.2f}</text>')
        for i, series in enumerate(values.values()):
            points = " ".join(f"{86 + n*step:.2f},{182 - val*168/high:.2f}" for n, val in enumerate(series))
            v.web.append(f'<polyline points="{points}" stroke="{colors[i % len(colors)]}" '
                         'stroke-width="2.5" fill="none" stroke-linejoin="round"/>')
        for n in frontier["strict_switches"]:
            x = 86 + step * (n - 1)
            if 140 < x < 855:
                v.web.append(f'<path d="M{x:.2f} 8V182" stroke="#123447" stroke-dasharray="4 3"/>'
                             f'<text x="{x:.2f}" y="207" text-anchor="middle">N* {n}</text>')
    v.web.append(f'<text x="86" y="207">1 片</text><text x="918" y="207" text-anchor="end">{end} 片</text>'
                 '</svg></figure>')


_COMPONENTS = (
    ("buy", "元件买断", "#00766b"), ("setup", "换料", "#c46518"),
    ("extra", "附加", "#7652a5"), ("revision", "改版", "#315ea2"),
    ("salvage", "残值抵扣（向左）", "#a63955"),
)


def _cost_bars(totals):
    """同批次共享零轴。残值向左画，表格仍是金额的唯一来源。"""
    with localcontext(MONEY_CONTEXT):
        rows = {name: [Decimal(q[key + "_cny"]) for key, _, _ in _COMPONENTS]
                for name, q in totals.items()}
        offset = max(row[-1] for row in rows.values())
        span = offset + max(sum(row[:-1]) for row in rows.values())
        scale = Decimal(1000) / span if span else Decimal(0)
        legend = "".join(f'<span><i style="background:{color}"></i>{label}</span>'
                         for _, label, color in _COMPONENTS)
        html = ['<figure class="costs"><figcaption><b>成本构成</b>', legend, '</figcaption>']
        for name, row in rows.items():
            html.append(f'<div><b>{escape(name)}</b><svg aria-hidden="true" viewBox="0 0 1000 20" '
                        'width="100%" height="20" preserveAspectRatio="none">')
            x = offset
            for (key, _, color), value in zip(_COMPONENTS, row, strict=True):
                start = offset - value if key == "salvage" else x
                html.append(f'<rect x="{start * scale:.4f}" width="{value * scale:.4f}" '
                            f'height="20" fill="{color}"/>')
                x += value
            html.append('</svg></div>')
        return "".join(html) + '</figure>'


def _lot(v, b, refs):
    n = b["boards"]
    v.web.append(f'<section id="lot-{n}">')
    v.text(f"{n} 片 · {b['selected']}", 2)
    for eco in b["eco"]:
        v.web.append('<div class="notice"><strong>L3 ECO · 需工程师签核</strong>')
        v.text(f"L3 改版提案 · {eco['plan']} 比 {eco['compared_with']} 可再省 "
               f"{_cash(eco['savings_cny'])}，已计改版费 {_cash(eco['revision_cny'])}。禁止自动改板。")
        v.text("、".join(eco["checklist"]))
        v.web.append('</div>')
    for warning in b["warnings"]:
        v.text("注意 · " + warning)
    if b["totals"]:
        costs, items = [], []
        for name, q in b["totals"].items():
            style = "pick" if name == b["selected"] else ""
            costs.append((style, [name] + [_cash(q[key + "_cny"]) for key in (
                "buy", "salvage", "setup", "extra", "revision", "cash", "total", "unit")]))
            for line in q["items"]:
                p = line["purchase"]
                items.append((style, [name, line["lcsc"], p["need"], p["loss"], p["buy"],
                                      _cash(p["unit_price"]), _cash(line["buy_cny"]), _cash(line["feeder_cny"]),
                                      line["excess"], _cash(line["excess_cny"])]))
                if line["reel_amortized_unit_cny"] is not None:
                    v.text(f"{line['lcsc']} 整盘用完后每颗摊薄 {_cash(line['reel_amortized_unit_cny'])}")
            if q["warnings"]:
                v.text(name + " · " + " / ".join(q["warnings"]))
        v.web.append(_cost_bars(b["totals"]))
        v.table(["方案", "买断", "残值", "换料", "附加", "改版", "现金", "净成本", "每板"], costs, range(1, 9))
        v.web.append('<details><summary>查看各料号用量、损耗与沉淀金额</summary>')
        v.text("逐料号采购明细", 3)
        v.table(["方案", "立创料号", "需求", "损耗", "买入", "单价", "货款", "换料", "余料", "沉淀"],
                items, range(2, 10))
        v.web.append("</details>")
    outcomes = []
    for name, decisions in b["decisions"].items():
        for d in decisions:
            ref, verdict = d["designator"], d["verdict"]
            gates = d["rejected_gates"] + d["insufficient_gates"] + d["review_gates"]
            state = "stop" if d["rejected_gates"] else "check" if gates else ""
            # 原始锁定文本可能含有未核验的报价。原文留在 JSON，禁止作为计算金额展示。
            reasons = [_MONEY.sub("〔未核验金额〕", r) if r.startswith(("G18 ", "G22 ")) else r
                       for r in d["reasons"]]
            reason = " / ".join(reasons + ([d["next_action"]] if d["next_action"] else []))
            outcomes.append((state, [name, ref or "—", refs.get(ref) or "—", d["candidate_lcsc"] or "—",
                                     _LABELS[verdict], ", ".join(gates) or "通过", reason]))
    if outcomes:
        v.web.append('<details open><summary>逐位号判定与复核依据</summary>')
        v.text("候选审查", 3)
        v.table(["方案", "位号", "原料", "候选", "判定", "规则", "证据与行动"], outcomes, long=(6,))
        v.web.append("</details>")
    v.web.append("</section>")


def render(data):
    v = Views(data)
    v.text("批量决策", 2)
    v.text("可控子集口径（人民币）。净成本 = 元件买断费 − 余料残值 + 换料费 + 附加工艺费 + 改版费。"
           "共同工程、钢网和焊点费不计入。待核方案仅供估算。")
    summary = []
    for b in data["batches"]:
        q = b["totals"]
        summary.append(("", [b["boards"], b["selected"], len(b["recommended_plan"]),
                            _cash(q.get("原方案", {}).get("total_cny")),
                            _cash(q.get(b["selected"], {}).get("total_cny")),
                            _cash(b["savings_cny"]), " / ".join(e["plan"] for e in b["eco"]) or "—"]))
    v.table(["批量", "同封装决策", "换料位号数", "原成本", "决策成本", "节省", "L3 人工提案"], summary, (0,2,3,4,5))
    if data["frontier"]:
        f = data["frontier"]
        v.text("成本切换点 N* · " + ("、".join(map(str, f["strict_switches"])) or "区间内无严格反超"), 2)
        v.text("逐片比较指定方案，仅表示成本排序。平局优先保留原料，实际准入以该批次门禁为准。")
        _chart(v, f)
        v.table(["起始批量", "结束批量", "最低成本方案", "并列方案"],
                [("", [s["start"], s["end"], s["winner"], "、".join(s["tied"]) or "—"])
                 for s in f["segments"]], (0,1))
    for issue in data["input_issues"]:
        v.text(" / ".join(issue["reasons"]))
    refs = {p["designator"]: p["source_lcsc"] for p in data["rows"]}
    for batch in data["batches"]:
        _lot(v, batch, refs)
    v.web.append('<section id="audit">')
    v.text("来源与 SHA-256", 2)
    for key, sha in data["source_sha256"].items():
        v.text(key + " · " + sha)
    v.text(data["policy_id"] + " · " + data["policy_sha256"])
    for s in data["sources"]:
        v.text(s["id"] + " · " + s["sha256"])
    v.web.append("</section></main></body></html>")
    md, html = "\n\n".join(v.md) + "\n", "\n".join(v.web)
    verify_amounts(data, md, html)
    return md, html


def export(data, out, *, split_curves=False):
    md, html = render(data)
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    files = {"report.md": md, "report.html": html}
    if split_curves and data["frontier"]:
        frontier = data["frontier"].copy()
        detail = {k: frontier.pop(k) for k in ("curves_cny", "events")}
        raw = json.dumps(detail, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        files["curves.json"] = raw
        frontier["detail"] = {"file": "curves.json", "sha256": sha256(raw.encode()).hexdigest()}
        data = data | {"frontier": frontier}
    files["report.json"] = json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False)
    if data["eco"]:
        files["ECO_PROPOSAL.json"] = json.dumps(
            {k: data[k] for k in ("sources", "source_sha256", "eco")}, ensure_ascii=False, indent=2)
    if any(out.iterdir()):
        raise ValueError("请提供新的空报告目录，避免覆盖已有文件")
    for name, text in files.items():
        with (out / name).open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return out
