"""存储布局（02 §3.1）：`<项目>/.rag/unreal-rag/` 内目录与文件路径的唯一出处。

- 本模块是存储路径拼接的唯一实现；其它模块（含 identity）一律经此取路径。
- 通道闭合集合 {text, assets}；其它值 → `INVALID_REQUEST`。
- 进入路径的标识符（`build_id`、`task_id`）按 02 §4 的 Windows 名字规则校验
  （复用 `fsx.paths`，不另起一套），拒绝分隔符/保留名/非法字符，防止被污染的
  `state.json` 把后续任务引到存储根之外。
"""

from __future__ import annotations

import os
import re
from typing import Iterable

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import case_key, invalid_name_reason, normalize_abs

__all__ = [
    "CHANNELS",
    "store_dir",
    "state_path",
    "lock_path",
    "channel_dir",
    "build_dir",
    "staging_dir",
    "cache_dir",
    "embeddings_cache_path",
    "tmp_dir",
    "ensure_store_dirs",
    "build_id_dirname",
    "is_valid_segment",
]

#: 通道闭合集合（02 §3.1：text 与 assets 两条独立通道）
CHANNELS: tuple[str, ...] = ("text", "assets")

#: 设计内目录（02 §3.1 目录树）：通道目录 + cache/staging/tmp；lock 是文件不是目录
_DESIGN_DIRS: tuple[str, ...] = ("text", "assets", "cache", "staging", "tmp")

# 目录名时间戳形 = 02 §3.1.1 示例 `20261130T101500Z`（不是 built_at 的 ISO 形）
_STAMP_RE = re.compile(r"\A\d{8}T\d{6}Z\Z")
# 摘要 = SHA-256 小写 hex（03 §1）
_DIGEST_RE = re.compile(r"\A[0-9a-f]{64}\Z")


def _invalid_name(field: str) -> RagError:
    return RagError(ErrorCode.INVALID_REQUEST, details={"field": field})


def store_dir(project_root: str) -> str:
    """`<项目根>/.rag/unreal-rag`（绝对规范路径，02 §3.1）。"""
    return os.path.join(normalize_abs(project_root), ".rag", "unreal-rag")


def state_path(project_root: str) -> str:
    """唯一提交点 `<store>/state.json`。"""
    return os.path.join(store_dir(project_root), "state.json")


def lock_path(project_root: str) -> str:
    """构建期独占锁文件 `<store>/lock`。"""
    return os.path.join(store_dir(project_root), "lock")


def channel_dir(project_root: str, channel: str) -> str:
    """`<store>/<channel>`；`channel` 必须 ∈ CHANNELS，否则 `INVALID_REQUEST`。"""
    if not isinstance(channel, str) or channel not in CHANNELS:
        raise _invalid_name("channel")
    return os.path.join(store_dir(project_root), channel)


def _require_segment(value: object, field: str) -> None:
    """单段目录名校验：非空、无分隔符/冒号，且过 02 §4 名字规则。"""
    if not isinstance(value, str) or not value:
        raise _invalid_name(field)
    if "/" in value or "\\" in value or ":" in value:
        raise _invalid_name(field)
    if invalid_name_reason(value) is not None:
        raise _invalid_name(field)


def is_valid_segment(value: object) -> bool:
    """单段目录名是否可安全进入存储路径（供 `state.json` 校验等复用，不抛错）。"""
    try:
        _require_segment(value, "segment")
    except RagError:
        return False
    return True


def build_dir(project_root: str, channel: str, build_id: str) -> str:
    """`<store>/<channel>/<build_id>`；非法通道或非法目录名 → `INVALID_REQUEST`。"""
    _require_segment(build_id, "build_id")
    return os.path.join(channel_dir(project_root, channel), build_id)


def staging_dir(project_root: str, task_id: str) -> str:
    """`<store>/staging/<task_id>`；非法任务名 → `INVALID_REQUEST`。"""
    _require_segment(task_id, "task_id")
    return os.path.join(store_dir(project_root), "staging", task_id)


def cache_dir(project_root: str) -> str:
    return os.path.join(store_dir(project_root), "cache")


def embeddings_cache_path(project_root: str) -> str:
    """`<store>/cache/embeddings.sqlite`（03 §6，可整体删除）。"""
    return os.path.join(cache_dir(project_root), "embeddings.sqlite")


def tmp_dir(project_root: str) -> str:
    return os.path.join(store_dir(project_root), "tmp")


def ensure_store_dirs(project_root: str) -> None:
    """只创建 02 §3.1 目录树中存在的目录；幂等，不建任何设计外目录。"""
    store = store_dir(project_root)
    for name in ("", *_DESIGN_DIRS):
        os.makedirs(os.path.join(store, name) if name else store, exist_ok=True)


def build_id_dirname(existing_names: Iterable[str], built_at_utc: str, source_digest: str) -> str:
    """按 03 §2.2 生成构建目录名：`<UTC 时间戳>-<source_digest 前 8 字符>`。

    - `built_at_utc` 必须是目录名形时间戳（如 `20261130T101500Z`）；把 `built_at`
      字段那种 `2026-11-30T10:15:00Z` 传进来 → `INVALID_REQUEST`（两者不同，别混）。
    - `source_digest` 必须是 SHA-256 小写 hex。
    - 与 `existing_names` 冲突时依次追加 `-2`、`-3`（再冲突继续递增），
      比较按 Windows 大小写不敏感语义（`case_key`）。
    """
    if not isinstance(built_at_utc, str) or not _STAMP_RE.match(built_at_utc):
        raise _invalid_name("built_at_utc")
    if not isinstance(source_digest, str) or not _DIGEST_RE.match(source_digest):
        raise _invalid_name("source_digest")

    base = f"{built_at_utc}-{source_digest[:8]}"
    taken = {case_key(name) for name in existing_names}
    if case_key(base) not in taken:
        return base
    n = 2
    while case_key(f"{base}-{n}") in taken:
        n += 1
    return f"{base}-{n}"
