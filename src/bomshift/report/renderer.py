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
BRAND_SVG = '<div class="brand"><svg viewBox="0 0 24 24" fill="none" aria-hidden="true"><path d="M2 6h6l9 12h5M2 18h6L17 6h5" stroke="currentColor" stroke-width="2.3" stroke-linejoin="round"/><path d="M18 2l4 4-4 4M18 14l4 4-4 4" stroke="currentColor" stroke-width="2.3" stroke-linejoin="round"/></svg>BOMShift</div>'
_BRAND = BRAND_SVG
DESIGN_TOKENS = """
@font-face{font-family:Digits;src:local("JetBrains Mono"),local("Cascadia Code"),local("Consolas");unicode-range:U+0030-0039;font-weight:400 700}
:root{
 --canvas:#F6F7F9;--card:#FFFFFF;--border:#E5E7EB;--rule:#F1F5F9;--head:#F8FAFC;--rail:#EEF2F6;
 --ink:#0F172A;--secondary:#475569;--muted:#64748B;--gray:#94A3B8;--blue:#2563EB;--hover:#1D4ED8;
 --ok:#059669;--ok-bg:#ECFDF5;--warn:#D97706;--warn-bg:#FFFBEB;--bad:#DC2626;--bad-bg:#FEF2F2;
 --shadow:0 1px 2px rgba(15,23,42,.04);
 --sans:Digits,system-ui,-apple-system,"Segoe UI","PingFang SC","HarmonyOS Sans SC","Microsoft YaHei UI",sans-serif;
 --mono:"JetBrains Mono","Cascadia Code",Consolas,monospace;
}
*{box-sizing:border-box;font-variant-numeric:tabular-nums}
body{margin:0;background:var(--canvas);color:var(--ink);font:15px/1.55 var(--sans)}
.brand{display:inline-flex;align-items:center;gap:9px;font:700 16px/22px var(--sans);letter-spacing:-.025em}
.brand svg{color:var(--blue);width:22px;height:22px}
.demo{display:inline-flex;align-items:center;height:24px;padding:0 9px;background:#F1F5F9;border:1px solid #CBD5E1;border-radius:99px;color:#475569;font:500 11px/1 var(--mono)}
.eyebrow{color:var(--muted);font:600 12px/18px var(--sans);letter-spacing:.06em}
.badge{display:inline-flex;align-items:center;gap:7px;border-radius:99px;font:600 12px/22px var(--sans);padding:1px 10px;color:var(--secondary);background:var(--rule);white-space:nowrap}
.badge:before{content:"";height:6px;width:6px;border-radius:50%;background:var(--muted)}
.ok .badge,.badge.ok{color:var(--ok);background:var(--ok-bg)}
.check .badge,.badge.check{color:#92400E;background:var(--warn-bg)}
.stop .badge,.badge.stop{color:var(--bad);background:var(--bad-bg)}
.ok .badge:before,.badge.ok:before{background:var(--ok)}
.check .badge:before,.badge.check:before{background:var(--warn)}
.stop .badge:before,.badge.stop:before{background:var(--bad)}
:focus-visible{outline:2px solid var(--blue);outline-offset:2px}
table{border-collapse:collapse;width:100%;font-size:15px}
th,td{white-space:nowrap;text-align:left}
th{background:var(--head);color:var(--secondary);font:600 12px/18px var(--sans)}
td{border-top:1px solid var(--rule)}
.num,code,time,output,svg text{font-family:var(--mono);font-variant-numeric:tabular-nums}

"""
_CSS = DESIGN_TOKENS + """
main,header>div{max-width:1280px;margin:auto;padding:0 clamp(16px,4.1vw,52px)}
header{border-bottom:1px solid var(--border);background:white}
header>div{height:56px;display:flex;align-items:center;gap:16px}
header .context{margin-right:auto;color:var(--muted);font-size:13px}
header .context:before{content:"/";margin-right:16px;color:#CBD5E1}
main{padding-top:26px;padding-bottom:48px}
h1,h2,h3{font-weight:700;line-height:1.2;letter-spacing:-.02em;overflow-wrap:anywhere}
h1{font-size:clamp(24px,3vw,32px);margin:6px 0 12px}
h2{font-size:22px;margin:24px 0 10px}
h3{font-size:16px;margin:18px 0 8px}
p{color:var(--secondary);margin:6px 0;overflow-wrap:anywhere}
.intro p{font-size:14px;display:inline;margin-right:12px}
.provenance{color:var(--muted);font:13px/1.6 var(--mono);overflow-wrap:anywhere;border:none;margin:0}
.provenance summary{font:500 13px/22px var(--sans);padding:6px 0}
.provenance strong{font-weight:400}
a{color:var(--blue);text-decoration:none}
a:hover{color:var(--hover);text-decoration:underline}
nav{display:flex;gap:12px 24px;flex-wrap:wrap;font-size:14px;margin:18px 0}
.wrap,.kpis,figure{background:white;border:1px solid var(--border);border-radius:12px;box-shadow:var(--shadow)}
.kpis{display:grid;grid-template-columns:repeat(4,minmax(0,1fr));padding:20px 0;margin:16px 0}
.kpis div{padding:0 24px;color:var(--secondary);font-size:14px}
.kpis div+div{border-left:1px solid var(--border)}
.kpis b{display:block;font:700 clamp(20px,2.3vw,30px)/1.3 var(--mono);margin-top:6px;color:var(--ink);overflow-wrap:anywhere}
.kpis div:first-child b{font-family:var(--sans);color:var(--blue)}
.kpis small{font:400 16px var(--sans);color:var(--muted)}
.notice{margin:14px 0;border-left:2px solid var(--warn);background:var(--warn-bg);color:#92400E;padding:12px 18px;border-radius:0 6px 6px 0}
.stale{border-color:var(--bad);color:var(--bad);background:var(--bad-bg)}
.wrap{overflow:auto;margin:14px 0 20px}
th,td{padding:10px 18px}
th.num{font-family:var(--sans)}
.num{text-align:right}
td{font:14px/1.6 var(--mono)}
td.long{min-width:260px;white-space:normal;overflow-wrap:anywhere;color:var(--secondary)}
td.cash{font-weight:600}
tr.pick td:first-child{color:var(--blue);font-weight:700}
summary{cursor:pointer;font-weight:600;padding:12px 0;color:var(--secondary)}
section{margin-top:36px;border-top:1px solid var(--border);scroll-margin-top:12px}
#audit p{font:13px/1.7 var(--mono)}
figure{margin:16px 0;padding:22px 26px;break-inside:avoid}
figcaption{display:flex;align-items:center;flex-wrap:wrap;gap:8px 20px;margin-bottom:18px;color:var(--secondary);font-size:13px}
figcaption b{color:var(--ink);margin-right:auto;font-size:15px}
figcaption i{display:inline-block;width:10px;height:10px;margin-right:7px;border-radius:3px}
.costs div{display:grid;grid-template-columns:112px minmax(0,1fr);align-items:center;overflow-wrap:anywhere;margin-top:14px}
.costs svg{background:var(--rail);border-radius:5px}
.trend svg{display:block}
@media(max-width:760px){
 .kpis{grid-template-columns:repeat(2,minmax(0,1fr));row-gap:18px}
 .kpis div{padding:0 14px}.kpis div:nth-child(3){border:none}
 th,td{padding:10px}figure{padding:14px}.costs div{grid-template-columns:28% 1fr}
 header .context{display:none}header .demo{margin-left:auto}
}
@media print{
 body{background:white;font-size:10pt}main{padding:0}nav{display:none}
 table,td{font-size:8pt}td,th{white-space:normal;padding:4px}
 .wrap{overflow:visible}tr{break-inside:avoid}details::details-content{display:block;content-visibility:visible}
}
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
        ("首个成本切换点 N*", switches[0] if switches else "—"),
    ]
    html = '<div class="kpis">'
    for i, (label, value) in enumerate(cards):
        unit = '<small> 片</small>' if i == 3 and switches else ''
        html += f'<div>{label}<b>{escape(str(value))}{unit}</b></div>'
    html += '</div>'
    if stale:
        html += '<div class="notice stale"><strong>STALE_SNAPSHOT</strong>　快照过期，请更新后重新评估。金额仅供参考。</div>'
    if data["eco"]:
        html += '<div class="notice"><strong>L3 ECO</strong>　跨封装方案仅供人工评审，禁止自动改板。</div>'
    return html


class Views:
    def __init__(self, data):
        title = "BOMShift · " + data["title"]
        demo = any(s["source_type"] == "DEMO_SYNTHETIC" for s in data["sources"])
        badge = '<span class="demo">DEMO_SYNTHETIC</span>' if demo else ""
        self.md = ["# " + _md(title)]
        self.web = ['<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">',
                    '<meta name="viewport" content="width=device-width, initial-scale=1">',
                    '<title>' + escape(title) + '</title><style>' + _CSS + '</style></head>',
                    '<body><header><div>' + BRAND_SVG + '<span class="context">成本分析报告</span>' + badge +
                    '</div></header><main><div class="eyebrow">BOM ANALYSIS</div><h1>' +
                    escape(data["title"]) + '</h1>',
                    '<details class="provenance"><summary>查看快照来源与时效</summary>']
        for s in data["sources"]:
            line = f"{s['source_type']}  /  {s['id']}  /  距评估时钟 {s['age_days']} 天"
            self.md.append("**" + _md(line) + "**")
            self.web.append("<p><strong>" + escape(line) + "</strong></p>")
        self.web.append('</details><div class="intro">')
        self.text(f"评估时钟 {data['eval_clock']}，时效阈值 {data['snapshot_max_age_days']} 天。"
                  + data["status"])
        if demo:
            self.text("包含合成演示数据，仅供算法验算。请勿用于采购或生产。")
        self.web.append("</div>" + _overview(data) + "<nav>" + "".join(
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
                elif headers[i] == "同封装决策":
                    state = "check" if cell == "暂停比较" else "" if cell == "原方案" else "ok"
                    content = f'<span class="badge {state}">{content}</span>'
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
    colors = {"原方案": "#64748B", "基础库": "#059669", "跨封装": "#2563EB", "同封装": "#64748B"}
    series_colors = [colors.get(name, ("#2563EB", "#94A3B8")[i % 2]) for i, name in enumerate(names)]
    v.web.append('<figure class="trend"><figcaption><b>各批量最低成本方案的净成本趋势（人民币）</b>')
    for name, color in zip(names, series_colors, strict=True):
        v.web.append(f'<span><i style="background:{color}"></i>{escape(name)}</span>')
    v.web.append('</figcaption><svg viewBox="0 0 960 260" width="100%" role="img" '
                 'aria-label="随批量变化的成本曲线" fill="#64748B" font-size="13">')
    with localcontext(MONEY_CONTEXT):
        step = Decimal(832) / (end - 1)
        for j in range(5):
            y = 222 - j * 46
            v.web.append(f'<path d="M86 {y}H918" stroke="#E5E7EB" stroke-width="1"/>'
                         f'<text x="74" y="{y+4}" text-anchor="end">{high*j/4:.2f}</text>')

        def height(value):
            return 222 - value * 184 / high if high else Decimal(222)

        for series, color in zip(values.values(), series_colors, strict=True):
            points = " ".join(f"{86 + n*step:.2f},{height(val):.2f}" for n, val in enumerate(series))
            v.web.append(f'<polygon points="86,222 {points} 918,222" fill="{color}" fill-opacity=".065"/>'
                         f'<polyline points="{points}" stroke="{color}" stroke-width="2" '
                         'vector-effect="non-scaling-stroke" fill="none" stroke-linejoin="round"/>')
        last_label = -100
        for n in frontier["strict_switches"]:
            x = 86 + step * (n - 1)
            y = height(min(series[n - 1] for series in values.values()))
            v.web.append(f'<path d="M{x:.2f} 32V222" stroke="#94A3B8" stroke-dasharray="4 4"/>'
                         f'<circle cx="{x:.2f}" cy="{y:.2f}" r="4" stroke="#2563EB" stroke-width="2" fill="white"/>')
            # 相邻切换点保留逐个标记，长标签避让。完整列表在图上方。
            if x - last_label >= 108:
                v.web.append(f'<g transform="translate({x:.2f} 15)"><rect x="-52" y="-13" width="104" '
                             'height="26" rx="13" fill="white" stroke="#CBD5E1"/>'
                             f'<text y="4" text-anchor="middle" fill="#2563EB">N* = {n}</text></g>')
                last_label = x
    v.web.append(f'<text x="86" y="248">1 片</text><text x="918" y="248" text-anchor="end">{end} 片</text>'
                 '</svg></figure>')


_COMPONENTS = (
    ("buy", "元件买断", "#2563EB"), ("setup", "换料", "#D97706"),
    ("extra", "附加", "#94A3B8"), ("revision", "改版", "#475569"),
    ("salvage", "残值抵扣（向左）", "#059669"),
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
                        'width="100%" height="24" preserveAspectRatio="none">')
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
            label = ("首次指派 · " if d.get("assignment_mode") == "FIRST_ASSIGN" else "") + _LABELS[verdict]
            outcomes.append((state, [name, ref or "—", refs.get(ref) or "—", d["candidate_lcsc"] or "—",
                                     label, ", ".join(gates) or "通过", reason]))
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
    if qf := data.get("quote_fetch"):
        v.text("取价口径与警告", 2)
        v.text(f"价格口径：{qf.get('price_basis') or 'UNKNOWN'}")
        if "second_stage_candidates" in qf:
            v.text("二阶段候选 · second_stage_candidates：" + ("、".join(qf["second_stage_candidates"]) or "[]"))
            v.text("候选来源 · second_stage_sources：" + ("、".join(
                f"{s['designator']}（{s['for_lcsc']}）→ {s['candidate']}" for s in qf["second_stage_sources"]
            ) or "[]"))
        for item in qf.get("eol_warnings", []):
            name = f"（{item['description']}）" if item["description"] else ""
            v.text(f"停产风险 · {item['lcsc']}{name}：{item['eol_status']}，请核实替代料并确认库存")
        for code, reason in (qf.get("warnings") or {}).items():
            v.text(f"警告 · {code}：{reason}（静态回退时单价留空，不计入成本核算）")
        for item in (qf.get("failed") or []):
            v.text(f"抓价失败 · {item.get('code')}：{item.get('reason')}")
        if references := data.get("reference_prices"):
            v.text("参考价（非人民币报价，未换算，不计入成本核算） · reference_prices", 3)
            for code, ref in references.items():
                hints = []
                for source in ref["sources"]:
                    qty, price = source["tiers"][0]
                    hints.append(f"{source['source']} USD {qty}+:{price}（参考，未换算）")
                detail = "无人民币价；" + "；".join(hints) if hints else "无人民币价，也无国际站参考价"
                if ref["errors"]:
                    reasons = (_MONEY.sub("〔未核验金额〕", str(e)).split("\n")[0][:80] for e in ref["errors"])
                    detail += " · " + "；".join(reasons)
                v.text(f"{code}：{detail}")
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


def export(data, out, *, split_curves=False, with_scan=False, fetched_files=()):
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
    # run 已在空目录中生成本次扫描，报告仍然只允许独占新建。
    if any(not (with_scan and ((entry.name == "scan" and entry.is_dir()) or
                               (entry in fetched_files and entry.is_file()))) for entry in out.iterdir()):
        raise ValueError("请提供新的空报告目录，避免覆盖已有文件")
    for name, text in files.items():
        with (out / name).open("x", encoding="utf-8", newline="\n") as f:
            f.write(text)
    return out
