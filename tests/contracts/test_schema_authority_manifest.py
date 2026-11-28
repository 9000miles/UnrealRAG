from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator

ROOT = Path(__file__).parents[2]
AUTHORITY = json.loads((ROOT / "tests/fixtures/contracts/schema-authority-manifest.json").read_text(encoding="utf-8"))


def _walk(node: object, pointer: str, objects: dict[str, object], unions: dict[str, object], constraints: dict[str, object]) -> None:
    if isinstance(node, dict):
        if node.get("type") == "object" and ("required" in node or "additionalProperties" in node):
            objects[pointer] = {
                "properties": sorted(cast(dict[str, object], node.get("properties", {}))),
                "required": sorted(cast(list[str], node.get("required", []))),
                "closed": node.get("additionalProperties") is False,
            }
        for keyword in ("oneOf", "anyOf"):
            if keyword in node:
                unions[pointer] = {"keyword": keyword, "branches": len(cast(list[object], node[keyword]))}
        found = {key: node[key] for key in ("enum", "const", "pattern", "minimum", "minLength", "minItems", "uniqueItems") if key in node}
        if found:
            constraints[pointer] = found
        for key, value in sorted(node.items()):
            _walk(value, f"{pointer}/{key.replace('~', '~0').replace('/', '~1')}", objects, unions, constraints)
    elif isinstance(node, list):
        for index, value in enumerate(node):
            _walk(value, f"{pointer}/{index}", objects, unions, constraints)


def _actual_manifest() -> dict[str, object]:
    actual: dict[str, Any] = {"schema_files": [], "objects": {}, "unions": {}, "constraints": {}}
    for path in sorted((ROOT / "contracts").glob("*.schema.json")):
        actual["schema_files"].append(path.name)
        document = json.loads(path.read_text(encoding="utf-8"))
        objects: dict[str, object] = {}
        unions: dict[str, object] = {}
        constraints: dict[str, object] = {}
        _walk(document, "", objects, unions, constraints)
        for bucket, values in (("objects", objects), ("unions", unions), ("constraints", constraints)):
            actual[bucket].update({f"{path.name}#{pointer}": value for pointer, value in values.items()})
    return actual


def _resolve(document: object, pointer: str) -> object:
    value = document
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        value = cast(dict[str, object], value)[key] if isinstance(value, dict) else cast(list[object], value)[int(key)]
    return value


def test_frozen_authority_enumerates_every_schema_object_union_and_constraint() -> None:
    assert _actual_manifest() == AUTHORITY
    assert len(cast(dict[str, object], AUTHORITY["objects"])) >= 170
    assert len(cast(dict[str, object], AUTHORITY["unions"])) >= 20


def test_every_concrete_wire_object_is_closed_and_has_independent_missing_unknown_negatives() -> None:
    objects = cast(dict[str, dict[str, object]], AUTHORITY["objects"])
    deliberately_open = {"common-envelope.schema.json#/oneOf/1/properties/error/properties/details"}
    for key, authority in objects.items():
        assert authority["closed"] is (key not in deliberately_open), key
        if key in deliberately_open:
            continue
        path_name, pointer = key.split("#", 1)
        document = json.loads((ROOT / "contracts" / path_name).read_text(encoding="utf-8"))
        schema = deepcopy(cast(dict[str, object], _resolve(document, pointer)))
        schema["properties"] = {name: {} for name in cast(list[str], authority["properties"])}
        schema.pop("allOf", None)
        required = cast(list[str], authority["required"])
        valid = {name: None for name in required}
        validator = Draft202012Validator(schema)
        assert validator.is_valid(valid), key
        assert not validator.is_valid({**valid, "__unknown_authority_probe__": None}), key
        if required:
            missing = dict(valid)
            missing.pop(required[0])
            assert not validator.is_valid(missing), key


def test_every_frozen_enum_and_union_has_negative_probe() -> None:
    constraints = cast(dict[str, dict[str, object]], AUTHORITY["constraints"])
    for key, authority in constraints.items():
        if "enum" in authority:
            assert not Draft202012Validator({"enum": authority["enum"]}).is_valid("__outside_frozen_enum__"), key
        if "const" in authority:
            assert not Draft202012Validator({"const": authority["const"]}).is_valid("__outside_frozen_const__"), key
    unions = cast(dict[str, dict[str, object]], AUTHORITY["unions"])
    for key, authority in unions.items():
        branch_count = cast(int, authority["branches"])
        keyword = cast(str, authority["keyword"])
        probe = {keyword: [{"const": f"branch-{index}"} for index in range(branch_count)]}
        assert not Draft202012Validator(probe).is_valid("__outside_frozen_union__"), key
