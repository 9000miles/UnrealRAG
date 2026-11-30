from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.assets.document import AssetReference, normalize_asset_document

D = "a" * 64
P = "b" * 64


def raw_document() -> dict[str, object]:
    return {
        "asset_identity": "asset-hero",
        "asset_type": "blueprint",
        "object_path": "/Game/Hero.Hero",
        "package_path": "/Game/Hero",
        "class_path": "/Script/Engine.Blueprint",
        "editor_state": "saved",
        "exported_at": "2026-11-30T00:00:00Z",
        "semantic_sections": {"graph": {"nodes": ["BeginPlay"]}, "defaults": {"health": 100}},
        "dependencies": [{"asset_identity": "asset-base", "object_path": "/Game/Base.Base"}],
        "referencers": [],
        "unsupported_fields": ["construction_script_bytecode"],
        "diagnostics": ["OPTIONAL_FIELD_UNAVAILABLE"],
        "password": "must-not-persist",
        "unknown_extension": {"secret": True},
    }


def test_normalization_keeps_only_contract_fields_and_recomputes_digest() -> None:
    document = normalize_asset_document(
        raw_document(),
        asset_export_contract_id=D,
        capability_id="asset.blueprint.v1",
        snapshot_proof_sha256=P,
    )

    persisted = document.to_mapping()
    assert "password" not in persisted and "unknown_extension" not in persisted
    assert persisted["semantic_sections"] == {"defaults": {"health": 100}, "graph": {"nodes": ["BeginPlay"]}}
    assert document.dependencies == (AssetReference("asset-base", "/Game/Base.Base"),)
    assert document.source_digest == document.compute_source_digest()
    assert document.partial is False


def test_document_requires_saved_complete_export_and_is_tamper_evident() -> None:
    raw = raw_document()
    raw["editor_state"] = "dirty"
    with pytest.raises(ValueError, match="saved"):
        normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)

    raw = raw_document()
    raw["partial"] = True
    with pytest.raises(ValueError, match="partial"):
        normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)

    document = normalize_asset_document(raw_document(), asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)
    with pytest.raises(ValueError, match="source_digest"):
        replace(document, source_digest="0" * 64)


def test_document_defensively_copies_nested_semantic_data() -> None:
    raw = raw_document()
    document = normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)
    sections = raw["semantic_sections"]
    assert isinstance(sections, dict)
    graph = sections["graph"]
    assert isinstance(graph, dict)
    graph["nodes"] = ["Injected"]

    assert document.to_mapping()["semantic_sections"] == {"defaults": {"health": 100}, "graph": {"nodes": ["BeginPlay"]}}
    with pytest.raises(TypeError):
        document.semantic_sections["graph"] = {}  # type: ignore[index]
    graph_view = document.semantic_sections["graph"]
    assert isinstance(graph_view, dict) or hasattr(graph_view, "__getitem__")
    with pytest.raises((AttributeError, TypeError)):
        graph_view["nodes"].append("INJECTED")


def test_nested_sensitive_semantic_fields_are_rejected() -> None:
    raw = raw_document()
    raw["semantic_sections"] = {"graph": {"nodes": ["BeginPlay"], "password": "secret"}}
    with pytest.raises(ValueError, match="sensitive"):
        normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)


@pytest.mark.parametrize("sensitive_key", ["access_token", "authorization", "client_secret"])
def test_nested_sensitive_semantic_aliases_are_rejected(sensitive_key: str) -> None:
    raw = raw_document()
    raw["semantic_sections"] = {
        "graph": {"nodes": ["BeginPlay", {sensitive_key: "must-not-persist"}]}
    }
    with pytest.raises(ValueError, match="sensitive"):
        normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)


def test_references_must_be_strictly_sorted_unique() -> None:
    raw = raw_document()
    raw["dependencies"] = [
        {"asset_identity": "z", "object_path": "/Game/Z.Z"},
        {"asset_identity": "a", "object_path": "/Game/A.A"},
    ]
    with pytest.raises(ValueError, match="ordered"):
        normalize_asset_document(raw, asset_export_contract_id=D, capability_id="asset.blueprint.v1", snapshot_proof_sha256=P)
