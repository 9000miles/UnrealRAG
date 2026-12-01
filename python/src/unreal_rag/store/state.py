"""`state.json`（02 §3.1.1、03 §2.2）：唯一提交点的读、纯改写与原子落盘。

三态语义（T2-01 / T2-17、03 §8）：

- 缺失 → `StateRead(None, None)`：两通道视为 empty（由调用方取 `default_state`）。
- 不可解析 / 结构非法 → `StateRead(None, "STATE_UNREADABLE")`：freshness 记
  `unknown`，**绝不**回退默认态或猜「最新构建」。
- 合法 → `StateRead(state, None)`。

`write_channel` 是纯函数（T2-02 的基础）：只覆盖本通道字段，另一通道的键序与
内容原样保留；合并结果必须仍通过同一结构校验，否则拒绝（不落盘）。
"""

from __future__ import annotations

import copy
import json
import os
import re
from dataclasses import dataclass
from typing import Any, Mapping

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN
from unreal_rag.fsx.atomic import atomic_write_json
from unreal_rag.store import layout

__all__ = [
    "STATE_SCHEMA",
    "StateRead",
    "default_state",
    "load_state",
    "read_state",
    "write_channel",
    "save_state",
    "freshness",
]

STATE_SCHEMA = "unreal-rag.state/1"

CHANNELS = layout.CHANNELS

#: 每通道字段集合（02 §3.1.1 逐字；assets 特有 snapshot_at，text 特有 build_mode 等）
CHANNEL_FIELDS: dict[str, tuple[str, ...]] = {
    "text": (
        "build_id",
        "built_at",
        "status",
        "build_mode",
        "config_digest",
        "source_digest",
        "inventory_sha256",
        "contracts",
        "last_error",
    ),
    "assets": (
        "build_id",
        "built_at",
        "status",
        "snapshot_at",
        "contracts",
        "last_error",
    ),
}

#: 每通道契约角色（02 §3.1.1 的两套 contracts 键）
CHANNEL_CONTRACT_ROLES: dict[str, tuple[str, ...]] = {
    "text": ("embedding", "parser", "chunker"),
    "assets": ("embedding", "chunker", "extractor"),
}

STATUSES: frozenset[str] = frozenset({"ready", "empty", "disabled", "failed"})
_BUILD_MODES: frozenset[str] = frozenset({"full", "incremental"})

_CONTRACT_ID_RE = re.compile(r"\A[a-z][a-z0-9_]*@\d+\.\d+\.\d+\Z")
_DIGEST_RE = re.compile(r"\A[0-9a-f]{64}\Z")
_NONEMPTY_STR = (lambda v: isinstance(v, str) and v != "")


def _corrupt(detail: str) -> RagError:
    """结构非法；消息只带字段/规则名，不带路径与值（05 §7、01 不变量）。"""
    return RagError(ErrorCode.STORAGE_CORRUPT, message=f"state.json 结构非法：{detail}")


def _contract_id(role: str) -> str:
    """从 `contracts.frozen.FROZEN` 取角色契约 ID，不硬编码版本字面量。

    优先命中顶层键（如 `embedding@1.0.0`）；`extractor` 的内容表尚未入顶层键，
    其 ID 取 `asset_semantic_sections.contract` 的值。命中数 ≠ 1 属冻结表缺陷。
    """
    prefix = role + "@"
    hits: set[str] = set()
    for key, value in FROZEN.items():
        if _CONTRACT_ID_RE.fullmatch(key) and key.startswith(prefix):
            hits.add(key)
        if isinstance(value, str) and _CONTRACT_ID_RE.fullmatch(value) and value.startswith(prefix):
            hits.add(value)
        elif isinstance(value, dict):
            for inner in value.values():
                if isinstance(inner, str) and _CONTRACT_ID_RE.fullmatch(inner) and inner.startswith(prefix):
                    hits.add(inner)
    if len(hits) != 1:
        raise RuntimeError(f"冻结表中角色 {role!r} 的契约 ID 缺失或不唯一")
    return hits.pop()


