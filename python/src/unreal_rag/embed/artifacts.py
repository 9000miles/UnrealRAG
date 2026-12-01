"""模型工件目录与 manifest 校验（02 §3.2、08 附录 A.5）。

- 用户数据根 = `%LOCALAPPDATA%/UnrealRAG/`；模型按 `models/<role>/<revision_dir>/` 存放，
  不混放。`user_data_root()` 复用 Task 4 `config.settings` 的唯一实现（re-export，不重复定义）。
- `manifest.json` 契约（schema `unreal-rag.artifact/1`）：
  `{"schema", "repo_id", "revision", "files": [{"name", "sha256", "bytes"}]}`，
  `files` 只列权重与 tokenizer/config，按文件名升序。
- 全部失败 → `RagError(RUNTIME_NOT_READY)`；错误信息不含绝对路径（日志纪律，01 不变量）。
  05 §7 中 `RUNTIME_NOT_READY` 的 details 允许键集合为空，故本模块不携带 details
  （简报「details 只含文件名」与闭合错误码表冲突，以错误码表为准）。
"""

from __future__ import annotations

import json
import os

from unreal_rag.config.settings import user_data_root
from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN

__all__ = [
    "user_data_root",
    "model_dir",
    "default_model_dir",
    "MANIFEST_BASENAME",
    "MANIFEST_SCHEMA",
    "read_manifest",
    "verify_manifest",
]

#: 唯一角色枚举（02 §3.2 模型目录）
_ROLES = frozenset({"embedding", "reranker"})

MANIFEST_BASENAME = "manifest.json"
MANIFEST_SCHEMA = "unreal-rag.artifact/1"

_BLOCKED_FILE_KEYS = ("schema", "repo_id", "revision", "files")


def _not_ready(message: str) -> RagError:
    return RagError(ErrorCode.RUNTIME_NOT_READY, message)


def model_dir(role: str, revision_dir: str) -> str:
    """`<用户数据根>/models/<role>/<revision_dir>`；非法 role → `INVALID_CONFIG`。"""
    if not isinstance(role, str) or role not in _ROLES:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "model.role", "reason": "角色必须为 embedding|reranker"},
        )
    if not isinstance(revision_dir, str) or not revision_dir or "/" in revision_dir or "\\" in revision_dir:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "model.revision_dir", "reason": "必须为单一目录名"},
        )
    return os.path.join(user_data_root(), "models", role, revision_dir)


def default_model_dir(role: str) -> str:
    """冻结工件目录（附录 A.5 `<role>_artifact.dir`）下的模型目录。"""
    artifact = FROZEN[f"{role}_artifact"]
    rel = str(artifact["dir"]).strip("/").replace("/", os.sep)
    return os.path.join(user_data_root(), rel)


def _check_relative_name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise _not_ready("manifest 文件条目名无效")
    norm = name.replace("\\", "/")
    if norm.startswith("/") or os.path.splitdrive(norm)[0] or ".." in norm.split("/"):
        raise _not_ready("manifest 文件条目名越界")
    return norm.replace("/", os.sep)


def read_manifest(dir: str) -> dict:
    """读取并结构校验 `dir/manifest.json`；失败 → `RUNTIME_NOT_READY`。"""
    path = os.path.join(dir, MANIFEST_BASENAME)
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        raise _not_ready("模型 manifest 缺失或不可解析") from None
    if not isinstance(raw, dict):
        raise _not_ready("模型 manifest 顶层必须是对象")
    if raw.get("schema") != MANIFEST_SCHEMA:
        raise _not_ready("模型 manifest schema 不符")
    for key in _BLOCKED_FILE_KEYS:
        if key not in raw:
            raise _not_ready("模型 manifest 缺少必需字段")
    if not isinstance(raw["repo_id"], str) or not isinstance(raw["revision"], str):
        raise _not_ready("模型 manifest 标识字段类型无效")
    files = raw["files"]
    if not isinstance(files, list) or not files:
        raise _not_ready("模型 manifest 文件清单无效")
    for entry in files:
        if not isinstance(entry, dict) or set(entry) != {"name", "sha256", "bytes"}:
            raise _not_ready("模型 manifest 文件条目字段不符")
        if not isinstance(entry["name"], str) or not isinstance(entry["sha256"], str):
            raise _not_ready("模型 manifest 文件条目类型无效")
        if isinstance(entry["bytes"], bool) or not isinstance(entry["bytes"], int):
            raise _not_ready("模型 manifest 文件条目字节数无效")
        _check_relative_name(entry["name"])
    return raw


def verify_manifest(dir: str) -> None:
    """逐一校验 manifest 列出的文件的 SHA-256 与字节数；不符/缺失 → `RUNTIME_NOT_READY`。"""
    manifest = read_manifest(dir)
    for entry in manifest["files"]:
        name = _check_relative_name(entry["name"])
        path = os.path.join(dir, name)
        digest = file_sha256(path)
        if digest is None:
            raise _not_ready("模型工件文件缺失或不可读")
        if digest != entry["sha256"].lower():
            raise _not_ready("模型工件摘要不符")
        size = os.path.getsize(path)
        if size != entry["bytes"]:
            raise _not_ready("模型工件字节数不符")


def file_sha256(path: str) -> str | None:
    """流式文件 SHA-256（小写 hex）；不可读 → None。"""
    import hashlib

    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
    except OSError:
        return None
    return h.hexdigest()


def manifest_entry_for(name: str, path: str) -> dict | None:
    """生成 manifest 文件条目 `{"name","sha256","bytes"}`；文件不可读 → None。"""
    digest = file_sha256(path)
    if digest is None:
        return None
    return {"name": name, "sha256": digest, "bytes": os.path.getsize(path)}
