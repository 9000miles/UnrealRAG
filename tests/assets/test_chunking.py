from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.assets.chunking import AssetChunk, chunk_asset_document
from unreal_rag.assets.document import AssetDocument, normalize_asset_document

D = "a" * 64
P = "b" * 64
C = "c" * 64


def document(*, health: int = 100) -> AssetDocument:
    return normalize_asset_document(
        {
            "asset_identity": "asset-hero",
            "asset_type": "blueprint",
            "object_path": "/Game/Hero.Hero",
            "package_path": "/Game/Hero",
            "class_path": "/Script/Engine.Blueprint",
            "editor_state": "saved",
            "exported_at": "2026-11-30T00:00:00Z",
            "semantic_sections": {"defaults": {"health": health}, "graph": {"nodes": ["BeginPlay"]}},
            "dependencies": [],
            "referencers": [],
            "unsupported_fields": [],
            "diagnostics": [],
        },
        asset_export_contract_id=D,
        capability_id="asset.blueprint.v1",
        snapshot_proof_sha256=P,
    )


def test_chunk_identity_is_stable_and_source_digest_controls_reembedding() -> None:
    before = chunk_asset_document(document(health=100), chunker_contract_id=C)
    after = chunk_asset_document(document(health=200), chunker_contract_id=C)

    assert [chunk.semantic_section for chunk in before] == ["defaults", "graph"]
    assert [chunk.chunk_identity for chunk in before] == [chunk.chunk_identity for chunk in after]
    assert all(left.requires_reembedding(right) for left, right in zip(before, after, strict=True))


def test_chunk_identity_binds_asset_type_section_and_contracts() -> None:
    chunks = chunk_asset_document(document(), chunker_contract_id=C)
    defaults = chunks[0]
    assert defaults.chunk_identity == AssetChunk.identity_for(
        asset_identity="asset-hero",
        asset_type="blueprint",
        semantic_section="defaults",
        asset_export_contract_id=D,
        chunker_contract_id=C,
    )
    with pytest.raises(ValueError, match="chunk_identity"):
        replace(defaults, chunk_identity="0" * 64)


def test_chunk_content_is_deeply_immutable() -> None:
    graph = chunk_asset_document(document(), chunker_contract_id=C)[1]
    with pytest.raises(TypeError):
        graph.content["nodes"] = []
    with pytest.raises((AttributeError, TypeError)):
        graph.content["nodes"].append("Injected")
