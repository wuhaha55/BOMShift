// 固定的嘉立创 API 适配器。仅接收 Python 生成的结构化操作，不执行外部代码。
const {action, edits = []} = __CLI__.args;
if (!["read", "apply"].includes(action)) throw Error("unsupported operation");
const ed = eda.dmt_EditorControl;
if (await eda.dmt_Project.getReadyState() === "notLoaded" ||
    !await eda.dmt_Project.waitForReady(undefined, 60000)) throw Error("project not ready");
const boards = await eda.dmt_Board.getAllBoardsInfo();
if (boards.length !== 1 || !boards[0].pcb?.uuid || !boards[0].schematic?.page?.length)
    throw Error("one board with schematic and PCB required");
const board = boards[0];
const result = {sch: [], pcb: [], erc: [], drc: [], written: []};
const documents = board.schematic.page.map(page => ["sch", page.uuid]);
documents.push(["pcb", board.pcb.uuid]);
for (const [kind, uuid] of documents) {
    const tab = await ed.openDocument(uuid);
    if (!tab || !await ed.activateDocument(tab) || !await ed.waitForDocumentReady(tab, 30000))
        throw Error("document not ready: " + uuid);
    const sch = kind === "sch";
    const items = await (sch ? eda.sch_PrimitiveComponent : eda.pcb_PrimitiveComponent).getAll();
    let dirty = false;
    for (const item of items) {
        const ref = item.getState_Designator();
        if (!ref) continue;
        const attrs = item.getState_OtherProperty() || {};
        const fp = item.getState_Footprint();
        const fields = {
            "LCSC Part #": item.getState_SupplierId() ?? "",
            "MPN": item.getState_ManufacturerId() ?? "",
            "Value": attrs.Value ?? ""
        };
        if (action === "apply") {
            const patch = edits.filter(e => e.designator === ref);
            for (const e of patch) {
                if (!Object.hasOwn(fields, e.field) || fields[e.field] !== e.before ||
                    typeof e.after !== "string" || !e.after) throw Error("precondition failed: " + ref);
                if (e.field === "MPN") item.setState_ManufacturerId(e.after);
                if (e.field === "LCSC Part #") item.setState_SupplierId(e.after);
                if (e.field === "Value") item.setState_OtherProperty({...attrs, Value: e.after});
            }
            if (patch.length) {
                if (!await item.done()) throw Error("modify failed: " + ref);
                result.written.push([kind, ref]);
                dirty = true;
            }
            continue;
        }
        const {Value, ...other} = attrs;
        result[kind].push({
            ref, fields, document: uuid, id: item.getState_PrimitiveId(), unique: item.getState_UniqueId(),
            footprint: fp?.name ?? "", footprintId: fp?.uuid ?? "", manufacturer: item.getState_Manufacturer(),
            name: item.getState_Name(), supplier: item.getState_Supplier(), other,
            inBom: item.getState_AddIntoBom(), inPcb: sch ? item.getState_AddIntoPcb() : true,
            x: item.getState_X(), y: item.getState_Y(), rotation: item.getState_Rotation(),
            layer: sch ? null : item.getState_Layer()
        });
    }
    if (dirty && !await (sch ? eda.sch_Document : eda.pcb_Document).save())
        throw Error("save failed: " + uuid);
    if (action !== "read") continue;
    if (sch) {
        if (!result.netlist) result.netlist = JSON.parse(await eda.sch_Netlist.getNetlist("JLCEDA"));
        const issues = await eda.sch_Drc.check(true, false, true);
        if (!Array.isArray(issues)) throw Error("incomplete ERC");
        result.erc.push(...issues);
    } else if (!sch) {
        const check = await eda.pcb_Drc.checkDetailed();
        if (!["passed", "failed"].includes(check.state) || !Array.isArray(check.violations) ||
            check.violations.length !== check.totalCount) throw Error("incomplete PCB DRC");
        result.drc = check.violations.map(({globalIndex, ...rule}) => rule);
    }
}
return action === "read" ? result : {written: result.written};
