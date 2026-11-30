from __future__ import annotations

import ctypes
import json
import msvcrt
import os
import uuid
from ctypes import wintypes
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
_FILE_SHARE_READ = 0x00000001
_FILE_SHARE_WRITE = 0x00000002
_OPEN_EXISTING = 3
_OPEN_ALWAYS = 4
_FILE_ATTRIBUTE_NORMAL = 0x00000080
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_WRITE_THROUGH = 0x80000000
_LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
_LOCKFILE_FAIL_IMMEDIATELY = 0x00000001
_INVALID_HANDLE_VALUE = -1
_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)


class _BY_HANDLE_FILE_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("dwFileAttributes", wintypes.DWORD),
        ("ftCreationTime", wintypes.FILETIME),
        ("ftLastAccessTime", wintypes.FILETIME),
        ("ftLastWriteTime", wintypes.FILETIME),
        ("dwVolumeSerialNumber", wintypes.DWORD),
        ("nFileSizeHigh", wintypes.DWORD),
        ("nFileSizeLow", wintypes.DWORD),
        ("nNumberOfLinks", wintypes.DWORD),
        ("nFileIndexHigh", wintypes.DWORD),
        ("nFileIndexLow", wintypes.DWORD),
    ]


class _OVERLAPPED(ctypes.Structure):
    _fields_ = [
        ("Internal", ctypes.c_size_t),
        ("InternalHigh", ctypes.c_size_t),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_KERNEL32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_KERNEL32.CreateFileW.restype = wintypes.HANDLE
_KERNEL32.LockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_OVERLAPPED)]
_KERNEL32.LockFileEx.restype = wintypes.BOOL
_KERNEL32.UnlockFileEx.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.POINTER(_OVERLAPPED)]
_KERNEL32.UnlockFileEx.restype = wintypes.BOOL
_KERNEL32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
_KERNEL32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
_KERNEL32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)]
_KERNEL32.GetFileInformationByHandle.restype = wintypes.BOOL
_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
_KERNEL32.CloseHandle.restype = wintypes.BOOL


_ACTIVE_OWNER_LOCKS: set[WindowsOwnerLock] = set()


