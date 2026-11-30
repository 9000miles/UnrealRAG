from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType

from jsonschema import Draft202012Validator

from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.uemcp.client import TransportFailure, UeMcpClient
from unreal_rag.uemcp.compatibility import assess_capability, freeze_capability
from unreal_rag.uemcp.capabilities import validate_asset_type_requirements

_HANDSHAKE_FIELDS = frozenset({
    "schema_version",
    "editor_session_id",
    "project_identity",
    "uemcp_package_version",
    "protocol_version",
    "asset_export_schema_version",
    "capability_inventory",
    "dirty_object_paths",
})


@dataclass(frozen=True, slots=True)
class GateRequirements:
    project_identity: ProjectIdentity
    supported_package_versions: frozenset[str]
    supported_protocol_versions: frozenset[int]
    supported_asset_export_schema_versions: frozenset[int]
    required_capability_ids: frozenset[str]
    capability_contracts: Mapping[str, Mapping[str, object]]

    def __post_init__(self) -> None:
        if not isinstance(self.project_identity, ProjectIdentity):
            raise TypeError("project_identity must be a ProjectIdentity")
        if not self.supported_package_versions:
            raise ValueError("supported_package_versions must not be empty")
        if not self.supported_protocol_versions or not self.supported_asset_export_schema_versions:
            raise ValueError("supported protocol and schema versions must not be empty")
        if set(self.capability_contracts) != set(self.required_capability_ids):
            raise ValueError("capability_contracts must exactly cover required_capability_ids")
        frozen = {key: MappingProxyType(freeze_capability(value)) for key, value in self.capability_contracts.items()}
        object.__setattr__(self, "capability_contracts", MappingProxyType(frozen))


@dataclass(frozen=True, slots=True)
class AssetGateResult:
    ok: bool
    error_code: str | None
    details: Mapping[str, object]
    asset_freshness: str
    text_layer_available: bool
    editor_session_id: str | None = None
    capability_inventory: Mapping[str, object] | None = None
    capability_compatibility: Mapping[str, str] | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "details", MappingProxyType(dict(self.details)))
        if self.capability_inventory is not None:
            object.__setattr__(self, "capability_inventory", MappingProxyType(dict(self.capability_inventory)))
        if self.capability_compatibility is not None:
            object.__setattr__(self, "capability_compatibility", MappingProxyType(dict(self.capability_compatibility)))


def _failure(code: str, details: Mapping[str, object], freshness: str) -> AssetGateResult:
    return AssetGateResult(
        ok=False,
        error_code=code,
        details=details,
        asset_freshness=freshness,
        text_layer_available=True,
    )


def _closed_project_identity(value: object) -> dict[str, str] | None:
    if not isinstance(value, Mapping) or set(value) != {"volume_serial", "root_file_id", "uproject_relative_path"}:
        return None
    if not all(isinstance(value[key], str) and value[key] for key in value):
        return None
    try:
        identity = ProjectIdentity(
            volume_serial=value["volume_serial"],
            root_file_id=value["root_file_id"],
            uproject_relative_path=value["uproject_relative_path"],
        )
    except (TypeError, ValueError):
        return None
    return identity.to_mapping()


def _sorted_strings(value: object) -> list[str] | None:
    if not isinstance(value, Sequence) or isinstance(value, (str, bytes)):
        return None
    if not all(isinstance(item, str) and item for item in value):
        return None
    return sorted(set(value))


def _validated_capabilities(inventory: object) -> dict[str, Mapping[str, object]] | None:
    if not isinstance(inventory, Mapping):
        return None
    inventory_schema_version = inventory.get("schema_version")
    if not isinstance(inventory_schema_version, int) or isinstance(inventory_schema_version, bool):
        return None
    schema_path = Path(__file__).parents[3] / "contracts" / "asset-export.schema.json"
    schema = json.loads(schema_path.read_text(encoding="utf-8"))
    # Preserve the full local $defs graph while selecting CapabilityInventory.
    root = {"$schema": schema["$schema"], "$defs": schema["$defs"], "$ref": "#/$defs/CapabilityInventory"}
    if list(Draft202012Validator(root).iter_errors(dict(inventory))):
        return None
    capabilities = inventory.get("capabilities")
    assert isinstance(capabilities, list)
    result: dict[str, Mapping[str, object]] = {}
    for item in capabilities:
        if not isinstance(item, Mapping) or not isinstance(item.get("capability_id"), str):
            return None
        capability_id = item["capability_id"]
        if capability_id in result:
            return None
        result[capability_id] = item
    if not validate_asset_type_requirements(inventory, frozenset(result)):
        return None
    return result


