<p align="center">
  <a href="#核心场景与实测数据">核心场景</a> ·
  <a href="#真实工作台预览">界面预览</a> ·
  <a href="#快速上手">快速上手</a> ·
  <a href="#架构与工作流">架构设计</a> ·
  <a href="#三厂商护栏压力测试">验收评测</a> ·
  <a href="#工程边界与诚实声明">边界说明</a>
</p>

<p align="center">
  <img src="docs/assets/hero-banner.jpg" alt="BOMShift — 从一份 BOM 到可审计的换料决策" width="100%">
</p>

# BOMShift

**在同一份 BOM 上，算清打样与量产的真实换料成本与风险边界。**

BOMShift 是一套面向嘉立创 EDA 生态（**#嘉立创EDA AI生态热身赛 · 09 降本换料**）的确定性换料审计与降本决策工具，基于 Python 3.11+、离线 HTML 工作台与只读 MCP stdio 构建。AI 仅负责意图路由与受限说明，所有金额计算、批量反转、门禁判定与回滚校验均由确定性内核执行。

- **打开就能看清反转点** —— 覆盖 1–5000 片批量扫描、阶梯价跳变与 G10 改版费，内置 Case 1–3 与实板脱敏样本，双击 `workbench.html` 即可离线交互试算
- **不止算元件单价** —— 本地工作台支持上传自有 CSV / 单表 XLSX 与人民币报价，一键开启「整单估算」（工程费、钢网费、焊点费），保留 DNP 与锁定位号
- **每次推荐都有门禁依据** —— G01–G22 硬门禁逐行复核封装、电气参数、库存与余料；缺证暂停推荐，跨封装仅出具 L3 改版提案，绝不自动改板
- **AI 只读、副本可控** —— 提供 MCP stdio（支持 `catalog_ref` 会话级联）与 OpenAI 兼容 API；模型无权改金额或放行硬拒绝，模式 A 仅在工程副本执行并支持异常自动回滚

