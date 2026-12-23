"""模拟官方 CLI 的 JSON 通道，离线跑完整事务和独立重开。"""

from copy import deepcopy
import json
from pathlib import Path

import pytest

from bomshift.cli import main
from bomshift.ingest.lceda_bridge import BridgeError, LcedaBridge
from bomshift.writeback.mode_a import execute
from bomshift.writeback.sandbox import Sandbox, fingerprint, manifest, save


DEMO = Path(__file__).resolve().parents[1] / "examples/mode_a/plan.json"


def sample():
    sch = [dict(ref=ref, unique=ref, id=ref, footprint="R0201", footprintId="0201",
                fields={"LCSC Part #": "C2107912", "MPN": "CR0201-FW-4701GLF", "Value": "4.7kΩ"},
                manufacturer="BOURNS", supplier="LCSC", other={}, inBom=ref != "R99", inPcb=True)
           for ref in ("R1", "R99")]
    pcb = [dict(deepcopy(row), x=idx, y=2, layer=1, rotation=0) for idx, row in enumerate(sch)]
    components = {r["ref"]: dict(props={"Designator": r["ref"], "Supplier Part": "C2107912",
                                       "Manufacturer Part": "CR0201-FW-4701GLF", "Value": "4.7kΩ"},
                                  pinInfoMap={"1": {"net": "GND"}, "2": {"net": "VCC"}})
                  for r in sch}
    return dict(sch=sch, pcb=pcb, netlist=dict(components=components), erc=[], drc=[{"rule": "existing"}])


class Client:
    def __init__(self, tmp):
        self.project = tmp / "source/board.eprj3"
        self.project.parent.mkdir()
        save(self.project, sample())
        self.variant = self.project.with_suffix(".evar")
        self.variant.write_bytes(b"assembly")
        self.original = manifest(self.project.parent)
        self.plan = json.loads(DEMO.read_bytes())
        self.plan["source_sha256"] = fingerprint(self.original)
        self.output = tmp / "work"
        self.opened, self.closed, self.writes = [], [], []
        self.fault = None

    def send(self, args):
        if args == ("doctor",):
            value = dict(connected=True, versionMatch=True, resultChannel=True, bridgeVersion="4.1.70")
        elif args[0] == "open":
            assert args[1] == "--path" and args[3:] == ("--headless", "true")
            self.path = Path(args[2])
            assert self.path.parent.name == "copy" and self.path != self.project
            if not self.opened:
                assert manifest(self.path.parent) == self.original
            self.opened.append(str(len(self.opened) + 1))
            value = dict(sessionId=self.opened[-1], path=args[2], headless=True)
        elif args[0] == "invoke":
            assert args[2] == self.opened[-1] and Path(args[4]).name == "client.js"
            request = json.loads(args[6])
            state = json.loads(self.path.read_bytes())
            if request["action"] == "read":
                value = state
            else:
                self.writes.append(request)
                names = {"MPN": "Manufacturer Part", "LCSC Part #": "Supplier Part", "Value": "Value"}
                for e in request["edits"]:
                    assert e["designator"] == "R1"
                    key = e["field"]
                    for side in ("sch", "pcb"):
                        state[side][0]["fields"][key] = e["after"]
                    state["netlist"]["components"]["R1"]["props"][names[key]] = e["after"]
                if self.fault:
                    self.fault(self.path, state)
                save(self.path, state)
                value = {"written": [["sch", "R1"], ["pcb", "R1"]]}
        else:
            assert args == ("session", "close", "--session", self.opened[-1], "--destroy", "true")
            self.closed.append(args[3])
            value = dict(sessionId=args[3], status="closed")
        return 0, json.dumps({"ok": True, "value": value})

    def run(self, *, apply=True):
        path = self.output.parent / "plan.json"
        save(path, self.plan)
        result = execute(self.project, self.output, plan=path if apply else None,
                         apply=apply, bridge=LcedaBridge(self.send))
        assert self.original == manifest(self.project.parent) and result["source_unchanged"]
        assert self.opened == self.closed
        folder = Path(result["run"])
        assert manifest(folder / "backup") == self.original
        assert json.loads((folder / "verification.json").read_bytes()) == result
        return result, folder


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr("bomshift.ingest.lceda_bridge.time.sleep", lambda _: None)
    return Client(tmp_path)


def test_export_only(client):
    result, folder = client.run(apply=False)
    assert result["status"] == "EXPORTED"
    assert client.opened == ["1"] and not client.writes
    for name in ("bom.csv", "pick_and_place.csv", "netlist.json", "checks.json"):
        assert (folder / "before" / name).is_file()


def test_apply_and_reopen(client):
    client.plan["values"] = {"R1": "4700Ω"}
    result, folder = client.run()
    assert result["status"] == "VERIFIED", result
    assert result["checks"]["drc"] == {"before": 1, "after": 1, "delta": 0, "added": 0}
    assert client.opened == ["1", "2"] and len(client.writes) == 1
    edits = json.loads((folder / "patch.json").read_bytes())
    assert {e["field"] for e in edits} == {"LCSC Part #", "MPN", "Value"}
    assert all(e["designator"] == "R1" for e in edits)
    assert (folder / "after/netlist.json").is_file()


