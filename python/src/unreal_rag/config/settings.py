"""用户设置（02 §3.2）：`%LOCALAPPDATA%/UnrealRAG/settings.yaml`。

闭合字段校验；缺失字段用内置默认；文件不存在 → 默认（不写盘）。
所有违规 → `RagError(INVALID_CONFIG)`，`details` 仅用合法键，值不含绝对路径。
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field

import yaml

from unreal_rag.contracts import frozen
from unreal_rag.contracts.errors import ErrorCode, RagError

__all__ = [
    "CenterSettings",
    "Settings",
    "user_data_root",
    "settings_path",
    "load_settings",
]

# 宿主适配器名与 compute 值取自 frozen（08 附录 A.7），不硬编码字面量
_ALLOWED_HOSTS = frozenset(frozen.FROZEN["host_config_paths"])
_PYTHON_MODES = frozenset({"managed", "system"})
_COMPUTE_MODES = frozenset({frozen.FROZEN["compute"]})
_TEXT_POLICIES = frozenset({"vector_only", "allow_text"})

_TOP_KEYS = frozenset({"schema_version", "runtime", "center", "text_sync", "hosts"})
_RUNTIME_KEYS = frozenset({"python", "compute"})
_CENTER_KEYS = frozenset({"origin", "query_text_policy"})
_TEXT_SYNC_KEYS = frozenset({"watch"})

# http://host:port 形式（host 允许字母数字与 . - _，port 数字）
_ORIGIN_RE = re.compile(r"^http://[A-Za-z0-9._-]+:\d{1,5}$")

#: details.reason 回显未知键名时的截断长度（防病态文件塞长串）
_MAX_KEY_CHARS = 64


def _short_key(key: str) -> str:
    return key[:_MAX_KEY_CHARS]


@dataclass(frozen=True)
class CenterSettings:
    origin: str | None
    query_text_policy: str


@dataclass(frozen=True)
class Settings:
    schema_version: int
    runtime_python: str
    runtime_compute: str
    center: CenterSettings
    text_sync_watch: bool
    hosts: dict[str, str] = field(default_factory=dict)


def _invalid(field_name: str, reason: str) -> RagError:
    return RagError(ErrorCode.INVALID_CONFIG, details={"field": field_name, "reason": reason})


def user_data_root() -> str:
    local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    return os.path.join(local, "UnrealRAG")


def settings_path(root: str | None = None) -> str:
    base = root if root is not None else user_data_root()
    return os.path.join(base, "settings.yaml")


def _check_unknown(raw: dict, allowed: frozenset[str], where: str) -> None:
    unknown = set(raw) - allowed
    if unknown:
        raise _invalid(where, f"未知字段：{sorted(_short_key(str(k)) for k in unknown)}")


def load_settings(path: str | None = None) -> Settings:
    resolved = path if path is not None else settings_path()
    if not os.path.isfile(resolved):
        if os.path.exists(resolved):
            # 路径存在但不是文件（如目录）：配置错误而非缺省
            raise _invalid("settings", "not_a_file")
        return Settings(
            schema_version=1,
            runtime_python="managed",
            runtime_compute=frozen.FROZEN["compute"],
            center=CenterSettings(origin=None, query_text_policy="vector_only"),
            text_sync_watch=True,
            hosts={},
        )

    try:
        with open(resolved, "r", encoding="utf-8-sig") as fh:
            raw = yaml.safe_load(fh)
    except yaml.YAMLError:
        raise _invalid("settings", "YAML 解析失败") from None
    except UnicodeDecodeError:
        # 非 UTF-8（如 GBK 存盘）：固定 reason，不回显文件内容或路径
        raise _invalid("settings", "encoding") from None
    except OSError:
        raise _invalid("settings", "设置文件不可读") from None

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise _invalid("settings", "顶层必须是映射")
    _check_unknown(raw, _TOP_KEYS, "settings")

    version = raw.get("schema_version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise _invalid("schema_version", "仅支持 schema_version 1")

    runtime = raw.get("runtime", {})
    if not isinstance(runtime, dict):
        raise _invalid("runtime", "必须是映射")
    _check_unknown(runtime, _RUNTIME_KEYS, "runtime")
    py = runtime.get("python", "managed")
    if not isinstance(py, str) or py not in _PYTHON_MODES:
        raise _invalid("runtime.python", "必须为 managed|system")
    compute = runtime.get("compute", frozen.FROZEN["compute"])
    if not isinstance(compute, str) or compute not in _COMPUTE_MODES:
        raise _invalid("runtime.compute", "首版仅支持 cuda")

    center_raw = raw.get("center", {})
    if not isinstance(center_raw, dict):
        raise _invalid("center", "必须是映射")
    _check_unknown(center_raw, _CENTER_KEYS, "center")
    origin = center_raw.get("origin", None)
    if origin is not None:
        if not isinstance(origin, str) or not _ORIGIN_RE.match(origin):
            raise _invalid("center.origin", "须为 null 或 http://host:port")
    policy = center_raw.get("query_text_policy", "vector_only")
    if not isinstance(policy, str) or policy not in _TEXT_POLICIES:
        raise _invalid("center.query_text_policy", "必须为 vector_only|allow_text")

    text_sync = raw.get("text_sync", {})
    if not isinstance(text_sync, dict):
        raise _invalid("text_sync", "必须是映射")
    _check_unknown(text_sync, _TEXT_SYNC_KEYS, "text_sync")
    watch = text_sync.get("watch", True)
    if not isinstance(watch, bool):
        raise _invalid("text_sync.watch", "必须为布尔值")

    hosts_raw = raw.get("hosts", {})
    if hosts_raw is None:
        hosts_raw = {}
    if not isinstance(hosts_raw, dict):
        raise _invalid("hosts", "必须是映射")
    hosts: dict[str, str] = {}
    for key, value in hosts_raw.items():
        if key not in _ALLOWED_HOSTS:
            raise _invalid("hosts", f"未知适配器：{_short_key(str(key))}")
        if not isinstance(value, str):
            raise _invalid(f"hosts.{key}", "值必须为字符串路径")
        hosts[key] = value

    return Settings(
        schema_version=1,
        runtime_python=py,
        runtime_compute=compute,
        center=CenterSettings(origin=origin, query_text_policy=policy),
        text_sync_watch=watch,
        hosts=hosts,
    )
