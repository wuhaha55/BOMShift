"""Refresh the bundled basic/preferred parts mirror from its upstream GitHub Pages CSV.

Exit codes: 0 = refreshed or already current; 1 = upstream invalid / fetch failed;
2 = --check found the mirror older than --max-age-days.
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "src" / "bomshift" / "data"
CSV = DATA / "basic_ref_parts.csv"
META = DATA / "basic_ref_meta.json"
LIMIT = 16 * 1024 * 1024


def _counts(raw):
    from io import StringIO
    import csv as _csv
    reader = _csv.DictReader(StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
    if not {"lcsc", "basic", "preferred"} <= set(reader.fieldnames or ()):
        raise ValueError("镜像表头不完整")
    basic = preferred = rows = 0
    for row in reader:
        rows += 1
        basic += row["basic"] == "1"
        preferred += row["preferred"] == "1"
    return dict(rows=rows, basic_count=basic, preferred_count=preferred)


def fetch(url, timeout=90):
    request = urllib.request.Request(url, headers={"User-Agent": "bomshift-mirror-refresh/1.0"})
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read(LIMIT + 1)
        modified = getattr(response, "headers", {}).get("Last-Modified")
    if not 0 < len(raw) <= LIMIT:
        raise ValueError("镜像为空或超过 16 MiB")
    return raw, modified


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", help="覆盖源地址（必须是 GitHub Pages HTTPS CSV）")
    parser.add_argument("--check", action="store_true", help="只检查时效，不下载写入")
    parser.add_argument("--max-age-days", type=int, default=7)
    parser.add_argument("--dry-run", action="store_true", help="下载校验但不写文件")
    args = parser.parse_args(argv)

    meta = json.loads(META.read_text("utf-8"))
    if args.check:
        stamp = parsedate_to_datetime(meta["last_modified"])
        age = (datetime.now(timezone.utc) - stamp.astimezone(timezone.utc)).days
        print(json.dumps(dict(last_modified=meta["last_modified"], age_days=age,
                              sha256=meta["sha256"], max_age_days=args.max_age_days), ensure_ascii=False))
        return 0 if age <= args.max_age_days else 2

    url = args.url or meta["source_url"]
    if not url.startswith("https://") or ".github.io/" not in url or not url.endswith(".csv"):
        raise SystemExit("源地址必须是 GitHub Pages 的 HTTPS CSV")
    raw, modified = fetch(url)
    from bomshift.ingest.basic_matcher import Index
    db = Index(raw)  # same validation gate as runtime
    counts = _counts(raw)
    digest = hashlib.sha256(raw).hexdigest()
    changed = digest != meta.get("sha256") or raw != CSV.read_bytes()
    if not modified:
        modified = meta.get("last_modified") or format_datetime(datetime.now(timezone.utc), usegmt=True)
    new_meta = dict(meta, last_modified=modified, sha256=digest, **counts)
    print(json.dumps(dict(changed=changed, sha256=digest, last_modified=modified, **counts,
                          indexed=len(db.codes)), ensure_ascii=False))
    if args.dry_run or not changed:
        return 0
    for path, payload in ((CSV, raw), (META, (json.dumps(new_meta, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))):
        fd, temp = tempfile.mkstemp(dir=DATA, prefix=path.name + ".", suffix=".tmp")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(payload)
            os.replace(temp, path)
        finally:
            if os.path.exists(temp):
                os.unlink(temp)
    return 0


if __name__ == "__main__":
    sys.exit(main())
