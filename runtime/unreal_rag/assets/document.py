from __future__ import annotations

import copy
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

from unreal_rag.contracts.canonical import sha256_hex

_SHA256 = re.compile(r"^[0-9a-f]{64}$")
_ALLOWED_RAW = frozenset({
    "asset_identity", "asset_type", "object_path", "package_path", "class_path",
    "editor_state", "exported_at", "semantic_sections", "dependencies", "referencers",
    "partial", "unsupported_fields", "diagnostics",
})


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _strings(value: object, label: str) -> tuple[str, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise TypeError(f"{label} must be an array")
    result = tuple(_nonempty(item, label) for item in value)
    if len(result) != len(set(result)):
        raise ValueError(f"{label} must be unique")
    return result


@dataclass(frozen=True, slots=True, order=True)
class AssetReference:
    asset_identity: str
    object_path: str

    def __post_init__(self) -> None:
        _nonempty(self.asset_identity, "asset_identity")
        _nonempty(self.object_path, "object_path")

    def to_mapping(self) -> dict[str, str]:
        return {"asset_identity": self.asset_identity, "object_path": self.object_path}


def _references(value: object, label: str) -> tuple[AssetReference, ...]:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        raise TypeError(f"{label} must be an array")
    refs: list[AssetReference] = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != {"asset_identity", "object_path"}:
            raise ValueError(f"{label} entries must use the closed reference projection")
        refs.append(AssetReference(_nonempty(item["asset_identity"], "asset_identity"), _nonempty(item["object_path"], "object_path")))
    keys = [(ref.asset_identity.encode("utf-8"), ref.object_path.encode("utf-8")) for ref in refs]
    if keys != sorted(keys) or len(keys) != len(set(keys)):
        raise ValueError(f"{label} must be strictly ordered and unique")
    return tuple(refs)


_SENSITIVE_FIELD_NAMES = frozenset({
    "password", "passwd", "secret", "client_secret", "token", "access_token", "refresh_token",
    "auth_token", "authorization", "api_key", "apikey", "private_key", "credential", "credentials",
})


def _plain_json(value: Any, *, path: str = "semantic_sections") -> Any:
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, item in value.items():
            if not isinstance(key, str) or not key:
                raise ValueError(f"{path} object keys must be non-empty strings")
            if key.casefold() in _SENSITIVE_FIELD_NAMES:
                raise ValueError(f"{path} contains sensitive field {key!r}")
            result[key] = _plain_json(item, path=f"{path}/{key}")
        return result
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [_plain_json(item, path=f"{path}/*") for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        sha256_hex(value)
        return value
    raise TypeError(f"{path} contains an unsupported JSON value")


def _json_sections(value: object) -> dict[str, Any]:
    if not isinstance(value, Mapping) or not value:
        raise ValueError("semantic_sections must be a non-empty object")
    result: dict[str, Any] = {}
    for key in sorted(value):
        if not isinstance(key, str) or not key:
            raise ValueError("semantic section names must be non-empty strings")
        result[key] = _plain_json(value[key], path=f"semantic_sections/{key}")
    sha256_hex(result)
    return result


def _freeze_json(value: Any) -> Any:
    if isinstance(value, dict):
        return MappingProxyType({key: _freeze_json(item) for key, item in value.items()})
    if isinstance(value, list):
        return tuple(_freeze_json(item) for item in value)
    return value


def _thaw_json(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {key: _thaw_json(item) for key, item in value.items()}
    if isinstance(value, tuple):
        return [_thaw_json(item) for item in value]
    return value


@dataclass(frozen=True, slots=True)
class AssetDocument:
    asset_identity: str
    asset_type: str
    object_path: str
    package_path: str
    class_path: str
    editor_state: str
    exported_at: str
    asset_export_contract_id: str
    capability_id: str
    snapshot_proof_sha256: str
    semantic_sections: Mapping[str, Any]
    dependencies: tuple[AssetReference, ...]
    referencers: tuple[AssetReference, ...]
    source_digest: str
    partial: bool = False
    unsupported_fields: tuple[str, ...] = ()
    diagnostics: tuple[str, ...] = ()
    _sections_json: dict[str, Any] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        for name in ("asset_identity", "asset_type", "object_path", "package_path", "class_path", "exported_at", "capability_id"):
            _nonempty(getattr(self, name), name)
        if self.editor_state != "saved":
            raise ValueError("successful AssetDocument requires editor_state=saved")
        if self.partial is not False:
            raise ValueError("partial AssetDocument cannot be normalized")
        for name in ("asset_export_contract_id", "snapshot_proof_sha256", "source_digest"):
            if not _SHA256.fullmatch(getattr(self, name)):
                raise ValueError(f"{name} must be a lowercase SHA-256 digest")
        sections = _json_sections(self.semantic_sections)
        object.__setattr__(self, "_sections_json", sections)
        object.__setattr__(self, "semantic_sections", _freeze_json(copy.deepcopy(sections)))
        if tuple(sorted(self.unsupported_fields, key=lambda value: value.encode("utf-8"))) != self.unsupported_fields:
            raise ValueError("unsupported_fields must be UTF-8 sorted")
        if self.source_digest != self.compute_source_digest():
            raise ValueError("source_digest mismatch")

    def source_projection(self) -> dict[str, object]:
        return {
            "asset_identity": self.asset_identity,
            "asset_type": self.asset_type,
            "object_path": self.object_path,
            "package_path": self.package_path,
            "class_path": self.class_path,
            "editor_state": self.editor_state,
            "semantic_sections": copy.deepcopy(self._sections_json),
            "dependencies": [ref.to_mapping() for ref in self.dependencies],
            "referencers": [ref.to_mapping() for ref in self.referencers],
            "asset_export_contract_id": self.asset_export_contract_id,
            "capability_id": self.capability_id,
        }

    def compute_source_digest(self) -> str:
        return sha256_hex(self.source_projection())

    def to_mapping(self) -> dict[str, object]:
        return {
            **self.source_projection(),
            "exported_at": self.exported_at,
            "source_digest": self.source_digest,
            "snapshot_proof_sha256": self.snapshot_proof_sha256,
            "partial": self.partial,
            "unsupported_fields": list(self.unsupported_fields),
            "diagnostics": list(self.diagnostics),
        }


def normalize_asset_document(raw: Mapping[str, object], *, asset_export_contract_id: str, capability_id: str, snapshot_proof_sha256: str) -> AssetDocument:
    if not isinstance(raw, Mapping):
        raise TypeError("raw asset export must be an object")
    known = {key: raw[key] for key in _ALLOWED_RAW if key in raw}
    required = _ALLOWED_RAW - {"partial"}
    if not required.issubset(known):
        raise ValueError("raw asset export is missing required contract fields")
    sections = _json_sections(known["semantic_sections"])
    dependencies = _references(known["dependencies"], "dependencies")
    referencers = _references(known["referencers"], "referencers")
    unsupported = tuple(sorted(_strings(known["unsupported_fields"], "unsupported_fields"), key=lambda value: value.encode("utf-8")))
    diagnostics = _strings(known["diagnostics"], "diagnostics")
    fields: dict[str, object] = {
        "asset_identity": known["asset_identity"], "asset_type": known["asset_type"],
        "object_path": known["object_path"], "package_path": known["package_path"],
        "class_path": known["class_path"], "editor_state": known["editor_state"],
        "exported_at": known["exported_at"], "asset_export_contract_id": asset_export_contract_id,
        "capability_id": capability_id, "snapshot_proof_sha256": snapshot_proof_sha256,
        "semantic_sections": sections, "dependencies": dependencies, "referencers": referencers,
        "partial": known.get("partial", False), "unsupported_fields": unsupported, "diagnostics": diagnostics,
    }
    projection = {
        "asset_identity": fields["asset_identity"], "asset_type": fields["asset_type"],
        "object_path": fields["object_path"], "package_path": fields["package_path"],
        "class_path": fields["class_path"], "editor_state": fields["editor_state"],
        "semantic_sections": sections, "dependencies": [ref.to_mapping() for ref in dependencies],
        "referencers": [ref.to_mapping() for ref in referencers], "asset_export_contract_id": asset_export_contract_id,
        "capability_id": capability_id,
    }
    fields["source_digest"] = sha256_hex(projection)
    return AssetDocument(**fields)  # type: ignore[arg-type]
