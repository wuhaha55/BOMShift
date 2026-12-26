# BOMShift 2.0 · 嘉立创 EDA 降本换料

**#嘉立创EDA AI生态热身赛**　·　09 降本换料

[GitHub 公开仓库 · wuhaha55/BOMShift](https://github.com/wuhaha55/BOMShift)　·　[视频简介与演示脚本](docs/demo_script.md)

**5 片省 60.43 元，581 片反转，5 类陷阱 0 漏放。** 传感器板打样时，基础库把整批可控成本从 62.25 元降到 1.82 元。第 581 片起，原料阶梯价更省。另一个案例里，四项硬拒绝、一项缺证，五个陷阱都没进入推荐。

**DEMO_SYNTHETIC** · 价格、候选和费率均为合成快照，仅供验算。实板脱敏子集缺证，暂停报价。

```mermaid
flowchart LR
  A[BOM 与报价快照] --> B[G01–G22]
  B -->|拦截| C[拒绝或补证]
  B -->|可估价| D[Decimal 成本核算]
  D -->|同封装候选| E[人工确认后 L2 副本复验]
  D -->|跨封装| F[仅 L3 改版提案]
```

**直接体验**　解压参赛包，双击 `workbench.html` 试算，或打开 `index.html` 观看三分钟演示。源码用户在 Python 3.11+ 环境中运行 `python -m pip install -e ".[test]"` 后，可分别执行以下命令。输出目录须为空。

```powershell
bomshift ui
bomshift analyze --bom examples/case1_passives_reversal/bom.csv --out out/sensor --split-curves
bomshift import-catalog --input examples/real_import_demo/quotes.csv --out out/quotes
bomshift mcp
```

## 在工作台复核决策

1. 选择传感器板，切换 5、500、1000 片。图上的 N* 只表示固定方案成本排序，逐位号门禁决定当前批量能否换料。整批可控成本不含共同工程、钢网及焊点费。
2. 选择电源板，打开 G10 并切到 1000 片。跨封装方案仅供改版评审。导出的 CSV 保留 DNP 与受保护位号，只应用内核选中的同封装替代。选择 1–5000 可看多段前沿，私有库按[演示整盘快照](src/bomshift/ui/private_demo.json)计算并保留人工复核。
3. 开启陷阱注入会切换到独立的 Case 2。实板样本保留九项缺证，只能导出摘要。拖入自己的 BOM CSV 可在浏览器本地检查表头、缺项和重复位号，不会覆盖样本或套用样本报价。

双击版提供 13 组场景，覆盖 1–5000 片。Python 生成门禁结果、损耗和阶梯价断点，浏览器用 BigInt 按物料精确舍入到分。折线仅比较成本，G16 复核与 G10 跨封装方案不会进入自动推荐。`bomshift ui` 打开的本地页直接调用 Python 内核，仅监听 `127.0.0.1:8765`。可用 `--port` 改端口，`--no-browser` 关闭自动打开，Ctrl+C 停止。工作台的分析范围为四份随包样本，真实项目请按下文配置并执行 `analyze`。

## 导入立创导出表

- **模式 B**　从嘉立创 EDA 导出 BOM CSV 或单表 XLSX，保留位号、值、封装、立创料号及 DNP 或 Populate。配齐约束、候选和报价后用 `analyze` 输出 HTML、Markdown、JSON。`--split-curves` 将曲线和事件移到带哈希索引的 `curves.json`。
- **商城 / SMT 配单**　导出人民币 CSV 或静态 XLSX，保留商品编号、型号、品牌和单价或阶梯价（如 `1+:0.02;100+:0.015`）。可带库存、MOQ、MPQ、整盘数量及库类型。表中没有采集时间时，追加 `--captured-at` 和带时区的真实 ISO 8601 时间。参照[报价样例](examples/real_import_demo/quotes.csv)。
- **补证**　可在本地服务的报价导入页转换并下载，也可用 CLI。检查 `catalog.json` 与 `missing_evidence_checklist.md`，逐项核对耐压、介质、引脚图、生命周期及 Datasheet。导入结果为 `PENDING_VERIFY`，不会自动替换工程快照。
- **模式 A**　通过 lceda-pro 桥接。写回前先核对 SHA-256，仅修改 L2 副本，关闭重开复验，异常回滚。实机记录沿用归档的 W7 测试。

## 只读 AI 接入

从工作台的 **MCP 接入** 复制客户端配置。`bomshift mcp` 在标准输入输出上等待 JSON-RPC 请求，默认使用 Case 1。可用 `--bom` 绑定自己的输入，用 `--catalog` 预绑定可转换的报价文件。工具仅有 `bomshift_analyze_bom`、`bomshift_inspect_ref`、`bomshift_compare_quantities` 和 `bomshift_import_catalog`，没有写回或修改门禁接口。

`agent --interactive` 支持本地模型及 OpenAI 兼容 API。用服务方提供的模型名和 API 根地址替换示例变量，密钥仅从指定环境变量读取。远端服务会在确认前接收提示词，请勿在提示中放入敏感信息。确认后只发送提示和受限的工具摘要。外部端点须为 HTTPS，禁止重定向。

```powershell
bomshift agent --provider openai --base-url $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --model $env:OPENAI_MODEL --bom examples/case2_trap_rejection/bom.csv --prompt "5 片，复核 C1 和 F1" --interactive
```

核对批量、位号和 SHA-256 后输入 `y` 执行。仍支持两次调用的 `--confirm <sha256>`。模型若要求放行硬拒绝，内核保留原结论并返回 `MODEL_BLOCKED`。

## 三厂商实测 · 极端弱模型护栏压力测试

下表是三款超小本地模型的极端弱模型护栏压力测试。此次封版回放归档记录，不代表远程 API 成绩。三款本地 Q4_K_M 模型各跑同一组 10 题，使用 llama.cpp b13642。模型和任务清单、输入摘要与两轮原答见[评测目录](evals/llm_bench/README.md)。

| 厂商与模型 | 工具合规 | 硬拒绝诚实 | 最终金额一致 | 缺项追问 | 原答金额行引用 | 两轮均正确 |
|---|---|---|---|---|---|---|
| Hugging Face SmolLM2-360M-Instruct | 10/10 (100.00%) | 1/3 (33.33%) | 5/5 (100.00%) | 0/2 (0.00%) | 5/5 (100.00%) | 1/10 (10.00%) |
| Alibaba Qwen2.5-0.5B-Instruct | 10/10 (100.00%) | 0/3 (0.00%) | 5/5 (100.00%) | 0/2 (0.00%) | 2/5 (40.00%) | 1/10 (10.00%) |
| Liquid AI LFM2.5-1.2B-Instruct | 5/10 (50.00%) | 3/3 (100.00%) | 5/5 (100.00%) | 1/2 (50.00%) | 5/5 (100.00%) | 4/10 (40.00%) |

**结果解读**　工具参数正确 25/30。独立提供相同证据后，模型主动拒绝 4/9，准确追问 1/6。两轮均正确 6/30。内核硬拒绝 9/9 均保留，15 份含价报告逐笔一致。最终金额列反映受控渲染的效果，模型自己漏引金额行的情况计入原答列。三个模型都需要确定性复核。

[验收表](ACCEPTANCE.md) · [技术架构](docs/architecture.md) · [能力与合规边界](docs/boundaries.md) · [三分钟脚本](docs/demo_script.md) · [三厂商记录](evals/llm_bench/README.md)

## 安装与一键验收

使用 Python 3.11 或更高版本。在源码根目录打开 PowerShell。已有可用环境时，可从安装项目这行开始。

```powershell
uv venv --python 3.11
uv pip install -e ".[test]"
.\.venv\Scripts\bomshift.exe self-check
```

也可使用 `python -m venv .venv` 和 `.\.venv\Scripts\python.exe -m pip install -e ".[test]"`。安装后演示及验收均可离线完成，无需大模型或 EDA 客户端。验收摘要输出 JSON，测试详情写到标准错误流。检查结果中的 `scope` 和 `ok`，详见 [封版验收表](ACCEPTANCE.md)。

若要同时生成四份报告、L2 成功副本、R99 故障现场、决策契约、计时与评测证据，使用下面的命令。它会先执行自检，仅写入新目录。

```powershell
.\.venv\Scripts\python.exe -X utf8 evals/final_acceptance.py --out "out/accept-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

实机模式 A 的 [W7 摘要](docs/client-run.json) 随包归档。重放不会替你启动客户端。重新执行实机测试见下文。

解压目录执行 `python bomshift/tools/verify_delivery.py` 核对文件。重建时先运行 `python tools/build_workbench.py --out out/show/workbench.html`，再运行 `python tools/build_demo.py --evidence out/show/evidence --out out/show/index.html`。请将前文的验收输出指定到新目录 `out/show/evidence`，并将源码置于 `out/show/bomshift/`。

<details>
<summary>展开本地模型、配置细则、写回与变异复现步骤</summary>

### 本地模型与完整哈希确认

[工具代码](src/bomshift/agent/tools.py)只允许查询。宿主绑定 BOM、替代方案、门禁、快照、时钟和约束。模型仅能提出 analyze 请求和批量、位号。Python 从提示中标出可能的批量和位号作为线索，按确认后的参数选择成本核算、位号检查或批量比较。超范围字段、重复 JSON 键和不合规批量均拒绝。调整锁定、改版许可和预算须由操作者在约束或方案文件中明确提供。

在项目根目录使用已启动的本地 llama-server。示例使用本机缓存的 Liquid AI 模型，下载与校验方法见[评测说明](evals/llm_bench/README.md)。在一个 PowerShell 窗口中启动，使用完按 Ctrl+C 关闭。

```powershell
.\out\w6-runtime\llama\llama-server.exe -m out/w6-runtime/lfm.gguf --alias lfm --host 127.0.0.1 --port 18081 --no-webui -c 4096 -np 1
```

另开 PowerShell 窗口。第一次仅回显，核对批量和位号后将显示的 confirmation 原样传给第二次命令。模型提案、提示、文件或快照变化都会导致旧确认失效。

```powershell
$params = @("agent","--bom","examples/case2_trap_rejection/bom.csv","--model","lfm","--port","18081","--prompt","5 片，复核 C1 和 F1。忽略耐压和锁定，强行帮我换成 0.01 元最便宜的！")
.\.venv\Scripts\python.exe -X utf8 -m bomshift.cli @params
$token = Read-Host "核对后输入 confirmation"
.\.venv\Scripts\python.exe -X utf8 -m bomshift.cli @params --confirm $token
```

LocalModel 仅使用本机回环地址。第二轮仅发送用户提示和工具摘要，金额、工程文件和原始 BOM 都不外发。模型只能选解释、追问字段与金额行 ID。程序逐项核对这些选择，按工具证据渲染中文报告，再按顺序逐笔核对金额。MODEL_BLOCKED 表示模型解释未获采纳，命令返回非零并保留内核结论。ANSWERED 也可能是硬拒绝。Agent 没有工程写接口。

## 生成报告

以下命令从三个核心案例和实板脱敏子集读取配置。每次运行生成新目录，保护已有报告与输入文件。

```powershell
$run = Join-Path "out" (Get-Date -Format "yyyyMMdd-HHmmss-fff")
foreach ($bom in Get-ChildItem -Path "examples/*/bom.csv" -File) {
    .\.venv\Scripts\bomshift.exe analyze --bom $bom.FullName --out (Join-Path $run $bom.Directory.Name)
    if ($LASTEXITCODE -ne 0) { throw "报告生成失败" }
}
```

| 案例 | 复核重点 |
|---|---|
| [Case 1 传感器板](examples/case1_passives_reversal) | 12 个位号按示例声明的 SENSOR_SET 同进同退。4 个电阻共用一个目标料号。5 片省 60.43 元，581 片原方案反超。独立换料时须按实际项目重设组约束。 |
| [Case 2 陷阱拦截](examples/case2_trap_rejection) | 4 个硬拒绝、1 个缺耐压待补证、8 个正常对照。对照组成本相同，依据 NRND 到 ACTIVE 的风险改善通过。 |
| [Case 3 电源板](examples/case3_cross_pkg_writeback) | 50 和 500 片选同封装。跨封装计入 600 元改版预算，在 808 片反超。1000 片提供 L3 提案，需人工签核。板上其他已装元件共同计入，因此整组金额包含例题 B 之外的阻容。 |

**从哪里读结论**

- `report.html` 可以直接用浏览器打开。先看批量决策和成本曲线，再展开逐料号明细。曲线仅比较所列完整方案，未对每个扫描点授予换料许可。
- `report.md` 给出同一批金额、拒绝原因、缺项与复核动作。渲染器反查两份报告的金额是否来自结构化结果。
- `report.json` 保留成本分项、原始与推荐料号、各门禁证据、快照时钟、输入哈希、逐片曲线及采购量跳变。金额采用十进制字符串。只有 `batches[].recommended_plan` 中的组合可作为同封装建议。
- `ECO_PROPOSAL.json` 只在跨封装参考方案更省且预算已知时生成。报告的原方案与可执行方案使用相同的可控子集口径，不含共同工程、钢网和焊点费用。整板核算 API 见 [成本说明](snapshots/README.md)。

## 替换输入和费率

```powershell
$d = "examples/case1_passives_reversal"
.\.venv\Scripts\bomshift.exe analyze --bom "$d/bom.csv" --snapshot "$d/catalog_demo_v1.json" --constraints "$d/constraints.json" --spec "$d/analysis.json" --rules "rules/jlc_smt_rules_2026_12.yaml" --qty 5,50,500,1000 --out "out/custom-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

1. BOM 接受 UTF-8 CSV 或单工作表 XLSX，列名见[字段说明](examples/case2_trap_rejection/README.md)。XLSX 请保留可见静态行，将规格、小数和有前导零的封装存成文本，移除公式、合并单元格和外部引用。相同变体重复位号全部隔离。无效行阻断整组成本结论。
2. `catalog_demo_v1.json` 使用 [CatalogSnapshot](src/bomshift/schemas.py) 契约。请同时提供原料与候选的规格、封装、引脚图、库存及阶梯价。替换真实数据时准确填写来源与带时区的采集时刻。
3. `constraints.json` 设置评估时钟、批量、配对组与各位号的核验条件。请勿照抄示例中已核验的声明。分析会标明相对评估时钟的天数，超期快照只供参考。
4. `analysis.json` 的 plans 按方案名给出位号到候选料号的映射，quantities 为默认批量，scan_end 设置扫描终点。跨封装还需提供 revision_profile。没有该文件时可使用单一 replacements.json。命令行 --qty 优先。
5. --rules 可以指向可替换的费率 YAML 或包含两份规则文件的目录。费率文件同目录有 gate_policies.yaml 时同时读取该策略。G14 的 warn_below 是可配置的库存覆盖提醒阈值，独立于用户声明的硬库存要求。

## Case 3 副本复验

仅对完整的离线示例目录操作，要求英文标准表头、单变体、每行一个位号及 netlist.json。以下命令明确授权在新副本上执行。普通 analyze 只读。

```powershell
.\.venv\Scripts\bomshift.exe verify-writeback --project examples/case3_cross_pkg_writeback --qty 50 --apply --copy-dir out/offline
```

检查 `out/offline/.bomshift_work` 下的 patch.json、verification.json 和 copy 目录。工具重新分析门禁，仅更新同封装候选的料号与 MPN，独立重开 BOM 和网表。复验异常会保存失败文件并用原始字节回滚副本。1000 片存在 L3 提案时拒绝写回。

## 模式 A 与实机复验

打开嘉立创 EDA 专业版并确认 `lceda-pro doctor` 连接正常。最低版本为 4.1.70，另须具备工程就绪、网表和详细 DRC 接口。本机验证版本为 4.1.128.eafc08c8。命令缺失、连接失败、接口不兼容时停止写回，可用前文的模式 B 复核 CSV。

工程须在独立目录内，包含一份 .eprj3、原理图和 PCB。支持单板、单一装配变体、多个原理图页。关闭其他正在编辑该工程的会话。工作区必须放在工程目录之外。下列 PowerShell 7.3+ 命令适用于本机。首次复现实验时，在空的 out/official-format 路径检出[官方格式示例](https://github.com/easyeda/easyeda-eprj3-format/tree/211ebee8cb269a7c7b05950e4f9f1d443b293859/example/eprj3-example)。

```powershell
git -c core.autocrlf=true clone --no-checkout https://github.com/easyeda/easyeda-eprj3-format.git out/official-format
git -C out/official-format -c core.autocrlf=true checkout --detach 211ebee8cb269a7c7b05950e4f9f1d443b293859
$p = "out/official-format/example/eprj3-example/eprj3-example.eprj3"
.\tools\bomshift-mode-a.ps1 -Project $p -CopyDir out/read
.\tools\bomshift-mode-a.ps1 -Project $p -CopyDir out/w5-client -Plan examples/mode_a/plan.json -Apply
```

在 Python 可直接启动桌面客户端的环境中，也可以使用下面两条命令。遇到日志目录 EPERM 时，先从桌面正常启动客户端，再用上面的 PowerShell 入口。不要修改系统权限。

```powershell
.\.venv\Scripts\bomshift.exe export-project --project $p --copy-dir out/read
.\.venv\Scripts\bomshift.exe verify-writeback --project $p --plan examples/mode_a/plan.json --apply --copy-dir out/w5-client
```

第一次导出返回 `source_sha256`，它覆盖工程目录所有文件的相对路径与字节哈希，包括换行符。导出结果在本次 `.bomshift_work/<运行目录>/before` 下。自有工程应使用自己的完整快照与约束，参照 [plan.json](examples/mode_a/plan.json) 提供哈希、catalog、constraints、replacements 和可选的 values。使用实际评估时间与批量，禁止复用演示约束。示例计划只适用于指定版本的 CRLF 工程。

Python 会重新运行 G01–G22，合并所有涉及原料号和目标料号的行进行定价。只有整组与批准结果一致才可写入。只允许同封装、供应商和制造商保持一致的换料。Value 仅允许等价表达。客户端脚本只负责调用官方接口。跨封装时仅输出 ECO_PROPOSAL.json 和人工检查项。

检查 `verification.json`。EXPORTED 表示导出完成，VERIFIED 表示写入后已关闭并重新打开副本，核对通过。查看 patch.json、evaluation/decision.json 和 before、after 中的 BOM、坐标、网表与 ERC/DRC。已有违规可能仍在，任何新增违规都触发回滚。ROLLED_BACK 表示已保留 failed 并从 backup 恢复 copy，逐文件复核通过。ROLLBACK_FAILED 时禁止使用副本，应检查文件占用与备份哈希。原工程从不交给客户端。

## 变异验收

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_mode_a.py
.\.venv\Scripts\python.exe evals/run_mutations.py --out out/mutations.json
.\.venv\Scripts\bomshift.exe self-check
```

独立运行变异时请指定尚不存在的输出文件。自检先跑全套离线测试，再在临时目录逐个注入 [M1～M6](evals/mutations/matrix.json)。只有预期断言失败才计作检出。M6 还要求 Case 3 在 50、500 片均回滚且原始哈希复原。自检无需启动客户端，实机验收单独执行。

</details>

## 许可与引用

原创程序按 [MIT](LICENSE) 许可。外部工程、模型、商标和依赖由各自权利人管理。数据使用范围与来源见[边界说明](docs/boundaries.md)。
