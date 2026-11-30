from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path

from unreal_rag.inventory.assets import SQLiteAssetInventory
from unreal_rag.inventory.text import TextInventory

REQUIRED_COMPONENTS = (
    "text.lexical",
    "text.vector",
    "text.relationships",
    "assets.lexical",
    "assets.vector",
    "assets.relationships",
    "text.inventory",
    "assets.inventory",
    "state",
    "epochs",
    "diagnostics",
    "contracts",
)

_COMPONENT_PATHS = {
    "text.lexical": Path("text/lexical"),
    "text.vector": Path("text/vector"),
    "text.relationships": Path("text/relationships"),
    "assets.lexical": Path("assets/lexical"),
    "assets.vector": Path("assets/vector"),
    "assets.relationships": Path("assets/relationships"),
    "text.inventory": Path("inventory.sqlite"),
    "assets.inventory": Path("asset-inventory.sqlite"),
    "state": Path("metadata/state.json"),
    "epochs": Path("metadata/epochs.json"),
    "diagnostics": Path("metadata/diagnostics.json"),
    "contracts": Path("metadata/contracts.json"),
}
_DIRECTORY_COMPONENTS = frozenset({
    "text.lexical", "text.vector", "text.relationships",
    "assets.lexical", "assets.vector", "assets.relationships",
})
_FILE_COMPONENTS = frozenset(set(REQUIRED_COMPONENTS) - set(_DIRECTORY_COMPONENTS))


def _canonical_root(path: Path) -> Path:
    if path.is_symlink():
        raise ValueError("generation root must not be a symbolic link")
    return path.resolve(strict=True)


@dataclass(frozen=True, slots=True)
class GenerationLayout:
    root: Path
    generation_id: str

    @classmethod
    def create(cls, root: Path, *, generation_id: str) -> GenerationLayout:
        if not generation_id:
            raise ValueError("generation_id must be non-empty")
        if root.exists() and any(root.iterdir()):
            raise FileExistsError("candidate generation directory must be empty")
        root.mkdir(parents=True, exist_ok=True)
        for name, relative in _COMPONENT_PATHS.items():
            target = root / relative
            if name == "text.inventory":
                with TextInventory.create(target, generation_id=generation_id):
                    pass
            elif name == "assets.inventory":
                with SQLiteAssetInventory.create(target, generation_id=generation_id):
                    pass
            elif name in {"state", "epochs", "diagnostics", "contracts"}:
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text("{}\n", encoding="utf-8")
            else:
                target.mkdir(parents=True, exist_ok=True)
        (root / "generation.json").write_text(
            json.dumps({"schema_version": 1, "generation_id": generation_id}, separators=(",", ":"), sort_keys=True) + "\n",
            encoding="utf-8",
        )
        layout = cls(root=root.resolve(strict=True), generation_id=generation_id)
        layout.validate_self_contained()
        return layout

    @classmethod
    def open(cls, root: Path, *, expected_generation_id: str) -> GenerationLayout:
        canonical = _canonical_root(root)
        raw = json.loads((canonical / "generation.json").read_text(encoding="utf-8"))
        if raw != {"schema_version": 1, "generation_id": expected_generation_id}:
            raise ValueError("generation identity mismatch")
        layout = cls(root=canonical, generation_id=expected_generation_id)
        layout.validate_self_contained()
        return layout

    def component_paths(self) -> dict[str, Path]:
        return {name: self.root / relative for name, relative in _COMPONENT_PATHS.items()}

    def validate_self_contained(self) -> None:
        root = _canonical_root(self.root)
        expected = self.component_paths()
        for name, path in expected.items():
            if not path.exists():
                raise ValueError(f"missing generation component: {name}")
            if name in _DIRECTORY_COMPONENTS and not path.is_dir():
                raise ValueError(f"generation component type mismatch: {name} must be a directory")
            if name in _FILE_COMPONENTS and not path.is_file():
                raise ValueError(f"generation component type mismatch: {name} must be a file")
        seen_casefolded: dict[str, str] = {}
        for path in root.rglob("*"):
            relative = path.relative_to(root).as_posix()
            casefolded = relative.casefold()
            previous = seen_casefolded.get(casefolded)
            if previous is not None and previous != relative:
                raise ValueError(f"case-colliding generation paths are forbidden: {previous}, {relative}")
            seen_casefolded[casefolded] = relative
            if path.is_symlink():
                raise ValueError(f"symbolic link is forbidden in generation: {path.relative_to(root)}")
            resolved = path.resolve(strict=True)
            if not resolved.is_relative_to(root):
                raise ValueError("generation component escapes candidate root")
            if path.name.endswith(("-wal", "-shm", "-journal")):
                raise ValueError(f"SQLite sidecar is forbidden in sealed generation: {relative}")
            if path.is_file() and os.stat(path, follow_symlinks=False).st_nlink != 1:
                raise ValueError(f"undeclared hard link is forbidden in generation: {path.relative_to(root)}")
        with TextInventory.open(expected["text.inventory"], expected_generation_id=self.generation_id) as inventory:
            if any(record.last_generation != self.generation_id for record in inventory.records()):
                raise ValueError("text inventory record generation mismatch")
        with SQLiteAssetInventory.open(expected["assets.inventory"], expected_generation_id=self.generation_id):
            pass