@pytest.mark.parametrize("fault", [
    lambda p, s: s["sch"][1]["fields"].update(Value="1K"),
    lambda p, s: s["pcb"][1].update(inBom=True),
    lambda p, s: s["pcb"][0].update(x=999),
    lambda p, s: s["sch"][0]["fields"].update(MPN="not saved"),
    lambda p, s: s["sch"].pop(),
    lambda p, s: s["netlist"]["components"]["R99"]["pinInfoMap"]["1"].update(net="VCC"),
    lambda p, s: s["erc"].append({"severity": "Error"}),
    lambda p, s: s.update(drc=[{"rule": "different"}]),
    lambda p, s: p.with_suffix(".evar").write_bytes(b"other"),
    lambda p, s: (_ for _ in ()).throw(TimeoutError("save timeout")),
])
def test_unauthorized_change_or_timeout_rolls_back(client, fault):
    client.fault = fault
    result, folder = client.run()
    assert client.writes and result["status"] == "ROLLED_BACK", result
    assert manifest(folder / "copy") == client.original
    assert (folder / "failed").is_dir() and (folder / "patch.json").is_file()


@pytest.mark.parametrize("fault", ["locked", "stale", "no_pins", "eco", "bad_value", "wrong_mpn"])
def test_cannot_override_gates(client, fault):
    cfg = client.plan["constraints"]
    old, candidate = client.plan["catalog"]["parts"]
    if fault == "locked":
        cfg["locked_refs"] = ["R1"]
    elif fault == "stale":
        cfg["eval_clock"] = "2028-01-01T00:00:00+08:00"
    elif fault == "no_pins":
        candidate.pop("pin_map")
    elif fault == "eco":
        candidate["footprint"] = "0402"
        cfg["allow_pkg_change"] = True
    elif fault == "wrong_mpn":
        old["mpn"] = "unrelated"
    else:
        client.plan["values"] = {"R1": "10M"}
    result, folder = client.run()
    assert not client.writes and result["status"] == "ROLLED_BACK"
    if fault == "eco":
        assert json.loads((folder / "ECO_PROPOSAL.json").read_bytes())["automatic_writeback"] is False


def test_nested_hash_and_overlap(client):
    client.variant.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        client.run()
    assert not client.opened
    with pytest.raises(ValueError, match="重叠"):
        Sandbox(client.project, client.project.parent / "out")


def test_directory_handle_blocks_rename(client, monkeypatch):
    original = Path.rename

    def locked(path, target):
        if path.name == "copy":
            raise PermissionError("folder watcher")
        return original(path, target)

    monkeypatch.setattr(Path, "rename", locked)
    client.fault = lambda p, s: s["pcb"][1].update(x=-10)
    result, folder = client.run()
    assert result["status"] == "ROLLED_BACK" and manifest(folder / "copy") == client.original
    assert manifest(folder / "failed") != client.original


@pytest.mark.parametrize("problem", ["dnp", "lock", "pin", "mpn"])
def test_project_evidence_overrides_plan(client, problem):
    state = sample()
    if problem == "pin":
        state["netlist"]["components"]["R1"]["pinInfoMap"].pop("1")
    elif problem == "mpn":
        state["pcb"][0]["fields"]["MPN"] = "wrong"
    else:
        state["sch"][0]["other"]["DNP" if problem == "dnp" else "ProtectedLock"] = "yes"
    save(client.project, state)
    client.original = manifest(client.project.parent)
    client.plan["source_sha256"] = fingerprint(client.original)
    result, _ = client.run()
    assert result["status"] == "ROLLED_BACK" and not client.writes


def test_approval_in_plan_is_forbidden(client):
    client.plan["verdict"] = "APPROVED_CANDIDATE"
    with pytest.raises(ValueError, match="verdict"):
        client.run()
    assert not client.opened


def test_retry_only_before_writes(client, monkeypatch):
    send = client.send
    delayed = []

    def startup(args):
        if args[0] == "invoke" and not delayed:
            delayed.append(True)
            return 1, '{"ok":false,"error":{"message":"project not ready"}}'
        return send(args)

    monkeypatch.setattr(client, "send", startup)
    record, _ = client.run()
    assert delayed and record["status"] == "VERIFIED" and len(client.writes) == 1


def test_requires_explicit_apply(client):
    with pytest.raises(SystemExit) as exc:
        main(["verify-writeback", "--project", str(client.project), "--plan", str(DEMO),
              "--copy-dir", str(client.output)])
    assert exc.value.code == 2 and not client.output.exists()
    with pytest.raises(ValueError, match="--apply"):
        execute(client.project, client.output, plan=DEMO)


@pytest.mark.parametrize("reply", [(127, ""), (0, "malformed"), (1, '{"ok":false}'),
    (0, '{"ok":true,"value":{"connected":false}}'),
    (0, '{"ok":true,"value":{"connected":true,"versionMatch":true,"resultChannel":true,"bridgeVersion":"4.1.69"}}')])
def test_doctor_fails_closed(client, reply):
    with pytest.raises(BridgeError, match="模式 B"):
        execute(client.project, client.output, bridge=LcedaBridge(lambda args: reply))
    assert not client.output.exists()
