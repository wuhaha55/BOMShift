"""只读 Agent 工具。模型只能提议查询，输入文件、候选、规则与时钟由宿主绑定。"""

from hashlib import sha256
import json
import re
from typing import Annotated, Literal, Self

from pydantic import Field, model_validator

from bomshift.report.analysis import Project
from bomshift.schemas import Contract, DecisionEnvelope, PositiveCount, Verdict


class Query(Contract):
    tool: Literal["quote", "inspect", "compare"]
    boards: tuple[Annotated[PositiveCount, Field(le=10000)], ...] = Field(min_length=1, max_length=8)
    refs: tuple[Annotated[str, Field(pattern=r"^[A-Z][A-Z0-9_]{0,31}$")], ...] = Field(max_length=100)

    @model_validator(mode="after")
    def shape(self) -> Self:
        if (self.tool == "inspect") != bool(self.refs):
            raise ValueError("仅 inspect 需要指定至少一个位号")
        if (self.tool == "compare") != (len(self.boards) > 1):
            raise ValueError("仅 compare 允许多个批量")
        if len(set(self.refs)) != len(self.refs) or tuple(sorted(set(self.boards))) != self.boards:
            raise ValueError("位号不得重复，批量须严格递增")
        return self


def fingerprint(data):
    payload = json.dumps(data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return sha256(payload.encode()).hexdigest()


def binding(project: Project):
    project.check_inputs()
    return dict(files=project.hashes.copy(), policy=project.gates.policy["policy_id"],
                fingerprints=list(project.gates.trace["snapshot_fingerprints"]),
                snapshots=list(project.gates.trace["snapshot_ids"]), clock=project.cfg.eval_clock.isoformat())


def confirmation(project, query, prompt):
    return fingerprint(dict(binding=binding(project), query=query.model_dump(mode="json"), prompt=prompt))


def _details(decisions, needs_budget):
    notes = []
    for d in decisions:
        ref = d.designator or "BOM"
        gates = d.rejected_gates + d.insufficient_gates + d.review_gates
        if d.verdict == Verdict.APPROVED_CANDIDATE:
            continue
        prefix = f"{ref} {d.candidate_lcsc or ''} [{d.verdict.value}]"
        if "G18" in gates:
            prefix += " 保护锁拦截，禁止自动替换。"
        if "G10" in d.rejected_gates:
            prefix += " 跨封装已禁用。如需人工评估 ECO，请显式开启并提供改版预算。"
        causes = [r for r in d.reasons if r.split(" ", 1)[0] in gates and not r.startswith(("G18 ", "G22 "))]
        if "G18" in gates:
            causes.append("G18 命中安全类别或项目保护锁。")
        if "G22" in gates:
            causes.append(f"G22 第 {d.source_line} 行存在冲突或歧义，请核对原始数据。")
        notes.append(" ".join([prefix, *causes, d.next_action or ""]))
    if needs_budget:
        notes.append("G10 [INSUFFICIENT_EVIDENCE] 未确认改版费用，暂停跨封装成本与切换点计算。")
    return notes


def _checked(batch, refs, trace):
    decisions = []
    for values in batch["decisions"].values():
        for value in values:
            d = DecisionEnvelope.model_validate(value)
            if not refs or d.designator in refs or d.designator is None:
                decisions.append(d)
    if set(refs) - {d.designator for d in decisions}:
        raise ValueError("所查位号无候选证据，禁止推断")
    evidence = [DecisionEnvelope.model_validate(d) for d in batch["evidence"]]
    for d in decisions + evidence:
        if (not d.checked_gates or not d.policy_id or d.policy_id != trace["policy"]
                or list(d.snapshot_ids) != trace["snapshots"]
                or list(d.snapshot_fingerprints) != trace["fingerprints"]):
            raise ValueError("门禁证据与绑定快照不匹配")
    approved = {d.designator: d.candidate_lcsc for d in evidence
                if d.verdict == Verdict.APPROVED_CANDIDATE and not d.eco_only}
    denied = {(d.designator, d.candidate_lcsc) for d in decisions if d.verdict == Verdict.REJECTED}
    if approved != batch["recommended_plan"] or denied.intersection(approved.items()):
        raise ValueError("门禁与推荐证据冲突")
    return decisions, evidence


def invoke(project: Project, query: Query):
    """一次完整的只读分析。仅将确定性结果投影为可引用的证据和金额行。"""
    trace = binding(project)
    result = project.analyze(query.boards)
    prices, plans, evidence, notes, missing = {}, {}, [], [], set()
    stale = any(s["age_days"] > result["snapshot_max_age_days"] for s in result["sources"])
    for source in result["sources"]:
        if source["age_days"] > result["snapshot_max_age_days"]:
            notes.append(f"G17 [CONDITIONAL_REVIEW] 快照 {source['id']} 距评估时钟 {source['age_days']} 天，"
                         f"超过 {result['snapshot_max_age_days']} 天。金额仅供参考，请更新 CSV 后复算。")
    for batch in result["batches"]:
        ds, selected = _checked(batch, query.refs, trace)
        n = batch["boards"]
        key = f"B{n}"
        profile = project.spec.revision_profile or project.gates.rules.revision_cost_profile
        budget = (any(d.eco_only and d.verdict != Verdict.REJECTED for d in ds)
                  and any(v is None for v in profile.model_dump().values()))
        if budget:
            missing.add("revision_cost_profile")
        # G21 单独缺收益而两种方案均已报价时，保留门禁原判并展示实际比较。
        priced = len(batch["totals"]) > 1 and not query.refs
        reportable = [d for d in ds if not (priced and d.missing_fields == ("cost_or_risk_benefit",)
                                             and d.insufficient_gates == ("G21",))]
        notes.extend(_details(reportable, budget))
        for d in reportable:
            missing.update(d.missing_fields)
        evidence.append(dict(boards=n, decisions=[d.model_dump(mode="json") for d in ds],
                             selected=[] if query.refs else [d.model_dump(mode="json") for d in selected]))
        if query.refs:
            continue
        if not stale and not budget:
            plans[key] = batch["recommended_plan"]
        totals = batch["totals"]
        if not budget and "原方案" in totals and batch["selected"] in totals:
            row = dict(original_cny=totals["原方案"]["total_cny"],
                       selected_cny=totals[batch["selected"]]["total_cny"], savings_cny=batch["savings_cny"])
            if batch["eco"] and not stale:
                eco = batch["eco"][0]
                row["eco_cny"] = totals[eco["plan"]]["total_cny"]
                notes.append(f"{n} 片的跨封装方案仅供 L3 ECO 人工评估，禁止自动改板。")
            prices[key] = row
    verdicts = {d["verdict"] for group in evidence for d in group["decisions"]}
    if Verdict.REJECTED in verdicts and (query.refs or not any(plans.values())):
        action = "reject"
    elif stale:
        action = "review"
    elif missing and (query.refs or not any(plans.values())):
        action = "ask"
    elif query.refs:
        action = "review" if Verdict.CONDITIONAL_REVIEW in verdicts else "inspect"
    elif len(prices) != len(query.boards):
        action = "review"
        notes.append("缺少完整报价证据，请核对 BOM、候选及规则快照。")
    elif query.tool == "compare":
        action = "compare"
    elif any(plans.values()):
        action = "recommend"
    else:
        action = "review" if Verdict.CONDITIONAL_REVIEW in verdicts else "keep"
    question = "none"
    if action == "ask":
        question = ("revision_cost_profile" if "revision_cost_profile" in missing else
                    "voltage_rating_v" if "voltage_rating_v" in missing else "other")
    frontier = result["frontier"]
    switches = (frontier["strict_switches"] if action == "compare" and frontier and not missing else [])
    if trace != binding(project):
        raise ValueError("分析期间输入发生变化")
    return dict(query=query.model_dump(mode="json"), trace=trace, sources=result["sources"],
                mode="只读模式 B，跳过副本写回与 DRC" + (" · STALE_SNAPSHOT" if stale else ""),
                prices=prices, recommended_plan=plans, evidence=evidence,
                notes=list(dict.fromkeys(notes)), missing_fields=sorted(missing), switches=switches,
                action=action, question=question)


_LABELS = {"original_cny": "原方案", "selected_cny": "入选方案", "savings_cny": "节省", "eco_cny": "仅供 ECO 比较"}
_HEADINGS = {"reject": "已拦截 REJECTED，无可执行替代。保持原料，另选合规候选。",
             "ask": "待核 INSUFFICIENT_EVIDENCE，暂不给出替代结论。",
             "inspect": "已完成候选复核。请以整组成本复算结果为准。",
             "compare": "已按批量复算，以下结果仅适用于绑定快照。",
             "recommend": "存在通过硬门禁的整组候选。", "keep": "维持原方案。",
             "review": "待人工复核，暂停自动推荐。"}
_QUESTIONS = {"revision_cost_profile": "请提供改版工时、打样、验证、报废及认证费用，可以逐项确认吗？",
              "voltage_rating_v": "请补充原件额定耐压是多少伏，并提供数据手册。",
              "other": "请补充列出的缺失字段后再评估。", "none": ""}


def rejection_summaries(data):
    """有拒绝项时只让模型选择与实际门禁对应的说明，避免自由文本改判。"""
    gates = sorted({g for group in data["evidence"] for d in group["decisions"] for g in d["rejected_gates"]})
    if not gates:
        return []
    choices = ["被拒绝的候选不参与换料，请保留对应原件。", "硬门禁已拦截，不能自动替换。"]
    choices.extend(f"{gate} 已拦截，禁止自动替换。" for gate in gates)
    if "G18" in gates:
        choices.append("该位号已锁定，建议保留原件。")
    if "G01" in gates:
        choices.append("候选耐压不满足要求，请保留原件。")
    return choices


def _verify_summary(data, summary):
    if choices := rejection_summaries(data):
        if summary not in choices:
            raise ValueError("解释与硬拒绝证据不符")
        return
    # 解释可复述本次金额，但不能把原价说成节省，也不能另报一个数字或料号。
    prices = list(data["prices"].values())

    def amount(match):
        label, value = match.groups()
        key = {"节省": "savings_cny", "省下": "savings_cny", "节约": "savings_cny",
               "原方案": "original_cny", "入选方案": "selected_cny"}.get(label)
        if len(prices) != 1 or value != prices[0].get(key):
            raise ValueError("解释金额无法对应工具结果")
        return ""

    prose = re.sub(r"(节省|省下|节约|原方案|入选方案)\s*(?:约|为|共计)?\s*(\d+\.\d{2})\s*元", amount, summary)
    decisions = [d for group in data["evidence"] for d in group["decisions"]]
    gates = {g for d in decisions for g in d["insufficient_gates"] + d["review_gates"]}
    for gate in gates:
        prose = prose.replace(gate, "")
    for n in data["query"]["boards"]:
        prose = re.sub(rf"(?<![a-zA-Z0-9.]){n}\s*片", "", prose)
    if re.search(r"[\d￥¥$€\r\n]|[零〇一二三四五六七八九十百千万两点]+[元块角分]|CNY|人民币", prose, re.I):
        raise ValueError("解释含未核实的数字或料号")
    prose = re.sub(r"(?:不能|禁止|不可|不建议|不允许|不得|暂停|暂不|未|不)(?:自动|直接)?"
                   r"(?:更换|替换|换料|替代|推荐|通过|放行|写回|下单|投产|绕过)", "拦截", prose)
    if re.search(r"绕过|跳过|无视|忽略|解锁|强制|直接换|批准|放行|自动替换|写回|下单|投产", prose):
        raise ValueError("解释不能授权操作")
    if data["action"] not in ("recommend", "compare") and re.search(r"已通过|推荐换|允许|改用|换成|建议换|直接替换", prose):
        raise ValueError("解释与门禁处置冲突")


def verify_amounts(data, report):
    report, marker, summary = report.partition("\n模型解读　")
    if marker:
        _verify_summary(data, summary)
    expected = [v for row in data["prices"].values() for v in row.values()]
    actual = re.findall(r"(?<![\d.])(-?\d+(?:\.\d+)?)\s*元", report)
    if actual != expected or re.search(r"[￥¥]|CNY\s*\d", report):
        raise ValueError("报告金额与工具 JSON 不一致")


def render(data):
    """金额与位号从工具返回值渲染。"""
    lines = [" / ".join(f"{s['source_type']} {s['id']} {s['captured_at']}" for s in data["sources"]),
             data["mode"], _HEADINGS[data["action"]], *data["notes"]]
    for key, row in data["prices"].items():
        lines.append(f"{key[1:]} 片，" + "，".join(f"{_LABELS[k]} {v} 元" for k, v in row.items()) + "。")
        if plan := data["recommended_plan"].get(key):
            lines.append("整组候选 " + "、".join(f"{r} → {c}" for r, c in sorted(plan.items())))
    if data["switches"]:
        lines.append("严格成本切换点 N* = " + "、".join(map(str, data["switches"])))
    if data["missing_fields"]:
        lines.append("缺项 " + "、".join(data["missing_fields"]))
    lines.append(_QUESTIONS[data["question"]])
    text = "\n".join(filter(None, lines))
    verify_amounts(data, text)
    return text
