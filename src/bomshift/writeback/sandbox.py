"""仅复制独立工程目录。备份不交给客户端，失败副本原样隔离。"""

import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
from datetime import datetime, timezone
from uuid import uuid4

from bomshift.report.analysis import digest


def save(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8")


def _check_path(path):
    mode = path.lstat()
    if stat.S_ISLNK(mode.st_mode) or getattr(mode, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"工程目录包含链接或重解析点 {path}")
    if not (stat.S_ISREG(mode.st_mode) or stat.S_ISDIR(mode.st_mode)):
        raise ValueError(f"不支持的工程文件 {path}")


def manifest(root):
    _check_path(root)
    files = {}
    def fail(exc):
        raise exc
    for parent, folders, names in os.walk(root, onerror=fail):
        for name in folders + names:
            _check_path(Path(parent, name))
        for name in names:
            path = Path(parent, name)
            files[path.relative_to(root).as_posix()] = digest(path)
    return files


def fingerprint(files):
    data = json.dumps(files, sort_keys=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(data).hexdigest()


class Sandbox:
    def __init__(self, project, destination, expected=None):
        _check_path(project)
        project = project.resolve(strict=True)
        self.root = project.parent
        dest = destination.resolve() / ".bomshift_work"
        if dest.is_relative_to(self.root) or self.root.is_relative_to(dest):
            raise ValueError("工作区与原工程目录不能重叠")
        if project.suffix.lower() != ".eprj3" or not project.is_file():
            raise ValueError("模式 A 需要独立目录内的 .eprj3 文件")
        self.files = manifest(self.root)
        if sum(name.lower().endswith(".eprj3") for name in self.files) != 1:
            raise ValueError("目录须仅包含一个工程")
        self.sha = fingerprint(self.files)
        if expected is not None and expected != self.sha:
            raise ValueError("计划与原工程 SHA-256 不匹配")
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest.mkdir(parents=True, exist_ok=True)
        _check_path(dest)
        self.run = dest / f"{stamp}_{self.sha[:12]}_{uuid4().hex[:10]}"
        self.run.mkdir()
        self.backup = self.run / "backup"
        self.copy = self.run / "copy"
        self.project = self.copy / project.name
        save(self.run / "manifest.json", self.files)
        shutil.copytree(self.root, self.backup, symlinks=True)
        self.check()
        self.restore()

    def check(self):
        if manifest(self.root) != self.files or manifest(self.backup) != self.files:
            raise ValueError("原工程或备份 SHA-256 已变化")

    def restore(self):
        if manifest(self.backup) != self.files:
            raise ValueError("备份不完整，禁止恢复")
        shutil.copytree(self.backup, self.copy, symlinks=True)
        if manifest(self.copy) != self.files:
            raise ValueError("副本 SHA-256 校验失败")

    def rollback(self):
        failed = self.run / "failed"
        if manifest(self.backup) != self.files:
            raise ValueError("备份已变化，禁止恢复")
        current = manifest(self.copy)
        try:
            self.copy.rename(failed)
        except PermissionError:
            # Windows 的文件监视器可能仍持有目录句柄。先保全所有文件，再逐项原子替换。
            shutil.copytree(self.copy, failed, symlinks=True)
            if manifest(failed) != current or manifest(self.copy) != current:
                raise ValueError("失败证据不一致，拒绝覆盖仍被写入的文件")
            for name, sha in self.files.items():
                if current.get(name) == sha:
                    continue
                target = self.copy / name
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = self.run / uuid4().hex
                shutil.copy2(self.backup / name, temp)
                if digest(temp) != sha:
                    raise ValueError("恢复文件 SHA-256 不匹配")
                os.replace(temp, target)
            for name in current.keys() - self.files.keys():
                extra = self.copy / name
                if digest(extra) != current[name]:
                    raise ValueError("额外文件仍被写入")
                extra.rename(self.run / uuid4().hex)
            if manifest(self.copy) != self.files:
                raise ValueError("恢复后副本 SHA-256 校验失败")
        else:
            self.restore()
