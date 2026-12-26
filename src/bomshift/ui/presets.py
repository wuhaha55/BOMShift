"""公开案例的只读投影。离线构建与本地 HTTP 调用共用 Project.batch 和逐片扫描。"""
from contextlib import contextmanager
from decimal import Decimal, localcontext, ROUND_CEILING
from functools import lru_cache
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Literal

from pydantic import Field, StrictBool
from pydantic_core import to_jsonable_python

from bomshift.pricing.optimizer import scan_frontier
from bomshift.pricing.tco import MONEY_CONTEXT
from bomshift.report.analysis import Project
from bomshift.schemas import Contract, Count, PositiveCount

EXAMPLES = Path(__file__).resolve().parents[3] / "examples"
if not (EXAMPLES / "case1_passives_reversal/bom.csv").is_file():
    EXAMPLES = Path(sys.prefix) / "share/bomshift/examples"
CASES = {"case1": "case1_passives_reversal", "case2": "case2_trap_rejection",
         "case3": "case3_cross_pkg_writeback", "field": "field_board"}
MODES = ("economic", "standard", "private")
LIMIT = 5000
COMPONENTS = ("buy_cny", "setup_cny", "salvage_cny", "revision_cny", "extra_cny")
BOARD_FEES = ("engineering_cny", "stencil_cny", "solder_cny")


class Selection(Contract):
    case: Literal["case1", "case2", "case3", "field"]
    mode: Literal["economic", "standard", "private"] = "economic"
    boards: PositiveCount = Field(le=LIMIT)
    g10: StrictBool = False
    scope: Literal["subset", "board"] = "subset"
    joints_per_board: Count | None = None

    def key(self):
        if self.g10 and self.case != "case3":
            raise ValueError("仅 Case 3 允许评估 G10")
        if self.case == "field" and self.mode != "economic":
            raise ValueError("实板样本缺证，禁止切换费率估价")
        return f"{self.case}-{self.mode}-{int(self.g10)}"


@contextmanager
def preset(s):
    s.key()
    path = EXAMPLES / CASES[s.case] / "bom.csv"
    base = Project(path)
    project = base
    with TemporaryDirectory(prefix="bomshift-ui-") as tmp:
        if s.mode != "economic":
            # 复用 Project 的全套加载、策略校验和指纹绑定，绝不覆盖样本文件。
            rules = base.cost.rules.model_dump(mode="json")
            catalog = base.cost.catalog.model_dump(mode="json")
            if catalog["source_type"] != "DEMO_SYNTHETIC" or rules["source_type"] != "DEMO_SYNTHETIC":
                raise ValueError("只允许对合成快照演练费率")
            if s.mode == "standard":
                rules["order_mode"] = "standard"
                rules["snapshot_id"] += "_standard"
            else:
                demo = json.loads(Path(__file__).with_name("private_demo.json").read_bytes())
                if (demo["source_type"] != "DEMO_SYNTHETIC"
                        or demo["captured_at"] != catalog["captured_at"]):
                    raise ValueError("私有库演示快照不匹配")
                rules["private_reel"] = demo["private_reel"]
                rules["snapshot_id"] += "_" + demo["snapshot_id"]
                catalog["snapshot_id"] += "_" + demo["snapshot_id"]
                reels = demo["reel_qty"][s.case].copy()
                for part in catalog["parts"]:
                    if part["lcsc"] in reels:
                        part.update(library_tier="private_reel", reel_qty=reels.pop(part["lcsc"]))
                if reels:
                    raise ValueError("整盘料号不存在")
            rates, parts = Path(tmp, "rates.json"), Path(tmp, "catalog.json")
            rates.write_text(json.dumps(rules), encoding="utf-8")
            parts.write_text(json.dumps(catalog), encoding="utf-8")
            project = Project(path, snapshot=parts, rules=rates)
        if s.case == "case3":
            if s.g10 and project.cfg.allow_pkg_change is not True:
                raise ValueError("工程没有授权 ECO 评估")
            if not s.g10:
                project.cfg = project.cfg.model_copy(update={"allow_pkg_change": False})
        yield project
        project.check_inputs()
        base.check_inputs()


def _bars(totals, board):
    components = COMPONENTS + BOARD_FEES if board else COMPONENTS
    rows = {name: [Decimal(q[k]) for k in components] for name, q in totals.items()}
    if not rows:
        return {}
    left = max(row[2] for row in rows.values())
    span = left + max(sum(row) - row[2] for row in rows.values())
    scale = Decimal(10000) / span if span else Decimal(0)
    bars = {}
    for name, row in rows.items():
        x = left
        segments = []
        for key, value in zip(components, row, strict=True):
            start = left - value if key == "salvage_cny" else x
            segments.append([f"{start*scale:.3f}", f"{value*scale:.3f}"])
            if key != "salvage_cny":
                x += value
        bars[name] = {"total_cny": totals[name]["total_cny"], "segments": segments,
                      **{key: totals[name][key] for key in components}}
    return bars


