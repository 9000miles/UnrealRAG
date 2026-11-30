from __future__ import annotations

import json
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Final

from unreal_rag.identity.engine import parse_engine_association
from unreal_rag.identity.source import ProjectIdentity
from unreal_rag.project.identity import build_project_identity


class ProjectDetectionState(StrEnum):
    FOUND = "found"


class ProjectError(RuntimeError):
    pass


@dataclass(frozen=True, slots=True)
class ProjectDetection:
    state: ProjectDetectionState
    project_root: Path
    uproject_path: Path
    project_identity: ProjectIdentity
    raw_engine_identity: str | None
    engine_identity_state: str


_UPROJECT_SUFFIX: Final[str] = ".uproject"


def _reject_reparse(path: Path) -> None:
    if path.is_symlink():
        raise ProjectError("REPARSE_POINT: symbolic links are not project roots")


def _candidates(root: Path) -> list[Path]:
    _reject_reparse(root)
    return sorted(
        path for path in root.iterdir() if path.is_file() and path.suffix.lower() == _UPROJECT_SUFFIX
    )


def _select_root(project_root: Path | None, cwd: Path | None) -> tuple[Path, Path]:
    if project_root is not None:
        root = project_root.expanduser()
        _reject_reparse(root)
        root = root.resolve()
        candidates = _candidates(root)
        if not candidates:
            raise ProjectError("PROJECT_NOT_FOUND: no .uproject file")
        if len(candidates) > 1:
            raise ProjectError("PROJECT_AMBIGUOUS: multiple .uproject files")
        return root, candidates[0]
    current = (cwd or Path.cwd()).expanduser()
    _reject_reparse(current)
    current = current.resolve()
    if current.is_file():
        current = current.parent
    for candidate_root in (current, *current.parents):
        candidates = _candidates(candidate_root)
        if len(candidates) == 1:
            return candidate_root, candidates[0]
        if len(candidates) > 1:
            raise ProjectError("PROJECT_AMBIGUOUS: multiple .uproject files")
    raise ProjectError("PROJECT_NOT_FOUND: no ancestor .uproject file")


def detect_project(*, project_root: Path | None = None, cwd: Path | None = None) -> ProjectDetection:
    root, uproject = _select_root(project_root, cwd)
    raw_engine: str | None = None
    engine_state = "missing"
    try:
        payload = json.loads(uproject.read_text(encoding="utf-8"))
        raw = payload.get("EngineAssociation") if isinstance(payload, dict) else None
        if isinstance(raw, str) and raw:
            raw_engine = parse_engine_association(raw)
            engine_state = "present"
        elif raw is not None:
            engine_state = "invalid"
    except (OSError, UnicodeError, json.JSONDecodeError, TypeError, ValueError):
        engine_state = "invalid"
    identity = build_project_identity(root, uproject)
    return ProjectDetection(ProjectDetectionState.FOUND, root, uproject, identity, raw_engine, engine_state)
