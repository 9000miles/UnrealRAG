from __future__ import annotations

from collections.abc import Mapping, Sequence

from unreal_rag.contracts.canonical import sha256_hex

_INVENTORY_FIELDS = ("asset_identity", "asset_type", "class_path", "object_path", "package_path")
_EDGE_FIELDS = ("asset_identity", "object_path")


def _closed_string_projection(value: object, fields: tuple[str, ...]) -> dict[str, str]:
    if not isinstance(value, Mapping):
        raise TypeError("digest item must be an object")
    projected: dict[str, str] = {}
    for field in fields:
        item = value.get(field)
        if not isinstance(item, str) or not item:
            raise ValueError(f"digest item requires non-empty {field}")
        projected[field] = item
    return projected


def inventory_projection(items: object) -> list[dict[str, str]]:
    if not isinstance(items, Sequence) or isinstance(items, (str, bytes)):
        raise TypeError("inventory items must be an array")
    return [_closed_string_projection(item, _INVENTORY_FIELDS) for item in items]


def inventory_digest(items: object) -> str:
    return sha256_hex(inventory_projection(items))


def dependency_projection(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise TypeError("dependency proof must be an object")
    asset_identity = value.get("asset_identity")
    if not isinstance(asset_identity, str) or not asset_identity:
        raise ValueError("dependency proof requires asset_identity")
    dependencies = value.get("dependencies")
    referencers = value.get("referencers")
    if not isinstance(dependencies, Sequence) or isinstance(dependencies, (str, bytes)):
        raise TypeError("dependencies must be an array")
    if not isinstance(referencers, Sequence) or isinstance(referencers, (str, bytes)):
        raise TypeError("referencers must be an array")
    return {
        "asset_identity": asset_identity,
        "dependencies": [_closed_string_projection(item, _EDGE_FIELDS) for item in dependencies],
        "referencers": [_closed_string_projection(item, _EDGE_FIELDS) for item in referencers],
    }


def dependency_digest(value: object) -> str:
    return sha256_hex(dependency_projection(value))