def sample(project, n, joints=None, *, details=False):
    with localcontext(MONEY_CONTEXT):
        batch, _ = project.batch(n, joints_per_board=joints)
        if not project.spec.plans:
            batch["decisions"]["原件核查"] = to_jsonable_python(project.gates.audit_sources(project.bom, project.cfg))
        changes = batch["recommended_plan"]
        approved = {d["designator"]: d["candidate_lcsc"] for d in batch["evidence"]
                    if d["verdict"] == "APPROVED_CANDIDATE" and not d["eco_only"]}
        checks = []
        for name, decisions in batch["decisions"].items():
            for d in decisions:
                ref, code = d["designator"], d["candidate_lcsc"]
                if changes.get(ref) == code and code and d["verdict"] == "REJECTED":
                    raise ValueError("硬拒绝与推荐冲突")
                checks.append([name, ref, code, d["verdict"],
                               d["rejected_gates"] + d["insufficient_gates"] + d["review_gates"],
                               d["missing_fields"]])
        if approved != changes:
            raise ValueError("缺少同封装推荐证据")
        result = dict(selected=batch["selected"], recommended_plan=changes, savings_cny=batch["savings_cny"],
                      costs=_bars(batch["totals"], joints is not None), checks=checks, warnings=batch["warnings"],
                      eco=[e["plan"] for e in batch["eco"]])
        if details:
            if "first_assignments" in batch:
                result["first_assignments"] = batch["first_assignments"]
                result["avoidable_feeder_fee_upper_bound_cny"] = batch["avoidable_feeder_fee_upper_bound_cny"]
            result["reasons"] = [d["reasons"] for group in batch["decisions"].values() for d in group]
            result["missing_prices"] = batch.get("missing_prices", [])
            for name, total in batch["totals"].items():
                result["warnings"].extend(f"{name} {w}" for w in total["warnings"])
        return result


def _curve(project, joints):
    with localcontext(MONEY_CONTEXT):
        # 仅绘制两端均可报价的固定方案，经济性曲线不决定任一批量的门禁结论。
        _, plans = project.batch(5, joints_per_board=joints)
        _, last = project.batch(LIMIT, joints_per_board=joints)
        common = tuple(plan for name, plan in plans.items() if last.get(name) == plan)
        if not common:
            return None
        front = scan_frontier(project.cost, common, 1, LIMIT)
        series = front.curves_cny
        views = {}
        for end in (1000, LIMIT):
            peak = max(max(values[:end]) for values in series.values())
            top = max(Decimal(4), (peak / 4).to_integral_value(rounding=ROUND_CEILING) * 4)
            views[str(end)] = dict(ticks=[str(int(top * i / 4)) for i in range(5)],
                                   lines={name: [int(v * 10000 / top) for v in values[:end]]
                                          for name, values in series.items()})
        return dict(views=views, switches=front.strict_switches, segments=to_jsonable_python(front.segments))


def metadata(project, joints=None, *, curve=True):
    rows = [dict(ref=p.designator, value=p.raw_value, footprint=p.source_footprint, code=p.source_lcsc,
                 quantity=p.quantity, dnp=p.dnp, group=p.ref_group, locked=p.protected_lock, reason=p.lock_reason)
            for p in project.parts]
    return dict(rows=rows, issues=[i.designator for i in project.bom.issues],
                mpn={k: v.mpn for k, v in project.gates.index.items()},
                source_type=project.cost.catalog.source_type, clock=project.cfg.eval_clock.isoformat(),
                snapshots=project.gates.trace["snapshot_ids"], fingerprints=project.gates.trace["snapshot_fingerprints"],
                input_sha256=project.hashes, curve=_curve(project, joints) if curve else None)


@lru_cache(maxsize=16)
def _cached_meta(key, identity, joints):
    case, mode, g10 = key.split("-")
    with preset(Selection(case=case, mode=mode, boards=5, g10=g10 == "1")) as project:
        if _identity(project) != identity:
            raise ValueError("样本已变化")
        return metadata(project, joints)


def _identity(project):
    return tuple(sorted(project.hashes.items())), tuple(project.gates.trace["snapshot_fingerprints"])


def insufficient(fields, message=None):
    fields = sorted(set(fields))
    warning = "INSUFFICIENT_EVIDENCE · " + (message or "请补齐 " + "、".join(fields))
    result = dict(status="INSUFFICIENT_EVIDENCE", missing_fields=fields, warnings=[warning],
                  selected="暂停比较", costs={}, recommended_plan={}, savings_cny=None, checks=[], eco=[])
    return dict(result=result, meta=dict(rows=[], curve=None, issues=[]))


def missing_fees(s, mode):
    if s.scope != "board":
        return []
    missing = [] if s.joints_per_board is not None else ["joints_per_board"]
    missing.extend(key for key in ("engineering_fee_cny", "stencil_fee_cny") if getattr(mode, key) is None)
    if s.joints_per_board and not mode.solder_joint_fee_table:
        missing.append("solder_joint_fee_table")
    return missing


def analyze(s):
    with preset(s) as project:
        if missing := missing_fees(s, project.cost.mode):
            data = insufficient(missing)
            if s.case == "field":
                data["result"]["checks"] = sample(project, s.boards)["checks"]
                data["meta"] = metadata(project, curve=False)
            return dict(selection=s.model_dump(), **data)
        joints = s.joints_per_board if s.scope == "board" else None
        return dict(selection=s.model_dump(), result=sample(project, s.boards, joints),
                    meta=_cached_meta(s.key(), _identity(project), joints))
