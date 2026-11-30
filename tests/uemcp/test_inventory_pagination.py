from __future__ import annotations

from dataclasses import replace

import pytest
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.uemcp.digests import dependency_digest, inventory_digest
from unreal_rag.uemcp.snapshot import (
    ASSET_EXPORT_PARTIAL,
    AssetSnapshotBuilder,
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


def item(identity: str) -> dict[str, str]:
    return {
        "asset_identity": identity,
        "asset_type": "blueprint",
        "class_path": "/Script/Engine.Blueprint",
        "object_path": f"/Game/{identity}.{identity}",
        "package_path": f"/Game/{identity}",
    }


def page(*, cursor: str | None, next_cursor: str | None, items: list[dict[str, str]], digest: str, total: int = 2, token: str = "secret-token", current: SnapshotAuthority | None = None) -> dict[str, object]:
    current = current or authority()
    return {
        "request_cursor": cursor,
        "next_cursor": next_cursor,
        "snapshot_token": token,
        "editor_session_id": current.editor_session_id,
        "project_identity": current.project_identity.to_mapping(),
        "total_count": total,
        "inventory_digest": digest,
        "items": items,
        "capability_digest": current.capability_digest,
        "dirty_set_digest": current.dirty_set_digest,
    }


def test_inventory_pages_produce_complete_proof_without_storing_token() -> None:
    items = [item("A"), item("B")]
    digest = inventory_digest(items)
    builder = AssetSnapshotBuilder(authority())
    assert builder.add_inventory_page(page(cursor=None, next_cursor="c1", items=items[:1], digest=digest)) is None
    assert builder.add_inventory_page(page(cursor="c1", next_cursor=None, items=items[1:], digest=digest)) is None
    for identity in ("A", "B"):
        dependency: dict[str, object] = {"asset_identity": identity, "dependencies": [], "referencers": []}
        builder.add_dependency_page({
            "asset_identity": identity,
            "snapshot_token": "secret-token",
            "dependency_count": 0,
            "referencer_count": 0,
            "dependency_digest": dependency_digest(dependency),
            "dependencies": [],
            "referencers": [],
        })
    proof = builder.finalize(authority())
    assert proof.total_count == 2
    assert proof.page_count == 2
    assert proof.first_asset_identity == "A"
    assert proof.last_asset_identity == "B"
    assert proof.snapshot_token_sha256 != "secret-token"
    assert "secret-token" not in repr(proof)


@pytest.mark.parametrize(
    "pages",
    [
        [(None, "c1", ["A"]), ("c1", "c1", ["B"])],
        [(None, "c1", ["A"]), ("wrong", None, ["B"])],
        [(None, "c1", ["B"]), ("c1", None, ["A"])],
        [(None, "c1", ["A"]), ("c1", None, ["A"])],
    ],
)
def test_cursor_and_identity_invariants_fail_closed(pages: list[tuple[str | None, str | None, list[str]]]) -> None:
    all_items = [item("A"), item("B")]
    builder = AssetSnapshotBuilder(authority())
    with pytest.raises(SnapshotPartialError) as error:
        for cursor, next_cursor, identities in pages:
            builder.add_inventory_page(
                page(
                    cursor=cursor,
                    next_cursor=next_cursor,
                    items=[item(identity) for identity in identities],
                    digest=inventory_digest(all_items),
                )
            )
    assert error.value.error_code == ASSET_EXPORT_PARTIAL
    assert builder.partial
    assert not builder.can_activate


def test_terminal_count_digest_and_authority_changes_fail_closed() -> None:
    items = [item("A"), item("B")]
    digest = inventory_digest(items)
    cases = [
        page(cursor=None, next_cursor=None, items=items, digest=digest, total=3),
        page(cursor=None, next_cursor=None, items=items, digest="0" * 64),
        page(cursor=None, next_cursor=None, items=items, digest=digest, current=replace(authority(), editor_session_id="changed")),
        page(cursor=None, next_cursor=None, items=items, digest=digest, current=replace(authority(), capability_digest="d" * 64)),
        page(cursor=None, next_cursor=None, items=items, digest=digest, current=replace(authority(), dirty_set_digest="e" * 64)),
    ]
    for candidate in cases:
        builder = AssetSnapshotBuilder(authority())
        with pytest.raises(SnapshotPartialError):
            builder.add_inventory_page(candidate)
        assert builder.partial
        assert builder.staging_only
