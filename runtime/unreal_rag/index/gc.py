from __future__ import annotations

import shutil
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from unreal_rag.index.activation import CurrentPointerStore
from unreal_rag.index.leases import ReaderLeaseRegistry

if TYPE_CHECKING:
    from unreal_rag.owner.service import OwnerLease
    from unreal_rag.tasks.service import OwnerDecisionLock


@dataclass(frozen=True, slots=True)
class GenerationReferences:
    receipts: frozenset[str] = frozenset()
    journals: frozenset[str] = frozenset()
    tasks: frozenset[str] = frozenset()
    backups: frozenset[str] = frozenset()
    carry_sources: frozenset[str] = frozenset()

    @property
    def all(self) -> frozenset[str]:
        return frozenset().union(
            self.receipts,
            self.journals,
            self.tasks,
            self.backups,
            self.carry_sources,
        )


@dataclass(frozen=True, slots=True)
class GarbageCollectionResult:
    deleted: tuple[str, ...]
    protected: tuple[str, ...]


class GenerationGarbageCollector:
    """Deletes only unreferenced non-current generations under the Owner lock."""

    def __init__(
        self,
        *,
        generations_root: Path,
        pointers: CurrentPointerStore,
        readers: ReaderLeaseRegistry,
        owner_lease: OwnerLease,
        decision_lock: OwnerDecisionLock,
    ) -> None:
        self._generations_root = generations_root
        self._pointers = pointers
        self._readers = readers
        self._owner_lease = owner_lease
        self._decisions = decision_lock

    def collect(
        self,
        *,
        references: GenerationReferences,
        eligible: Iterable[str],
        before_delete: Callable[[str], None] | None = None,
    ) -> GarbageCollectionResult:
        deleted: list[str] = []
        protected: list[str] = []
        with self._decisions:
            self._owner_lease.validate_active()
            current = self._pointers.read()
            current_id = None if current is None else current.generation_id
            persistent = references.all
            for generation_id in sorted(set(eligible), key=str.encode):
                path = self._controlled_path(generation_id)
                if (
                    generation_id == current_id
                    or generation_id in persistent
                    or self._readers.count(generation_id) != 0
                ):
                    protected.append(generation_id)
                    continue
                if not path.exists():
                    continue
                if before_delete is not None:
                    before_delete(generation_id)
                if self._readers.count(generation_id) != 0:
                    protected.append(generation_id)
                    continue
                shutil.rmtree(path)
                deleted.append(generation_id)
        return GarbageCollectionResult(tuple(deleted), tuple(protected))

    def _controlled_path(self, generation_id: str) -> Path:
        if (
            not generation_id
            or generation_id in {".", ".."}
            or Path(generation_id).is_absolute()
            or len(Path(generation_id).parts) != 1
        ):
            raise ValueError("GC generation identity is invalid")
        root = self._generations_root.resolve(strict=False)
        path = self._generations_root / generation_id
        if path.is_symlink() or path.is_junction():
            raise ValueError("GC generation path is not controlled")
        try:
            if path.resolve(strict=False).parent != root:
                raise ValueError("GC generation path escapes generations root")
        except OSError as exc:
            raise ValueError("GC generation path is not controlled") from exc
        return path
