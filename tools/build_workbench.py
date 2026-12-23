"""为每个可用场景、每个整数批量独立执行门禁与定价。只打包四份随附样本。"""
import argparse
from base64 import b64encode
from concurrent.futures import ProcessPoolExecutor
import gzip
import json
from pathlib import Path

from bomshift.ui.presets import CASES, LIMIT, MODES, Selection, metadata, preset, sample


def pack(selection):
    with preset(selection) as project:
        meta = metadata(project)
        rows, checks, indexes = [], [], {}
        for boards in range(1, LIMIT + 1):
            row = sample(project, boards)
            audit = row.pop("checks")
            key = json.dumps(audit, ensure_ascii=False)
            if key not in indexes:
                indexes[key] = len(checks)
                checks.append(audit)
            row["audit"] = indexes[key]
            rows.append(row)
        payload = json.dumps(dict(meta=meta, rows=rows, checks=checks),
                             ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        encoded = b64encode(gzip.compress(payload.encode(), compresslevel=6, mtime=0)).decode()
        return selection.key(), encoded


def build(target):
    from bomshift.ui.server import page
    selections = [Selection(case=case, mode=mode, g10=g10, boards=5)
                  for case in CASES for mode in (MODES if case != "field" else ("economic",))
                  for g10 in ((False, True) if case == "case3" else (False,))]
    with ProcessPoolExecutor(max_workers=4) as pool:
        packed = {}
        for name, encoded in pool.map(pack, selections):
            packed[name] = encoded
            print(name, LIMIT, flush=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("xb") as f:
        f.write(page(packed=packed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    build(parser.parse_args().out)
