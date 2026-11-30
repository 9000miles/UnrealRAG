from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from unreal_rag.identity.source import ProjectIdentity


class IdentityDecision(StrEnum):
    SAME_PROJECT = "same_project"
    ADOPT_REQUIRED = "adopt_required"


@dataclass(frozen=True, slots=True)
class OpenedRootIdentity:
    volume_serial: str
    root_file_id: str

    def __post_init__(self) -> None:
        if not self.volume_serial or not self.root_file_id:
            raise ValueError("opened root identity fields must be non-empty")


def observe_opened_root(root: Path) -> OpenedRootIdentity:
    """Observe stable identifiers without following a reparse point."""
    if root.is_symlink():
        raise ValueError("project root cannot be a reparse point")
    stat_result = root.stat(follow_symlinks=False)
    return OpenedRootIdentity(
        volume_serial=f"{stat_result.st_dev:x}",
        root_file_id=f"{stat_result.st_ino:x}",
    )


def build_project_identity(
    root: Path, uproject: Path, *, opened_root: OpenedRootIdentity | None = None
) -> ProjectIdentity:
    if root.is_symlink() or uproject.is_symlink():
        raise ValueError("project root or .uproject cannot be a reparse point")
    root_resolved = root.resolve(strict=True)
    project_resolved = uproject.resolve(strict=True)
    try:
        relative = project_resolved.relative_to(root_resolved).as_posix()
    except ValueError as error:
        raise ValueError("uproject escapes project root") from error
    observed = opened_root or observe_opened_root(root_resolved)
    return ProjectIdentity(observed.volume_serial, observed.root_file_id, relative)


def compare_project_identity(existing: ProjectIdentity, observed: ProjectIdentity) -> IdentityDecision:
    if existing == observed:
        return IdentityDecision.SAME_PROJECT
    return IdentityDecision.ADOPT_REQUIRED
