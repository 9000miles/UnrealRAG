from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Self

from unreal_rag.index.activation import CurrentPointer, CurrentPointerStore

if TYPE_CHECKING:
    from unreal_rag.owner.service import OwnerLease
    from unreal_rag.tasks.service import OwnerDecisionLock


@dataclass(slots=True)
class ReaderLease:
    """An in-process query pin binding one query to one immutable generation."""

    pointer: CurrentPointer
    _registry: ReaderLeaseRegistry
    _released: bool = False

    @property
    def generation_id(self) -> str:
        return self.pointer.generation_id

    def release(self) -> None:
        if not self._released:
            self._registry._release(self.generation_id)
            self._released = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()


class ReaderLeaseRegistry:
    """Owner-local reference counts serialized with activation and GC decisions."""

    def __init__(
        self,
        pointers: CurrentPointerStore,
        *,
        owner_lease: OwnerLease,
        decision_lock: OwnerDecisionLock,
    ) -> None:
        self._pointers = pointers
        self._owner_lease = owner_lease
        self._decisions = decision_lock
        self._counts: dict[str, int] = {}
        self._counts_lock = threading.RLock()

    def acquire(self) -> ReaderLease:
        with self._decisions:
            pointer = self._pointers.read()
            if pointer is None:
                raise ValueError("CURRENT_GENERATION_NOT_FOUND")
            return self._acquire_locked(pointer)

    def acquire_generation(self, *, current: CurrentPointer) -> ReaderLease:
        """Pin an already-authorized pointer while sharing the Owner decision lock."""
        with self._decisions:
            return self._acquire_locked(current)

    def _acquire_locked(self, pointer: CurrentPointer) -> ReaderLease:
        self._owner_lease.validate_active()
        if pointer.owner_epoch > self._owner_lease.owner_epoch:
            raise ValueError("reader generation owner epoch is from the future")
        with self._counts_lock:
            self._counts[pointer.generation_id] = self._counts.get(pointer.generation_id, 0) + 1
        return ReaderLease(pointer, self)

    def _release(self, generation_id: str) -> None:
        with self._counts_lock:
            count = self._counts.get(generation_id, 0)
            if count <= 0:
                raise ValueError("reader lease reference count underflow")
            if count == 1:
                del self._counts[generation_id]
            else:
                self._counts[generation_id] = count - 1

    def count(self, generation_id: str) -> int:
        with self._counts_lock:
            return self._counts.get(generation_id, 0)
