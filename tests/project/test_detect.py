from __future__ import annotations

import json
from pathlib import Path

import pytest
from unreal_rag.project.detect import ProjectDetectionState, ProjectError, detect_project


def _uproject(path: Path, engine: str = "5.8") -> None:
    path.write_text(json.dumps({"EngineAssociation": engine}), encoding="utf-8")


def test_explicit_root_has_priority_and_parses_raw_engine(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    root.mkdir()
    _uproject(root / "Game.uproject", "{Custom-Fork}")
    (tmp_path / "Other.uproject").write_text("{}", encoding="utf-8")
    result = detect_project(project_root=root, cwd=tmp_path)
    assert result.state is ProjectDetectionState.FOUND
    assert result.project_root == root.resolve()
    assert result.uproject_path == (root / "Game.uproject").resolve()
    assert result.raw_engine_identity == "{Custom-Fork}"
    assert result.engine_identity_state == "present"


def test_cwd_and_ancestor_discovery(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    nested = root / "Source" / "Private"
    nested.mkdir(parents=True)
    _uproject(root / "Game.uproject")
    result = detect_project(cwd=nested)
    assert result.state is ProjectDetectionState.FOUND
    assert result.project_root == root.resolve()


def test_missing_and_ambiguous_projects_are_stable_errors(tmp_path: Path) -> None:
    with pytest.raises(ProjectError, match="PROJECT_NOT_FOUND"):
        detect_project(cwd=tmp_path)
    root = tmp_path / "Ambiguous"
    root.mkdir()
    _uproject(root / "A.uproject")
    _uproject(root / "B.uproject")
    with pytest.raises(ProjectError, match="PROJECT_AMBIGUOUS"):
        detect_project(project_root=root)


def test_invalid_uproject_engine_state_is_closed(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    root.mkdir()
    (root / "Game.uproject").write_text("{not json", encoding="utf-8")
    result = detect_project(project_root=root)
    assert result.state is ProjectDetectionState.FOUND
    assert result.engine_identity_state == "invalid"
    assert result.raw_engine_identity is None


def test_reparse_point_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "Game"
    root.mkdir()
    _uproject(root / "Game.uproject")
    link = root / "Link"
    try:
        link.symlink_to(tmp_path, target_is_directory=True)
    except (OSError, NotImplementedError):
        pytest.skip("symlink creation unavailable")
    with pytest.raises(ProjectError, match="REPARSE_POINT"):
        detect_project(project_root=link)
