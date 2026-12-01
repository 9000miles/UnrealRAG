"""引擎身份、项目身份与项目发现（02 §1 ~ §2）。"""

from __future__ import annotations

from unreal_rag.identity.discovery import Project, discover_project
from unreal_rag.identity.engine import read_engine_identity, storage_key
from unreal_rag.identity.project import (
    IDENTITY_SCHEMA,
    IdentityRecord,
    IdentityState,
    detect_identity_state,
    identity_path,
    read_identity,
    store_dir,
    write_identity,
)

__all__ = [
    "Project",
    "discover_project",
    "read_engine_identity",
    "storage_key",
    "IDENTITY_SCHEMA",
    "IdentityRecord",
    "IdentityState",
    "detect_identity_state",
    "identity_path",
    "read_identity",
    "store_dir",
    "write_identity",
]
