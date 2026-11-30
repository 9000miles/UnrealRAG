from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Literal

CompletenessStatus = Literal["complete", "unsupported"]


@dataclass(frozen=True, slots=True)
class AssetTypeRequirement:
    asset_type: str
    required_capabilities: tuple[str, ...]
    optional_capabilities: tuple[str, ...] = ()
    required_output_pointers: tuple[str, ...] = ()
    activation_requires_dependencies: bool = True


@dataclass(frozen=True, slots=True)
class AssetTypeCompleteness:
    asset_type: str
    status: CompletenessStatus
    missing_capability_ids: tuple[str, ...]


_COMMON = ("asset.inventory.v1", "asset.dependencies.v1")
_BLUEPRINT_POINTERS = (
    "/variables",
    "/functions",
    "/components",
    "/graphs/*/nodes",
    "/graphs/*/edges",
    "/graphs/*/nodes/*/pins",
)


def _requirement(
    asset_type: str,
    capability: str | tuple[str, ...],
    pointers: tuple[str, ...],
    *,
    optional: tuple[str, ...] = (),
) -> AssetTypeRequirement:
    structures = (capability,) if isinstance(capability, str) else capability
    return AssetTypeRequirement(
        asset_type=asset_type,
        required_capabilities=tuple(dict.fromkeys((*_COMMON, *structures))),
        optional_capabilities=optional,
        required_output_pointers=("/asset_identity", "/asset_type", "/object_path", "/class_path", *pointers),
    )


ASSET_TYPE_REQUIREMENTS: Mapping[str, AssetTypeRequirement] = MappingProxyType({
    item.asset_type: item
    for item in (
        _requirement("blueprint", "blueprint.structure.v1", _BLUEPRINT_POINTERS),
        _requirement(
            "animation_blueprint",
            ("blueprint.structure.v1", "animation.blueprint.v1"),
            (*_BLUEPRINT_POINTERS, "/state_machines/*/states", "/state_machines/*/transitions", "/animation_graphs"),
        ),
        _requirement("animation_sequence", "animation.sequence.v1", ("/sequence_length", "/skeleton", "/tracks", "/notifies", "/curves")),
        _requirement("animation_montage", "animation.montage.v1", ("/skeleton", "/sections", "/slots", "/segments", "/notifies")),
        _requirement("animation_blendspace", "animation.blendspace.v1", ("/skeleton", "/axes", "/samples")),
        _requirement("skeleton", "skeleton.structure.v1", ("/bones", "/parent_indices", "/slots", "/sockets")),
        _requirement("material", "material.graph.v1", ("/parameters", "/nodes", "/edges")),
        _requirement(
            "material_instance",
            "material.instance.v1",
            ("/parent_material", "/parameter_overrides", "/static_switch_overrides"),
            optional=("material.graph.v1",),
        ),
        _requirement("behavior_tree", "behavior.tree.v1", ("/root", "/nodes", "/edges", "/blackboard")),
        _requirement("blackboard", "blackboard.schema.v1", ("/keys", "/parent_blackboard")),
        _requirement("state_tree", "statetree.graph.v1", ("/states", "/transitions", "/tasks", "/evaluators")),
        _requirement(
            "widget_blueprint",
            ("blueprint.structure.v1", "widget.blueprint.v1"),
            (*_BLUEPRINT_POINTERS, "/widget_tree", "/bindings", "/animations"),
        ),
        _requirement("data_asset", "data.asset.v1", ("/properties", "/property_schema")),
        _requirement("data_table", "data.table.v1", ("/row_struct", "/columns", "/rows", "/row_count")),
        _requirement("level", "level.summary.v1", ("/actors", "/actor_count", "/class_counts", "/sublevels")),
    )
})


def capability_ids() -> tuple[str, ...]:
    ids = {
        capability_id
        for requirement in ASSET_TYPE_REQUIREMENTS.values()
        for capability_id in (*requirement.required_capabilities, *requirement.optional_capabilities)
    }
    return tuple(sorted(ids))


def asset_type_requirement_mappings() -> tuple[dict[str, object], ...]:
    return tuple(
        {
            "asset_type": requirement.asset_type,
            "required_capability_ids": list(requirement.required_capabilities),
            "optional_capability_ids": list(requirement.optional_capabilities),
            "required_output_pointers": list(requirement.required_output_pointers),
            "activation_requires_dependencies": requirement.activation_requires_dependencies,
        }
        for requirement in ASSET_TYPE_REQUIREMENTS.values()
    )


def validate_asset_type_requirements(inventory: Mapping[str, object], declared_ids: frozenset[str]) -> bool:
    discovered = inventory.get("asset_type_requirements")
    if not isinstance(discovered, Sequence) or isinstance(discovered, (str, bytes)):
        return False
    expected = {item["asset_type"]: item for item in asset_type_requirement_mappings()}
    actual: dict[object, object] = {}
    for item in discovered:
        if not isinstance(item, Mapping):
            return False
        asset_type = item.get("asset_type")
        if asset_type in actual:
            return False
        actual[asset_type] = dict(item)
    if actual != expected:
        return False
    referenced = {
        capability_id
        for item in discovered
        for field in ("required_capability_ids", "optional_capability_ids")
        for capability_id in item[field]
    }
    return referenced <= declared_ids


def _inventory_ids(inventory: Mapping[str, object]) -> frozenset[str]:
    capabilities = inventory.get("capabilities")
    if not isinstance(capabilities, Sequence) or isinstance(capabilities, (str, bytes)):
        raise TypeError("capabilities must be an array")
    ids: set[str] = set()
    for descriptor in capabilities:
        if not isinstance(descriptor, Mapping):
            raise TypeError("capability descriptor must be an object")
        capability_id = descriptor.get("capability_id")
        if not isinstance(capability_id, str) or not capability_id:
            raise ValueError("capability_id must be a non-empty string")
        if capability_id in ids:
            raise ValueError(f"duplicate capability: {capability_id}")
        ids.add(capability_id)
    return frozenset(ids)


def assess_asset_type_completeness(asset_type: str, inventory: Mapping[str, object]) -> AssetTypeCompleteness:
    requirement = ASSET_TYPE_REQUIREMENTS.get(asset_type)
    if requirement is None:
        raise ValueError(f"unknown asset type: {asset_type}")
    available = _inventory_ids(inventory)
    missing = tuple(sorted(set(requirement.required_capabilities) - available))
    return AssetTypeCompleteness(
        asset_type=asset_type,
        status="unsupported" if missing else "complete",
        missing_capability_ids=missing,
    )
