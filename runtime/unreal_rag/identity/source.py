from __future__ import annotations

import hashlib
from dataclasses import dataclass

from unreal_rag.contracts.canonical import canonical_json_bytes, sha256_hex

_SOURCE_KINDS = frozenset({"engine", "project"})


def _nonempty(value: object, label: str) -> str:
    if not isinstance(value, str) or not value:
        raise ValueError(f"{label} must be a non-empty string")
    return value


def _canonical_relative_path(value: object, label: str) -> str:
    path = _nonempty(value, label)
    parts = path.split("/")
    if (
        path.startswith("/")
        or "\\" in path
        or (len(path) >= 2 and path[1] == ":")
        or any(part in {"", ".", ".."} for part in parts)
    ):
        raise ValueError(f"{label} must be a canonical POSIX relative path")
    return path


@dataclass(frozen=True, slots=True)
class ProjectIdentity:
    """Stable Windows project identity; never stores a physical absolute path."""

    volume_serial: str
    root_file_id: str
    uproject_relative_path: str

    def __post_init__(self) -> None:
        _nonempty(self.volume_serial, "volume_serial")
        _nonempty(self.root_file_id, "root_file_id")
        _canonical_relative_path(self.uproject_relative_path, "uproject_relative_path")
        if not self.uproject_relative_path.lower().endswith(".uproject"):
            raise ValueError("uproject_relative_path must name a .uproject file")

    def to_mapping(self) -> dict[str, str]:
        return {
            "volume_serial": self.volume_serial,
            "root_file_id": self.root_file_id,
            "uproject_relative_path": self.uproject_relative_path,
        }


@dataclass(frozen=True, slots=True)
class SourceIdentity:
    source_kind: str
    project_identity: ProjectIdentity
    source_identity: str

    def __post_init__(self) -> None:
        if self.source_kind not in _SOURCE_KINDS:
            raise ValueError("source_kind is invalid")
        if not isinstance(self.project_identity, ProjectIdentity):
            raise TypeError("project_identity must be a ProjectIdentity")
        fields = {"source_kind": self.source_kind, "project_identity": self.project_identity.to_mapping()}
        if self.source_identity != sha256_hex(fields):
            raise ValueError("source_identity does not match its project identity preimage")

    @classmethod
    def create(cls, *, source_kind: str, project_identity: ProjectIdentity) -> SourceIdentity:
        if source_kind not in _SOURCE_KINDS:
            raise ValueError("source_kind is invalid")
        fields = {"source_kind": source_kind, "project_identity": project_identity.to_mapping()}
        return cls(source_kind=source_kind, project_identity=project_identity, source_identity=sha256_hex(fields))


def source_storage_key(project_identity: ProjectIdentity, source_kind: str) -> str:
    if source_kind not in _SOURCE_KINDS:
        raise ValueError("source_kind is invalid")
    payload = {"source_kind": source_kind, "project_identity": project_identity.to_mapping()}
    digest = hashlib.sha256(canonical_json_bytes(payload)).digest()
    import base64

    return base64.b32encode(digest).decode("ascii").rstrip("=").lower()
