from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex
from unreal_rag.contracts.generated.cross_language_fixture import CrossLanguageFixture
from unreal_rag.contracts.registry import SchemaRegistry
from unreal_rag.contracts.validation import ContractValidationError, validate_json_schema

ROOT = Path(__file__).parents[2]


def test_python_and_typescript_share_real_root_ref_format_and_generated_type() -> None:
    fixture = json.loads((ROOT / "tests/fixtures/contracts/cross-language-roundtrip.json").read_text(encoding="utf-8"))
    schema = json.loads((ROOT / "tests/fixtures/contracts/cross-language.schema.json").read_text(encoding="utf-8"))
    registry = SchemaRegistry({"cross-language-fixture": schema})
    schema = registry.get("cross-language-fixture")
    value = cast(CrossLanguageFixture, fixture["value"])
    encoded = canonical_json_bytes(value)
    decoded = json.loads(encoded)
    validate_json_schema(schema, decoded)
    assert canonical_json_bytes(decoded) == encoded
    assert sha256_hex(decoded) == fixture["canonical_sha256"]
    failures: list[str] = []
    for name, invalid in fixture["invalid_values"].items():
        with pytest.raises(ContractValidationError):
            validate_json_schema(schema, invalid)
        failures.append(name)
    assert sorted(failures) == sorted(fixture["expected_failure_set"])