class WindowsOwnerLock:
    def __init__(self, path: Path) -> None:
        self.path = path
        self._stream: BinaryIO | None = None
        self._handle: int | None = None
        self._root_handle: int | None = None
        self._overlapped: _OVERLAPPED | None = None
        self._owner_instance_id: str | None = None
        self._acquired_at: str | None = None
        self._diagnostics_written = False

    def acquire(self, *, project_root: Path | None = None) -> None:
        if self._handle is not None:
            raise ValueError("PROJECT_OWNER_BUSY")
        self.path.parent.mkdir(parents=True, exist_ok=True)
        root = (project_root or self.path.parent).resolve(strict=True)
        root_handle = _open_handle(root, _GENERIC_READ, _FILE_SHARE_READ | _FILE_SHARE_WRITE, _OPEN_EXISTING, _FILE_FLAG_BACKUP_SEMANTICS)
        try:
            handle = _open_handle(self.path, _GENERIC_READ | _GENERIC_WRITE, 0, _OPEN_ALWAYS, _FILE_ATTRIBUTE_NORMAL | _FILE_FLAG_WRITE_THROUGH)
        except Exception:
            _KERNEL32.CloseHandle(wintypes.HANDLE(root_handle))
            raise
        overlapped = _OVERLAPPED()
        locked = False
        stream: BinaryIO | None = None
        try:
            locked = bool(_KERNEL32.LockFileEx(wintypes.HANDLE(handle), _LOCKFILE_EXCLUSIVE_LOCK | _LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, ctypes.byref(overlapped)))
            if not locked:
                raise ValueError("PROJECT_OWNER_BUSY")
            self._validate_open_handles(root_handle, handle, root)
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
            stream = os.fdopen(descriptor, "r+b", buffering=0)
            self._stream = stream
            self._handle = handle
            self._root_handle = root_handle
            self._overlapped = overlapped
            self._owner_instance_id = uuid.uuid4().hex
            self._acquired_at = datetime.now(UTC).isoformat()
            _ACTIVE_OWNER_LOCKS.add(self)
        except Exception:
            if locked:
                _KERNEL32.UnlockFileEx(wintypes.HANDLE(handle), 0, 1, 0, ctypes.byref(overlapped))
            if stream is not None:
                stream.close()
            else:
                _KERNEL32.CloseHandle(wintypes.HANDLE(handle))
            _KERNEL32.CloseHandle(wintypes.HANDLE(root_handle))
            self._clear()
            raise

    def _validate_open_handles(self, root_handle: int, lock_handle: int, root: Path) -> None:
        root_final = Path(_final_path(root_handle)).resolve(strict=False)
        lock_final = Path(_final_path(lock_handle)).resolve(strict=False)
        expected = self.path.resolve(strict=False)
        if root_final != root or lock_final != expected or not lock_final.is_relative_to(root_final):
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
        if _file_information(root_handle).dwVolumeSerialNumber != _file_information(lock_handle).dwVolumeSerialNumber:
            raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")

    @property
    def is_held(self) -> bool:
        return self._handle is not None and self._stream is not None and self._overlapped is not None

    def assert_held(self) -> None:
        if not self.is_held:
            raise ValueError("PROJECT_OWNER_BUSY")

    def write_diagnostics(self, *, owner_epoch: int) -> None:
        if self._stream is None or self._owner_instance_id is None or self._acquired_at is None:
            raise ValueError("PROJECT_OWNER_NOT_HELD")
        diagnostics = {"schema_version": 1, "owner_instance_id": self._owner_instance_id, "pid": os.getpid(), "process_creation_time": None, "boot_session_id": None, "acquired_at": self._acquired_at, "owner_epoch": owner_epoch}
        self._stream.seek(0)
        self._stream.truncate()
        self._stream.write(json.dumps(diagnostics, sort_keys=True).encode("utf-8"))
        self._stream.flush()
        os.fsync(self._stream.fileno())
        self._diagnostics_written = True

    def read_diagnostics(self) -> dict[str, object]:
        if self._stream is None or not self._diagnostics_written:
            raise ValueError("PROJECT_OWNER_NOT_HELD")
        self._stream.seek(0)
        value = json.loads(self._stream.read().decode("utf-8"))
        if not isinstance(value, dict):
            raise TypeError("PROJECT_OWNER_RECOVERY_REQUIRED")
        return value

    def release(self) -> None:
        if self._stream is None or self._handle is None or self._overlapped is None:
            return
        _ACTIVE_OWNER_LOCKS.discard(self)
        unlocked = _KERNEL32.UnlockFileEx(wintypes.HANDLE(self._handle), 0, 1, 0, ctypes.byref(self._overlapped))
        self._stream.close()
        if self._root_handle is not None:
            _KERNEL32.CloseHandle(wintypes.HANDLE(self._root_handle))
        self._clear()
        if not unlocked:
            raise OSError(ctypes.get_last_error(), "UnlockFileEx failed")

    def _clear(self) -> None:
        self._stream = None
        self._handle = None
        self._root_handle = None
        self._overlapped = None
        self._owner_instance_id = None
        self._acquired_at = None
        self._diagnostics_written = False


def validate_active_owner_lock(lock: object) -> None:
    if type(lock) is not WindowsOwnerLock or lock not in _ACTIVE_OWNER_LOCKS:
        raise ValueError("PROJECT_OWNER_BUSY")
    if lock._handle is None or lock._stream is None or lock._overlapped is None:
        raise ValueError("PROJECT_OWNER_BUSY")


def _open_handle(path: Path, access: int, share: int, creation: int, flags: int) -> int:
    raw = _KERNEL32.CreateFileW(str(path), access, share, None, creation, flags, None)
    if raw is None or int(raw) == _INVALID_HANDLE_VALUE:
        raise ValueError("PROJECT_OWNER_BUSY")
    return int(raw)


def _final_path(handle: int) -> str:
    buffer = ctypes.create_unicode_buffer(32768)
    length = _KERNEL32.GetFinalPathNameByHandleW(wintypes.HANDLE(handle), buffer, len(buffer), 0)
    if length == 0 or length >= len(buffer):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    value = buffer.value
    return value[4:] if value.startswith("\\\\?\\") else value


def _file_information(handle: int) -> _BY_HANDLE_FILE_INFORMATION:
    info = _BY_HANDLE_FILE_INFORMATION()
    if not _KERNEL32.GetFileInformationByHandle(wintypes.HANDLE(handle), ctypes.byref(info)):
        raise ValueError("PROJECT_OWNER_RECOVERY_REQUIRED")
    return info
