"""SHA-256 摘要（小写 hex）。

`canonical_sha256(obj)` = `sha256_hex(canonical_bytes(obj))`；所有基于结构的摘要
（配置摘要、语义键、契约摘要）都应经此函数，而不是对任意 `json.dumps` 输出取摘要。
"""

from __future__ import annotations

import hashlib
from typing import Any

from unreal_rag.contracts.canonical import canonical_bytes

__all__ = ["sha256_hex", "canonical_sha256"]


def sha256_hex(data: bytes) -> str:
    """`data` 的 SHA-256，小写十六进制（64 字符）。接受任意 bytes-like。"""
    return hashlib.sha256(data).hexdigest()


def canonical_sha256(obj: Any) -> str:
    """`obj` 的规范 JSON 字节的 SHA-256（小写 hex）。"""
    return sha256_hex(canonical_bytes(obj))
