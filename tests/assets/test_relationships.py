from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.assets.document import AssetDocument, normalize_asset_document
from unreal_rag.contracts.relationship import RelationshipContract, RelationshipEdge, SourceLocation
from unreal_rag.relationships.assets import AssetRelationshipStore, build_asset_relationships

D = "a" * 64
P = "b" * 64


def document(
    identity: str, *, dependencies: tuple[tuple[str, str], ...] = (), proof: str = P,
    semantic_sections: dict[str, object] | None = None,
) -> AssetDocument:
    return normalize_asset_document(
        {
            "asset_identity": identity,
            "asset_type": "blueprint",
            "object_path": f"/Game/{identity}.{identity}",
            "package_path": f"/Game/{identity}",
            "class_path": "/Script/Engine.Blueprint",
            "editor_state": "saved",
            "exported_at": "2026-11-30T00:00:00Z",
            "semantic_sections": semantic_sections or {"summary": {"name": identity}},
            "dependencies": [{"asset_identity": target, "object_path": path} for target, path in dependencies],
            "referencers": [],
            "unsupported_fields": [],
            "diagnostics": [],
        },
        asset_export_contract_id=D,
        capability_id="asset.blueprint.v1",
        snapshot_proof_sha256=proof,
    )


def test_asset_dependencies_emit_only_forward_depends_on_and_derived_reverse() -> None:
    base = document("Base")
    hero = document("Hero", dependencies=(("Base", "/Game/Base.Base"),))
    contract_id = RelationshipContract.baseline().contract_id
    forward = build_asset_relationships(
        documents=(base, hero), generation_id="g1", raw_engine_identity="5.8", source_identity="project-source", relationship_contract_id=contract_id
    )
    assert len(forward) == 1 and forward[0].relation_type == "depends_on"
    assert forward[0].source_digest == hero.source_digest

    store = AssetRelationshipStore()
    store.replace_complete(forward, documents=(base, hero), snapshot_proof_sha256=P)
    assert [edge.relation_type for edge in store.edges()] == ["depends_on", "referenced_by"]


def test_asset_relationships_fail_closed_on_missing_target_or_cross_snapshot() -> None:
    hero = document("Hero", dependencies=(("Missing", "/Game/Missing.Missing"),))
    with pytest.raises(ValueError, match="target"):
        build_asset_relationships(
            documents=(hero,), generation_id="g1", raw_engine_identity="5.8", source_identity="project-source", relationship_contract_id=RelationshipContract.baseline().contract_id
        )

    base = document("Base", proof="c" * 64)
    with pytest.raises(ValueError, match="snapshot"):
        build_asset_relationships(
            documents=(base, document("Hero")), generation_id="g1", raw_engine_identity="5.8", source_identity="project-source", relationship_contract_id=RelationshipContract.baseline().contract_id
        )


def test_partial_replacement_keeps_existing_asset_edges() -> None:
    base = document("Base")
    hero = document("Hero", dependencies=(("Base", "/Game/Base.Base"),))
    edges = build_asset_relationships(
        documents=(base, hero), generation_id="g1", raw_engine_identity="5.8", source_identity="project-source", relationship_contract_id=RelationshipContract.baseline().contract_id
    )
    store = AssetRelationshipStore()
    store.replace_complete(edges, documents=(base, hero), snapshot_proof_sha256=P)

    with pytest.raises(ValueError, match="complete"):
        store.replace_complete((), documents=(base,), snapshot_proof_sha256=P, complete=False)
    assert len(store.edges()) == 2


def test_store_rejects_wrong_dependency_semantic_section_atomically() -> None:
    base = document("Base")
    hero = document("Hero", dependencies=(("Base", "/Game/Base.Base"),))
    edge = build_asset_relationships(
        documents=(base, hero), generation_id="g1", raw_engine_identity="5.8",
        source_identity="project-source", relationship_contract_id=RelationshipContract.baseline().contract_id,
    )[0]
    wrong_location = SourceLocation(
        location_kind="asset", source_identity=edge.source_location.source_identity,
        asset_identity=edge.source_location.asset_identity, object_path=edge.source_location.object_path,
        semantic_section="WRONG", asset_export_contract_id=edge.source_location.asset_export_contract_id,
        capability_id=edge.source_location.capability_id, source_digest=edge.source_location.source_digest,
        snapshot_proof_sha256=edge.source_location.snapshot_proof_sha256,
    )
    forged = RelationshipEdge.create(
        "depends_on", edge.source_endpoint, edge.target_endpoint, wrong_location,
        generation_id=edge.generation_id, raw_engine_identity=edge.raw_engine_identity,
        relationship_contract_id=edge.relationship_contract_id,
        asset_export_contract_id=edge.asset_export_contract_id, capability_id=edge.capability_id,
        source_digest=edge.source_digest, target_source_digest=edge.target_source_digest,
        target_snapshot_proof_sha256=edge.target_snapshot_proof_sha256,
        target_asset_export_contract_id=edge.target_asset_export_contract_id,
        target_capability_id=edge.target_capability_id,
    )
    store = AssetRelationshipStore()
    with pytest.raises(ValueError, match="authority|semantic"):
        store.replace_complete((forged,), documents=(base, hero), snapshot_proof_sha256=P)
    assert store.edges() == ()


def test_asset_edge_binds_both_endpoint_authorities_and_store_rejects_forgery() -> None:
    base = document("Base")
    hero = document("Hero", dependencies=(("Base", "/Game/Base.Base"),))
    edges = build_asset_relationships(
        documents=(base, hero), generation_id="g1", raw_engine_identity="5.8",
        source_identity="project-source", relationship_contract_id=RelationshipContract.baseline().contract_id,
    )
    edge = edges[0]
    assert edge.target_source_digest == base.source_digest
    assert edge.target_snapshot_proof_sha256 == base.snapshot_proof_sha256
    assert edge.target_asset_export_contract_id == base.asset_export_contract_id
    assert edge.target_capability_id == base.capability_id

    store = AssetRelationshipStore()
    forged_target = document("Base", semantic_sections={"summary": {"name": "Base", "forged": True}})
    with pytest.raises(ValueError, match="authority|digest"):
        store.replace_complete(edges, documents=(forged_target, hero), snapshot_proof_sha256=P)
    assert store.edges() == ()

    forged_locator = replace(
        edge.target_endpoint,
        canonical_locator={"asset_type": "WRONG", "object_path": "/Game/Evil.Evil", "semantic_section": "asset"},
        semantic_identity=dict(edge.target_endpoint.semantic_identity),
    )
    with pytest.raises(ValueError, match="authority|identity"):
        replace(edge, target_endpoint=forged_locator)
    assert store.edges() == ()
