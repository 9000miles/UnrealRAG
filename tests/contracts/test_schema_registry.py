from __future__ import annotations

import json
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from unreal_rag.contracts.registry import SchemaRegistry, UnknownSchemaError
from unreal_rag.contracts.validation import ContractValidationError, validate_envelope


def _schema(*, title: str) -> dict[str, object]:
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        "type": "object",
        "properties": {
            "schema_version": {"const": 1},
            "name": {"type": "string"},
        },
        "required": ["schema_version", "name"],
        "additionalProperties": False,
    }


def test_registry_rejects_unknown_schema_name() -> None:
    registry = SchemaRegistry({"known": _schema(title="Known")})

    with pytest.raises(UnknownSchemaError, match="unknown schema: missing"):
        registry.get("missing")


def test_registry_rejects_duplicate_schema_name() -> None:
    registry = SchemaRegistry()
    registry.register("known", _schema(title="First"))

    with pytest.raises(ValueError, match="schema already registered: known"):
        registry.register("known", _schema(title="Second"))


def test_validation_rejects_unknown_major_version_with_stable_path() -> None:
    registry = SchemaRegistry({"request": _schema(title="Request")})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"schema_version": 2, "name": "demo"})

    assert caught.value.code == "UNSUPPORTED_SCHEMA_VERSION"
    assert caught.value.path == "/schema_version"


@pytest.mark.parametrize("version", [True, 1.0, "1", None])
def test_validation_rejects_non_integer_schema_version_with_stable_path(version: object) -> None:
    registry = SchemaRegistry({"request": _schema(title="Request")})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"schema_version": version, "name": "demo"})

    assert caught.value.code == "UNSUPPORTED_SCHEMA_VERSION"
    assert caught.value.path == "/schema_version"


def test_validation_const_uses_strict_json_type_equality() -> None:
    schema = _schema(title="Request")
    schema["properties"] = {
        "schema_version": {"const": 1},
        "name": {"const": 1},
    }
    registry = SchemaRegistry({"request": schema})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"schema_version": 1, "name": True})

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == "/name"


@pytest.mark.parametrize(
    ("constant", "actual"),
    [
        ({"nested": 1}, {"nested": True}),
        ([{"nested": 1}], [{"nested": True}]),
    ],
)
def test_validation_const_recursively_distinguishes_boolean_from_number(
    constant: object, actual: object
) -> None:
    schema = _schema(title="Request")
    schema["properties"] = {
        "schema_version": {"const": 1},
        "name": {"const": constant},
    }
    registry = SchemaRegistry({"request": schema})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"schema_version": 1, "name": actual})

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == "/name"


def test_validation_const_treats_nested_integer_and_float_as_equal_json_numbers() -> None:
    schema = _schema(title="Request")
    schema["properties"] = {
        "schema_version": {"const": 1},
        "name": {"const": {"items": [1, {"value": 2.0}]}},
    }
    registry = SchemaRegistry({"request": schema})

    validate_envelope(
        registry,
        "request",
        {"schema_version": 1, "name": {"items": [1.0, {"value": 2}]}},
    )


def test_validation_rejects_non_string_object_key_with_stable_error() -> None:
    registry = SchemaRegistry({"request": _schema(title="Request")})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"schema_version": 1, "name": "demo", 7: True})

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == ""


def test_validation_rejects_unknown_field_with_stable_path() -> None:
    registry = SchemaRegistry({"request": _schema(title="Request")})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(
            registry,
            "request",
            {"schema_version": 1, "name": "demo", "unexpected": True},
        )

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == "/unexpected"


def test_validation_rejects_missing_schema_version_with_stable_path() -> None:
    registry = SchemaRegistry({"request": _schema(title="Request")})

    with pytest.raises(ContractValidationError) as caught:
        validate_envelope(registry, "request", {"name": "demo"})

    assert caught.value.code == "INVALID_REQUEST"
    assert caught.value.path == "/schema_version"


def test_type_generation_legalizes_titles_and_preserves_arbitrary_field_names(
    tmp_path: Path,
) -> None:
    schema_dir = tmp_path / "schemas"
    output_dir = tmp_path / "generated"
    schema_dir.mkdir()
    cases: dict[str, tuple[str, dict[str, dict[str, object]]]] = {
        "hyphen": (
            "request-item",
            {
                "schema_version": {"const": 1},
                "display name": {"type": "string"},
                "class": {"type": "string"},
                "1st-value": {"type": "integer"},
                "名字": {"type": "string"},
            },
        ),
        "collision": ("TypedDict", {"schema_version": {"const": 1}}),
        "digit": ("1 event", {"schema_version": {"const": 1}}),
    }
    for module_name, (title, properties) in cases.items():
        schema = {
            "$schema": "https://json-schema.org/draft/2020-12/schema",
            "title": title,
            "type": "object",
            "properties": properties,
            "required": list(properties),
            "additionalProperties": False,
        }
        (schema_dir / f"{module_name}.schema.json").write_text(
            json.dumps(schema, ensure_ascii=False), encoding="utf-8"
        )

    command = [
        sys.executable,
        "tools/contracts/generate_types.py",
        "--schema-dir",
        str(schema_dir),
        "--output-dir",
        str(output_dir),
    ]
    subprocess.run(command, check=True)
    subprocess.run(
        [sys.executable, "-m", "py_compile", *map(str, sorted(output_dir.glob("*.py")))],
        check=True,
    )

    hyphen_module = runpy.run_path(str(output_dir / "hyphen.py"))
    generated = hyphen_module["RequestItem"]
    assert generated.__required_keys__ == frozenset(
        {"schema_version", "display name", "class", "1st-value", "名字"}
    )
    assert "TypedDict2" in runpy.run_path(str(output_dir / "collision.py"))
    assert "Contract1Event" in runpy.run_path(str(output_dir / "digit.py"))


def test_type_generation_is_repeatable_and_does_not_modify_sources(tmp_path: Path) -> None:
    schema_dir = tmp_path / "schemas"
    output_dir = tmp_path / "generated"
    schema_dir.mkdir()
    (schema_dir / "zeta.schema.json").write_text(
        json.dumps(_schema(title="Zeta")), encoding="utf-8"
    )
    (schema_dir / "alpha.schema.json").write_text(
        json.dumps(_schema(title="Alpha")), encoding="utf-8"
    )

    schema_sources = {path.name: path.read_bytes() for path in schema_dir.iterdir()}

    command = [
        sys.executable,
        "tools/contracts/generate_types.py",
        "--schema-dir",
        str(schema_dir),
        "--output-dir",
        str(output_dir),
    ]
    subprocess.run(command, check=True)
    first = {path.name: path.read_bytes() for path in output_dir.iterdir()}
    subprocess.run(command, check=True)
    second = {path.name: path.read_bytes() for path in output_dir.iterdir()}

    assert first == second
    assert sorted(first) == ["alpha.py", "zeta.py"]
    assert {path.name: path.read_bytes() for path in schema_dir.iterdir()} == schema_sources
