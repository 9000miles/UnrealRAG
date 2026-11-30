from __future__ import annotations

from pathlib import Path

import pytest
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.project.identity import (
    IdentityDecision,
    OpenedRootIdentity,
    build_project_identity,
    compare_project_identity,
)


def test_identity_uses_root_file_id_and_relative_uproject(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    root.mkdir()
    uproject = root / "Config" / "Game.uproject"
    uproject.parent.mkdir()
    uproject.write_text("{}", encoding="utf-8")
    identity = build_project_identity(
        root,
        uproject,
        opened_root=OpenedRootIdentity("volume-a", "root-42"),
    )
    assert identity == ProjectIdentity("volume-a", "root-42", "Config/Game.uproject")


def test_same_root_identity_survives_move_or_directory_rename() -> None:
    old = ProjectIdentity("volume-a", "root-42", "Game.uproject")
    moved = ProjectIdentity("volume-a", "root-42", "Game.uproject")
    assert compare_project_identity(old, moved) is IdentityDecision.SAME_PROJECT


@pytest.mark.parametrize(
    "candidate",
    [
        ProjectIdentity("volume-b", "root-42", "Game.uproject"),
        ProjectIdentity("volume-a", "root-99", "Game.uproject"),
        ProjectIdentity("volume-a", "root-42", "Renamed.uproject"),
    ],
)
def test_cross_volume_file_change_or_uproject_rename_requires_adopt(
    candidate: ProjectIdentity,
) -> None:
    existing = ProjectIdentity("volume-a", "root-42", "Game.uproject")
    assert compare_project_identity(existing, candidate) is IdentityDecision.ADOPT_REQUIRED


def test_identity_rejects_uproject_outside_root(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    root.mkdir()
    outside = tmp_path / "Outside.uproject"
    outside.write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError, match="escapes"):
        build_project_identity(root, outside, opened_root=OpenedRootIdentity("v", "r"))


def test_identity_rejects_reparse_root(tmp_path: Path) -> None:
    target = tmp_path / "Target"
    target.mkdir()
    link = tmp_path / "Link"
    try:
        link.symlink_to(target, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ValueError, match="reparse"):
        build_project_identity(link, link / "Game.uproject")
