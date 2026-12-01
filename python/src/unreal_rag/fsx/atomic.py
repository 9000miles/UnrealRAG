"""原子写入（03 §3 步骤 6、§3.4）：同目录临时文件 + fsync + `os.replace`。

纪律（T2-03）：

- 失败路径必须清理 `.tmp-` 临时文件，且原文件字节不变（`os.replace` 要么整体
  生效、要么目标不动，见 03 §3.4「重命名失败视为未提交」）。
- 任何 `OSError`（父目录缺失、目标被独占句柄持有、只读属性等）归一为
  `RagError(STORAGE_CORRUPT)`：05 §7 闭合集合中最贴切的既有存储类码，不新增码。
- 错误消息不含绝对路径（01 不变量「不出本机」）；`from None` 截断链，避免
  底层 `OSError` 复述路径。
"""

from __future__ import annotations

import json
import os
import tempfile

from unreal_rag.contracts.errors import ErrorCode, RagError

__all__ = ["atomic_write_bytes", "atomic_write_json", "TMP_PREFIX"]

#: 同目录临时文件前缀（与 identity 侧 `.identity-` 前缀不冲突）
TMP_PREFIX = ".tmp-"


def _storage_error(step: str) -> RagError:
    """存储写入失败；消息只携带失败步骤名，不携带路径。"""
    return RagError(ErrorCode.STORAGE_CORRUPT, message=f"原子写入失败：{step}")


def _cleanup_tmp(tmp: str) -> None:
    try:
        os.unlink(tmp)
    except OSError:
        # 清理失败不改变「未提交」事实；残留由启动清理兜底（03 §7）
        pass


def atomic_write_bytes(path: str, payload: bytes) -> None:
    """把 `payload` 原子落到 `path`：mkstemp（同目录）→ 写 → flush → fsync → replace。"""
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise TypeError(f"payload 必须是 bytes，得到 {type(payload).__name__}")
    target = os.fspath(path)
    if isinstance(target, bytes):
        target = os.fsdecode(target)
    directory = os.path.dirname(target) or "."
    try:
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=TMP_PREFIX, suffix=".tmp")
    except OSError:
        raise _storage_error("创建临时文件") from None
    try:
        # F-J #2：单层 try + 两个互斥 except——旧版外层 BaseException 会把
        # except OSError 刚构造好的 RagError 再捕一次并重复清理（死代码）。
        with os.fdopen(fd, "wb") as fh:
            fh.write(payload)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, target)
    except OSError:
        _cleanup_tmp(tmp)
        raise _storage_error("替换目标文件") from None
    except BaseException:
        # 非 OSError 的实现级错误（如编码异常）也要清临时文件，原文件不受影响
        _cleanup_tmp(tmp)
        raise


def atomic_write_json(path: str, obj: dict) -> None:
    """UTF-8、`ensure_ascii=False`、缩进 2、按键插入序落盘。

    与 `contracts.canonical.canonical_json` 的差异是有意的：规范 JSON（排序+紧凑）
    只服务摘要输入；`state.json` 是磁盘文档，不参与任何摘要，保留键插入序才能让
    「只改写本通道」在字节层面可断言（T2-02）。
    """
    try:
        payload = json.dumps(obj, ensure_ascii=False, indent=2).encode("utf-8")
    except (TypeError, ValueError) as exc:
        # 对象不可序列化属调用方/实现缺陷，不是存储故障；消息不回显内容
        raise TypeError(f"对象无法序列化为 JSON：{type(exc).__name__}") from None
    atomic_write_bytes(path, payload)
