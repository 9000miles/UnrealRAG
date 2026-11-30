from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace

import pytest
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.uemcp.digests import dependency_digest, inventory_digest
from unreal_rag.uemcp.snapshot import (
    AssetSnapshotBuilder,
    InMemoryAtomicAssetInventory,
    SnapshotAuthority,
    SnapshotPartialError,
)


def authority() -> SnapshotAuthority:
    return SnapshotAuthority(
        editor_session_id="editor-1",
        project_identity=ProjectIdentity("vol", "root", "Game.uproject"),
        capability_digest="a" * 64,
        dirty_set_digest="b" * 64,
        asset_export_contract_id="c" * 64,
    )


def inventory_item() -> dict[str, str]:
    return {
        "asset_identity": "A",
        "asset_type": "blueprint",
        "class_path": "/Script/Engine.Blueprint",
        "object_path": "/Game/A.A",
        "package_path": "/Game/A",
    }


def complete_builder() -> AssetSnapshotBuilder:
    current = authority()
    item = inventory_item()
    builder = AssetSnapshotBuilder(current)
    builder.add_inventory_page({
        "request_cursor": None,
        "next_cursor": None,
        "snapshot_token": "secret",
        "editor_session_id": current.editor_session_id,
        "project_identity": current.project_identity.to_mapping(),
        "total_count": 1,
        "inventory_digest": inventory_digest([item]),
        "items": [item],
        "capability_digest": current.capability_digest,
        "dirty_set_digest": current.dirty_set_digest,
    })
    dependency = {"asset_identity": "A", "dependencies": [], "referencers": []}
    builder.add_dependency_page({
        "asset_identity": "A",
        "snapshot_token": "secret",
        "dependency_count": 0,
        "referencer_count": 0,
        "dependency_digest": dependency_digest(dependency),
        "dependencies": [],
        "referencers": [],
    })
    return builder


def test_build_and_activation_boundaries_revalidate_authority() -> None:
    builder = complete_builder()
    proof = builder.finalize(authority())
    assert builder.can_activate
    builder.validate_before_activation(authority(), proof)
    changed = replace(authority(), project_identity=ProjectIdentity("vol", "other", "Game.uproject"))
    with pytest.raises(SnapshotPartialError):
        builder.activate(InMemoryAtomicAssetInventory(), changed, proof)
    assert builder.partial
    assert not builder.can_activate


def test_partial_snapshot_never_mutates_active_inventory() -> None:
    active = InMemoryAtomicAssetInventory({"A": {"version": "old"}})
    builder = complete_builder()
    proof = builder.finalize(authority())
    builder.mark_partial("EXPORT_TIMEOUT", asset_types=("blueprint",))
    with pytest.raises(SnapshotPartialError) as error:
        builder.activate(active, authority(), proof)
    assert error.value.details == {
        "asset_types": ["blueprint"],
        "reason_codes": ["EXPORT_TIMEOUT", "SNAPSHOT_PARTIAL"],
    }
    assert active.snapshot() == {"A": {"version": "old"}}
    assert builder.staging_only


def test_activation_uses_atomic_replace_without_exposing_failed_current() -> None:
    class FailingInventory(InMemoryAtomicAssetInventory):
        def replace_all(self, replacement: Mapping[str, Mapping[str, str]]) -> None:
            raise RuntimeError("injected commit failure")

    active = FailingInventory({"old": {"version": "kept"}})
    builder = complete_builder()
    proof = builder.finalize(authority())
    with pytest.raises(RuntimeError, match="injected"):
        builder.activate(active, authority(), proof)
    assert active.snapshot() == {"old": {"version": "kept"}}


def test_snapshot_proof_is_closed_against_dataclass_replace() -> None:
    builder = complete_builder()
    proof = builder.finalize(authority())
    with pytest.raises(ValueError, match="proof"):
        replace(proof, inventory_digest="0" * 64)
