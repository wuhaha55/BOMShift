# BOMShift 变更记录

按仓库开发阶段整理，版本标题不表示已发布 Git 标签。

## v4.9.0

- 手册抽参升级到 `ds-extract-v5`。对乱码表格按位置匹配 OCR 表头、单位和行，区分直流电阻的典型值与最大值、测试电流与额定电流。保留原 PDF 和页码。
- 新增 `MPN_CODE` 证据，按手册内的型号编码规则核对字段位置与换算。匹配型号的参数表优先，冲突的参数表仍留待人工复核。10 份真实手册评测达成 **100.00% 正确率 / 100.00% 召回率 / 0 误填 / 100.00% 锚点**，全量测试 **`867 passed`**。详见[抽参评测](docs/datasheet_eval.md)。

## v4.8.0

- 将公共网络请求、限速和访问受限检测抽到 `ingest/net.py`，将报价时间、价格口径与人民币 CSV 转换抽到 `ingest/quote_util.py`。保留原有缓存时效规则，美元参考价与静态末档参考价仍不进入 TCO。
- 清理死代码，合并离线测试 fixture 和报价样例，增加请求头与 CSV 导入导出往返测试。等价重构后全量测试 **`843 passed`**，G01–G22 与 TCO 口径不变。

## v4.7.0

- [HK32 真实板复测](docs/hk32_real_board_eval.md)补齐了 8 颗 100 nF 0603 电容的引脚、焊盘、生命周期和温区证据。C2、C4–C9、C14 均为 `CONDITIONAL_REVIEW`，保留 C30926，待人工复核 G04、G09 和 G16 后再决定是否换为 C14663。
- 5 片板合计用量为 40 颗。两种料的 MPQ 均为 4000 颗，按输入报价计算，原件与候选的采购金额分别为 ¥41.60 和 ¥47.20。¥20 只是预计可免的换料费，整板仍有 11 个料号缺少 `pin_count`，无法计算净节省。

## v4.6.0

- **数据手册抽参升级（`ds-extract-v4`）**：`Min / Typ / Max` 多列表优先提取并校验 `Typ` 代表值，消除 `C2290` `VF` 误填；放行系列手册按目标封装/型号参数行提取（保留编码/订货规则表拦截）。10 份真实 PDF（9 颗已核验）DeepSeek 实跑汇总正确率 **76.09%**、召回率 **73.17%**、误填数 **0**、锚点通过率 **100%**；`C68035` 第 6 页已渲染图片读出候选真值待人工确认。
- **HK32 真实板端到端实测**：从报价 `atta.szlcsc.com` 下载 8 份 R/C/LED 手册并跑通 `extract-part → accept-part → run --specs --quote`，产出可解释结论（`C30926 → C14663` 8 颗 100nF 0603 候选可避开 ¥20 换料费、停产零库存预警 `U1`/`LED2`、精确列出 `eol_status` 等补证清单），见 `docs/hk32_real_board_eval.md`。
- **适用边界与双价路文档收口**：完成 200/500 行 BOM 压测（500 行 `scan` 2.25s、`run` 2.68s），明确「快照参考价 vs 用户导出官方报价单」两条价路、固定导出 `missing_evidence_checklist.md` 人工复核交付物，并在 `README.md` 新增「适用 / 不适用场景表」。

## v4.5.1

- 新增可选 `fetch-quotes`（默认自动阶梯价、`run --fetch-quotes` 一步取价与二阶段候选补抓、停产 `EOL` 风险提示、HK32 常见封装归一、`403`/`429`/验证码快速失败，静态回退留空单价且 `moq` 取 `limitNumberEncapPrice`）。
- 新增 SQLite 本地行情知识库 `bomshift price-book`（`BOMSHIFT_DATA_DIR`、`show`/`stats`/`import`/`export`/`refresh`、`--book-only`）与缺 CNY 价时的 `alt_quotes` 纯 USD 参考提示（24h 缓存、共用 `>=1.5s` 限速、不进 TCO）。
- 修复 `ds-extract-v3` 数据手册抽参 6 缺陷：`run --specs` 与 `--quote` 并存算价、`AMBIGUOUS_QUOTE` 防假过 + 多型号 `header` 列序对齐/`Min/Typ/Max` 范围表、分数功率 `1/16W`、84 页分块与 `120s` 超时、`NONPOLAR mlcc_cap` G12 豁免、`accept-part --manufacturer`、8 码介质白名单，并完成 9/10 器件真实 DeepSeek 评测。

