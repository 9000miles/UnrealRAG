from __future__ import annotations

from copy import deepcopy

import pytest
from unreal_rag.uemcp.capabilities import (
    ASSET_TYPE_REQUIREMENTS,
    AssetTypeCompleteness,
    assess_asset_type_completeness,
    capability_ids,
)

from .test_transport import capability_descriptor

EXPECTED_ASSET_TYPES = {
    "blueprint",
    "animation_blueprint",
    "animation_sequence",
    "animation_montage",
    "animation_blendspace",
    "skeleton",
    "material",
    "material_instance",
    "behavior_tree",
    "blackboard",
    "state_tree",
    "widget_blueprint",
    "data_asset",
    "data_table",
    "level",
}


def _inventory(*ids: str) -> dict[str, object]:
    capabilities = []
    for capability_id in ids:
        descriptor = deepcopy(capability_descriptor())
        descriptor["capability_id"] = capability_id
        capabilities.append(descriptor)
    return {"capabilities": capabilities}


def test_first_release_freezes_exactly_fifteen_asset_types() -> None:
    assert set(ASSET_TYPE_REQUIREMENTS) == EXPECTED_ASSET_TYPES
    assert len(capability_ids()) == 17
    assert all("asset.inventory.v1" in item.required_capabilities for item in ASSET_TYPE_REQUIREMENTS.values())
    assert all("asset.dependencies.v1" in item.required_capabilities for item in ASSET_TYPE_REQUIREMENTS.values())


def test_material_instance_optional_capability_does_not_block_support() -> None:
    requirement = ASSET_TYPE_REQUIREMENTS["material_instance"]
    inventory = _inventory(*requirement.required_capabilities)
    result = assess_asset_type_completeness("material_instance", inventory)
    assert result == AssetTypeCompleteness(asset_type="material_instance", status="complete", missing_capability_ids=())


def test_missing_required_capability_is_unsupported_without_weaker_fallback() -> None:
    requirement = ASSET_TYPE_REQUIREMENTS["blueprint"]
    inventory = _inventory(*(item for item in requirement.required_capabilities if item != "blueprint.structure.v1"))
    result = assess_asset_type_completeness("blueprint", inventory)
    assert result.status == "unsupported"
    assert result.missing_capability_ids == ("blueprint.structure.v1",)


def test_gate_rejects_duplicate_or_forged_asset_type_requirements() -> None:
    from unreal_rag.uemcp.client import UeMcpClient
    from unreal_rag.uemcp.gate import run_asset_gate

    from .test_transport import FakeTransport, requirements, valid_response

    response = deepcopy(valid_response())
    inventory = response["capability_inventory"]
    assert isinstance(inventory, dict)
    mappings = inventory["asset_type_requirements"]
    assert isinstance(mappings, list)
    forged = deepcopy(mappings[0])
    forged["required_capability_ids"] = ["made.up.v1"]
    mappings.append(forged)
    result = run_asset_gate(UeMcpClient(FakeTransport(response=response)), requirements())
    assert result.error_code == "UE_MCP_CAPABILITY_MISSING"
    assert result.details == {"capability_ids": ["capability_inventory_schema"]}


def test_unknown_asset_type_fails_closed() -> None:
    with pytest.raises(ValueError, match="unknown asset type"):
        assess_asset_type_completeness("unknown", _inventory())


def test_duplicate_or_malformed_inventory_fails_closed() -> None:
    duplicate = _inventory("asset.inventory.v1", "asset.inventory.v1")
    with pytest.raises(ValueError, match="duplicate capability"):
        assess_asset_type_completeness("blueprint", duplicate)
    with pytest.raises(TypeError, match="capabilities"):
        assess_asset_type_completeness("blueprint", {"capabilities": "bad"})
