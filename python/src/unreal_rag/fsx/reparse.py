"""重解析点检测与安全遍历（02 §4.1）。

不跟随 junction/symlink/挂载点：采集与配置展开遇到重解析点即跳过并计数。
仅 Windows 语义（`st_file_attributes`），非 Windows 平台该属性缺省为 0，
`walk_nofollow` 退化为不跟随符号链接的普通遍历（`follow_symlinks=False`）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Iterator

__all__ = [
    "FILE_ATTRIBUTE_REPARSE_POINT",
    "WalkStats",
    "is_reparse_point",
    "walk_nofollow",
]

FILE_ATTRIBUTE_REPARSE_POINT = 0x400  # 从 stat 的 st_file_attributes 取


def is_reparse_point(path: str) -> bool:
    """路径本身（不跟随）是否为重解析点（junction/symlink/挂载点）。

    不存在或权限错误按 False 返回，由调用方处理（02 §4.1 计数的职责在 walk）。
    """
    try:
        st = os.lstat(path)
    except OSError:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT)


@dataclass
class WalkStats:
    """遍历计数（02 §4.1）：跳过项分别计入 reparse 与其它（含 OSError）。"""

    visited_dirs: int = 0
    files: int = 0
    skipped_reparse: int = 0
    skipped_other: int = 0


def walk_nofollow(root: str, stats: WalkStats | None = None) -> Iterator[tuple[str, list[str]]]:
    """等价 `os.walk(topdown=True)` 但不跟随任何重解析点，绝不 `followlinks=True`。

    yield `(dirpath, filenames)`；目录/文件条目遇到重解析点 → `skipped_reparse += 1`
    并跳过（不进入、不列出）；`os.scandir` 抛 `OSError` 的目录 → `skipped_other += 1`
    并跳过（不抛）。`stats` 省略时内部新建。
    """
    if stats is None:
        stats = WalkStats()
    queue: list[str] = [root]
    while queue:
        current = queue.pop(0)
        try:
            with os.scandir(current) as it:
                entries = list(it)
        except OSError:
            stats.skipped_other += 1
            continue
        stats.visited_dirs += 1
        files: list[str] = []
        subdirs: list[str] = []
        for entry in entries:
            try:
                st = entry.stat(follow_symlinks=False)
            except OSError:
                stats.skipped_other += 1
                continue
            if getattr(st, "st_file_attributes", 0) & FILE_ATTRIBUTE_REPARSE_POINT:
                stats.skipped_reparse += 1
                continue
            try:
                is_dir = entry.is_dir(follow_symlinks=False)
            except OSError:
                stats.skipped_other += 1
                continue
            if is_dir:
                subdirs.append(entry.path)
            else:
                files.append(entry.path)
                stats.files += 1
        yield current, files
        queue.extend(subdirs)