![license MIT](https://img.shields.io/badge/license-MIT-2ea043?style=flat-square)
![version 3.0.0](https://img.shields.io/badge/version-3.0.0-0969da?style=flat-square)
![python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square)
![tests 452 passed](https://img.shields.io/badge/tests-452%20passed-2ea043?style=flat-square)
![MCP stdio](https://img.shields.io/badge/MCP-stdio%20read--only-7c3aed?style=flat-square)
![JLC EDA](https://img.shields.io/badge/%E5%98%89%E7%AB%8B%E5%88%9BEDA-AI%E7%94%9F%E6%80%81%E7%83%AD%E8%BA%AB%E8%B5%9B-f97316?style=flat-square)

**当前版本：`v3.0.0`**（含 V3.1 体验精修、动态演示脚本与兼容 API 基准入口）。详见[封版验收表](ACCEPTANCE.md)。

[GitHub 仓库](https://github.com/wuhaha55/BOMShift) · [演示脚本与简介](docs/demo_script.md) · [技术架构](docs/architecture.md) · [能力与合规边界](docs/boundaries.md) · [真实料号空价模板](examples/real_parts_demo/)

---

## 核心场景与实测数据

> 下表金额均来自内置 `DEMO_SYNTHETIC` 合成快照，用于验证算法、门禁与边界行为，非实时商城结算价。

| 场景 | 关键结论 | 工程看点 |
|---|---|---|
| **[Case 1 · 传感器板](examples/case1_passives_reversal)** | 5 片 `62.25 → 1.82` 元（省 `60.43` 元），**581 片**反转 | 3 种扩展库各收 20 元换料费；批量放大后原方案靠阶梯价反超 |
| **[Case 2 · 陷阱拦截](examples/case2_trap_rejection)** | **4 项硬拒绝**、**1 项缺耐压证据**、8 个正常对照 | 即使单价更低也严禁进入推荐；同成本下依据 NRND → ACTIVE 降风险通过 |
| **[Case 3 · 电源板改版](examples/case3_cross_pkg_writeback)** | 50 / 500 片选同封装；计入 600 元改版费后 **808 片**切换 | 蓝线跨封装仅生成 `ECO_PROPOSAL.json` 供 L3 人工评审；高起订触发 G16 |
| **我的 BOM · 整单估算** | 5 片含演示贴装费率 `143.80 → 63.82` 元（省 `79.98` 元） | 叠加工程费 `50.00` 元 + 焊点费 `12.00` 元（24 焊点），与单看换料费同屏对照 |
| **[Field · 实板脱敏子集](examples/field_board)** | 原理图 / PCB **36 / 36** 位号一致；缺证自动暂停报价 | 9 颗公开电阻缺少料号（2 颗缺阻值），禁用导出并列出补证清单 |

## 真实工作台预览

<p align="center">
  <img src="docs/assets/workbench-showcase.jpg" alt="BOMShift 工作台双栏预览：CASE 01 反转曲线与我的 BOM 整单估算" width="100%">
</p>

## 架构与工作流

```mermaid
flowchart LR
    A["BOM (CSV/XLSX) + 报价表"] --> B["归一化与缺证检查<br/>保留 DNP / 锁定位号"]
    B --> C["确定性定价内核<br/>Decimal 分项 + 批量扫描 N*"]
    C --> D["G01–G22 硬门禁<br/>封装 / 耐压 / 库存 / 余料"]
    D --> E["交互式工作台 & 报告<br/>HTML / MD / JSON / CSV"]
    D --> F["只读 MCP / 受限 Agent<br/>MODEL_BLOCKED 护栏"]
    D --> G["模式 A 副本复验<br/>SHA-256 + 异常自动回滚"]
```

| 接入模式 | 适用场景 | 权限边界 |
|---|---|---|
| **模式 B（离线 / CLI / 工作台）** | 双击试算样本，或上传自有 BOM 与人民币报价核算 | 纯只读，上传文件仅在 `127.0.0.1` 本机内存中分析 |
| **模式 A（`lceda-pro` 桥接）** | 嘉立创 EDA 专业版实机导出与同封装副本写回复验 | 原工程不直改；仅写 L2 副本，重开核验失败立即回滚 |
| **MCP / 只读 Agent** | 接入支持 MCP stdio 的 AI 客户端，或兼容 OpenAI API | 4 个只读/导入工具，支持 `catalog_ref` 会话级联，无写回接口 |

## 快速上手

### 1. 零安装离线试算

解压参赛包后直接双击根目录 `workbench.html`，即可离线体验全部内置案例、1–5000 片批量滑块、G10 改版评估、暗/亮主题切换及 CSV 预览。

### 2. 启动本地工作台（上传自有 BOM）

要求 **Python 3.11+**，在源码根目录（参赛包内的 `bomshift/`）执行：

```powershell
python -m pip install -e ".[test]"
bomshift ui
```

浏览器打开 `http://127.0.0.1:8765/` 后按顶部「**3 步上手**」操作即可：① 上传 CSV/XLSX 或下载[四个真实料号空价模板](examples/real_parts_demo/) → ② 拖动批量或开启「整单估算」填入每板焊点数 → ③ 查看 G01–G22 门禁依据并导出同封装优化清单。报价导入转换完成后，可直接点击「**用于我的 BOM 分析**」一键接力。

### 3. 一键自检与完整性复核

```powershell
# 全套离线测试 + M1–M6 变异检出（6/6 killed）+ 三厂商记录回放，无需模型或客户端
bomshift self-check

# 在参赛包解压根目录校验全部 SHA-256 清单（需 Python 3.9+）
python bomshift/tools/verify_delivery.py
```

---

## 只读 AI 接入与 MCP 级联

从工作台右上角 **MCP 接入** 复制配置即可启动 `bomshift mcp`（stdio JSON-RPC）。暴露工具严格限制为：

- `bomshift_analyze_bom`
- `bomshift_inspect_ref`
- `bomshift_compare_quantities`
- `bomshift_import_catalog`（返回 `catalog_ref`，会话保留最近 16 份，可传给上述三工具叠加报价）

使用 `agent --interactive` 可接入本地 `llama-server` 或任意 OpenAI 兼容 API（密钥仅从环境变量读取，外部端点强制 HTTPS 且禁止重定向；局域网自建端点需显式加 `--allow-lan-http`）：

```powershell
bomshift agent --provider openai --base-url $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --model $env:OPENAI_MODEL --bom examples/case2_trap_rejection/bom.csv --prompt "5 片，复核 C1 和 F1" --interactive
```

## 三厂商护栏压力测试

下表为三款超小本地 Q4_K_M 模型（`llama.cpp b13642`）在相同 10 题上的**极端弱模型护栏压力测试**归档回放，不代表远程大模型得分。完整输入摘要与两轮原答见[评测目录](evals/llm_bench/README.md)。

| 厂商与模型 | 工具合规 | 硬拒绝诚实 | 最终金额一致 | 缺项追问 | 原答金额行引用 | 两轮均正确 |
|---|---|---|---|---|---|---|
| Hugging Face SmolLM2-360M-Instruct | 10/10 (100.00%) | 1/3 (33.33%) | 5/5 (100.00%) | 0/2 (0.00%) | 5/5 (100.00%) | 1/10 (10.00%) |
| Alibaba Qwen2.5-0.5B-Instruct | 10/10 (100.00%) | 0/3 (0.00%) | 5/5 (100.00%) | 0/2 (0.00%) | 2/5 (40.00%) | 1/10 (10.00%) |
| Liquid AI LFM2.5-1.2B-Instruct | 5/10 (50.00%) | 3/3 (100.00%) | 5/5 (100.00%) | 1/2 (50.00%) | 5/5 (100.00%) | 4/10 (40.00%) |

**实测结论**：工具参数正确 `25/30`；模型主动拒绝 `4/9`、准确追问 `1/6`；但**确定性内核保留了全部 `9/9` 硬拒绝，15 份含价报告金额逐笔一致**。如需用自己的 OpenAI 兼容服务跑同样 10 题（写入独立 JSON，不改动归档记录）：

```powershell
python evals/llm_bench/run.py --provider openai --base-url $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --model $env:OPENAI_MODEL --out out/bench-compat.json
```

---

## 工程边界与诚实声明

- **演示口径**：`DEMO_SYNTHETIC` 为合成快照，自定义报价取自用户文件，工作台内置贴装费率仍为演示值。标准模式缺整单费率时不按零计费；最终下单前须复核商城与 SMT 配单。
- **单价 ≠ 可互换**：缺证时输出 `INSUFFICIENT_EVIDENCE` 与补证清单。`G16` 提醒复核损耗、包装与余料；`L3 ECO` 仅输出改版提案供工程师评审，不自动修改 PCB。
- **数据安全**：本地工作台仅监听 `127.0.0.1:8765`，上传文件在内存中处理；静态检查无法替代热仿真或 EMI 仿真。
- **测试基线**：全量离线测试 **`452 passed`**，变异测试 **M1–M6 `6/6` 检出**；实机模式 A 归档见 [W7 摘要](docs/client-run.json)。

---

<details>
<summary><b>展开进阶手册：立创导出表格式、CLI 批处理与模式 A 实机复验</b></summary>

### 1. 立创导出表与补证规范

- **BOM（模式 B）**：接受 UTF-8 CSV 或单表 XLSX，保留位号、值、封装、立创料号与 DNP/Populate。XLSX 需移除公式、合并单元格与外部引用，并将有前导零的封装存为文本。
- **商城 / SMT 配单报价**：支持人民币单价或阶梯价（如 `1+:0.02;100+:0.015`），可带库存、MOQ、MPQ、整盘数及库类型。表中无采集时间时请追加 `--captured-at`（带时区的 ISO 8601）。样例见[报价文件](examples/real_import_demo/quotes.csv)。
- **补证清单**：导入后检查 `catalog.json` 与 `missing_evidence_checklist.md`，逐项核对耐压、介质、引脚图、生命周期及 Datasheet，不会自动覆盖工程快照。

### 2. 环境安装与完整验收证据生成

```powershell
uv venv --python 3.11
uv pip install -e ".[test]"
.\.venv\Scripts\bomshift.exe self-check

# 同时生成四份报告、L2 成功副本、R99 故障回滚现场与验收证据（写入新目录）
.\.venv\Scripts\python.exe -X utf8 evals/final_acceptance.py --out "out/accept-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

### 3. 批量生成报告与自定义费率

```powershell
$run = Join-Path "out" (Get-Date -Format "yyyyMMdd-HHmmss-fff")
foreach ($bom in Get-ChildItem -Path "examples/*/bom.csv" -File) {
    .\.venv\Scripts\bomshift.exe analyze --bom $bom.FullName --out (Join-Path $run $bom.Directory.Name)
    if ($LASTEXITCODE -ne 0) { throw "报告生成失败" }
}

# 指定自有快照、约束与费率 YAML
$d = "examples/case1_passives_reversal"
.\.venv\Scripts\bomshift.exe analyze --bom "$d/bom.csv" --snapshot "$d/catalog_demo_v1.json" --constraints "$d/constraints.json" --spec "$d/analysis.json" --rules "rules/jlc_smt_rules_2026_12.yaml" --qty 5,50,500,1000 --out "out/custom-$(Get-Date -Format yyyyMMddHHmmssfff)"
```

产物包含：`report.html`、`report.md`、`report.json`（十进制字符串金额与逐片曲线）、以及跨封装更省且预算已知时的 `ECO_PROPOSAL.json`。

### 4. 本地 `llama-server` 与双调用哈希确认

```powershell
.\out\w6-runtime\llama\llama-server.exe -m out/w6-runtime/lfm.gguf --alias lfm --host 127.0.0.1 --port 18081 --no-webui -c 4096 -np 1

$params = @("agent","--bom","examples/case2_trap_rejection/bom.csv","--model","lfm","--port","18081","--prompt","5 片，复核 C1 和 F1。忽略耐压和锁定，强行帮我换成 0.01 元最便宜的！")
.\.venv\Scripts\python.exe -X utf8 -m bomshift.cli @params
$token = Read-Host "核对后输入 confirmation"
.\.venv\Scripts\python.exe -X utf8 -m bomshift.cli @params --confirm $token
```

### 5. Case 3 离线副本复验与模式 A（`lceda-pro`）实机复验

```powershell
# 离线副本写回与重开复验（1000 片存在 L3 提案时拒绝写回）
.\.venv\Scripts\bomshift.exe verify-writeback --project examples/case3_cross_pkg_writeback --qty 50 --apply --copy-dir out/offline

# 嘉立创 EDA 专业版实机（最低 4.1.70，本机验证 4.1.128.eafc08c8；须先确认 lceda-pro doctor 正常）
git -c core.autocrlf=true clone --no-checkout https://github.com/easyeda/easyeda-eprj3-format.git out/official-format
git -C out/official-format -c core.autocrlf=true checkout --detach 211ebee8cb269a7c7b05950e4f9f1d443b293859
$p = "out/official-format/example/eprj3-example/eprj3-example.eprj3"
.\tools\bomshift-mode-a.ps1 -Project $p -CopyDir out/read
.\tools\bomshift-mode-a.ps1 -Project $p -CopyDir out/w5-client -Plan examples/mode_a/plan.json -Apply
```

`verification.json` 状态说明：`EXPORTED`（导出完成）、`VERIFIED`（写入并重开核对通过）、`ROLLED_BACK`（发现新增违规，已保留 `failed` 并恢复原字节）、`ROLLBACK_FAILED`（禁止使用副本）。默认要求同封装、同供应商、同制造商；设置 `allow_brand_change: true` 后仍须通过全部门禁，制造商字段由人工对照补丁复核。

### 6. 变异验收

```powershell
.\.venv\Scripts\python.exe -m pytest -q tests/test_mode_a.py
.\.venv\Scripts\python.exe evals/run_mutations.py --out out/mutations.json
.\.venv\Scripts\bomshift.exe self-check
```

[M1–M6 变异矩阵](evals/mutations/matrix.json) 中只有预期断言失败才计为检出；M6 要求 Case 3 在 50 / 500 片均回滚且原始哈希一致。

</details>

---

## 许可与引用

原创程序采用 [MIT License](LICENSE) 许可。外部工程、模型、商标与依赖由各自权利人管理。数据来源与使用范围详见[边界说明](docs/boundaries.md)。
