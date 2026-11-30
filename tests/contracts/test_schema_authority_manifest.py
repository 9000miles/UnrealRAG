from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any, cast

import pytest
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


def _assert_error(
    errors: list[Any], expected_keyword: str, expected_fields: list[str], entry: dict[str, Any]
) -> None:
    matching = [error for error in errors if error.validator == expected_keyword]
    assert matching, entry
    for field in expected_fields:
        assert any(field in error.validator_value for error in matching), entry


def _assert_conditional_authority(document: dict[str, Any], entry: dict[str, Any]) -> None:
    node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
    assert "if" in node and "then" in node, entry
    validator = _validator(document, node)

    then = entry["then"]
    assert validator.is_valid(then["valid_instance"]), entry
    then_cases = then.get("field_cases", [then])
    for case in then_cases:
        then_errors = list(validator.iter_errors(case["invalid_instance"]))
        _assert_error(then_errors, case["expected_keyword"], case["required_fields"], entry)

    otherwise = entry["else"]
    assert validator.is_valid(otherwise["valid_instance"]), entry
    if otherwise["present"]:
        assert "else" in node, entry
        else_cases = otherwise.get("field_cases", [otherwise])
        for case in else_cases:
            else_errors = list(validator.iter_errors(case["invalid_instance"]))
            _assert_error(else_errors, case["expected_keyword"], case["required_fields"], entry)
    else:
        assert "else" not in node, entry
        assert otherwise["invalid_instance"] is None, entry
        assert otherwise["expected_keyword"] is None, entry
        assert otherwise["required_fields"] == [], entry
        assert otherwise["unconstrained_reason"], entry


def test_every_conditional_executes_complete_then_and_else_authority_contexts() -> None:
    for entry in AUTHORITY["conditionals"]:
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        _assert_conditional_authority(document, entry)


def test_every_conditional_field_case_kills_its_exact_required_or_forbidden_rule() -> None:
    for entry in AUTHORITY["conditionals"]:
        then_cases = entry["then"].get("field_cases", [])
        else_cases = entry["else"].get("field_cases", [])
        if not then_cases and not else_cases:
            continue
        document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
        node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
        for case in then_cases:
            changed = deepcopy(document)
            changed_node = cast(dict[str, Any], _resolve(changed, entry["schema_pointer"]))
            changed_node["then"]["required"].remove(case["field"])
            with pytest.raises(AssertionError):
                _assert_conditional_authority(changed, entry)
        for case in else_cases:
            changed = deepcopy(document)
            changed_node = cast(dict[str, Any], _resolve(changed, entry["schema_pointer"]))
            branches = changed_node["else"]["not"]["anyOf"]
            changed_node["else"]["not"]["anyOf"] = [
                branch for branch in branches if case["field"] not in branch.get("required", [])
            ]
            with pytest.raises(AssertionError):
                _assert_conditional_authority(changed, entry)
        assert node["then"] and node["else"]


@pytest.mark.parametrize("mutation", ["remove", "weaken"])
def test_every_constrained_conditional_branch_is_killed_by_authority_fixture(mutation: str) -> None:
    exercised = 0
    for entry in AUTHORITY["conditionals"]:
        for branch in ("then", "else"):
            if branch == "else" and not entry["else"]["present"]:
                continue
            document = json.loads((ROOT / "contracts" / entry["schema"]).read_text(encoding="utf-8"))
            node = cast(dict[str, Any], _resolve(document, entry["schema_pointer"]))
            if mutation == "remove":
                del node[branch]
            else:
                node[branch] = {}
            with pytest.raises(AssertionError):
                _assert_conditional_authority(document, entry)
            exercised += 1
    expected_exercised = sum(1 + int(entry["else"]["present"]) for entry in AUTHORITY["conditionals"])
    assert exercised == expected_exercised