def default_state(raw_engine_identity: str) -> dict[str, Any]:
    """新建/缺失项目的默认态：两通道 `status="empty"`（03 §3 步骤 2）。"""
    if not isinstance(raw_engine_identity, str) or not raw_engine_identity:
        raise RagError(ErrorCode.INVALID_REQUEST, details={"field": "raw_engine_identity"})
    return {
        "schema": STATE_SCHEMA,
        "raw_engine_identity": raw_engine_identity,
        "channels": {
            "text": {
                "build_id": None,
                "built_at": None,
                "status": "empty",
                "build_mode": None,
                "config_digest": None,
                "source_digest": None,
                "inventory_sha256": None,
                "contracts": {r: _contract_id(r) for r in CHANNEL_CONTRACT_ROLES["text"]},
                "last_error": None,
            },
            "assets": {
                "build_id": None,
                "built_at": None,
                "status": "empty",
                "snapshot_at": None,
                "contracts": {r: _contract_id(r) for r in CHANNEL_CONTRACT_ROLES["assets"]},
                "last_error": None,
            },
        },
    }


# ---------------------------------------------------------------- 结构校验


def _check_channel(channel: str, value: Any) -> None:
    if not isinstance(value, dict):
        raise _corrupt(f"channels.{channel} 不是对象")
    expected = set(CHANNEL_FIELDS[channel])
    actual = set(value)
    if actual != expected:
        missing = expected - actual
        extra = actual - expected
        if missing:
            raise _corrupt(f"channels.{channel} 缺字段 {sorted(missing)}")
        raise _corrupt(f"channels.{channel} 含未知字段 {sorted(extra)}")

    status = value["status"]
    if not isinstance(status, str) or status not in STATUSES:
        raise _corrupt(f"channels.{channel}.status 不在闭合集合")
    build_id = value["build_id"]
    if build_id is not None:
        if not isinstance(build_id, str) or not build_id:
            raise _corrupt(f"channels.{channel}.build_id 类型错")
        if not layout.is_valid_segment(build_id):
            raise _corrupt(f"channels.{channel}.build_id 非法目录名")
    if status == "ready" and build_id is None:
        raise _corrupt("ready 态必须有 build_id")
    if status == "empty" and build_id is not None:
        raise _corrupt("empty 态不得有 build_id")

    for field in ("built_at",) + (("snapshot_at",) if channel == "assets" else ()):
        v = value[field]
        if v is not None and not _NONEMPTY_STR(v):
            raise _corrupt(f"channels.{channel}.{field} 类型错")
    if channel == "text":
        mode = value["build_mode"]
        if mode is not None and mode not in _BUILD_MODES:
            raise _corrupt("channels.text.build_mode 非闭合值")
        for field in ("config_digest", "source_digest", "inventory_sha256"):
            v = value[field]
            if v is not None and (not isinstance(v, str) or not _DIGEST_RE.match(v)):
                raise _corrupt(f"channels.text.{field} 非 64 位小写 hex")

    contracts = value["contracts"]
    roles = CHANNEL_CONTRACT_ROLES[channel]
    if not isinstance(contracts, dict) or set(contracts) != set(roles):
        raise _corrupt(f"channels.{channel}.contracts 角色键不符")
    for rid in contracts.values():
        if not isinstance(rid, str) or not _CONTRACT_ID_RE.fullmatch(rid):
            raise _corrupt(f"channels.{channel}.contracts 值非契约 ID 形")

    last_error = value["last_error"]
    if last_error is not None:
        if not isinstance(last_error, dict) or set(last_error) != {"code", "at"}:
            raise _corrupt(f"channels.{channel}.last_error 结构须为 {{code, at}}")
        if last_error["code"] not in ErrorCode.__members__:
            raise _corrupt("last_error.code 不在 05 §7 闭合错误码集合")
        if not _NONEMPTY_STR(last_error["at"]):
            raise _corrupt("last_error.at 类型错")
    if status == "failed" and last_error is None:
        raise _corrupt("failed 态必须有 last_error")


def _validate_state(data: Any) -> dict[str, Any]:
    """合法则原样返回；任何偏差 → RagError(STORAGE_CORRUPT)。"""
    if not isinstance(data, dict):
        raise _corrupt("顶层不是对象")
    if data.get("schema") != STATE_SCHEMA:
        raise _corrupt("schema")
    if not _NONEMPTY_STR(data.get("raw_engine_identity")):
        raise _corrupt("raw_engine_identity")
    channels = data.get("channels")
    if not isinstance(channels, dict) or set(channels) != set(CHANNELS):
        raise _corrupt("channels 键集合必须恰为 {text, assets}")
    for name in CHANNELS:
        _check_channel(name, channels[name])
    return data


