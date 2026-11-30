from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import replace

import pytest

from unreal_rag.identity.source import ProjectIdentity, SourceIdentity, source_storage_key


def _project(uproject: str = "Game.uproject") -> ProjectIdentity:
    return ProjectIdentity(
        volume_serial="A1B2-C3D4",
        root_file_id="0000000000000042",
        uproject_relative_path=uproject,
    )


def test_source_storage_key_uses_full_sha256_base32_project_identity() -> None:
    first = source_storage_key(_project(), "project")
    case_variant = source_storage_key(
        ProjectIdentity("A1B2-C3D4", "0000000000000042", "game.uproject"), "project"
    )
    assert len(first) == 52
    expected_preimage = {
        "project_identity": {
            "root_file_id": "0000000000000042",
            "uproject_relative_path": "Game.uproject",
            "volume_serial": "A1B2-C3D4",
        },
        "source_kind": "project",
    }
    canonical = json.dumps(expected_preimage, ensure_ascii=False, separators=(",", ":"), sort_keys=True).encode("utf-8")
    expected = base64.b32encode(hashlib.sha256(canonical).digest()).decode("ascii").rstrip("=").lower()
    assert first == expected
    assert set(first) <= set("abcdefghijklmnopqrstuvwxyz234567")
    assert first != case_variant


def test_source_identity_is_project_and_source_kind_scoped() -> None:
    project = _project()
    identity = SourceIdentity.create(source_kind="project", project_identity=project)
    expected = hashlib.sha256(
        b'{"project_identity":{"root_file_id":"0000000000000042","uproject_relative_path":"Game.uproject","volume_serial":"A1B2-C3D4"},"source_kind":"project"}'
    ).hexdigest()
    assert identity.source_identity == expected
    assert identity.source_identity == SourceIdentity.create(
        source_kind="project", project_identity=project
    ).source_identity
    assert identity.source_identity != SourceIdentity.create(
        source_kind="engine", project_identity=project
    ).source_identity


def test_two_files_in_same_project_share_source_identity() -> None:
    project = _project("Projects/Game.uproject")
    first = SourceIdentity.create(source_kind="project", project_identity=project)
    second = SourceIdentity.create(source_kind="project", project_identity=project)
    assert first.source_identity == second.source_identity


def test_project_identity_rejects_physical_or_noncanonical_paths() -> None:
    for invalid in (
        "D:/Projects/Game.uproject",
        "/Projects/Game.uproject",
        "Projects\\Game.uproject",
        "Projects/../Game.uproject",
        "Projects//Game.uproject",
        "Projects/Game.txt",
    ):
        with pytest.raises(ValueError):
            _project(invalid)


def test_derived_source_and_project_identities_cannot_be_forged() -> None:
    project = _project()
    source = SourceIdentity.create(source_kind="project", project_identity=project)
    with pytest.raises(ValueError, match="source_identity|identity"):
        replace(source, source_identity="forged")
    with pytest.raises(ValueError, match="source_identity|identity"):
        replace(source, source_kind="engine")
    with pytest.raises(ValueError, match="project_identity|identity"):
        replace(source, project_identity=_project("Other.uproject"))
    with pytest.raises(ValueError):
        replace(project, uproject_relative_path="../Game.uproject")


def test_source_identity_rejects_unknown_or_empty_fields() -> None:
    with pytest.raises(ValueError):
        SourceIdentity.create(source_kind="unknown", project_identity=_project())
    with pytest.raises(ValueError):
        ProjectIdentity("", "0000000000000042", "Game.uproject")
