from __future__ import annotations

from collections.abc import Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from typing import Literal

from jsonschema import Draft202012Validator, exceptions

from unreal_rag.contracts.canonical import sha256_hex

Compatibility = Literal["exact", "compatible", "incompatible"]
_ANNOTATIONS = frozenset({"$comment", "description", "examples"})
_GUARANTEE_ORDER = {
    "pagination": ("none", "snapshot_cursor", "snapshot_cursor_count", "snapshot_cursor_count_digest"),
    "ordering": ("none", "stable", "stable_unique_key_asc"),
    "snapshot": ("none", "editor_session", "editor_session_project"),
    "dependency_consistency": ("none", "same_session", "same_snapshot"),
}


@dataclass(frozen=True, slots=True)
class CapabilityAssessment:
    capability_id: str
    compatibility: Compatibility


def _json_copy(value: object) -> object:
    return deepcopy(value)


def _normalized(value: object) -> object:
    if isinstance(value, dict):
        return {key: _normalized(item) for key, item in value.items() if key not in _ANNOTATIONS}
    if isinstance(value, list):
        return [_normalized(item) for item in value]
    return value


def schema_digest(schema: object) -> str:
    return sha256_hex(_normalized(schema))


def _major(value: object) -> int | None:
    if not isinstance(value, str):
        return None
    pieces = value.split(".")
    if len(pieces) != 3 or not all(piece.isdigit() for piece in pieces):
        return None
    return int(pieces[0])


def _valid_schema(value: object) -> bool:
    if not isinstance(value, dict) or value.get("$schema") != "https://json-schema.org/draft/2020-12/schema":
        return False
    try:
        Draft202012Validator.check_schema(value)
    except exceptions.SchemaError:
        return False
    return True


def _resolve_local(schema: Mapping[str, object], root: Mapping[str, object], seen: frozenset[str]) -> Mapping[str, object] | None:
    reference = schema.get("$ref")
    if reference is None:
        return schema
    if not isinstance(reference, str) or not reference.startswith("#/$defs/") or reference in seen:
        return None
    target: object = root
    for token in reference[2:].split("/"):
        if not isinstance(target, Mapping) or token not in target:
            return None
        target = target[token]
    if not isinstance(target, Mapping):
        return None
    return _resolve_local(target, root, seen | {reference})


def pointer_is_required(schema: object, pointer: str) -> bool:
    if not isinstance(schema, Mapping) or not pointer.startswith("/") or pointer == "/":
        return False
    current: Mapping[str, object] | None = schema
    root = schema
    for raw_token in pointer[1:].split("/"):
        if current is None or any(key in current for key in ("allOf", "anyOf", "oneOf", "not", "if", "then", "else", "dependentSchemas")):
            return False
        current = _resolve_local(current, root, frozenset())
        if current is None:
            return False
        token = raw_token.replace("~1", "/").replace("~0", "~")
        if token == "*":
            if current.get("type") != "array" or "prefixItems" in current:
                return False
            items = current.get("items")
            current = items if isinstance(items, Mapping) else None
            continue
        if current.get("type") != "object":
            return False
        properties = current.get("properties")
        required = current.get("required")
        if not isinstance(properties, Mapping) or not isinstance(required, Sequence) or token not in properties or token not in required:
            return False
        child = properties[token]
        current = child if isinstance(child, Mapping) else None
    return current is not None


def _contains_ref(value: object) -> bool:
    if isinstance(value, Mapping):
        return "$ref" in value or any(_contains_ref(item) for item in value.values())
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes)):
        return any(_contains_ref(item) for item in value)
    return False


def _compatible_tree(base: object, candidate: object, *, properties_map: bool = False) -> bool:
    if isinstance(base, dict):
        if not isinstance(candidate, dict):
            return False
        for key, base_value in base.items():
            if key not in candidate or not _compatible_tree(base_value, candidate[key], properties_map=(key == "properties")):
                return False
        extras = set(candidate) - set(base)
        if extras and not properties_map:
            return False
        if properties_map:
            for name in extras:
                extra = candidate[name]
                if not isinstance(extra, dict) or _contains_ref(extra):
                    return False
        return True
    if isinstance(base, list):
        return isinstance(candidate, list) and len(base) == len(candidate) and all(
            _compatible_tree(left, right) for left, right in zip(base, candidate, strict=True)
        )
    return base == candidate


def assess_capability(base: Mapping[str, object], candidate: Mapping[str, object]) -> CapabilityAssessment:
    capability_id = base.get("capability_id")
    if not isinstance(capability_id, str) or candidate.get("capability_id") != capability_id:
        return CapabilityAssessment(str(capability_id or "unknown"), "incompatible")
    if _major(base.get("semantic_version")) != _major(candidate.get("semantic_version")):
        return CapabilityAssessment(capability_id, "incompatible")
    for name in ("request_schema", "response_schema"):
        value = candidate.get(name)
        digest = candidate.get(f"{name}_sha256")
        if not _valid_schema(value) or digest != schema_digest(value):
            return CapabilityAssessment(capability_id, "incompatible")
    base_guarantees = base.get("guarantees")
    candidate_guarantees = candidate.get("guarantees")
    if not isinstance(base_guarantees, Mapping) or not isinstance(candidate_guarantees, Mapping):
        return CapabilityAssessment(capability_id, "incompatible")
    for key, values in _GUARANTEE_ORDER.items():
        base_value, candidate_value = base_guarantees.get(key), candidate_guarantees.get(key)
        if base_value not in values or candidate_value not in values or values.index(candidate_value) < values.index(base_value):
            return CapabilityAssessment(capability_id, "incompatible")
    pointers = base.get("required_output_pointers")
    response_schema = candidate.get("response_schema")
    if not isinstance(pointers, list) or not all(isinstance(item, str) and pointer_is_required(response_schema, item) for item in pointers):
        return CapabilityAssessment(capability_id, "incompatible")
    exact_fields = ("action", "asset_types", "required_output_pointers", "guarantees", "limitations")
    if any(candidate.get(field) != base.get(field) for field in exact_fields):
        return CapabilityAssessment(capability_id, "incompatible")
    base_version = base.get("semantic_version")
    candidate_version = candidate.get("semantic_version")
    if not isinstance(base_version, str) or not isinstance(candidate_version, str):
        return CapabilityAssessment(capability_id, "incompatible")
    if tuple(map(int, candidate_version.split("."))) < tuple(map(int, base_version.split("."))):
        return CapabilityAssessment(capability_id, "incompatible")
    base_request, candidate_request = _normalized(base.get("request_schema")), _normalized(candidate.get("request_schema"))
    base_response, candidate_response = _normalized(base.get("response_schema")), _normalized(candidate.get("response_schema"))
    if base_request == candidate_request and base_response == candidate_response and candidate_version == base_version:
        return CapabilityAssessment(capability_id, "exact")
    if _compatible_tree(base_request, candidate_request) and _compatible_tree(base_response, candidate_response):
        return CapabilityAssessment(capability_id, "compatible")
    return CapabilityAssessment(capability_id, "incompatible")


def freeze_capability(value: Mapping[str, object]) -> dict[str, object]:
    return _json_copy(dict(value))  # type: ignore[return-value]
