"""构建独占锁（03 §3 步骤 1 与其「锁」要点）：Windows `LockFileEx` 独占字节范围锁。

语义逐条对应设计，不做任何发明：

- 一次 `LockFileEx(LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY)` 尝试，
  不轮询、不等待（Ruling-1）；失败立刻 `RagError(BUILD_IN_PROGRESS)`
  （05 §7：`retryable=false`，`details` 键只有 `holder_pid`/`holder_started_at`）。
- 锁的正确性完全由 OS 提供：句柄随进程死亡关闭，锁由系统自动释放；
  不存在「读 pid → 判存活 → 接管」的代码路径（Ruling-3）。锁文件内容
  `{"pid","started_at"}` 只是诊断：取锁失败时读来填 `details`，
  缺失/损坏即退化为 `None/None`，错误码不变（Ruling-4 的容错半边）。
- 锁按句柄而非进程：每次 `acquire` 打开新文件句柄，同进程第二个句柄取锁
  同样失败（Ruling-2），因此绝不允许复用既有句柄「再取一次」。
- `release()` 幂等：重复调用/未取锁调用不抛；只 `UnlockFileEx` 自己持有的
  `OVERLAPPED` 区间（Ruling-4）。`UnlockFileEx` 失败不上抛——随后的
  `CloseHandle` 本身就保证全部范围锁释放。
- 锁文件路径只来自 `store.layout.lock_path`；取锁前 `ensure_store_dirs`，
  不创建任何设计外条目。

诊断内容的物理布局（实现要点，见 p2-t2-report）：

- 锁定区间固定为字节 `[0,1)`（OVERLAPPED 偏移 0、长度 1）。范围锁会拒绝
  **其它句柄**对锁内字节的读写，所以 0 号字节留作占位空格，JSON 正文从
  1 号字节开始；竞争者 `seek(1)` 读取即可在锁被持有时照常拿到诊断内容。
- 内容**就地**经持锁句柄写入（锁句柄对自家锁区间豁免）。刻意不用
  `fsx.atomic` 的 mkstemp+`os.replace`：替换会把路径指向一个**没有锁的
  新文件对象**，后续竞争者将锁在错误的对象上，独占性即告瓦解。写入是
  尽力而为（best-effort）：失败不改变「已持锁」这一事实。
- 错误消息与任何回显不含绝对路径（01「不出本机」）。
"""

from __future__ import annotations

import ctypes
import json
import os
import re
from ctypes import wintypes
from datetime import datetime, timezone

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.store import layout

__all__ = ["BuildLock", "acquire"]

# --- kernel32 绑定 ---------------------------------------------------------

_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)

_GENERIC_READ = 0x80000000
_GENERIC_WRITE = 0x40000000
#: RWD 全共享：独占性由范围锁提供，句柄共享模式只保证「打得开、读得了诊断」
_FILE_SHARE_ALL = 0x00000001 | 0x00000002 | 0x00000004
_OPEN_ALWAYS = 4

_LOCKFILE_EXCLUSIVE_LOCK = 0x00000002
_LOCKFILE_FAIL_IMMEDIATELY = 0x00000001

_INVALID_HANDLE_VALUE = ctypes.c_void_p(-1).value

#: 锁定区间：偏移 0、长度 1（0 号字节为占位，见模块 docstring）
_LOCK_OFFSET = 0
_LOCK_LENGTH = 1

_UTC_RE = re.compile(r"\A\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z\Z")


class _OVERLAPPED(ctypes.Structure):
    """x64 布局：Internal/InternalHigh 为 ULONG_PTR，之后 DWORD Offset/OffsetHigh
    （与 PVOID Pointer 共 union，锁语义只需偏移）+ HANDLE hEvent。"""

    _fields_ = [
        ("Internal", ctypes.c_void_p),
        ("InternalHigh", ctypes.c_void_p),
        ("Offset", wintypes.DWORD),
        ("OffsetHigh", wintypes.DWORD),
        ("hEvent", wintypes.HANDLE),
    ]


_KERNEL32.CreateFileW.argtypes = [
    wintypes.LPCWSTR,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.HANDLE,
]
_KERNEL32.CreateFileW.restype = wintypes.HANDLE
_KERNEL32.LockFileEx.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_OVERLAPPED),
]
_KERNEL32.LockFileEx.restype = wintypes.BOOL
_KERNEL32.UnlockFileEx.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.DWORD,
    ctypes.POINTER(_OVERLAPPED),
]
_KERNEL32.UnlockFileEx.restype = wintypes.BOOL
_KERNEL32.WriteFile.argtypes = [
    wintypes.HANDLE,
    ctypes.c_char_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    ctypes.POINTER(_OVERLAPPED),
]
_KERNEL32.WriteFile.restype = wintypes.BOOL
_KERNEL32.GetFileSizeEx.argtypes = [wintypes.HANDLE, ctypes.POINTER(ctypes.c_longlong)]
_KERNEL32.GetFileSizeEx.restype = wintypes.BOOL
_KERNEL32.FlushFileBuffers.argtypes = [wintypes.HANDLE]
_KERNEL32.FlushFileBuffers.restype = wintypes.BOOL
_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
_KERNEL32.CloseHandle.restype = wintypes.BOOL


