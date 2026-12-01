"""项目配置（02 §5、08 附录 A.3）。

`<项目>/.rag/unreal-rag.yaml`：全部字段闭合、未知字段拒绝；安全排除不可覆盖；
配置文件不存在 → 内置默认（不写盘）。所有违规 → `RagError(INVALID_CONFIG)`，
`details` 仅用合法键（`field`/`reason`），值不含绝对路径。

错误码说明（简报 vs 文档冲突，以文档为准）：`schema_version != 1` 归 `INVALID_CONFIG`
（02 §5「存在但 schema 不符或含未知字段 → INVALID_CONFIG」），非简报 T1-22 正文所称的
`INVALID_REQUEST`。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

import yaml

from unreal_rag.contracts import frozen
from unreal_rag.contracts.digest import canonical_sha256
from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import normalize_abs, validate_glob_under_root

__all__ = [
    "PROJECT_CONFIG_BASENAME",
    "SAFETY_EXCLUDE_PATTERNS",
    "TextConfig",
    "AssetsConfig",
    "ProjectConfig",
    "config_path",
    "load_project_config",
    "effective_exclude",
    "config_to_dict",
    "config_template",
]

PROJECT_CONFIG_BASENAME = "unreal-rag.yaml"

#: 不可覆盖的安全排除（02 §5：各层级的 .git/、.rag/、Binaries/、Intermediate/、
#: Saved/、DerivedDataCache/、node_modules/）。与 08 附录 A.3 `text_exclude_default`
#: 同一组模式。重解析点由 `fsx` 在采集期处理，不在此列。
SAFETY_EXCLUDE_PATTERNS: tuple[str, ...] = tuple(frozen.FROZEN["text_exclude_default"])

# 允许的顶层/分节键（闭合）
_TOP_KEYS = frozenset({"schema_version", "text", "assets"})
_TEXT_KEYS = frozenset({"include", "exclude", "max_file_bytes"})
_ASSETS_KEYS = frozenset({"enabled", "mounts", "exclude"})

# 挂载点禁用前缀（02 §5）
_FORBIDDEN_MOUNTS = ("/Engine", "/Script", "/Temp")

#: details.reason 回显未知键名时的截断长度（防病态文件把长串塞进 details）
_MAX_KEY_CHARS = 64


def _short_key(key: str) -> str:
    return key[:_MAX_KEY_CHARS]


@dataclass(frozen=True)
class TextConfig:
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    max_file_bytes: int


@dataclass(frozen=True)
class AssetsConfig:
    enabled: bool
    mounts: tuple[str, ...]
    exclude: tuple[str, ...]


@dataclass(frozen=True)
class ProjectConfig:
    schema_version: int
    text: TextConfig
    assets: AssetsConfig
    config_digest: str


def _invalid(field: str, reason: str) -> RagError:
    return RagError(ErrorCode.INVALID_CONFIG, details={"field": field, "reason": reason})


def config_path(project_root: str) -> str:
    return os.path.join(normalize_abs(project_root), ".rag", PROJECT_CONFIG_BASENAME)


def _default_text() -> TextConfig:
    return TextConfig(
        include=tuple(frozen.FROZEN["text_include_default"]),
        exclude=tuple(frozen.FROZEN["text_exclude_default"]),
        max_file_bytes=int(frozen.FROZEN["max_file_bytes"]),
    )


def _default_assets() -> AssetsConfig:
    return AssetsConfig(enabled=True, mounts=("/Game",), exclude=())


def _build(schema_version: int, text: TextConfig, assets: AssetsConfig) -> ProjectConfig:
    cfg = ProjectConfig(
        schema_version=schema_version, text=text, assets=assets, config_digest=""
    )
    digest = canonical_sha256(config_to_dict(cfg))
    return ProjectConfig(
        schema_version=schema_version, text=text, assets=assets, config_digest=digest
    )


def _as_str_tuple(value: Any, field: str) -> tuple[str, ...]:
    """转字符串元组。模式串不做空白裁剪：按字面处理，含空白的模式由 fsx 名字规则裁决。"""
    if not isinstance(value, (list, tuple)):
        raise _invalid(field, "必须是字符串列表")
    out: list[str] = []
    for item in value:
        if not isinstance(item, str):
            raise _invalid(field, "模式必须是字符串")
        out.append(item)
    return tuple(out)


def _validate_glob(pattern: str, field: str, project_root_abs: str) -> None:
    # validate_glob_under_root 自身抛 INVALID_CONFIG（details 不含绝对路径）
    validate_glob_under_root(pattern, project_root_abs)


def _load_text(raw: Any, project_root_abs: str) -> TextConfig:
    if raw is None:
        return _default_text()
    if not isinstance(raw, dict):
        raise _invalid("text", "必须是映射")
    unknown = set(raw) - _TEXT_KEYS
    if unknown:
        raise _invalid("text", f"未知字段：{sorted(_short_key(str(k)) for k in unknown)}")

    include = _as_str_tuple(raw.get("include", _default_text().include), "text.include")
    exclude = _as_str_tuple(raw.get("exclude", _default_text().exclude), "text.exclude")
    if not include:
        raise _invalid("text.include", "至少一项")

    if "max_file_bytes" in raw:
        mfb = raw["max_file_bytes"]
        if isinstance(mfb, bool) or not isinstance(mfb, int):
            raise _invalid("text.max_file_bytes", "必须为整数")
        if mfb < 0:
            raise _invalid("text.max_file_bytes", "不能为负")
        # 控制者裁决：0 与省略等价——在构造 config_to_dict 之前规范化为冻结默认，
        # 使「无文件 / 省略键 / 显式 0」得到同一个 config_digest（02 §5）。
        max_file_bytes = int(frozen.FROZEN["max_file_bytes"]) if mfb == 0 else int(mfb)
    else:
        max_file_bytes = int(frozen.FROZEN["max_file_bytes"])

    for pat in include:
        _validate_glob(pat, "text.include", project_root_abs)
    for pat in exclude:
        _validate_glob(pat, "text.exclude", project_root_abs)

    return TextConfig(include=include, exclude=exclude, max_file_bytes=max_file_bytes)


def _load_assets(raw: Any) -> AssetsConfig:
    if raw is None:
        return _default_assets()
    if not isinstance(raw, dict):
        raise _invalid("assets", "必须是映射")
    unknown = set(raw) - _ASSETS_KEYS
    if unknown:
        raise _invalid("assets", f"未知字段：{sorted(_short_key(str(k)) for k in unknown)}")

    enabled = raw.get("enabled", True)
    if not isinstance(enabled, bool):
        raise _invalid("assets.enabled", "必须为布尔值")

    mounts = _as_str_tuple(raw.get("mounts", _default_assets().mounts), "assets.mounts")
    for m in mounts:
        if not m.startswith("/"):
            raise _invalid("assets.mounts", "挂载点必须以 / 开头")
        if any(m == fm or m.startswith(fm + "/") for fm in _FORBIDDEN_MOUNTS):
            raise _invalid("assets.mounts", f"挂载点被禁止：{m}")

    exclude = _as_str_tuple(raw.get("exclude", ()), "assets.exclude")
    # 无论 enabled 与否，其余字段仍需合法
    return AssetsConfig(enabled=enabled, mounts=mounts, exclude=exclude)


def load_project_config(project_root: str) -> ProjectConfig:
    path = config_path(project_root)
    root_abs = normalize_abs(project_root)
    if not os.path.isfile(path):
        if os.path.exists(path):
            # 路径存在但不是文件（如目录）：配置错误而非缺省
            raise _invalid("config", "not_a_file")
        return _build(1, _default_text(), _default_assets())

    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            raw = yaml.safe_load(fh)
    except yaml.YAMLError:
        raise _invalid("config", "YAML 解析失败") from None
    except UnicodeDecodeError:
        # 非 UTF-8（如 GBK 存盘）：固定 reason，不回显文件内容或路径
        raise _invalid("config", "encoding") from None
    except OSError:
        raise _invalid("config", "配置文件不可读") from None

    if raw is None:
        raw = {}
    if not isinstance(raw, dict):
        raise _invalid("config", "顶层必须是映射")

    if "center" in raw:
        raise _invalid("center", "center 只能在用户设置中配置")
    unknown = set(raw) - _TOP_KEYS
    if unknown:
        raise _invalid("config", f"未知字段：{sorted(_short_key(str(k)) for k in unknown)}")

    version = raw.get("schema_version", 1)
    if isinstance(version, bool) or not isinstance(version, int) or version != 1:
        raise _invalid("schema_version", "仅支持 schema_version 1")

    text = _load_text(raw.get("text"), root_abs)
    assets = _load_assets(raw.get("assets"))
    return _build(1, text, assets)


def effective_exclude(cfg: ProjectConfig) -> tuple[str, ...]:
    """SAFETY_EXCLUDE ∪ cfg.text.exclude，去重、稳定顺序（安全排除在前）。"""
    seen: set[str] = set()
    out: list[str] = []
    for pat in SAFETY_EXCLUDE_PATTERNS:
        if pat not in seen:
            seen.add(pat)
            out.append(pat)
    for pat in cfg.text.exclude:
        if pat not in seen:
            seen.add(pat)
            out.append(pat)
    return tuple(out)


def config_to_dict(cfg: ProjectConfig) -> dict[str, Any]:
    """参与 `config_digest` 的规范 dict（键序无关，列表按书写顺序）。"""
    return {
        "schema_version": cfg.schema_version,
        "text": {
            "include": list(cfg.text.include),
            "exclude": list(cfg.text.exclude),
            "max_file_bytes": cfg.text.max_file_bytes,
        },
        "assets": {
            "enabled": cfg.assets.enabled,
            "mounts": list(cfg.assets.mounts),
            "exclude": list(cfg.assets.exclude),
        },
    }


_TEMPLATE_FIELDS: tuple[dict[str, Any], ...] = (
    {
        "name": "schema_version",
        "path": "schema_version",
        "type": "int",
        "default": 1,
        "required": True,
        "description": "配置 schema 版本，仅支持 1",
    },
    {
        "name": "include",
        "path": "text.include",
        "type": "list[str]",
        "default": list(frozen.FROZEN["text_include_default"]),
        "required": False,
        "description": "文本采集范围（项目根相对 glob），至少一项",
    },
    {
        "name": "exclude",
        "path": "text.exclude",
        "type": "list[str]",
        "default": list(frozen.FROZEN["text_exclude_default"]),
        "required": False,
        "description": "文本排除（追加于不可覆盖的安全排除之上）",
    },
    {
        "name": "max_file_bytes",
        "path": "text.max_file_bytes",
        "type": "int",
        "default": 0,
        "required": False,
        "description": "单文件上限字节；0 = 使用冻结默认（附录 A.3：2 MiB）",
    },
    {
        "name": "enabled",
        "path": "assets.enabled",
        "type": "bool",
        "default": True,
        "required": False,
        "description": "是否启用资产通道",
    },
    {
        "name": "mounts",
        "path": "assets.mounts",
        "type": "list[str]",
        "default": ["/Game"],
        "required": False,
        "description": "资产挂载点（以 / 开头；不允许 /Engine、/Script、/Temp）",
    },
    {
        "name": "exclude",
        "path": "assets.exclude",
        "type": "list[str]",
        "default": [],
        "required": False,
        "description": "被排除的资产对象路径或 glob",
    },
)


def config_template() -> dict[str, Any]:
    default_cfg = _build(1, _default_text(), _default_assets())
    yaml_text = yaml.safe_dump(
        {
            "schema_version": 1,
            "text": {
                "include": list(frozen.FROZEN["text_include_default"]),
                "exclude": list(frozen.FROZEN["text_exclude_default"]),
                # 0 = 使用冻结默认（附录 A.3），与 02 §5 示例书写形式一致
                "max_file_bytes": 0,
            },
            "assets": {"enabled": True, "mounts": ["/Game"], "exclude": []},
        },
        sort_keys=False,
        allow_unicode=True,
    )
    return {
        "schema_version": 1,
        "yaml": yaml_text,
        "fields": [dict(f) for f in _TEMPLATE_FIELDS],
    }
