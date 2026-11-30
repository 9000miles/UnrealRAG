from __future__ import annotations

import pytest
from unreal_rag.uemcp.digests import dependency_digest
from unreal_rag.uemcp.snapshot import SnapshotPartialError, validate_dependency_page


def test_dependency_projection_sorts_closed_edges_and_checks_proof() -> None:
    response: dict[str, object] = {
        "asset_identity": "A",
        "snapshot_token": "token",
        "dependencies": [
            {"asset_identity": "B", "object_path": "/Game/B.B", "ignored": "must not persist"},
            {"asset_identity": "C", "object_path": "/Game/C.C"},
        ],
        "referencers": [{"asset_identity": "D", "object_path": "/Game/D.D"}],
    }
    projected = {
        "asset_identity": "A",
        "dependencies": [
            {"asset_identity": "B", "object_path": "/Game/B.B"},
            {"asset_identity": "C", "object_path": "/Game/C.C"},
        ],
        "referencers": [{"asset_identity": "D", "object_path": "/Game/D.D"}],
    }
    response.update({
        "dependency_count": 2,
        "referencer_count": 1,
        "dependency_digest": dependency_digest(projected),
    })
    validated = validate_dependency_page(response, expected_asset_identity="A", expected_snapshot_token="token")
    assert validated == projected


@pytest.mark.parametrize(
    "mutation",
    [
        {"dependency_count": 3},
        {"referencer_count": 2},
        {"dependency_digest": "0" * 64},
        {"snapshot_token": "other"},
        {"asset_identity": "other"},
        {"dependency_count": False},
        {"referencer_count": False},
    ],
)
def test_dependency_count_digest_subject_or_snapshot_mismatch_rejects(mutation: dict[str, object]) -> None:
    response: dict[str, object] = {
        "asset_identity": "A",
        "snapshot_token": "token",
        "dependencies": [],
        "referencers": [],
    }
    response.update({
        "dependency_count": 0,
        "referencer_count": 0,
        "dependency_digest": dependency_digest({"asset_identity": "A", "dependencies": [], "referencers": []}),
    })
    response.update(mutation)
    with pytest.raises(SnapshotPartialError):
        validate_dependency_page(response, expected_asset_identity="A", expected_snapshot_token="token")


def test_dependency_order_and_duplicate_pairs_are_not_repaired() -> None:
    response: dict[str, object] = {
        "asset_identity": "A",
        "snapshot_token": "token",
        "dependencies": [
            {"asset_identity": "C", "object_path": "/Game/C.C"},
            {"asset_identity": "B", "object_path": "/Game/B.B"},
        ],
        "referencers": [],
    }
    projected = {
        "asset_identity": "A",
        "dependencies": response["dependencies"],
        "referencers": [],
    }
    response.update({
        "dependency_count": 2,
        "referencer_count": 0,
        "dependency_digest": dependency_digest(projected),
    })
    with pytest.raises(SnapshotPartialError):
        validate_dependency_page(response, expected_asset_identity="A", expected_snapshot_token="token")
