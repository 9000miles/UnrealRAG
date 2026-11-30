from __future__ import annotations

import pytest
from unreal_rag.assets.document import AssetDocument, normalize_asset_document
from unreal_rag.inventory.assets import AssetInventory, AssetInventoryRecord, CompleteAssetSnapshot

D = "a" * 64
P = "b" * 64


def document(identity: str, *, object_path: str | None = None) -> AssetDocument:
    path = object_path or f"/Game/{identity}.{identity}"
    return normalize_asset_document(
        {
            "asset_identity": identity,
            "asset_type": "blueprint",
            "object_path": path,
            "package_path": path.split(".", 1)[0],
            "class_path": "/Script/Engine.Blueprint",
            "editor_state": "saved",
            "exported_at": "2026-11-30T00:00:00Z",
            "semantic_sections": {"summary": {"name": identity}},
            "dependencies": [],
            "referencers": [],
            "unsupported_fields": [],
            "diagnostics": [],
        },
        asset_export_contract_id=D,
        capability_id="asset.blueprint.v1",
        snapshot_proof_sha256=P,
    )


def test_complete_snapshot_atomically_replaces_inventory_and_deletes_missing() -> None:
    inventory = AssetInventory((AssetInventoryRecord.from_document(document("old"), generation_id="g0", freshness="complete"),))
    snapshot = CompleteAssetSnapshot(
        documents=(document("new"),),
        snapshot_proof_sha256=P,
        generation_id="g1",
        complete=True,
    )
    inventory.replace_complete(snapshot)

    assert [record.asset_identity for record in inventory.records()] == ["new"]
    assert inventory.records()[0].last_generation == "g1"


def test_partial_or_mixed_proof_snapshot_cannot_replace_inventory() -> None:
    inventory = AssetInventory((AssetInventoryRecord.from_document(document("old"), generation_id="g0", freshness="complete"),))
    with pytest.raises(ValueError, match="complete"):
        inventory.replace_complete(CompleteAssetSnapshot(documents=(document("new"),), snapshot_proof_sha256=P, generation_id="g1", complete=False))

    other = document("other")
    object.__setattr__(other, "snapshot_proof_sha256", "c" * 64)
    with pytest.raises(ValueError, match="proof"):
        inventory.replace_complete(CompleteAssetSnapshot(documents=(document("new"), other), snapshot_proof_sha256=P, generation_id="g1", complete=True))

    assert [record.asset_identity for record in inventory.records()] == ["old"]
