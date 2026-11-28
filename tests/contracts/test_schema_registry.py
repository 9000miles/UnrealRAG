from __future__ import annotations

import json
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