def _utc_stamp() -> str:
    """UTC 时间戳，书写形与 02 §3.1.1 的 `built_at` 一致。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _close_handle(handle: int) -> None:
    try:
        _KERNEL32.CloseHandle(wintypes.HANDLE(handle))
    except (OSError, ctypes.ArgumentError):
        pass


def _read_diagnostic(path: str) -> dict:
    """读锁文件的诊断内容 → `details` 形如的字典。

    任何失败（缺文件、非 UTF-8、非 JSON、类型不对）都退化为
    `{"holder_pid": None, "holder_started_at": None}`，绝不抛出——
    它只在取锁失败路径上被调用，不得把锁错误掩盖成别的错误（02 §3）。
    跳过 0 号字节（锁定区间，非持锁句柄不可读）。
    """
    degraded = {"holder_pid": None, "holder_started_at": None}
    try:
        with open(path, "rb", buffering=0) as fh:
            fh.seek(1)
            raw = fh.read()
        obj = json.loads(raw.decode("utf-8").strip())
    except (OSError, UnicodeDecodeError, ValueError):
        return degraded
    if not isinstance(obj, dict):
        return degraded
    pid = obj.get("pid")
    started_at = obj.get("started_at")
    if isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0:
        return degraded
    if not isinstance(started_at, str) or not _UTC_RE.match(started_at):
        return degraded
    return {"holder_pid": pid, "holder_started_at": started_at}


class BuildLock:
    """一个项目一把构建锁：持有 `CreateFileW` 句柄与锁定 `[0,1)` 的 `OVERLAPPED`。

    生命周期：构造（未持锁）→ `acquire()` → …… → `release()`；
    或 `with acquire(project_root):`。实例不跨线程共享（构建协议为单写者）。
    """

    def __init__(self, project_root: str) -> None:
        self._project_root = project_root
        self._handle: int | None = None
        self._overlapped: _OVERLAPPED | None = None
        self._holder_info: dict | None = None

    # ------------------------------------------------------------ 取/放锁

    def acquire(self) -> BuildLock:
        """取锁并返回 self；失败立即抛 `BUILD_IN_PROGRESS`（无轮询、无等待）。"""
        if self._handle is not None:
            return self  # 同一对象重复 acquire 是自身别名，不另开句柄
        layout.ensure_store_dirs(self._project_root)
        path = layout.lock_path(self._project_root)
        handle = _KERNEL32.CreateFileW(
            path,
            _GENERIC_READ | _GENERIC_WRITE,
            _FILE_SHARE_ALL,
            None,
            _OPEN_ALWAYS,
            0,
            None,
        )
        if handle is None or handle == _INVALID_HANDLE_VALUE:
            # 打不开锁文件属存储故障；消息不带路径
            raise RagError(ErrorCode.STORAGE_CORRUPT, message="无法打开构建锁文件")
        overlapped = _OVERLAPPED()  # 全零：Offset=OffsetHigh=0
        ok = _KERNEL32.LockFileEx(
            wintypes.HANDLE(handle),
            _LOCKFILE_EXCLUSIVE_LOCK | _LOCKFILE_FAIL_IMMEDIATELY,
            0,
            _LOCK_LENGTH,
            0,
            ctypes.byref(overlapped),
        )
        if not ok:
            # 唯一失败分支：锁被别的句柄（别的进程，或本进程另一句柄）持有。
            # 只关自家新句柄；诊断读取失败也不允许改写错误码。
            _close_handle(handle)
            raise RagError(
                ErrorCode.BUILD_IN_PROGRESS,
                details=_read_diagnostic(path),
            )
        self._handle = handle
        self._overlapped = overlapped
        self._holder_info = {"pid": os.getpid(), "started_at": _utc_stamp()}
        self._write_diagnostic()
        return self

    def release(self) -> None:
        """释放锁；幂等，重复调用/未持锁调用都不抛（Ruling-4）。"""
        handle, self._handle = self._handle, None
        overlapped, self._overlapped = self._overlapped, None
        self._holder_info = None
        if handle is None:
            return
        if overlapped is not None:
            # UnlockFileEx 失败（含 ERROR_NOT_LOCKED）不上抛：紧随的
            # CloseHandle 已足以让 OS 释放该句柄的全部范围锁。
            _KERNEL32.UnlockFileEx(wintypes.HANDLE(handle), 0, _LOCK_LENGTH, 0, ctypes.byref(overlapped))
        _close_handle(handle)

    # ------------------------------------------------------------ 观测

    def holder_info(self) -> dict | None:
        """持锁期间返回本机写入的 `{"pid","started_at"}`；未持锁返回 None。"""
        if self._holder_info is None:
            return None
        return dict(self._holder_info)

    def __enter__(self) -> BuildLock:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.release()  # 异常路径同样释放

    # ------------------------------------------------------------ 内部

    def _write_diagnostic(self) -> None:
        """经持锁句柄就地写 `b" " + json`（补足空格覆盖旧尾，杜绝残留字节）。

        失败静默：内容只是诊断，绝不改变「已持锁」的事实。
        """
        assert self._handle is not None and self._holder_info is not None
        try:
            payload = b" " + json.dumps(self._holder_info, ensure_ascii=False).encode("utf-8")
            size = ctypes.c_longlong(0)
            if _KERNEL32.GetFileSizeEx(wintypes.HANDLE(self._handle), ctypes.byref(size)):
                if size.value > len(payload):
                    payload += b" " * (size.value - len(payload))
            written = wintypes.DWORD(0)
            ov = _OVERLAPPED()  # Offset=0：同步句柄经 OVERLAPPED 指定写入位置
            _KERNEL32.WriteFile(
                wintypes.HANDLE(self._handle), payload, len(payload), ctypes.byref(written), ctypes.byref(ov)
            )
            _KERNEL32.FlushFileBuffers(wintypes.HANDLE(self._handle))
        except (OSError, ctypes.ArgumentError, TypeError, ValueError):
            pass


def acquire(project_root: str) -> BuildLock:
    """模块级入口（P2-T3 按此消费）：返回已持有 `<project_root>` 构建锁的对象。"""
    return BuildLock(project_root).acquire()
