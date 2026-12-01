"""身份记录与检测状态（02 §2.2 ~ §2.3）。

`identity.json` 位于 `<项目>/.rag/unreal-rag/`，原子写（临时文件 + `os.replace`）。
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, dataclass
from datetime import datetime, timezone

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.atomic import atomic_write_bytes
from unreal_rag.identity.discovery import Project, normalize_path
from unreal_rag.identity.engine import read_engine_identity
from unreal_rag.store import layout as store_layout

__all__ = [
    "IDENTITY_SCHEMA",
    "IdentityRecord",
    "IdentityState",
    "store_dir",
    "identity_path",
    "read_identity",
    "write_identity",
    "detect_identity_state",
]

IDENTITY_SCHEMA = "unreal-rag.identity/1"

_REQUIRED_FIELDS = (
    "schema",
    "raw_engine_identity",
    "relative_uproject_path",
    "created_at",
)


@dataclass(frozen=True)
class IdentityRecord:
    schema: str
    raw_engine_identity: str
    relative_uproject_path: str
    created_at: str


@dataclass(frozen=True)
class IdentityState:
    status: str  # matched|engine_changed|path_changed|missing（02 §2.3 四态封闭）
    current_raw_engine_identity: str | None
    recorded: IdentityRecord | None


def store_dir(project_root: str) -> str:
    """委托 `store.layout`（P2-T1）：存储路径拼接的唯一出处，不留第二套。"""
    return store_layout.store_dir(project_root)


def identity_path(project_root: str) -> str:
    return os.path.join(store_dir(project_root), "identity.json")


def read_identity(project_root: str) -> IdentityRecord | None:
    """读取 `identity.json`；不存在 → None。schema 不符/字段缺失/类型错 → INVALID_CONFIG。"""
    path = identity_path(project_root)
    if not os.path.isfile(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise RagError(
            ErrorCode.INVALID_CONFIG, details={"reason": "identity.json 不是合法 JSON"}
        ) from None
    if not isinstance(data, dict):
        raise RagError(
            ErrorCode.INVALID_CONFIG, details={"reason": "identity.json 顶层不是对象"}
        )
    for field in _REQUIRED_FIELDS:
        if field not in data:
            raise RagError(
                ErrorCode.INVALID_CONFIG,
                details={"field": field, "reason": "字段缺失"},
            )
    if data["schema"] != IDENTITY_SCHEMA:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "schema", "reason": "schema 不符"},
        )
    for field in ("raw_engine_identity", "relative_uproject_path", "created_at"):
        if not isinstance(data[field], str):
            raise RagError(
                ErrorCode.INVALID_CONFIG,
                details={"field": field, "reason": "字段非字符串"},
            )
    return IdentityRecord(
        schema=data["schema"],
        raw_engine_identity=data["raw_engine_identity"],
        relative_uproject_path=data["relative_uproject_path"],
        created_at=data["created_at"],
    )


def _format_utc(dt: datetime) -> str:
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def write_identity(project: Project, *, now: datetime | None = None) -> IdentityRecord:
    """从当前 `.uproject` 读引擎身份并原子写 `identity.json`（覆盖旧记录）。

    F-H：原子提交走 `fsx.atomic.atomic_write_bytes`（T2-03 验证过的唯一写手），
    本模块不再自带 mkstemp/fsync/os.replace 副本；失败归一为
    `RagError(STORAGE_CORRUPT)`（05 §7 既有码，与原子写失败语义最贴切，
    理由见 fsx/atomic 模块 docstring），不再裸抛 `OSError`。
    身份文档自有序列化方言（UTF-8、`ensure_ascii=False`、缩进 2、
    行尾 CRLF——与旧文本模式写盘逐字节一致，02 §2.2 升级不改写既有字节），
    字节组装在落盘前完成，原子层只管提交。
    """
    raw = read_engine_identity(project.uproject_path)
    created_at = _format_utc(now if now is not None else datetime.now(timezone.utc))
    record = IdentityRecord(
        schema=IDENTITY_SCHEMA,
        raw_engine_identity=raw,
        relative_uproject_path=project.relative_uproject_path,
        created_at=created_at,
    )
    os.makedirs(store_dir(project.root), exist_ok=True)
    text = json.dumps(asdict(record), ensure_ascii=False, indent=2)
    # 与旧实现 `os.fdopen(fd, "w", encoding="utf-8")` 文本模式逐字节等价：
    # Windows newline=None 把逻辑换行 \n 翻译为 \r\n。
    atomic_write_bytes(identity_path(project.root), text.replace("\n", "\r\n").encode("utf-8"))
    return record


def _find_recorded(names: list[str], recorded_rel: str) -> str | None:
    """大小写不敏感匹配记录中的相对路径（Windows 语义，02 §4.5）。"""
    key = recorded_rel.replace("\\", "/").casefold()
    for name in names:
        if name.replace("\\", "/").casefold() == key:
            return name
    return None


def detect_identity_state(project_root: str) -> IdentityState | None:
    """每次项目活动/构建/`index_status` 重新计算身份漂移状态。

    `identity.json` 记录不存在 → 返回 `None`（缺席不是状态，02 §2.3 四态封闭；
    调用方无法把「还没建记录」误当成一种漂移状态），且不写盘、不探测
    （写盘只经 `write_identity`）。
    `engine_changed` 优先于 `path_changed`（二者同时变化报 `engine_changed`）。
    """
    root = normalize_path(project_root)
    record = read_identity(root)
    names = _direct_uprojects(root)

    if record is None:
        return None

    if not names:
        return IdentityState("missing", None, record)

    present = _find_recorded(names, record.relative_uproject_path)
    if present is not None:
        current = read_engine_identity(os.path.join(root, present))
        status = "matched" if current == record.raw_engine_identity else "engine_changed"
        return IdentityState(status, current, record)

    # 记录中的 .uproject 不在（改名/移动）：engine_changed 优先于 path_changed。
    # F-G（02 §2.1）：回退分支面对多个候选不猜测——多候选抛 PROJECT_AMBIGUOUS
    # （details 只列文件名，构造复用 discovery._ambiguous，与发现规则同一出处）。
    if len(names) > 1:
        from unreal_rag.identity.discovery import _ambiguous

        raise _ambiguous(root, names)
    current = read_engine_identity(os.path.join(root, names[0]))
    if current != record.raw_engine_identity:
        return IdentityState("engine_changed", current, record)
    return IdentityState("path_changed", current, record)


def _direct_uprojects(project_root: str) -> list[str]:
    from unreal_rag.identity.discovery import _uprojects_in

    return _uprojects_in(project_root)
