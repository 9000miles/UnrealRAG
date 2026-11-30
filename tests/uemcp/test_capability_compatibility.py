from __future__ import annotations

from copy import deepcopy
from typing import Any, cast

import pytest
from unreal_rag.contracts.canonical import sha256_hex
from unreal_rag.uemcp.client import UeMcpClient
from unreal_rag.uemcp.compatibility import assess_capability
from unreal_rag.uemcp.gate import run_asset_gate

from .test_transport import FakeTransport, capability_descriptor, requirements, valid_response


def _inventory(response: dict[str, object]) -> dict[str, Any]:
    return cast(dict[str, Any], response["capability_inventory"])


def _capability(response: dict[str, object]) -> dict[str, Any]:
    return cast(dict[str, Any], _inventory(response)["capabilities"][0])


@pytest.mark.parametrize(
    "field,value",
    [
        ("volume_serial", "other"),
        ("root_file_id", "other"),
        ("uproject_relative_path", "Other.uproject"),
    ],
)
def test_each_project_identity_component_is_authoritative(field: str, value: str) -> None:
    response = deepcopy(valid_response())
    cast(dict[str, object], response["project_identity"])[field] = value
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_PROJECT_MISMATCH"


@pytest.mark.parametrize("value", [True, False, 1.0, "1", None])
def test_handshake_schema_version_rejects_non_integer_values(value: object) -> None:
    response = deepcopy(valid_response())
    response["schema_version"] = value
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"


def test_capability_inventory_schema_version_rejects_float() -> None:
    response = deepcopy(valid_response())
    _inventory(response)["schema_version"] = 1.0
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"
    assert result.details == {"capability_ids": ["capability_inventory_schema"]}


@pytest.mark.parametrize(
    "mutation",
    [
        lambda cap: cap.update({"semantic_version": "2.0.0"}),
        lambda cap: cap.update({"asset_types": ["Material"]}),
        lambda cap: cap.update({"action": "wrong.action"}),
        lambda cap: cap.update({"response_schema_sha256": "0" * 64}),
        lambda cap: cap.update({"required_output_pointers": ["/missing"]}),
        lambda cap: cap["guarantees"].update({"ordering": "none"}),
        lambda cap: cap.update({"limitations": ["lossy"]}),
    ],
)
def test_semantically_incompatible_capability_is_rejected(mutation: object) -> None:
    response = deepcopy(valid_response())
    mutation(_capability(response))  # type: ignore[operator]
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"
    assert result.details == {"capability_ids": ["asset.inventory.v1"]}


def test_additive_optional_response_property_is_compatible() -> None:
    response = deepcopy(valid_response())
    cap = _capability(response)
    cast(dict[str, Any], cap["response_schema"])["properties"]["optional_note"] = {"type": "string"}
    cap["response_schema_sha256"] = sha256_hex(cap["response_schema"])
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.ok is True
    assert result.capability_compatibility == {"asset.inventory.v1": "compatible"}


def test_additive_optional_response_property_rejects_nested_ref() -> None:
    response = deepcopy(valid_response())
    cap = _capability(response)
    response_schema = cast(dict[str, Any], cap["response_schema"])
    response_schema["$defs"] = {"Existing": {"type": "string"}}
    response_schema["properties"]["optional_note"] = {
        "type": "object",
        "properties": {"nested": {"$ref": "#/$defs/Existing"}},
    }
    cap["response_schema_sha256"] = sha256_hex(response_schema)
    base = deepcopy(capability_descriptor())
    base_response = cast(dict[str, Any], base["response_schema"])
    base_response["$defs"] = {"Existing": {"type": "string"}}
    base["response_schema_sha256"] = sha256_hex(base_response)
    assessment = assess_capability(base, cap)
    assert assessment.compatibility == "incompatible"


def test_capability_descriptor_unknown_field_fails_closed() -> None:
    response = deepcopy(valid_response())
    _capability(response)["unknown"] = True
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"


def test_fixed_gate_order_still_reports_project_before_bad_capability() -> None:
    response = deepcopy(valid_response())
    cast(dict[str, object], response["project_identity"])["root_file_id"] = "wrong"
    _inventory(response)["capabilities"] = [capability_descriptor(action="wrong.action")]
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_PROJECT_MISMATCH"
