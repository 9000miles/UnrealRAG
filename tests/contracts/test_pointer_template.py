from __future__ import annotations

import pytest
from unreal_rag.contracts.pointer_template import (
    PointerTemplateError,
    parse_pointer_template,
    pointer_template_is_required,
    validate_pointer_template_value,
)


def _schema() -> dict[str, object]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "type": "object",
        "properties": {
            "items": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "object/path": {"type": "string"},
                        "tilde~name": {"type": "string"},
                    },
                    "required": ["object/path", "tilde~name"],
                },
            }
        },
        "required": ["items"],
    }


@pytest.mark.parametrize("template", ["", "items", "/items/**/x", "/items/0/x", "/items/~2bad", "/items/bad~"])
def test_invalid_pointer_templates_fail_closed(template: str) -> None:
    with pytest.raises(PointerTemplateError):
        parse_pointer_template(template)


def test_pointer_template_allows_root_level_empty_property_token() -> None:
    schema = {"type": "object", "properties": {"": {"type": "array"}}, "required": [""]}
    assert parse_pointer_template("/") == ("",)
    assert pointer_template_is_required(schema, "/") is True
    assert validate_pointer_template_value({"": []}, "/") is True


def test_pointer_template_allows_nested_empty_rfc6901_property_token() -> None:
    schema = {
        "type": "object",
        "properties": {"a": {"type": "object", "properties": {"": {"type": "string"}}, "required": [""]}},
        "required": ["a"],
    }
    assert parse_pointer_template("/a/") == ("a", "")
    assert pointer_template_is_required(schema, "/a/") is True
    assert validate_pointer_template_value({"a": {"": "ok"}}, "/a/") is True


def test_pointer_template_rejects_composition_after_local_ref_resolution() -> None:
    schema = {
        "$defs": {
            "X": {
                "type": "object",
                "properties": {"x": {"type": "string"}},
                "required": ["x"],
                "allOf": [{"type": "object"}],
            }
        },
        "$ref": "#/$defs/X",
    }
    assert pointer_template_is_required(schema, "/x") is False


def test_pointer_template_rejects_circular_and_external_refs() -> None:
    circular = {"$defs": {"X": {"$ref": "#/$defs/X"}}, "$ref": "#/$defs/X"}
    assert pointer_template_is_required(circular, "/x") is False
    assert pointer_template_is_required({"$ref": "https://example.invalid/schema"}, "/x") is False


def test_pointer_template_decodes_rfc6901_and_wildcard() -> None:
    assert parse_pointer_template("/items/*/object~1path") == ("items", "*", "object/path")
    assert parse_pointer_template("/items/*/tilde~0name") == ("items", "*", "tilde~name")
    assert pointer_template_is_required(_schema(), "/items/*/object~1path") is True


def test_pointer_template_requires_declared_schema_path() -> None:
    schema = _schema()
    schema["required"] = []
    assert pointer_template_is_required(schema, "/items/*/object~1path") is False


def test_pointer_template_runtime_expands_each_array_element() -> None:
    value = {"items": [{"object/path": "A", "tilde~name": "x"}, {"object/path": "B", "tilde~name": "y"}]}
    assert validate_pointer_template_value(value, "/items/*/object~1path") is True
    assert validate_pointer_template_value({"items": []}, "/items/*/object~1path") is True
    assert validate_pointer_template_value({"items": [{"object/path": "A"}, {}]}, "/items/*/object~1path") is False


def test_wildcard_never_matches_object_property() -> None:
    assert validate_pointer_template_value({"items": {"*": {"name": "x"}}}, "/items/*/name") is False
