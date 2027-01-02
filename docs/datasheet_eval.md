# 数据手册抽参评测

按器件计，10 个器件 / 9 份独立 PDF，按器件（lcsc）× 字段汇总。
C4109 与 C11702 共用同一份系列手册（SHA-256 相同），请分别按 MPN 核对。

已比对字段的整体正确率为 **100.00%**，召回率为 **100.00%**，误填 **0** 个，锚点通过率为 **100.00%**。

| LCSC | MPN | 类别 | 页数 | 文本字符数 | SHA-256 前 12 位 | 状态 | 锚点通过率 | 字段正确率 | 误填数 | 召回率 |
|---|---|---|---|---|---|---|---|---|---|---|
| C4109 | 0402WGF2001TCE | resistor | 9 | 18822 | 11cd644d5d8a | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C11702 | 0402WGF1001TCE | resistor | 9 | 18822 | 11cd644d5d8a | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C1523 | 0402B102K500NT | mlcc_cap | 30 | 54798 | 705023d3be04 | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C1525 | CL05B104KO5NNNC | mlcc_cap | 84 | 144904 | 96baebe4bd0c | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C1043 | CMI201209U2R2KT | inductor | 14 | 13083 | 0fa8456fe646 | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C68035 | MLF2012C101KT000 | inductor | 11 | 8103 | 427468fbe3fd | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C28646294 | SS33 | diode | 3 | 3630 | 6f4e0d4eb66a | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C28646298 | SS28 | diode | 3 | 3649 | dd6685a75cdc | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C2286 | KT-0603R | led | 11 | 10752 | a3bac1cc9c59 | 已比对 | 100.00% | 100.00% | 0 | 100.00% |
| C2290 | KT-0603W | led | 11 | 11419 | 50a1498cd5b1 | 已比对 | 100.00% | 100.00% | 0 | 100.00% |

## 统计口径

仅统计人工核对且有对应草稿的器件。汇总时合并字段计数，分母为空时该项不适用。
页数和文本字符数取自原始手册清单，不包含局部 OCR 补读的文本。

- 锚点通过率为草稿 fields 中 verified 为真的非空值占全部非空值的比例，目标为全部通过。采用抽取器的验证标记，不重复校验引文。
- 字段正确率为正确字段数除以已比对字段数。未验证或缺失的值视为空，双方均空计正确。数值按标准单位等值比较。
- 误填数为真值为空或值不符的非空 verified 值数量，目标为零。
- 召回率为正确抽出的非空真值数除以全部非空真值数。

## 实跑步骤

先安装 `python -m pip install -e ".[extract]"`。PDFium 和 RapidOCR 在本机读取乱码表格。
首次评测时将 evals/extract/truth_template.json 复制到 out/truth.json，逐项对照原文，按 FIELDS 标准单位填写，无法确定的保留 null。
每个器件核完全部字段后才将 human_verified 改为 true。以下 PowerShell 命令在仓库根目录执行，
替换服务地址和模型名，使用新的草稿目录。第二行会向配置的服务发送手册文本。

```powershell
$env:OPENAI_BASE_URL = '<服务地址含 /v1>'; $env:OPENAI_MODEL = '<模型名>'; $env:OPENAI_API_KEY = [Net.NetworkCredential]::new('', (Read-Host 'API Key' -AsSecureString)).Password
(Get-Content -Raw -Encoding UTF8 evals/extract/manifest.json | ConvertFrom-Json).parts | ForEach-Object { .venv\Scripts\bomshift.exe extract-part --part $_.lcsc --category $_.category --mpn $_.mpn --datasheet $_.path --out "out/drafts_v5/$($_.lcsc).json" }
.venv\Scripts\python.exe -X utf8 evals/extract/run_eval.py --check-pdfs --truth out/truth.json --drafts-dir out/drafts_v5
```
