"""解压后仅用标准库校验参赛包和证据目录。不执行包内脚本。"""

from hashlib import sha256
import json
from pathlib import Path
import sys


def verify(folder):
    folder = folder.resolve(strict=True)
    paths = json.loads((folder / "SHA256.json").read_bytes())
    if not paths:
        raise ValueError("清单为空")
    for name, expected in paths.items():
        file = (folder / name).resolve(strict=True)
        if not file.is_relative_to(folder) or not file.is_file():
            raise ValueError("清单路径越界")
        if sha256(file.read_bytes()).hexdigest() != expected:
            raise ValueError(f"文件哈希不符 {name}")
    print(f"校验通过 {len(paths)} 个清单文件")


if __name__ == "__main__":
    root = Path(sys.argv[1]) if len(sys.argv) > 1 else Path.cwd()
    verify(root)
    if (root / "evidence").is_dir():
        verify(root / "evidence")
