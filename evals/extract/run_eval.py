"""Offline evaluation of extract-part drafts against human-checked fields."""
import argparse
from collections import Counter
from decimal import Decimal
import hashlib
import json
from pathlib import Path

from bomshift.ingest.datasheet_extract import FIELDS, pdf_pages

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PENDING = "PENDING_REAL_RUN"


def read(path):
    return json.loads(path.read_bytes())


def check_pdfs(parts):
    failed = False
    for part in parts:
        try:
            raw = (ROOT / part["path"]).read_bytes()
            digest = hashlib.sha256(raw).hexdigest()
            if digest != part["sha256"]:
                raise ValueError("SHA-256 不匹配")
            pages = pdf_pages(raw)
            chars = sum(len(page.strip()) for page in pages)
            print(f"{part['lcsc']} OK SHA-256={digest[:12]} pages={len(pages)} text_chars={chars}")
        except (OSError, ValueError) as exc:
            failed = True
            print(f"{part['lcsc']} FAIL {exc}")
    if failed:
        raise SystemExit(1)


def score(part, truth, draft):
    for key in ("lcsc", "category", "mpn", "source_sha256"):
        if key in draft and draft[key] != part["sha256" if key == "source_sha256" else key]:
            raise ValueError(f"{part['lcsc']} 草稿 {key} 不匹配")
    if truth.keys() != FIELDS[part["category"]].keys():
        raise ValueError(f"{part['lcsc']} 真值字段不完整或有多余字段")
    counts = Counter(compared=len(truth))
    for key, expected in truth.items():
        item = draft["fields"].get(key)
        actual = None
        if item and item.get("value") not in (None, ""):
            counts["proposed"] += 1
            if item.get("verified") is True:
                counts["verified"] += 1
                actual = item["value"]
        if expected is not None:
            counts["known"] += 1
        correct = actual == expected
        if actual is not None and expected is not None and key != "dielectric":
            correct = Decimal(str(actual)) == Decimal(str(expected))
        if correct:
            counts["correct"] += 1
            if expected is not None:
                counts["recovered"] += 1
        elif actual is not None:
            counts["false_fills"] += 1
    return counts


def metrics(counts):
    def ratio(n, d):
        return counts[n] / counts[d] if counts[d] else None

    return dict(anchor_pass_rate=ratio("verified", "proposed"),
                field_accuracy=ratio("correct", "compared"),
                false_fills=counts["false_fills"] if counts else None,
                recall=ratio("recovered", "known"))


def evaluate(parts, truth, drafts):
    total = Counter()
    rows = []
    for part in parts:
        lcsc = part["lcsc"]
        entry = truth.get(lcsc, {})
        path = drafts / f"{lcsc}.json" if drafts else None
        counts = Counter()
        if entry.get("human_verified") is True and path and path.is_file():
            counts = score(part, entry["fields"], read(path))
            total.update(counts)
        rows.append(dict(lcsc=lcsc, status="SCORED" if counts else PENDING, metrics=metrics(counts)))
    unique = len({p["sha256"] for p in parts})
    scope = f"按器件计，{len(parts)} 个器件 / {unique} 份独立 PDF，按器件（lcsc）× 字段汇总"
    status = "SCORED" if all(r["status"] == "SCORED" for r in rows) else PENDING
    return dict(status=status if total else PENDING, scope=scope, metrics=metrics(total), rows=rows)


def markdown(parts, report):
    lines = ["# 数据手册抽参评测", "", report["scope"] + "。"]
    ids = {p["lcsc"] for p in parts}
    if {"C4109", "C11702"} <= ids:
        lines.append("C4109 与 C11702 共用同一份系列手册（SHA-256 相同），请分别按 MPN 核对。")
    summary = report["metrics"]
    if all(value is not None for value in summary.values()):
        lines += ["", f"已比对字段的整体正确率为 **{summary['field_accuracy']:.2%}**，"
                  f"召回率为 **{summary['recall']:.2%}**，误填 **{summary['false_fills']}** 个，"
                  f"锚点通过率为 **{summary['anchor_pass_rate']:.2%}**。"]
    lines += ["", "| LCSC | MPN | 类别 | 页数 | 文本字符数 | SHA-256 前 12 位 | 状态 | 锚点通过率 | 字段正确率 | 误填数 | 召回率 |",
              "|" + "---|" * 11]
    for part, row in zip(parts, report["rows"], strict=True):
        cells = [part[k] for k in ("lcsc", "mpn", "category", "pages", "text_chars")]
        pending = row["status"] == PENDING
        cells += [part["sha256"][:12], "待实跑" if pending else "已比对"]
        for value in row["metrics"].values():
            if value is None:
                cells.append("待实跑" if pending else "不适用")
            else:
                cells.append(f"{value:.2%}" if isinstance(value, float) else value)
        lines.append("| " + " | ".join(map(str, cells)) + " |")
    return "\n".join(lines) + r"""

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
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, default=HERE / "manifest.json")
    parser.add_argument("--truth", type=Path, default=HERE / "truth_template.json")
    parser.add_argument("--drafts-dir", type=Path)
    parser.add_argument("--check-pdfs", action="store_true")
    parser.add_argument("--out-json", type=Path, default=HERE / "results.json")
    parser.add_argument("--out-md", type=Path, default=ROOT / "docs/datasheet_eval.md")
    args = parser.parse_args(argv)
    parts = read(args.manifest)["parts"]
    if args.check_pdfs:
        check_pdfs(parts)
    report = evaluate(parts, read(args.truth), args.drafts_dir)
    for path in (args.out_json, args.out_md):
        path.parent.mkdir(parents=True, exist_ok=True)
    args.out_json.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8")
    args.out_md.write_text(markdown(parts, report), encoding="utf8")
    print(report["status"], report["scope"])


if __name__ == "__main__":
    main()
