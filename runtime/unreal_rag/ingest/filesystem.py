from __future__ import annotations

import ctypes
import msvcrt
import os
from collections.abc import Callable
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from unreal_rag.config.glob import PathPolicy
from unreal_rag.ingest.encoding import decode_text

_GENERIC_READ = 0x80000000
_FILE_SHARE_READ = 0x1
_FILE_SHARE_WRITE = 0x2
_FILE_SHARE_DELETE = 0x4
_OPEN_EXISTING = 3
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_FILE_FLAG_BACKUP_SEMANTICS = 0x02000000
_FILE_FLAG_OPEN_REPARSE_POINT = 0x00200000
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


_KERNEL32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_KERNEL32.CreateFileW.restype = wintypes.HANDLE
_KERNEL32.GetFinalPathNameByHandleW.argtypes = [wintypes.HANDLE, wintypes.LPWSTR, wintypes.DWORD, wintypes.DWORD]
_KERNEL32.GetFinalPathNameByHandleW.restype = wintypes.DWORD
_KERNEL32.GetFileInformationByHandle.argtypes = [wintypes.HANDLE, ctypes.POINTER(_BY_HANDLE_FILE_INFORMATION)]
_KERNEL32.GetFileInformationByHandle.restype = wintypes.BOOL
_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
_KERNEL32.CloseHandle.restype = wintypes.BOOL


@dataclass(frozen=True, slots=True)
class SafeTextFile:
    relative_path: str
    content: str
    encoding: str
    line_map: tuple[object, ...]
    volume_serial: str
    file_id: str


class SafeFileScanner:
    def __init__(self, root: Path, *, policy: PathPolicy, allowed_extensions: frozenset[str], max_bytes: int) -> None:
        self.root = root
        self.policy = policy
        self.allowed_extensions = frozenset(value.casefold() for value in allowed_extensions)
        self.max_bytes = max_bytes
        if max_bytes < 0:
            raise ValueError("max_bytes must be non-negative")
        if root.is_symlink() or root.is_junction():
            raise ValueError("PROJECT_ROOT_REPARSE_POINT")
        self._resolved_root = root.resolve(strict=True)
        root_handle = _open_directory(root)
        try:
            root_info = _information(root_handle)
            self._root_volume = root_info.dwVolumeSerialNumber
            self._root_file_id = (root_info.nFileIndexHigh << 32) | root_info.nFileIndexLow
        finally:
            _KERNEL32.CloseHandle(wintypes.HANDLE(root_handle))

    def scan(self) -> tuple[SafeTextFile, ...]:
        self._validate_current_root()
        results: list[SafeTextFile] = []
        identities: set[tuple[str, str]] = set()
        for directory, names, filenames in os.walk(self.root, followlinks=False):
            base = Path(directory)
            names[:] = [name for name in names if not _is_reparse(base / name)]
            for filename in filenames:
                candidate = base / filename
                try:
                    result = self.read(candidate)
                except ValueError as error:
                    if str(error) in {"FILE_NOT_INCLUDED", "FILE_REPARSE_POINT", "FILE_TOO_LARGE", "UNSUPPORTED_ENCODING", "text_scan_binary_excluded"}:
                        continue
                    raise
                identity = (result.volume_serial, result.file_id)
                if identity not in identities:
                    identities.add(identity)
                    results.append(result)
        return tuple(sorted(results, key=lambda item: item.relative_path.casefold()))

    def read(self, candidate: Path, *, after_preopen_check: Callable[[Path], None] | None = None) -> SafeTextFile:
        root_handle = self._open_validated_root()
        stream: BinaryIO | None = None
        handle = 0
        try:
            relative, pre_stat = self._preopen(candidate)
            if after_preopen_check is not None:
                after_preopen_check(candidate)
            handle = _open_file(candidate)
            info = _information(handle)
            final = Path(_final_path(handle)).resolve(strict=False)
            if info.dwFileAttributes & _FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("FILE_REPARSE_POINT")
            if final != candidate.resolve(strict=False):
                raise ValueError("FILE_CHANGED_DURING_SCAN")
            try:
                final_relative = final.relative_to(self._resolved_root).as_posix()
            except ValueError as error:
                raise ValueError("FILE_OUTSIDE_PROJECT") from error
            if final_relative.casefold() != relative.casefold() or info.dwVolumeSerialNumber != self._root_volume:
                raise ValueError("FILE_CHANGED_DURING_SCAN")
            file_id = (info.nFileIndexHigh << 32) | info.nFileIndexLow
            if pre_stat.st_ino != file_id:
                raise ValueError("FILE_CHANGED_DURING_SCAN")
            size = (info.nFileSizeHigh << 32) | info.nFileSizeLow
            if size > self.max_bytes:
                raise ValueError("FILE_TOO_LARGE")
            descriptor = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
            handle = 0
            stream = os.fdopen(descriptor, "rb", buffering=0)
            payload = stream.read(self.max_bytes + 1)
            decoded = decode_text(payload, max_bytes=self.max_bytes)
            return SafeTextFile(relative, decoded.text, decoded.encoding, decoded.line_map, f"{info.dwVolumeSerialNumber:x}", f"{file_id:x}")
        finally:
            if stream is not None:
                stream.close()
            elif handle:
                _KERNEL32.CloseHandle(wintypes.HANDLE(handle))
            _KERNEL32.CloseHandle(wintypes.HANDLE(root_handle))

    def _open_validated_root(self) -> int:
        handle = _open_directory(self.root, share_delete=False)
        try:
            info = _information(handle)
            file_id = (info.nFileIndexHigh << 32) | info.nFileIndexLow
            if info.dwVolumeSerialNumber != self._root_volume or file_id != self._root_file_id:
                raise ValueError("PROJECT_ROOT_CHANGED")
            return handle
        except Exception:
            _KERNEL32.CloseHandle(wintypes.HANDLE(handle))
            raise

    def _validate_current_root(self) -> None:
        handle = self._open_validated_root()
        _KERNEL32.CloseHandle(wintypes.HANDLE(handle))

    def _preopen(self, candidate: Path) -> tuple[str, os.stat_result]:
        try:
            relative = candidate.relative_to(self.root).as_posix()
        except ValueError as error:
            raise ValueError("FILE_OUTSIDE_PROJECT") from error
        if candidate.suffix.casefold() not in self.allowed_extensions or not self.policy.accepts(relative):
            raise ValueError("FILE_NOT_INCLUDED")
        cursor = self.root
        for part in Path(relative).parts:
            cursor = cursor / part
            if cursor.is_symlink() or cursor.is_junction():
                raise ValueError("FILE_REPARSE_POINT")
        stat_result = candidate.stat(follow_symlinks=False)
        if stat_result.st_size > self.max_bytes:
            raise ValueError("FILE_TOO_LARGE")
        return relative, stat_result


