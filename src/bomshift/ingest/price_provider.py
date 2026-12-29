"""报价来源仅限用户文件或经授权的嘉立创/立创官方开放平台 API。

后续 API 适配器需保留真实采集时间、来源与原始精度。禁止违规爬取或让模型生成价格。
"""
import os
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from bomshift.ingest.catalog_importer import import_catalog
from bomshift.ingest.passive_defaults import apply_defaults, confidence, default_fields
from bomshift.schemas import CatalogSnapshot, SourceType


class PriceProvider(ABC):
    @abstractmethod
    def snapshot(self) -> CatalogSnapshot:
        """取得一份有来源和采集时间的人民币报价快照，缺证字段留空。"""


@dataclass(frozen=True)
class FileSnapshotProvider(PriceProvider):
    path: str | Path
    captured_at: str | None = None

    def snapshot(self) -> CatalogSnapshot:
        return import_catalog(self.path, captured_at=self.captured_at)


_BRAND_TOKEN = re.compile(r"[0-9A-Za-z\u3400-\u4dbf\u4e00-\u9fff]+")
# 法律后缀与通用行业词不能证明厂商相同，也不应单独触发冲突。
_GENERIC_BRAND_TOKENS = frozenset({
    "co", "company", "corp", "corporation", "ltd", "limited", "inc", "incorporated",
    "llc", "plc", "gmbh", "sa", "ag", "kg", "bv", "nv", "srl", "spa", "pte", "pty",
    "group", "holdings", "holding", "international", "industries", "industry",
    "electronics", "electronic", "elec", "electric", "electrical", "electro",
    "mechanics", "mechanical", "technology", "technologies", "tech",
    "semiconductor", "semiconductors", "semi", "systems", "system",
    "components", "component", "solutions", "manufacturing", "mfg",
    "products", "devices", "device", "microelectronics", "microelectronic",
})


def _brand_words(name: str) -> list[str]:
    """把括号内外、以空白或标点分隔的字母/数字/CJK 连续词都切成候选 token。"""
    return _BRAND_TOKEN.findall(name.casefold())


def brands_match(a: str, b: str) -> bool:
    """判断两个厂商标注是否指向同一厂商。

    大小写不敏感；括号内外的名称都参与比较；忽略法律后缀和通用行业词。
    名称归一化后完全相同，或双方存在任一长度不少于 3 的有信息 token 相同，
    即视为同一厂商。不建立中英文别名映射，仅依赖共享的英文/数字 token。
    """
    if not a or not b:
        return False
    words_a = _brand_words(a)
    words_b = _brand_words(b)
    if "".join(words_a) == "".join(words_b):
        return True
    tokens_a = {w for w in words_a if len(w) >= 3 and w not in _GENERIC_BRAND_TOKENS}
    tokens_b = {w for w in words_b if len(w) >= 3 and w not in _GENERIC_BRAND_TOKENS}
    return bool(tokens_a & tokens_b)


def overlay_prices(base: CatalogSnapshot, quote: CatalogSnapshot, *, eval_clock=None,
                   allow_unpriced=()) -> CatalogSnapshot:
    """按料号叠加报价。保留工程规格，禁止用冲突身份的低价覆盖原件。"""
    if eval_clock and max(base.captured_at, quote.captured_at) > eval_clock:
        raise ValueError("报价晚于工程评估时间")
    unpriced_ok = {str(code).upper() for code in allow_unpriced}
    parts = {p.lcsc: p for p in base.parts}
    for row in quote.parts:
        old = parts.get(row.lcsc)
        if old is None:
            parts[row.lcsc] = apply_defaults(row)
            continue
        if (old.mpn != row.mpn or not brands_match(old.manufacturer, row.manufacturer)
                or row.category not in ("unknown", old.category)):
            raise ValueError(f"{row.lcsc} 型号、品牌或类别与工程快照不符")
        defaults = default_fields(old)
        row_defaults = default_fields(row)
        evidence = {}
        for key in ("footprint", "pin_map", "pin_count", "eol_status", "pads", "default_mux",
                    "exposed_pad", "internal_shorts", "pin1_mark", "tape_rotation_deg", "tape_length_mm"):
            value = getattr(row, key)
            if value is None or key in row_defaults:
                continue
            if key == "eol_status":
                if value == "UNKNOWN" and old.eol_status:
                    continue
                if old.eol_status in (None, "UNKNOWN", value):
                    evidence[key] = value
                    evidence["eol_source"] = row.eol_source or old.eol_source
                    continue
            if key not in defaults and getattr(old, key) is not None and value != getattr(old, key):
                raise ValueError(f"{row.lcsc} {key} 与工程快照不符，请先核实")
            evidence[key] = value
        specs = old.specs.model_dump()
        for key, value in row.specs.model_dump(exclude_none=True).items():
            if specs[key] is not None and value != specs[key]:
                raise ValueError(f"{row.lcsc} {key} 与工程快照不符，请先核实")
            specs[key] = value
        fields = ("library_tier", "reel_qty", "price_tiers")
        updates = {k: getattr(row, k) for k in fields if getattr(row, k) is not None}
        if defaults:
            # 先撤销推定项再按合并后的真实引脚重新计算，避免多脚/极性覆盖后遗留默认值。
            updates.update(dict.fromkeys(defaults))
            updates["param_confidence"] = confidence(old, set())
        updates.update(evidence, specs=specs, moq=row.moq, mpq=row.mpq, stock=row.stock)
        if not row.price_tiers:
            if row.lcsc.upper() in unpriced_ok:
                updates["price_tiers"] = None
            else:
                raise ValueError(f"{row.lcsc} 缺少价格")
        parts[row.lcsc] = apply_defaults(type(old).model_validate(old.model_dump() | updates))
    # 部分更新不延长其余工程证据的有效期，也不将演示数据升级为实价。
    source = SourceType.DEMO_SYNTHETIC if base.source_type == SourceType.DEMO_SYNTHETIC else quote.source_type
    return CatalogSnapshot(snapshot_id=f"{base.snapshot_id}+{quote.snapshot_id}", source_type=source,
                           captured_at=min(base.captured_at, quote.captured_at), currency="CNY",
                           parts=tuple(parts.values()))


class OfficialPartsProvider(PriceProvider):
    """只预留授权接口，凭据齐全后仍需对接官方签名和报价响应。"""
    credentials: tuple[str, ...] = ()

    def snapshot(self) -> CatalogSnapshot:
        missing = [key for key in self.credentials if not os.getenv(key)]
        reason = "未配置 " + ", ".join(missing) if missing else "官方签名和报价接口尚未接通"
        raise RuntimeError(reason + "，请使用基础库扫雷或粘贴/导入官网报价")


class JLCPCBOfficialProvider(OfficialPartsProvider):
    """api.jlcpcb.com Components API，待按官方授权范围接入。"""
    credentials = ("JLC_API_APP_ID", "JLC_API_SECRET")


class LCSCOfficialProvider(OfficialPartsProvider):
    """LCSC Open API，待按官方规范用密钥签名请求并核验响应。"""
    credentials = ("LCSC_API_KEY", "LCSC_API_SECRET")
