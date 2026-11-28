from __future__ import annotations

import json
from pathlib import Path
from typing import cast

import pytest
from unreal_rag.errors.mapping import mcp_error
from unreal_rag.errors.registry import ERROR_REGISTRY, ErrorCode

ROOT = Path(__file__).parents[2]


def fixture() -> dict[str, list[object]]:
    value = json.loads((ROOT / "tests/fixtures/contracts/error-registry.json").read_text(encoding="utf-8"))
    assert isinstance(value, dict)
    return cast(dict[str, list[object]], value)


def test_registry_matches_independent_authority_per_code() -> None:
    expected = fixture()
    assert set(ERROR_REGISTRY) == set(expected)
    assert {code.value for code in ErrorCode} == set(expected)
    for code, row in expected.items():
        http_status, retryable, detail_fields = row
        definition = ERROR_REGISTRY[code]
        assert definition.http_status == http_status
        assert definition.retryable is retryable
        assert definition.detail_fields == frozenset(cast(list[str], detail_fields))
    assert ERROR_REGISTRY["ENGINE_IDENTITY_CORRUPT"].http_status == 503
    assert ERROR_REGISTRY["INTERNAL_ERROR"].http_status == 500
    assert ERROR_REGISTRY["INVALID_REQUEST"].http_status == 422


def test_registry_rejects_unknown_details_for_every_code() -> None:
    for code in ErrorCode:
        with pytest.raises(ValueError, match="unknown error detail"):
            mcp_error(code, "safe", "trace", {"__unknown__": True})


def test_generated_schema_is_exactly_the_registry_without_duplicates() -> None:
    schema = json.loads((ROOT / "contracts/error.schema.json").read_text(encoding="utf-8"))
    branches = schema["properties"]["error"]["oneOf"]
    codes = [branch["properties"]["code"]["const"] for branch in branches]
    assert len(codes) == len(set(codes))
    assert set(codes) == set(fixture())
    for branch in branches:
        code = branch["properties"]["code"]["const"]
        assert branch["properties"]["retryable"]["const"] is fixture()[code][1]
        assert set(branch["properties"]["details"]["properties"]) == set(cast(list[str], fixture()[code][2]))