def _open_file(path: Path) -> int:
    return _open_handle(path, _GENERIC_READ, _FILE_FLAG_OPEN_REPARSE_POINT)


def _open_directory(path: Path, *, share_delete: bool = True) -> int:
    share_mode = _FILE_SHARE_READ | _FILE_SHARE_WRITE
    if share_delete:
        share_mode |= _FILE_SHARE_DELETE
    handle = _open_handle(path, _GENERIC_READ, _FILE_FLAG_BACKUP_SEMANTICS | _FILE_FLAG_OPEN_REPARSE_POINT, share_mode=share_mode)
    try:
        return_handle = handle
        handle = 0
        return return_handle
    finally:
        if handle:
            _KERNEL32.CloseHandle(wintypes.HANDLE(handle))


def _open_handle(path: Path, access: int, flags: int, *, share_mode: int | None = None) -> int:
    sharing = _FILE_SHARE_READ | _FILE_SHARE_WRITE | _FILE_SHARE_DELETE if share_mode is None else share_mode
    handle = _KERNEL32.CreateFileW(str(path), access, sharing, None, _OPEN_EXISTING, flags, None)
    value = int(handle)
    if value == _INVALID_HANDLE_VALUE:
        raise OSError(ctypes.get_last_error(), "CreateFileW failed")
    return value


def _information(handle: int) -> _BY_HANDLE_FILE_INFORMATION:
    info = _BY_HANDLE_FILE_INFORMATION()
    if not _KERNEL32.GetFileInformationByHandle(wintypes.HANDLE(handle), ctypes.byref(info)):
        raise OSError(ctypes.get_last_error(), "GetFileInformationByHandle failed")
    return info


def _final_path(handle: int) -> str:
    size = _KERNEL32.GetFinalPathNameByHandleW(wintypes.HANDLE(handle), None, 0, 0)
    if not size:
        raise OSError(ctypes.get_last_error(), "GetFinalPathNameByHandleW failed")
    buffer = ctypes.create_unicode_buffer(size + 1)
    if not _KERNEL32.GetFinalPathNameByHandleW(wintypes.HANDLE(handle), buffer, len(buffer), 0):
        raise OSError(ctypes.get_last_error(), "GetFinalPathNameByHandleW failed")
    value = buffer.value
    return value.removeprefix("\\\\?\\")


def _is_reparse(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()
