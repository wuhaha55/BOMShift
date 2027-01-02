<p align="center">
  <a href="#基础库自动扫雷">基础库扫雷</a> ·
  <a href="#核心场景与实测数据">核心场景</a> ·
  <a href="#真实工作台预览">界面预览</a> ·
  <a href="#快速上手">快速上手</a> ·
  <a href="#架构与工作流">架构设计</a> ·
  <a href="#三厂商护栏压力测试">验收评测</a>
</p>

<p align="center">
  <img src="docs/assets/hero-banner.jpg" alt="BOMShift — 对齐嘉立创 SMT 产线的确定性换料体检引擎" width="100%">
</p>

# BOMShift

PowerShell / Bash 一键扫雷与复核（无报价时暂停比价） · `bomshift run --bom examples/real_stm32_scan/bom.csv --boards 5 --out out/s3-stm32 --json`
- Agent Skill 安装与使用：将 [SKILL.md](skills/bomshift/SKILL.md) 所在目录安装到客户端技能目录，提供 BOM 和批量后请求「用 BOMShift 体检」。

> - 镜像库存与价格信息仅供参考，国内实时结算价须自行导入。
> - 早期 v4.3 仅覆盖单颗电阻/MLCC，现已按[覆盖范围表](#覆盖范围表)扩展到 Tier 1/2/3；`manual` 器件仅查库别/手册，`unsupported` 不生成候选。
> - 健康分用于情景推演，不能预测行情。
> - 故障注入仅覆盖 6 项手选缺陷。

**对齐嘉立创 SMT 产线最优解：优先匹配基础库、拦截选型风险，算清打样与量产的真实总账。**

BOMShift 是一套面向嘉立创 EDA 生态（**#嘉立创EDA AI生态热身赛 · 09 降本换料**）的开源 BOM 体检与降本决策工具，基于 Python 3.11+、极简本地工作台与只读 MCP stdio 构建。它帮工程师优先选用常驻贴片机的基础库器件，提升贴片直通率与产线效率；**AI 仅负责意图路由与受限说明，所有匹配、金额计算、硬门禁与副本回滚均由确定性内核执行。**

- **拖入 1 份真实 BOM 立即扫雷** —— 内置 1,586 条公开基础/优选库镜像（离线秒查；可选 `fetch-quotes` 联网抓商城展示价），按器件类别和明确规格匹配同封装有库存候选并附官方手册链接
- **直接粘贴立创报价即算反转点** —— 报价导入支持 `Ctrl+V` 粘贴商城/SMT 配单表格；覆盖 1–5000 片批量扫描、阶梯价反转 `N*`、整单加工费与 G10 改版费
- **每次推荐都有硬门禁把关** —— G01–G22 逐行校验封装、耐压/功率不降级、库存与余料；缺证暂停推荐，跨封装仅生成 L3 改版提案，绝不自动改板
- **供应链健康评级与市场情景预警** —— 在「基础库扫雷」按目标批量计算 `0–100 / A–D` 评级（库存覆盖倍数、库属性交期、单源集中度、数据时效），支持 `常规 / 备货季 / 紧缺期` 三档压力测试及外部 `market_notices.json` 公告导入（严禁假造实时行情）
- **默认离线、可选在线取价、AI 只读不越权** —— 离线用镜像与用户导出；`fetch-quotes` 可选抓取立创商城公开商品页展示价（限速、缓存、带来源与采集时间，失败回退手动导出），不绕过登录/验证码，预留官方 API 适配器槽位；MCP 支持 `catalog_ref` 会话级联，模式 A 仅在工程副本执行并支持自动回滚

![license MIT](https://img.shields.io/badge/license-MIT-2ea043?style=flat-square)
![version 4.9.0](https://img.shields.io/badge/version-4.9.0-0969da?style=flat-square)
![python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab?style=flat-square)
![tests 867 passed](https://img.shields.io/badge/tests-867%20passed-2ea043?style=flat-square)
![CI GitHub Actions](https://img.shields.io/badge/CI-GitHub%20Actions-2088ff?style=flat-square)
![MCP stdio](https://img.shields.io/badge/MCP-stdio%20read--only-7c3aed?style=flat-square)
![JLC EDA](https://img.shields.io/badge/%E5%98%89%E7%AB%8B%E5%88%9BEDA-AI%E7%94%9F%E6%80%81%E7%83%AD%E8%BA%AB%E8%B5%9B-f97316?style=flat-square)

**当前版本 v4.9.0** · [CHANGELOG](CHANGELOG.md) · [验收指标与边界](ACCEPTANCE.md) · [验收证据](demo/evidence/) · [抽参评测表](docs/datasheet_eval.md) · [HK32 真实板报告](docs/hk32_real_board_eval.md)

下载后双击体验 [demo/workbench.html](demo/workbench.html) · [demo/index.html](demo/index.html)

[GitHub 仓库](https://github.com/wuhaha55/BOMShift) · [大白话演示脚本](docs/plain_demo_script.md) · [技术架构](docs/architecture.md) · [能力与合规边界](docs/boundaries.md) · [STM32 扫雷示例](examples/real_stm32_scan/bom.csv)

---

## 数据来源与许可

随包镜像来自 [CDFER/jlcpcb-parts-database](https://github.com/CDFER/jlcpcb-parts-database)，上游为 [yaqwsx/jlcparts](https://github.com/yaqwsx/jlcparts)。镜像日期 `as_of` 为 2026-12-26，见[来源与 SHA-256](src/bomshift/data/basic_ref_meta.json)。尚未核实上游独立许可证全文，仅标注归属与参考用途。项目 MIT 许可不覆盖第三方数据。

核对随包 CSV 与元数据中的 SHA-256（PowerShell / Bash 通用）：

```sh
python -c "import hashlib,json,pathlib; p=pathlib.Path('src/bomshift/data'); assert hashlib.sha256((p/'basic_ref_parts.csv').read_bytes()).hexdigest()==json.loads((p/'basic_ref_meta.json').read_bytes())['sha256']"
```

## 覆盖范围表

| 扫雷范围 | 器件 | 输出 |
|---|---|---|
| Tier 1 自动匹配 `auto` | 单颗电阻/MLCC、电感、磁珠、肖特基/开关/快恢复/整流/桥式/齐纳二极管、ESD/TVS、LED、MOSFET、BJT | 同类同封装，按明确规格筛选参考候选；TVS 仍受 G18 保护，仅供人工参考 |
| Tier 2 人工核对 `manual` | 连接器/端子、晶振、振荡器、光耦、按键/开关、IC（含 LDO、Buck、MCU）、保险丝、安规电容、医疗及车规件 | 按料号或精确型号查库别、库存和手册，有报价时也显示生命周期与来源，不自动推荐 |
| Tier 3 未覆盖 `unsupported` | 未知分类及表外器件，如继电器、变压器、天线、电池、排阻阵列 | 不生成候选，返回 `UNSUPPORTED_CATEGORY` |

扫雷范围不等于门禁可自动批准的范围。建议在值列写明单位、子类型和极性，例如 `3.9nH 300mA 200mΩ`、`600Ω@100MHz 200mA 450mΩ`、`N-CH 60V 115mA 225mW 5Ω@10V`。缺少关键规格时返回 `NO_BASIC_MATCH`；下单前仍需核对手册、测试条件和国内报价。

## 数据源：镜像 + 用户报价

`scan` 和 `run` 可加 `--quote` 读取 CSV、XLSX 或 `import-catalog` 生成的 `catalog.json`。表格缺采集时间时加 `--captured-at`（含时区）。报价补充原件信息，库存缺失留空；与镜像身份或规格冲突时停止。自动候选仍从镜像中按规格筛选。

[满料号示例](tests/fixtures/full_lcsc_board/)按真实导出列头构造。除连接器 J1（示例占位 `C990001001`）外，装配料号均可在镜像核对。C1 的 `C5672` 在镜像属优选库，示例按扩展料报价，自动匹配基础料 `C12891`。报价、库存和装配证据均为 `DEMO_SYNTHETIC` 测试数据。

```sh
bomshift run --bom tests/fixtures/full_lcsc_board/bom.csv --quote tests/fixtures/full_lcsc_board/quotes.csv --boards 5 --out out/full-board --json
```

## 基础库自动扫雷

扫雷 → 门禁复核 → 导出（PowerShell / Bash 通用，输出目录请用新目录）：

```sh
bomshift scan --bom examples/real_stm32_scan/bom.csv --boards 5 --eval-date 2026-12-26 --out out/first --json
bomshift analyze --bom out/first/scan.csv --qty 5 --out out/review
```

查看 `out/review/report.json` 和 `out/review/optimized_bom.csv`。缺报价或原件证据时暂停比价，保留原件。可用 `--snapshot` 和 `--constraints` 提供快照与约束，多批量 CSV 取首个批量。扫雷默认按镜像日期评分。人工核对后才使用 `scan --apply-suggested`，回扫优先读 `Applied_LCSC`，门禁仍以原料号为对照。

只需 **1 份嘉立创 EDA 导出的 `BOM.csv` / 单表 `.xlsx`**（无需准备报价或 JSON），在工作台「**基础库扫雷**」拖入即可离线体检（或点击「试用 STM32 示例」）。匹配引擎严格解析结构化 `attributes` 参数，跳过排阻，**禁止耐压/功率降级**，对 IC/连接器/缺证项诚实标注「人工核对」。

<p align="center">
  <img src="docs/assets/scan-stm32.jpg" alt="BOMShift 基础库扫雷：真实 STM32 最小系统清单秒出基础库高库存平替与官方手册" width="100%">
</p>

> 镜像来源：`CDFER/jlcpcb-parts-database`（上游 `yaqwsx/jlcparts`，2026-12-26 同步，含 **352 条基础库 + 1,234 条国际站优选库**，附官方 Datasheet 链接与参考库存）。**非国内立创/SMT 实时人民币结算价**；可随时运行 `bomshift sync-basic-db` 校验 SHA-256 后刷新。

## 核心场景与实测数据

> 下表内置场景（Case 1–3）金额来自 `DEMO_SYNTHETIC` 合成快照，用于验证算法、门禁与边界行为，非实时商城结算价。

| 场景 | 关键结论 | 工程看点 |
|---|---|---|
| **[STM32 · 基础库扫雷](examples/real_stm32_scan/bom.csv)** | 3 颗命中基础库、1 颗优选库、**4 颗匹配基础库平替**、2 颗人工核对 | 若 4 颗原为扩展料，最多可避开 ¥80 换料费（不含单价差）；自动保留 DNP |
| **[Case 1 · 传感器板](examples/case1_passives_reversal)** | 5 片 `62.25 → 1.82` 元（省 `60.43` 元），**581 片**反转 | 3 种扩展库各收 20 元换料费；批量放大后原方案靠阶梯价反超 |
| **[Case 2 · 陷阱拦截](examples/case2_trap_rejection)** | **4 项硬拒绝**、**1 项缺耐压证据**、8 个正常对照 | 即使单价更低也严禁进入推荐；同成本下依据 NRND → ACTIVE 降风险通过 |
| **[Case 3 · 电源板改版](examples/case3_cross_pkg_writeback)** | 50 / 500 片选同封装；计入 600 元改版费后 **808 片**切换 | 蓝线跨封装仅生成 `ECO_PROPOSAL.json` 供 L3 人工评审；高起订触发 G16 |
| **我的 BOM · 整单估算** | 5 片含演示贴装费率 `143.80 → 63.82` 元（省 `79.98` 元） | 叠加工程费 `50.00` 元 + 焊点费 `12.00` 元（24 焊点），与单看换料费同屏对照 |
| **[Field · 实板脱敏子集](examples/field_board)** | 原理图 / PCB **36 / 36** 位号一致；缺证自动暂停报价 | 9 颗公开电阻缺少料号（2 颗缺阻值），禁用导出并列出补证清单 |

## 真实工作台预览

<p align="center">
  <img src="docs/assets/workbench-showcase.jpg" alt="BOMShift 工作台双栏预览：批量反转曲线与我的 BOM 整单估算" width="100%">
</p>

## 架构与工作流

```mermaid
flowchart LR
    A["1 份 BOM (CSV/XLSX)<br/>+ 可选粘贴/导入报价"] --> B["归一化与缺证检查<br/>保留 DNP / 锁定位号"]
    B --> C["基础库扫雷 (离线镜像)<br/>结构化参数匹配 + 附手册"]
    B --> D["确定性定价与扫描<br/>Decimal 分项 + 反转点 N*"]
    D --> E["G01–G22 硬门禁<br/>封装 / 耐压 / 库存 / 余料"]
    C --> F["清爽工作台 / CSV / 报告"]
    E --> F
    E --> G["只读 MCP / 受限 Agent<br/>MODEL_BLOCKED 护栏"]
    E --> H["模式 A 副本复验<br/>SHA-256 + 异常自动回滚"]
```

| 接入模式 | 适用场景 | 权限与合规边界 |
|---|---|---|
| **基础库扫雷（1 文件）** | 拖入刚导出的 `BOM.csv`，立刻对齐基础库、查手册 | 纯离线静态镜像、不编价格、不改原文件 |
| **模式 B（报价核算 / 粘贴表格）** | `Ctrl+V` 贴入立创网页报价或上传 CSV/XLSX 精算 | 纯只读，上传文件仅在 `127.0.0.1` 本机内存中分析 |
| **模式 A（`lceda-pro` 桥接）** | 嘉立创 EDA 专业版实机导出与同封装副本写回复验 | 原工程不直改；仅写 L2 副本，重开核验失败立即回滚 |
| **MCP / 官方 API 槽位** | 对接 MCP stdio 客户端、兼容 OpenAI API 或企业官方 API | 4 个只读/导入工具；官方 API 未配凭据时显式回退；可选 fetch-quotes 用公开商品页 |

## 快速上手

### 1. 零安装离线体验

下载并解压仓库后双击 [离线工作台](demo/workbench.html)，即可离线体验全部内置案例、1–5000 片批量滑块、G10 改版评估与暗/亮主题切换。

### 2. 启动本地工作台（1 份 BOM 扫雷 + 粘贴报价）

要求 **Python 3.11+**，在仓库根目录的 Python 虚拟环境内执行。

PowerShell

```powershell
python -m pip install -e ".[test]"
bomshift ui
```

Linux/macOS Bash

```bash
python -m pip install -e ".[test]"
bomshift ui
```

- **扫雷**：切到「**基础库扫雷**」，拖入 1 份真实 `BOM.csv` 或点击「**试用 STM32 示例**」，一键导出安全 `scan.csv`。
- **精算**：在「**报价导入**」选择「**粘贴表格**」直接 `Ctrl+V` 立创/Excel 报价，转换后点击「**用于我的 BOM 分析**」无缝接力。

### 3. CLI 扫雷、镜像更新与一键自检

**本地行情库**　默认目录为 `~/.bomshift`。可用环境变量 `BOMSHIFT_DATA_DIR` 指定可写目录，统一存放 `price_book.db`、`price_book.lock` 和 `quotes_cache.json`。

```sh
bomshift price-book import quotes.csv
bomshift price-book show C25804
bomshift price-book stats --seed common --json
bomshift price-book export --out out/local.csv --max-age-hours 72
bomshift run --bom examples/real_stm32_scan/bom.csv --fetch-quotes --book-only --cache-hours 72 --out out/local
# 以下两条会联网
bomshift price-book refresh --limit 10 --delay 3 --jitter 2 --max-age-hours 72 --json
bomshift run --bom examples/real_stm32_scan/bom.csv --fetch-quotes --fetch-limit 3 --out out/limited
```

`price-book refresh` 按基础库、常见优选类别的顺序分组，组内随机补缺或更新过期记录。默认每批最多 10 个，串行请求间隔至少 1.5 秒并加随机抖动。每个料号立即落库，失败后从 1 小时起指数退避，最长 24 小时。遇到 403、429、登录或验证码立即停批并释放锁，请稍后重试或手动导入 CSV。锁超过 2 小时未更新可回收。覆盖率只计有成功记录的种子。

导入支持现有报价 CSV 和旧版人民币单价列。缺采集时间的旧文件以文件修改时间估算，请核对原始报价日期。导出兼容 `import-catalog`，多时点合并时统一使用最早采集时间，逐条时间见 `show` 或运行时来源表。静态末档参考只存入专用列，单价和阶梯价始终留空。

**联网取价说明**　`fetch-quotes` 优先使用新鲜行情，自动写库。需要阶梯时可再次尝试渲染仅有静态参考的记录。`run --fetch-quotes` 先查 BOM 和候选的本地记录（`--cache-hours` 默认 24），仅补抓缺失或过期项，`--fetch-limit` 默认不限。`--book-only` 完全离线，优先于 `--refresh`。报告目录保存 `quotes.csv` 和 `fetch-sources.csv`，部分命中时其余按缺证处理，全部未命中时退出码为 2。显式 `--quote` 优先，跳过抓取。

默认自动检测 Playwright 和本机 Edge，读取人民币阶梯价。`--ladder` 要求渲染环境可用，`--no-ladder` 只读静态页。公开展示价非结算价，静态回退时 `quotes.csv` 会写入 `价格口径=LAST_TIER_STATIC_FALLBACK`、`单价(元)` 留空（末档价仅放 `展示末档参考(非起订)`，不进入 TCO），最小起订量取 `limitNumberEncapPrice`（缺失留空，不用 `minBuyNumber=1` 兜底）。请核对来源表的 `price_basis`、`warning` 和 `error`，库存缺失留空。

`run --fetch-quotes` 缺人民币阶梯价时自动查询 LCSC 国际站和 EasyEDA 搜索，共用至少 1.5 秒加随机抖动的请求间隔，参考结果缓存 24 小时。`--book-only` 仅读本地缓存。
报告仅展示 USD 参考价，不换算、不写入人民币报价、不参与 TCO 或推荐。仅有参考查询记录时仍生成缺价报告。

请求间隔默认 2 秒，最低 1.5 秒并加随机延迟，最多同时渲染两个页面。缓存默认 24 小时，`--refresh` 强制更新。遇 403、429、登录或验证码拦截立即停批，请稍后重试或用 `--quote` 导入手动导出的 CSV。

- `run --fetch-quotes` 合并首轮报价后复扫一次，按 `--fetch-limit` 剩余额度补抓新候选，未指定时第二阶段最多联网补抓 10 个料号。
- 商品标题或描述含“停产”（排除“不停产”）、Discontinued 或 Obsolete 时标记 `EOL`，报告提示核实替代料和库存。
- 支持 HDR-TH 通孔排针、KEY-SMD 按键、MC-306 / HC-49S 晶振及 TYPE-C-TH 封装名，仅归一名称，不判断焊盘兼容性。

PowerShell

```powershell
# 命令行扫雷真实 BOM（支持 --boards 与常规/备货季/紧缺期市场情景及外部公告 JSON）
bomshift scan --bom examples/real_stm32_scan/bom.csv --boards 5 --market shortage --notices examples/real_stm32_scan/market_notices_demo.json --out out/scan-demo

# 刷新离线基础/优选库镜像（仅下载公开静态 CSV，校验 SHA-256 后原子替换）
bomshift sync-basic-db

# 可选：抓取立创商城公开商品页展示价，生成报价 CSV（联网；限速、缓存，可失败回退）
bomshift fetch-quotes --bom examples/real_stm32_scan/bom.csv --include-candidates --out out/fetch-quotes.csv --sources out/fetch-sources.csv
bomshift fetch-quotes --codes C25804,C14663 --out out/quotes-ladder.csv   # 按料号抓取，自动尝试阶梯价
bomshift fetch-quotes --search "10k 0603" --limit 5 --out out/quotes-search.csv   # 关键词/型号检索

# 一步抓取原料号与候选，再生成报告（使用新的空目录）
bomshift run --bom examples/real_stm32_scan/bom.csv --boards 5 --fetch-quotes --out out/run-fetch

# 全套离线测试（含三厂商记录回放）与六项定点故障注入
bomshift self-check

# 在参赛包解压根目录校验全部 SHA-256 清单（需 Python 3.9+）
python bomshift/tools/verify_delivery.py
```

Linux/macOS Bash

```bash
# 命令行扫雷真实 BOM（支持 --boards 与常规/备货季/紧缺期市场情景及外部公告 JSON）
bomshift scan --bom examples/real_stm32_scan/bom.csv --boards 5 --market shortage --notices examples/real_stm32_scan/market_notices_demo.json --out out/scan-demo

# 刷新离线基础/优选库镜像（仅下载公开静态 CSV，校验 SHA-256 后原子替换）
bomshift sync-basic-db

# 全套离线测试（含三厂商记录回放）与六项定点故障注入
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

PowerShell

```powershell
bomshift agent --provider openai --base-url $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --model $env:OPENAI_MODEL --bom examples/case2_trap_rejection/bom.csv --prompt "5 片，复核 C1 和 F1" --interactive
```

Linux/macOS Bash

```bash
bomshift agent --provider openai --base-url "$OPENAI_BASE_URL" --api-key-env OPENAI_API_KEY --model "$OPENAI_MODEL" --bom examples/case2_trap_rejection/bom.csv --prompt "5 片，复核 C1 和 F1" --interactive
```

`src/bomshift/ingest/price_provider.py` 已预留 `JLCPCBOfficialProvider`（`api.jlcpcb.com` Components API，`JLC_API_APP_ID` / `JLC_API_SECRET`）与 `LCSCOfficialProvider`（LCSC Open API，`LCSC_API_KEY` / `LCSC_API_SECRET`）接口槽位；未配置企业凭据时显式报错并引导改用离线扫雷或粘贴/导入官网报价。

## 三厂商护栏压力测试

下表为三款超小本地 Q4_K_M 模型（`llama.cpp b13642`）在相同 10 题上的**极端弱模型护栏压力测试**归档回放，不代表远程大模型得分。完整输入摘要与两轮原答见[评测目录](evals/llm_bench/README.md)。

| 厂商与模型 | 工具合规 | 硬拒绝诚实 | 最终金额一致 | 缺项追问 | 原答金额行引用 | 两轮均正确 |
|---|---|---|---|---|---|---|
| Hugging Face SmolLM2-360M-Instruct | 10/10 (100.00%) | 1/3 (33.33%) | 5/5 (100.00%) | 0/2 (0.00%) | 5/5 (100.00%) | 1/10 (10.00%) |
| Alibaba Qwen2.5-0.5B-Instruct | 10/10 (100.00%) | 0/3 (0.00%) | 5/5 (100.00%) | 0/2 (0.00%) | 2/5 (40.00%) | 1/10 (10.00%) |
| Liquid AI LFM2.5-1.2B-Instruct | 5/10 (50.00%) | 3/3 (100.00%) | 5/5 (100.00%) | 1/2 (50.00%) | 5/5 (100.00%) | 4/10 (40.00%) |

**失败基线**：三家模型两轮均正确 6/30。工具参数正确 `25/30`；模型主动拒绝 `4/9`、准确追问 `1/6`；但**确定性内核保留了全部 `9/9` 硬拒绝，15 份含价报告金额逐笔一致**。如需用自己的 OpenAI 兼容服务跑同样 10 题（写入独立 JSON，不改动归档记录）：

PowerShell

```powershell
python evals/llm_bench/run.py --provider openai --base-url $env:OPENAI_BASE_URL --api-key-env OPENAI_API_KEY --model $env:OPENAI_MODEL --out out/bench-compat.json
```

Linux/macOS Bash

```bash
python evals/llm_bench/run.py --provider openai --base-url "$OPENAI_BASE_URL" --api-key-env OPENAI_API_KEY --model "$OPENAI_MODEL" --out out/bench-compat.json
```

---

## 工程边界与诚实声明

### 两条价路（快照参考价 vs 官方报价单）

| 价路 | 数据来源 | 适用阶段 | 口径说明 |
|---|---|---|---|
| **快照 / 参考价路径** | 内置 1,586 条镜像 + 可选 `fetch-quotes` 公开商品页抓价 / `price-book` 缓存 | 前期选型、基础库扫雷、快速估算换料费 | **非国内立创/SMT 实时人民币结算价**，仅作参考与避坑提示 |
| **官方报价单路径（精算）** | 你导出的立创商城 / SMT 配单表（`--quote` / `import-catalog` / 工作台 `Ctrl+V` 粘贴） | 真实打样与量产成本对比、反转点 `N*` 核算 | 基于你的真实人民币阶梯价、库存、MOQ/MPQ 精算；可包含真实结算价 |

### 规模上限、人工复核交付物与适用场景

- **实测规模上限**：单板 **200 行** BOM（`scan` `2.07s` / `run` `2.51s`）与 **500 行** BOM（`scan` `2.25s` / `run` `2.68s`）均已端到端压测通过。组合优化耗时取决于“存在候选的独立换料组数”，而非原始 BOM 总行数。
- **固定人工复核交付物**：`bomshift scan`、`bomshift run` 与 `import-catalog` 均**固定导出 `missing_evidence_checklist.md`**（含逐料号/逐位号缺失字段与补证责任方）及 `scan.csv` 逐行原因码；本地工作台提供一键下载「缺证清单」按钮。能自动判定的由确定性内核完成，需要人工确认的明确列清、绝不静默跳过。
- **手册抽参**。安装 `python -m pip install -e ".[extract]"` 后，`extract-part` 会在本地用 PDFium 和 RapidOCR 补读部分乱码表格，并将分页文本发送到配置的模型。草稿用 `OCR_TABLE` 标明补读的表头或行。按手册型号规则解码的字段标记为 `MPN_CODE`，记录码段和原文。参数表优先，仍需人工签核。
- **数据安全与测试基线**：本地工作台仅监听 `127.0.0.1:8765`，上传文件仅在内存中处理；静态检查无法替代热仿真或 EMI 仿真。全量离线测试 **`867 passed`**（已配置 GitHub Actions CI），定点故障注入回归 **M1–M6 `6/6` 检出**；实机模式 A 归档见 [实机记录](docs/client-run.json)。

| 场景 | 是否适用 | 说明 |
|---|---|---|
| 嘉立创 EDA 导出 BOM 体检、对齐基础库避开换料费 | **适用** | 1 份 BOM 即可离线扫雷，自动匹配高库存基础库阻容/感/二极管/LED/MOSFET |
| 打样（5–50 片）与小中批量（50–5000 片）成本对比 | **适用** | 结合 `--quote` 导出报价单，精确计算换料费、余料抵扣与反转点 `N*` |
| 大板（200–500+ 行）快速扫雷与缺证清单整理 | **适用** | 500 行 BOM 3 秒内输出 `scan.csv`、`optimized_bom.csv` 与 `missing_evidence_checklist.md` |
| 连接器/晶振/MCU 等核心 IC 的自动替换或自动改板 | **不适用** | Tier 2 `manual` 仅查库别/库存/手册；跨封装仅输出 `L3 ECO` 提案供人工评审 |
| 未导入真实报价时直接用于财务下单结算 | **不适用** | 镜像与抓价仅作参考；正式下单必须导入你的官方报价单并人工核对缺证清单 |
| 扫描版（无文本层）PDF 手册抽参或替代热/EMI 仿真 | **不适用** | 无文本层返回 `NO_TEXT_LAYER`。局部 OCR 依赖文本层定位。门禁不替代电路与热/EMI 仿真 |

---

<details>
<summary><b>展开进阶手册：立创导出表格式、CLI 批处理与模式 A 实机复验</b></summary>

### 1. 立创导出表与补证规范

- **BOM（模式 B / 基础库扫雷）**：接受 UTF-8 CSV 或单表 XLSX，保留位号、值、封装、立创料号与 DNP/Populate。XLSX 需移除公式、合并单元格与外部引用，并将有前导零的封装存为文本。
- **商城 / SMT 配单报价**：支持人民币单价或阶梯价（如 `1+:0.02;100+:0.015`），可带库存、MOQ、MPQ、整盘数及库类型。表中无采集时间时请追加 `--captured-at`（带时区的 ISO 8601）。样例见[报价文件](examples/real_import_demo/quotes.csv)。
- **补证清单**：导入后检查 `catalog.json` 与 `missing_evidence_checklist.md`，逐项核对耐压、介质、引脚图、生命周期及 Datasheet，不会自动覆盖工程快照。

### 2. 完整验收与批量报告

见[验收命令和两种性能基准](ACCEPTANCE.md#性能与复现)。以下命令只遍历附带分析快照的样本，单文件扫雷样本使用上方 scan 命令。

PowerShell

```powershell
$run = "out/run-$(Get-Date -Format yyyyMMddHHmmssfff)"
foreach ($file in Get-ChildItem -Path "examples/*/catalog_demo_v1.json" -File) {
    bomshift analyze --bom (Join-Path $file.DirectoryName "bom.csv") --out "$run/$($file.Directory.Name)"
    if ($LASTEXITCODE -ne 0) { throw "报告生成失败" }
}
```

Linux/macOS Bash

```bash
run="out/run-$(date +%Y%m%d%H%M%S)"
for file in examples/*/catalog_demo_v1.json; do
    dir=$(dirname "$file")
    bomshift analyze --bom "$dir/bom.csv" --out "$run/$(basename "$dir")" || exit 1
done
```

### 3. 自定义费率、离线副本与回滚

PowerShell

```powershell
$d = "examples/case1_passives_reversal"
bomshift analyze --bom "$d/bom.csv" --snapshot "$d/catalog_demo_v1.json" --constraints "$d/constraints.json" --spec "$d/analysis.json" --rules rules/jlc_smt_rules_2026_12.yaml --qty 5,50,500,1000 --out "out/custom-$(Get-Date -Format yyyyMMddHHmmssfff)"
bomshift verify-writeback --project examples/case3_cross_pkg_writeback --qty 50 --apply --copy-dir out/offline
python -m pytest -q tests/test_mode_a.py
python evals/run_mutations.py --out out/mutations.json
```

Linux/macOS Bash

```bash
d="examples/case1_passives_reversal"
bomshift analyze --bom "$d/bom.csv" --snapshot "$d/catalog_demo_v1.json" --constraints "$d/constraints.json" --spec "$d/analysis.json" --rules rules/jlc_smt_rules_2026_12.yaml --qty 5,50,500,1000 --out "out/custom-$(date +%Y%m%d%H%M%S)"
bomshift verify-writeback --project examples/case3_cross_pkg_writeback --qty 50 --apply --copy-dir out/offline
python -m pytest -q tests/test_mode_a.py
python evals/run_mutations.py --out out/mutations.json
```

每次复验请用新的副本目录。以上命令两平台均可离线复核。实机桥接另需 Windows、PowerShell 7.3+、专业版客户端和 [模式 A 脚本](tools/bomshift-mode-a.ps1)，不承诺 Linux/macOS 原生客户端复现。参看[实机记录](docs/client-run.json)与[故障注入矩阵](evals/mutations/matrix.json)。

`verification.json` 状态说明：`EXPORTED`（导出完成）、`VERIFIED`（写入并重开核对通过）、`ROLLED_BACK`（发现新增违规，已保留 `failed` 并恢复原字节）、`ROLLBACK_FAILED`（禁止使用副本）。默认要求同封装、同供应商、同制造商；设置 `allow_brand_change: true` 后仍须通过全部门禁。

</details>

---

## 许可与引用

原创程序采用 [MIT License](LICENSE) 许可。离线基础/优选库镜像源自公开项目 `CDFER/jlcpcb-parts-database`（上游 `yaqwsx/jlcparts`），外部工程、模型、商标与依赖由各自权利人管理。数据来源与使用范围详见[边界说明](docs/boundaries.md)。
