from __future__ import annotations

from collections.abc import Mapping
from copy import deepcopy
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, ClassVar

import yaml
from yaml.constructor import ConstructorError

from unreal_rag.config.glob import validate_glob_pattern

_JSON = str | int | float | bool | None | list["_JSON"] | dict[str, "_JSON"]


@dataclass(frozen=True, slots=True)
class ProjectConfig:
    schema_version: int
    include: tuple[str, ...]
    exclude: tuple[str, ...]
    extensions: Mapping[str, str]
    asset_types: tuple[str, ...]
    limits: Mapping[str, int]
    sync: Mapping[str, int | bool]
    retrieval: Mapping[str, str]

    FIELDS: ClassVar[frozenset[str]] = frozenset(
        {"schema_version", "include", "exclude", "extensions", "asset_types", "limits", "sync", "retrieval"}
    )

    def __post_init__(self) -> None:
        if self.schema_version != 1:
            raise ValueError("unsupported config schema_version")
        object.__setattr__(self, "extensions", MappingProxyType(dict(self.extensions)))
        object.__setattr__(self, "limits", MappingProxyType(dict(self.limits)))
        object.__setattr__(self, "sync", MappingProxyType(dict(self.sync)))
        object.__setattr__(self, "retrieval", MappingProxyType(dict(self.retrieval)))
        if not self.include:
            raise ValueError("include must not be empty")
        if any(not isinstance(value, str) or not value for value in (*self.include, *self.exclude)):
            raise ValueError("glob patterns must be non-empty strings")
        for pattern in (*self.include, *self.exclude):
            validate_glob_pattern(pattern)
        if any(not key.startswith(".") for key in self.extensions):
            raise ValueError("extension keys must start with '.'")
        _ensure_keys(self.limits, "limits", {"max_file_bytes"})
        _ensure_keys(self.sync, "sync", {"watch", "reconcile_interval_seconds"})
        _ensure_keys(self.retrieval, "retrieval", {"profile"})
        max_file_bytes = self.limits.get("max_file_bytes")
        if not isinstance(max_file_bytes, int) or isinstance(max_file_bytes, bool) or max_file_bytes <= 0:
            raise ValueError("limits.max_file_bytes must be positive")
        if not isinstance(self.sync.get("watch"), bool):
            raise ValueError("sync.watch must be a boolean")
        interval = self.sync.get("reconcile_interval_seconds")
        if not isinstance(interval, int) or isinstance(interval, bool) or interval <= 0:
            raise ValueError("sync.reconcile_interval_seconds must be positive")
        if self.retrieval.get("profile") not in {"balanced", "precise", "fast"}:
            raise ValueError("retrieval.profile is invalid")

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> ProjectConfig:
        unknown = set(value) - cls.FIELDS
        if unknown:
            raise ValueError(f"unknown config field: {min(unknown)}")
        missing = cls.FIELDS - set(value)
        if missing:
            raise ValueError(f"complete candidate required; missing: {min(missing)}")
        try:
            include = _string_tuple(value["include"], "include")
            exclude = _string_tuple(value["exclude"], "exclude")
            asset_types = _string_tuple(value["asset_types"], "asset_types")
            extensions = _mapping(value["extensions"], "extensions", str)
            limits = _mapping(value["limits"], "limits", int)
            sync = _mapping(value["sync"], "sync", (int, bool))
            retrieval = _mapping(value["retrieval"], "retrieval", str)
            schema_version = value["schema_version"]
            if not isinstance(schema_version, int) or isinstance(schema_version, bool):
                raise TypeError("schema_version must be an integer")
        except KeyError as exc:  # guarded above, retained as a closed parsing boundary
            raise ValueError(f"complete candidate required; missing: {exc.args[0]}") from exc
        return cls(
            schema_version=schema_version,
            include=include,
            exclude=exclude,
            extensions=extensions,
            asset_types=asset_types,
            limits=limits,
            sync=sync,
            retrieval=retrieval,
        )

    def to_mapping(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "include": list(self.include),
            "exclude": list(self.exclude),
            "extensions": deepcopy(dict(self.extensions)),
            "asset_types": list(self.asset_types),
            "limits": deepcopy(dict(self.limits)),
            "sync": deepcopy(dict(self.sync)),
            "retrieval": deepcopy(dict(self.retrieval)),
        }

    def to_yaml(self) -> str:
        return yaml.safe_dump(self.to_mapping(), allow_unicode=True, sort_keys=False)


def _string_tuple(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ValueError(f"{field} must be an array of strings")
    return tuple(value)


def _mapping(value: object, field: str, expected: type[Any] | tuple[type[Any], ...]) -> dict[str, Any]:
    if not isinstance(value, dict) or any(not isinstance(key, str) for key in value):
        raise ValueError(f"{field} must be an object")
    if any(not isinstance(item, expected) for item in value.values()):
        raise ValueError(f"{field} contains an invalid value")
    return dict(value)


def _ensure_keys(value: Mapping[str, object], field: str, expected: set[str]) -> None:
    unknown = set(value) - expected
    missing = expected - set(value)
    if unknown:
        raise ValueError(f"unknown config field: {field}.{min(unknown)}")
    if missing:
        raise ValueError(f"complete candidate required; missing: {field}.{min(missing)}")


class _UniqueKeyLoader(yaml.SafeLoader):
    pass


def _construct_unique_mapping(loader: yaml.SafeLoader, node: yaml.MappingNode, deep: bool = False) -> dict[object, object]:
    loader.flatten_mapping(node)
    result: dict[object, object] = {}
    for key_node, value_node in node.value:
        key = loader.construct_object(key_node, deep=deep)
        if key in result:
            raise ConstructorError("while constructing a mapping", node.start_mark, f"duplicate key: {key}", key_node.start_mark)
        result[key] = loader.construct_object(value_node, deep=deep)
    return result


_UniqueKeyLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_unique_mapping)


def parse_candidate_yaml(candidate_yaml: str) -> ProjectConfig:
    try:
        parsed = yaml.load(candidate_yaml, Loader=_UniqueKeyLoader)
    except yaml.YAMLError as exc:
        raise ValueError("candidate YAML is invalid") from exc
    if not isinstance(parsed, dict) or any(not isinstance(key, str) for key in parsed):
        raise ValueError("complete candidate must be a YAML object")
    return ProjectConfig.from_mapping(parsed)


DEFAULT_CONFIG = ProjectConfig.from_mapping(
    {
        "schema_version": 1,
        "include": ["**/*"],
        "exclude": ["**/.git/**", "**/generated/**", "**/vendor/**"],
        "extensions": {
            ".h": "cpp",
            ".hpp": "cpp",
            ".cpp": "cpp",
            ".as": "angelscript",
            ".cs": "csharp",
            ".ts": "typescript",
            ".js": "javascript",
            ".md": "markdown",
        },
        "asset_types": [
            "Blueprint",
            "AnimBlueprint",
            "AnimationSequence",
            "AnimationMontage",
            "BlendSpace",
            "Skeleton",
            "Material",
            "MaterialInstance",
            "BehaviorTree",
            "Blackboard",
            "StateTree",
            "WidgetBlueprint",
            "DataAsset",
            "DataTable",
            "Level",
        ],
        "limits": {"max_file_bytes": 4194304},
        "sync": {"watch": True, "reconcile_interval_seconds": 900},
        "retrieval": {"profile": "balanced"},
    }
)
