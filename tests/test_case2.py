"""Case 2，DEMO_SYNTHETIC。运行真实 CSV → 归一化 → 快照 → 门禁路径。"""

import json
from pathlib import Path

import pytest

from bomshift.gates.engine import Constraints, GateEngine
from bomshift.ingest.csv_parser import parse_csv
from bomshift.schemas import CatalogSnapshot, DecisionEnvelope, SourceType, Verdict

CASE = Path(__file__).resolve().parents[1] / "examples/case2_trap_rejection"


@pytest.fixture(scope="module")
def results():
    bom = parse_csv(CASE / "bom.csv")
    assert len(bom.parts) == 13 and not bom.issues
    catalog = CatalogSnapshot.model_validate_json((CASE / "catalog_demo_v1.json").read_bytes())
    cfg = Constraints.model_validate_json((CASE / "constraints.json").read_bytes())
    plan = json.loads((CASE / "replacements.json").read_bytes())
    engine = GateEngine(catalog)
    decisions = engine.evaluate(bom, plan, cfg)
    assert decisions == engine.evaluate(bom, dict(reversed(plan.items())), cfg)
    assert len(decisions) == len(plan) == 13
    for result in decisions:
        assert result.snapshot_ids[0] == catalog.snapshot_id
        assert result.source_types == (SourceType.DEMO_SYNTHETIC,) * 3
        assert result.snapshot_fingerprints[0] == catalog.fingerprint()
        # 无功率/电流约束、动态参数检查或跨封装改版；保险丝还不比耐压与阻容标称值。
        skipped = {"G02", "G05", "G10"}
        if result.designator == "F1":
            skipped.update(("G01", "G03"))
        assert result.checked_gates == tuple(sorted(set(engine.policy["gates"]) - skipped))
        assert DecisionEnvelope.model_validate_json(result.model_dump_json()) == result
    return {item.designator: item for item in decisions}


@pytest.mark.parametrize(("ref", "gate", "line"), [
    pytest.param("C1", "G01", 2, id="G01-10V-vs-25V"),
    pytest.param("C2", "G04", 3, id="G04-Y5V-vs-X7R"),
    pytest.param("C3", "G21", 4, id="G21-10uF-missing-voltage"),
    pytest.param("C4", "G15", 5, id="G15-cheap-EOL"),
    pytest.param("F1", "G18", 6, id="G18-locked-fuse"),
])
def test_five_traps(results, ref, gate, line):
    result = results[ref]
    assert result.source_line == line
    assert not result.all_gates_passed and result.benefit is None
    assert any(reason.startswith(gate) for reason in result.reasons)
    if ref == "C3":
        assert result.verdict == Verdict.INSUFFICIENT_EVIDENCE
        assert not result.rejected_gates and "G21" in result.insufficient_gates
        assert result.missing_fields == ("voltage_rating_v",)
        assert "voltage_rating_v" in result.next_action
        assert result.field_provenance["dielectric"] == "SNAPSHOT"
        assert result.field_provenance["voltage_rating_v"] == "UNKNOWN"
    else:
        assert result.verdict == Verdict.REJECTED
        assert result.rejected_gates == (gate,)
        assert not result.insufficient_gates and not result.review_gates


def test_only_normal_references_approved(results):
    approved = {ref for ref, result in results.items() if result.verdict == Verdict.APPROVED_CANDIDATE}
    assert approved == {f"C{i}" for i in range(5, 13)}
    assert all(results[ref].benefit == "risk" for ref in approved)
    assert sum(x.verdict == Verdict.REJECTED for x in results.values()) == 4
    assert sum(x.verdict == Verdict.INSUFFICIENT_EVIDENCE for x in results.values()) == 1
