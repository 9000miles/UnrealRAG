from __future__ import annotations

import json
from pathlib import Path

from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex
from unreal_rag.contracts.validation import ContractValidationError, validate_json_schema

ROOT = Path(__file__).parents[2]


def test_python_and_typescript_share_the_same_canonical_fixture() -> None:
    fixture = json.loads((ROOT / "tests/fixtures/contracts/python-ts-roundtrip.json").read_text(encoding="utf-8"))
    schema = json.loads((ROOT / "contracts/mcp-tools.schema.json").read_text(encoding="utf-8"))["properties"]["evidence_requirements"]
    encoded = canonical_json_bytes(fixture["value"])
    decoded = json.loads(encoded)
    validate_json_schema(schema, decoded)
    assert canonical_json_bytes(decoded) == encoded
    assert sha256_hex(decoded) == fixture["canonical_sha256"]
    failures: list[str] = []
    for name, invalid in fixture["invalid_values"].items():
        try:
            validate_json_schema(schema, invalid)
        except ContractValidationError:
            failures.append(name)
    assert sorted(failures) == sorted(fixture["expected_failure_set"])
