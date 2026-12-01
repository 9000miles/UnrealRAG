"""规范 JSON（canonical JSON）。

用途：`config_digest`、`content_sha256` 之外的各类摘要、轨迹与错误体序列化。
规则：

- 对象键按 Unicode **码位**升序（Python `str` 比较即码位序；非 UTF-16 码元序）。
- 键必须是 `str`：非字符串键或混合键类型一律拒绝（`TypeError`），
  避免 `1` 与 `"1"` 被 JSON 强制转换后碰撞。
- 分隔符紧凑：`","` 与 `":"`，无空白。
- `ensure_ascii=False`：非 ASCII 字符原样输出。
- 浮点：Python `repr`（最短往返表示），`1.0` 保留 `.0`；
  NaN/±Inf 拒绝（`allow_nan=False` → `ValueError`）。
- `canonical_bytes` 为 UTF-8 编码，不带 BOM。
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["canonical_json", "canonical_bytes"]

_SEPARATORS = (",", ":")


def _check_keys(obj: Any) -> None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if not isinstance(key, str):
                raise TypeError(
                    f"规范 JSON 要求对象键为 str，得到 {type(key).__name__}: {key!r}"
                )
            _check_keys(value)
    elif isinstance(obj, (list, tuple)):
        for item in obj:
            _check_keys(item)


def canonical_json(obj: Any) -> str:
    """把 `obj` 序列化为规范 JSON 字符串（键码位升序、紧凑、非 ASCII 原样）。"""
    _check_keys(obj)
    return json.dumps(
        obj,
        sort_keys=True,  # str 键按码位序
        separators=_SEPARATORS,
        ensure_ascii=False,
        allow_nan=False,
    )


def canonical_bytes(obj: Any) -> bytes:
    """规范 JSON 的 UTF-8 字节（无 BOM）。"""
    return canonical_json(obj).encode("utf-8")
