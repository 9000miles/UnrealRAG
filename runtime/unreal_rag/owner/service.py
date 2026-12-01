from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Self

if TYPE_CHECKING:
    from unreal_rag.tasks.service import OwnerTaskControl

from unreal_rag.owner.state import OwnerEpochState
from unreal_rag.owner.windows_lock import WindowsOwnerLock, validate_active_owner_lock

_RUNTIME_RELATIVE = Path(".rag/unreal-rag")


def _assert_safe_project_root(project_root: Path) -> None:
    absolute = project_root.absolute()
    cursor = Path(absolute.anchor)
    for part in absolute.parts[1:]:
        cursor = cursor / part
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")


def _assert_safe_runtime_path(project_root: Path, target: Path) -> None:
    try:
        relative = target.relative_to(project_root)
    except ValueError as exc:
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED") from exc
    cursor = project_root
    for part in relative.parts:
        cursor = cursor / part
        if cursor.is_symlink() or cursor.is_junction():
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        if cursor.exists() and not cursor.resolve(strict=False).is_relative_to(project_root):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")


@dataclass(slots=True)
class OwnerLease:
    owner_epoch: int
    _lock: WindowsOwnerLock
    _released: bool = False
    _task_control_claimed: bool = False

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()

    def validate_active(self) -> None:
        if self._released:
            raise ValueError("PROJECT_OWNER_BUSY")
        validate_active_owner_lock(self._lock)

    def release(self) -> None:
        if not self._released:
            self._lock.release()
            self._released = True


class OwnerService:
    def __init__(self, project_root: Path) -> None:
        _assert_safe_project_root(project_root)
        self.project_root = project_root.resolve(strict=False)
        self.runtime_root = self.project_root / _RUNTIME_RELATIVE
        self.state_path = self.runtime_root / "owner-state.sqlite"
        self.lock_path = self.runtime_root / "locks" / "owner.lock"

    def acquire(self) -> OwnerLease:
        _assert_safe_runtime_path(self.project_root, self.runtime_root)
        _assert_safe_runtime_path(self.project_root, self.lock_path)
        _assert_safe_runtime_path(self.project_root, self.state_path)
        lock = WindowsOwnerLock(self.lock_path)
        lock.acquire(project_root=self.project_root)
        try:
            _assert_safe_runtime_path(self.project_root, self.runtime_root)
            _assert_safe_runtime_path(self.project_root, self.lock_path)
            _assert_safe_runtime_path(self.project_root, self.state_path)
            state = OwnerEpochState(self.state_path)
            if not self.state_path.exists():
                if not self._is_fresh_empty_runtime():
                    raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
                state.initialise()
            epoch = state.increment()
            lock.write_diagnostics(owner_epoch=epoch)
            return OwnerLease(epoch, lock)
        except Exception:
            lock.release()
            raise

    def acquire_task_control(self) -> OwnerTaskControl:
        from unreal_rag.tasks.service import OwnerTaskControl

        return OwnerTaskControl._from_owner_lease(self.acquire())

    def _is_fresh_empty_runtime(self) -> bool:
        if not self.runtime_root.exists():
            return True
        ignored = {self.lock_path.resolve(strict=False)}
        for path in self.runtime_root.rglob("*"):
            if path.is_file() and path.resolve(strict=False) not in ignored:
                return False
        return True
