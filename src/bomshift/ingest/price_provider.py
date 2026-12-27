"""报价来源仅限用户文件或经授权的嘉立创/立创官方开放平台 API。

后续 API 适配器需保留真实采集时间、来源与原始精度。禁止违规爬取或让模型生成价格。
"""
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from pathlib import Path

from bomshift.ingest.catalog_importer import import_catalog
from bomshift.ingest.passive_defaults import confidence, default_fields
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


def overlay_prices(base: CatalogSnapshot, quote: CatalogSnapshot, *, eval_clock=None) -> CatalogSnapshot:
    """按料号叠加报价。保留工程规格，禁止用冲突身份的低价覆盖原件。"""
    if eval_clock and max(base.captured_at, quote.captured_at) > eval_clock:
        raise ValueError("报价晚于工程评估时间")
    parts = {p.lcsc: p for p in base.parts}
    for row in quote.parts:
        old = parts.get(row.lcsc)
        if old is None:
            parts[row.lcsc] = row
            continue
        if (old.mpn != row.mpn or old.manufacturer != row.manufacturer
                or row.category not in ("unknown", old.category)):
            raise ValueError(f"{row.lcsc} 型号、品牌或类别与工程快照不符")
        defaults = default_fields(old)
        evidence = {}
        for key in ("footprint", "pin_map", "pin_count", "eol_status", "pads", "default_mux",
                    "exposed_pad", "internal_shorts", "pin1_mark", "tape_rotation_deg", "tape_length_mm"):
            value = getattr(row, key)
            if value is None:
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
            updates["param_confidence"] = confidence(old, defaults - evidence.keys())
        updates.update(evidence, specs=specs, moq=row.moq, mpq=row.mpq, stock=row.stock)
        if not row.price_tiers:
            raise ValueError(f"{row.lcsc} 缺少价格")
        parts[row.lcsc] = type(old).model_validate(old.model_dump() | updates)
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
