"""商城生命周期信号。库存、价格和未提及停产都不能证明在售。"""
import re


def detect_eol_status(text):
    text = re.sub(r"\bnot\s+(?:discontinued|obsolete)\b", "", text or "", flags=re.I)
    if re.search(r"(?<![不未非])停[产售]|\b(?:discontinued|obsolete|EOL)\b", text, re.I):
        return "EOL"
    if re.search(r"\bNRND\b|不推荐用于新设计", text, re.I):
        return "NRND"
    return None


def _status(cycle):
    token = re.sub(r"[\s-]+", "_", str(cycle or "").strip().upper())
    return {
        "NORMAL": "ACTIVE", "ACTIVE": "ACTIVE", "在售": "ACTIVE", "正常在售": "ACTIVE",
        "EOL": "EOL", "DISCONTINUED": "EOL", "停产": "EOL", "停售": "EOL",
        "OBSOLETE": "OBSOLETE", "NRND": "NRND", "LAST_TIME_BUY": "LAST_TIME_BUY",
        "UNKNOWN": "UNKNOWN",
    }.get(token)


def lifecycle_status(cycle, description, *, declared=None):
    """productCycle 只认明确的状态值，商品名中的停产警示优先于 normal。"""
    status = _status(cycle)
    if declared:
        explicit = _status(declared)
        if not explicit:
            raise ValueError("生命周期不明确")
        if status in (None, "UNKNOWN"):
            status = explicit
        elif explicit not in (status, "UNKNOWN"):
            raise ValueError("生命周期与 productCycle 冲突")
    if status in ("EOL", "OBSOLETE"):
        return status
    return detect_eol_status(description) or status