def run_asset_gate(client: UeMcpClient, requirements: GateRequirements) -> AssetGateResult:
    request: dict[str, object] = {
        "schema_version": 1,
        "project_identity": requirements.project_identity.to_mapping(),
        "supported_protocol_versions": sorted(requirements.supported_protocol_versions),
        "supported_asset_export_schema_versions": sorted(requirements.supported_asset_export_schema_versions),
        "required_capability_ids": sorted(requirements.required_capability_ids),
    }
    try:
        response = client.discover(request)
    except TransportFailure as exc:
        return _failure("UE_MCP_UNAVAILABLE", {"state": exc.state}, "unavailable")

    # Gate 2: project identity. Shape errors fail at this gate without trusting later fields.
    actual_project = _closed_project_identity(response.get("project_identity"))
    expected_project = requirements.project_identity.to_mapping()
    if actual_project != expected_project:
        return _failure(
            "UE_MCP_PROJECT_MISMATCH",
            {"expected_project_identity": expected_project, "actual_project_identity": actual_project or {}},
            "unknown",
        )

    # Gate 3: closed handshake and package/protocol/schema compatibility.
    protocol = response.get("protocol_version")
    schema_version = response.get("asset_export_schema_version")
    package_version = response.get("uemcp_package_version")
    handshake_valid = (
        set(response) == _HANDSHAKE_FIELDS
        and isinstance(response.get("schema_version"), int)
        and not isinstance(response.get("schema_version"), bool)
        and response.get("schema_version") == 1
        and isinstance(response.get("editor_session_id"), str)
        and bool(response.get("editor_session_id"))
    )
    incompatible: list[str] = []
    if not handshake_valid:
        incompatible.append("handshake")
    if not isinstance(package_version, str) or package_version not in requirements.supported_package_versions:
        incompatible.append(f"package:{package_version}")
    if not isinstance(protocol, int) or isinstance(protocol, bool) or protocol not in requirements.supported_protocol_versions:
        incompatible.append(f"protocol:{protocol}")
    if not isinstance(schema_version, int) or isinstance(schema_version, bool) or schema_version not in requirements.supported_asset_export_schema_versions:
        incompatible.append(f"schema:{schema_version}")
    if incompatible:
        return _failure("UE_MCP_CAPABILITY_MISSING", {"capability_ids": incompatible}, "unknown")

    # Gate 4: locally validate and recompute capability compatibility.
    inventory = response.get("capability_inventory")
    available = _validated_capabilities(inventory)
    if available is None:
        return _failure("UE_MCP_CAPABILITY_MISSING", {"capability_ids": ["capability_inventory_schema"]}, "unknown")
    missing: list[str] = []
    compatibility: dict[str, str] = {}
    for capability_id in sorted(requirements.required_capability_ids):
        candidate = available.get(capability_id)
        if candidate is None:
            missing.append(capability_id)
            continue
        assessment = assess_capability(requirements.capability_contracts[capability_id], candidate)
        compatibility[capability_id] = assessment.compatibility
        if assessment.compatibility == "incompatible":
            missing.append(capability_id)
    if missing:
        return _failure("UE_MCP_CAPABILITY_MISSING", {"capability_ids": missing}, "unknown")

    # Gate 5: dirty packages are checked only after every authority above succeeds.
    dirty = _sorted_strings(response.get("dirty_object_paths"))
    if dirty is None:
        return _failure("EDITOR_UNSAVED_CHANGES", {"object_paths": []}, "unknown")
    if dirty:
        return _failure("EDITOR_UNSAVED_CHANGES", {"object_paths": dirty}, "stale")

    assert isinstance(response["editor_session_id"], str)
    assert isinstance(inventory, Mapping)
    return AssetGateResult(
        ok=True,
        error_code=None,
        details={},
        asset_freshness="fresh",
        text_layer_available=True,
        editor_session_id=response["editor_session_id"],
        capability_inventory=inventory,
        capability_compatibility=compatibility,
    )
