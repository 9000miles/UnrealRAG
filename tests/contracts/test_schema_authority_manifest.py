from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

from jsonschema import Draft202012Validator, FormatChecker

ROOT = Path(__file__).parents[2]
AUTHORITY = json.loads((ROOT / "tests/fixtures/contracts/schema-authority.json").read_text(encoding="utf-8"))
KEYWORDS = {"enum", "const", "format", "pattern", "minimum", "maximum", "minLength", "minItems", "uniqueItems"}


def _resolve(document: object, pointer: str) -> object:
    value = document
    for part in pointer.split("/")[1:]:
        key = part.replace("~1", "/").replace("~0", "~")
        value = cast(dict[str, object], value)[key] if isinstance(value, dict) else cast(list[object], value)[int(key)]
    return value


def _walk(node: object, pointer: str = "") -> list[tuple[str, dict[str, Any]]]:
    found: list[tuple[str, dict[str, Any]]] = []
    if isinstance(node, dict):
        found.append((pointer, node))
        for key, value in node.items():
            escaped = key.replace("~", "~0").replace("/", "~1")
            found.extend(_walk(value, f"{pointer}/{escaped}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_walk(value, f"{pointer}/{index}"))
    return found


def _key(entry: dict[str, Any]) -> tuple[str, str]:
    return entry["schema"], entry["schema_pointer"]


def _validator(document: dict[str, Any], node: dict[str, Any]) -> Any:
    return Draft202012Validator(document, format_checker=FormatChecker()).evolve(schema=node)


def _mutate_unknown(value: object, mutation: dict[str, Any]) -> object:
    changed = deepcopy(value)
    assert isinstance(changed, dict)
    changed[mutation["field"]] = mutation["value"]
    return changed


def test_manual_authority_pointer_coverage_equals_every_real_schema_target() -> None:
    actual_files = sorted(path.name for path in (ROOT / "contracts").glob("*.schema.json"))
    assert actual_files == AUTHORITY["schema_files"]
    assert len(actual_files) == 12
    expected: dict[str, set[tuple[str, str]]] = {name: set() for name in ("objects", "unions", "conditionals", "constraints")}
    for filename in actual_files:
        document = json.loads((ROOT / "contracts" / filename).read_text(encoding="utf-8"))
        Draft202012Validator.check_schema(document)
        for pointer, node in _walk(document):
            if node.get("type") == "object":
                expected["objects"].add((filename, pointer))
            if "oneOf" in node or "anyOf" in node:
                expected["unions"].add((filename, pointer))
            if "if" in node:
                expected["conditionals"].add((filename, pointer))
            if KEYWORDS.intersection(node):
                expected["constraints"].add((filename, pointer))
    for section, pointers in expected.items():
        assert {_key(entry) for entry in AUTHORITY[section]} == pointers, section


def test_every_object_executes_unknown_and_missing_required_mutations_on_real_node() -> None:
    for entry in AUTHORITY["objects"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
        value = entry["valid_instance"]
        validator = _validator(document, node)
        assert validator.is_valid(value), entry
        unknown_mutation = entry["unknown_field"]
        if unknown_mutation:
            unknown = _mutate_unknown(value, unknown_mutation)
            errors = list(validator.iter_errors(unknown))
            assert any(error.validator == unknown_mutation["expected_keyword"] for error in errors), entry
        missing = entry["missing_required"]
        if missing:
            changed = deepcopy(value)
            assert isinstance(changed, dict)
            changed.pop(missing["field"])
            errors = list(validator.iter_errors(changed))
            assert any(error.validator == missing["expected_keyword"] for error in errors), entry


def test_every_enum_const_and_scalar_constraint_executes_declared_negative() -> None:
    for entry in AUTHORITY["constraints"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
        assert node[entry["keyword"]] == entry["expected"], entry
        validator = _validator(document, node)
        # The violating value is the independent authority: apply it to the actual
        # constrained node and require that exact keyword. A valid parent/root context
        # is retained in the fixture for locatability, but local $refs can make a nested
        # standalone positive require its complete root context.
        errors = list(validator.iter_errors(entry["invalid_instance"]))
        assert any(error.validator == entry["expected_keyword"] for error in errors), entry


def test_every_union_executes_cross_branch_negative_on_real_union() -> None:
    for entry in AUTHORITY["unions"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
        assert entry["keyword"] in node
        validator = _validator(document, node)
        assert validator.is_valid(entry["valid_instance"]), entry
        errors = list(validator.iter_errors(entry["cross_branch_instance"]))
        assert any(error.validator == entry["expected_keyword"] for error in errors), entry


def test_every_conditional_has_explicit_positive_and_negative_authority_context() -> None:
    for entry in AUTHORITY["conditionals"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
        assert "if" in node
        positive = entry["positive_instance"]
        negative = entry["negative_instance"]
        assert isinstance(positive, dict) and positive, entry
        assert isinstance(negative, dict) and negative, entry
        condition = _validator(document, cast(dict[str, Any], node["if"]))
        assert condition.is_valid(positive), entry
        assert not condition.is_valid(negative), entry
        assert entry["expected_keyword"] == "if"