# ---------------------------------------------------------------- 读


def load_state(project_root: str) -> dict[str, Any] | None:
    """读并校验 `state.json`；文件不存在 → `None`；不可用 → 抛 STORAGE_CORRUPT。

    F-J #3（T2-17 绝不猜测）：路径上存在但不是普通文件（如目录）属不可用，
    不得按「缺失」落进空状态默认。
    """
    path = layout.state_path(project_root)
    if not os.path.exists(path):
        return None
    if not os.path.isfile(path):
        raise _corrupt("state.json 位置不是普通文件")
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise _corrupt("文件不可读或不是合法 JSON") from None
    return _validate_state(data)


@dataclass(frozen=True)
class StateRead:
    """三态读取结果：`(None, None)` 缺失；`(None, "STATE_UNREADABLE")` 不可用；否则正常。"""

    state: dict[str, Any] | None
    reason: str | None


def read_state(project_root: str) -> StateRead:
    """读取而不抛错；调用方据此区分 empty 默认与 `unknown`（03 §5、§8）。"""
    try:
        loaded = load_state(project_root)
    except RagError:
        return StateRead(None, "STATE_UNREADABLE")
    if loaded is None:
        return StateRead(None, None)
    return StateRead(loaded, None)


# ---------------------------------------------------------------- 写


def write_channel(
    state: dict[str, Any], channel: str, fields: Mapping[str, Any]
) -> dict[str, Any]:
    """纯函数：返回只更新 `channel` 字段后的新 dict（T2-02）。

    - 另一通道对象深拷贝隔离、键序原样保留。
    - `fields` 键必须 ⊆ 该通道闭合字段集；未知通道/字段 → `INVALID_REQUEST`。
    - 合并结果仍须通过结构校验（如 `ready` 必有 `build_id`），否则拒绝。
    """
    if not isinstance(channel, str) or channel not in CHANNELS:
        raise RagError(ErrorCode.INVALID_REQUEST, details={"field": "channel"})
    _validate_state(state)
    allowed = set(CHANNEL_FIELDS[channel])
    for key in fields:
        if key not in allowed:
            raise RagError(ErrorCode.INVALID_REQUEST, details={"field": str(key)})

    new_state = copy.deepcopy(state)
    target = new_state["channels"][channel]
    for key, value in fields.items():
        target[key] = value
    try:
        _validate_state(new_state)
    except RagError:
        raise RagError(
            ErrorCode.INVALID_REQUEST, message="通道字段更新后状态不自洽", details={"field": channel}
        ) from None
    return new_state


def save_state(project_root: str, state: dict[str, Any]) -> None:
    """校验后原子落盘到 `state_path`（唯一提交点，03 §2.2）。"""
    _validate_state(state)
    layout.ensure_store_dirs(project_root)
    atomic_write_json(layout.state_path(project_root), state)


# ---------------------------------------------------------------- freshness


def freshness(state: dict[str, Any], channel: str) -> tuple[str | None, str | None]:
    """由 `state.json` 单独可判定的 `(freshness, reason)`（03 §2.2 映射）。

    - `status != ready` → `(None, 映射值)`：empty → `NEVER_BUILT`、
      disabled → `ASSET_SCOPE_DISABLED`、failed → `last_error.code`。
    - `status == ready` → `(None, None)`：`fresh/stale` 依赖对账与监视器脏集
      （03 §5），本函数不猜——由调用方（P2-T3/T7）提供。
    """
    if not isinstance(channel, str) or channel not in CHANNELS:
        raise RagError(ErrorCode.INVALID_REQUEST, details={"field": "channel"})
    _validate_state(state)
    ch = state["channels"][channel]
    status = ch["status"]
    if status == "ready":
        return (None, None)
    if status == "empty":
        return (None, "NEVER_BUILT")
    if status == "disabled":
        return (None, "ASSET_SCOPE_DISABLED")
    return (None, ch["last_error"]["code"])