## v4.5.0

- 新增 **AI 数据手册抽参器（MVP）**：`bomshift extract-part` 与 `bomshift accept-part`（可选依赖 `[extract]`：`pypdf>=5,<8`），支持 `resistor` / `mlcc_cap` / `inductor` / `diode` / `led` 文本层 PDF 参数草稿抽取，无文本层返回 `NO_TEXT_LAYER`（不做 OCR）。
- 纯确定性锚点校验（`ds-extract-v1`）：归一化引文子串、页码边界、数值/单位/范围校验；失败字段置 `null` 并记录原因码（`ANCHOR_NOT_FOUND` / `VALUE_NOT_IN_QUOTE` / `UNIT_INVALID` / `OUT_OF_RANGE`），与镜像/报价冲突标 `CONFLICT`。
- 强制人工签核边界：`accept-part` 校验草稿 SHA-256、schema 与 `verified=true` 后才写出 `DATASHEET_AI_ACCEPTED`；未签核草稿不得被 `run` / `scan` / `import-catalog` 读取；不改动 G01–G22 与 TCO 口径。
- 新增 `evals/extract/` 评测框架、`manifest.json`（10 个真实器件 / 9 份独立 PDF，`C4109` 与 `C11702` 共用系列手册，PDF 不入仓）、全 `null` 人工真值模板 `truth_template.json`、`run_eval.py` 与 `docs/datasheet_eval.md`；在未提供 `OPENAI_*` 凭证与人工核对真值前保持 `PENDING_REAL_RUN` / `待实跑`。

## v4.4.1

- `FIRST_ASSIGN` 首次指派强制执行最小要求集：电阻要求标称值/精度/功率，电容要求标称值/耐压/介质/精度；缺任一项判 `INSUFFICIENT_EVIDENCE` 并列明缺失字段。
- 两脚片式阻容与电感（`0402`/`0603`/`0805`/`1206`）新增可追溯标准默认焊盘、编带与旋转角（`STD_DEFAULT`），用户显式值优先覆盖，温区取不到留空不臆测，跨封装仍严格拦截。
- 非精密位号在显式声明 `relax_tolerance=True` 时豁免缺精度要求；精密位号、默认配置、候选缺证与替换路径保持严格拦截。

## v4.4.0

- 新增无原始 LCSC 位号的 `FIRST_ASSIGN` 首次指派路径与 `bomshift run` 一条命令闭环，自动预填镜像规格并导出含 `Applied_LCSC` / `Assignment_Mode` 的清单（CLI 与网页逐字节一致）。
- 扫雷覆盖范围从 R/C 扩展至 Tier 1（电感、磁珠、二极管家族、LED、MOSFET、BJT、ESD/TVS，索引 422 → 1,394），Tier 2（连接器、晶振、光耦、按键、IC）仅识别并标人工核对。
- 支持将用户报价（CSV/XLSX/`catalog.json`）并入扫雷数据源并跑通满料号真实板端到端推荐与节省核算；修复耐压省略、条件额定值与 TVS 保护等边界缺陷。
- 新增 `skills/bomshift/SKILL.md`、`bomshift data-status --json`、MCP `bomshift_data_status` / `bomshift_refresh_data` 与每日镜像刷新 workflow。

## v4.3.1

- 扫雷支持回扫已应用料号、逐行原因码、镜像时点及可复现的情景评分。
- CLI 增加 UTF-8 JSON、结构化错误和门禁复核 CSV 导出，CI 覆盖 Linux 与 Windows。

## v4.3.0
- 仓库内提供离线入口与精简验收证据，区分模型失败基线、系统保护和故障注入范围。
- 区分实际规则参数与文档说明，公开库存预警阈值，增加独立组合搜索计时。

## v4.2.0
- 归一化中英文分类，提取带单位的规格，增加真实料号端到端测试。
- 按执行路径记录门禁，拆分原始证据解析与只读查询，加入 GitHub Actions。

## v4.1.0
- 增加供应链四维评分、三档市场压力测试及用户公告导入。

## v4.0.0
- 引入离线基础与优选库镜像、单文件 BOM 扫雷、STM32 示例和表格粘贴。

## v3.1.0
- 报价转换后可直接用于自定义分析，改进窄屏布局和兼容模型评测入口。

## v3.0.0
- 接通自定义 BOM 与整单估算，支持会话内报价引用、更多阶梯价格式和受控跨品牌复核。

## v2.0.0
- 提供离线与本机工作台、报价导入、只读 MCP 和受限模型查询。
