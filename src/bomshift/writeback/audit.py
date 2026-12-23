"""从独立会话的完整导出重建预期状态。写入回执不参与比对。"""

from collections import Counter
from copy import deepcopy
import csv
import json

from bomshift.writeback.sandbox import save

PROPS = {"LCSC Part #": "Supplier Part", "MPN": "Manufacturer Part", "Value": "Value"}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False)


def refs(rows):
    result = {row["ref"]: row for row in rows}
    if not result or len(result) != len(rows) or not all(result):
        raise ValueError("位号缺失或不唯一")
    for row in rows:
        if not row.get("unique") or not row.get("id") or set(row["fields"]) != PROPS.keys():
            raise ValueError("位号属性或唯一 ID 不完整")
        if type(row.get("inBom")) is not bool or type(row.get("inPcb")) is not bool:
            raise ValueError("装配标志不完整")
    return result


def dnp(row):
    if not row["inBom"] or not row["inPcb"]:
        return True
    for key, value in row["other"].items():
        if key.strip().casefold() in {"dnp", "dnf", "do not populate", "不贴装", "不装"}:
            if str(value).strip().casefold() not in {"0", "no", "false", "否"}:
                return True
    return False


def bom_csv(path, rows):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["Designator", *PROPS, "Footprint", "DNP", "Quantity"])
        for row in rows:
            writer.writerow([row["ref"], *(row["fields"][k] for k in PROPS),
                             row["footprint"], dnp(row), 1])


def capture(folder, state):
    folder.mkdir()
    save(folder / "state.json", state.model_dump(mode="json"))
    save(folder / "netlist.json", state.netlist)
    save(folder / "checks.json", {"erc": state.erc, "drc": state.drc})
    sch, pcb = refs(state.sch), refs(state.pcb)
    components = state.netlist["components"]
    if not components or len({r["unique"] for r in state.sch}) != len(sch):
        raise ValueError("网表或原理图 ID 不完整")
    for ref, row in sch.items():
        if row["inPcb"] and (ref not in pcb or pcb[ref]["unique"] != row["unique"]):
            raise ValueError(f"{ref} 原理图与 PCB 不匹配")
        if row["inPcb"] and components[row["unique"]]["props"]["Designator"] != ref:
            raise ValueError(f"{ref} 网表位号不匹配")
    bom_csv(folder / "bom.csv", state.sch)
    with (folder / "pick_and_place.csv").open("x", encoding="utf-8", newline="") as file:
        writer = csv.writer(file)
        keys = ("ref", "footprint", "x", "y", "rotation", "layer")
        writer.writerow(keys)
        writer.writerows([r[k] for k in keys] for r in state.pcb)


def expected_state(before, patch):
    expected = deepcopy(before)
    sch, pcb = refs(expected.sch), refs(expected.pcb)
    for edit in patch:
        ref, key = edit["designator"], edit["field"]
        props = expected.netlist["components"][sch[ref]["unique"]]["props"]
        if props[PROPS[key]] != edit["before"]:
            raise ValueError(f"{ref} 网表前值不匹配")
        props[PROPS[key]] = edit["after"]
        for row in (sch[ref], pcb[ref]):
            if row["fields"][key] != edit["before"] or dnp(row):
                raise ValueError(f"{ref} DNP 或字段前值冲突")
            row["fields"][key] = edit["after"]
    return expected


def compare(expected, actual):
    errors = []
    for kind in ("sch", "pcb"):
        left, right = refs(getattr(expected, kind)), refs(getattr(actual, kind))
        for ref in sorted(left.keys() | right.keys()):
            a, b = left.get(ref, {}), right.get(ref, {})
            if canonical(a) != canonical(b):
                changed = sorted(k for k in a.keys() | b.keys() if canonical(a.get(k)) != canonical(b.get(k)))
                errors.append(f"{kind}/{ref} 差异 {changed}")
    if canonical(expected.netlist) != canonical(actual.netlist):
        errors.append("网表与已批准的补丁不一致")
    checks = {}
    for kind in ("erc", "drc"):
        a, b = getattr(expected, kind), getattr(actual, kind)
        new = Counter(map(canonical, b)) - Counter(map(canonical, a))
        checks[kind] = dict(before=len(a), after=len(b), delta=len(b) - len(a), added=sum(new.values()))
        if new:
            errors.append(f"{kind} 新增问题 {sum(new.values())} 条")
    return dict(differences=errors, checks=checks)
