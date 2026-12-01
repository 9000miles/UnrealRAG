"""引擎身份（02 §1）。

- `read_engine_identity`：从 `.uproject` 逐字节读取 `EngineAssociation`。
- `storage_key`：`lower(base32(sha256(UTF-8(raw))) 去填充)`，固定 52 字符，只作目录名。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os

from unreal_rag.contracts.errors import ErrorCode, RagError

__all__ = ["storage_key", "read_engine_identity"]


def storage_key(raw_engine_identity: str) -> str:
    """存储键：`lower(base32(sha256(UTF-8(raw))) 去填充)`，固定 52 字符。

    仅用作中心库目录名；对外展示、日志、信封、错误一律使用原始身份。
    """
    digest = hashlib.sha256(raw_engine_identity.encode("utf-8")).digest()
    encoded = base64.b32encode(digest).decode("ascii")
    key = encoded.rstrip("=").lower()
    assert len(key) == 52  # 32 字节 → 52 个 base32 字符（无填充）
    return key


def read_engine_identity(uproject_path: str | os.PathLike) -> str:
    """读取 `.uproject` 的 `EngineAssociation`，逐字节保留（不解析/不规范化/不映射）。

    - 文件不存在或不可读 → `PROJECT_NOT_FOUND`。
    - 非合法 JSON、字段缺失、空串或非字符串 → `INVALID_CONFIG`。
    """
    path = os.fspath(uproject_path)
    if not os.path.isfile(path):
        raise RagError(ErrorCode.PROJECT_NOT_FOUND)
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            text = fh.read()
    except OSError:
        raise RagError(ErrorCode.PROJECT_NOT_FOUND) from None
    except UnicodeDecodeError:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "EngineAssociation", "reason": "uproject 不是合法 UTF-8 文本"},
        ) from None

    try:
        data = json.loads(text)
    except ValueError:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"reason": "uproject 不是合法 JSON"},
        ) from None

    if not isinstance(data, dict):
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"reason": "uproject 顶层不是对象"},
        )

    if "EngineAssociation" not in data:
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "EngineAssociation", "reason": "字段缺失"},
        )

    assoc = data["EngineAssociation"]
    if not isinstance(assoc, str) or assoc == "":
        raise RagError(
            ErrorCode.INVALID_CONFIG,
            details={"field": "EngineAssociation", "reason": "字段为空或非字符串"},
        )

    return assoc
