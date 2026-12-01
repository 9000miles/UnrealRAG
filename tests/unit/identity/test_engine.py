"""引擎身份（02 §1）：storage_key 派生 + EngineAssociation 原样读取。

覆盖 T1-05 ~ T1-08。
"""

from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.identity.engine import read_engine_identity, storage_key

# ---------------------------------------------------------------- T1-05


def test_storage_key_is_52_char_lower_base32() -> None:
    raw = "5.8"
    key = storage_key(raw)
    expected = (
        base64.b32encode(hashlib.sha256(raw.encode("utf-8")).digest())
        .decode("ascii")
        .rstrip("=")
        .lower()
    )
    assert key == expected
    assert len(key) == 52
    assert key == key.lower()
    assert "=" not in key
    assert set(key) <= set("abcdefghijklmnopqrstuvwxyz234567")


# ---------------------------------------------------------------- T1-06


def test_storage_key_distinct_for_distinct_identity() -> None:
    raws = [
        "5.8",
        "5.8.0",
        "{0A1B2C3D-0000-0000-0000-000000000000}",
        " 5.8",
    ]
    keys = [storage_key(r) for r in raws]
    assert len(set(keys)) == len(raws)


# ---------------------------------------------------------------- T1-07


def test_engine_identity_missing_uproject(tmp_path: Path) -> None:
    missing = tmp_path / "Nope" / "Nope.uproject"
    with pytest.raises(RagError) as excinfo:
        read_engine_identity(missing)
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND
    # 错误体不含绝对路径（02 §1；details 闭合）
    assert not any(
        sep in str(v)
        for v in excinfo.value.to_body().values()
        for sep in (str(tmp_path), ":\\")
    )

    # 目录存在但文件不存在，同样 PROJECT_NOT_FOUND
    with pytest.raises(RagError) as excinfo:
        read_engine_identity(tmp_path / "Ghost.uproject")
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND


# ---------------------------------------------------------------- T1-08


def _write_uproject(path: Path, payload: object) -> Path:
    path.write_text(
        payload if isinstance(payload, str) else json.dumps(payload),
        encoding="utf-8",
    )
    return path


def test_engine_identity_invalid_field(tmp_path: Path) -> None:
    cases: list[object] = [
        {"Modules": []},  # 字段缺失
        {"EngineAssociation": ""},  # 空串
        {"EngineAssociation": 5.8},  # 非字符串（数字）
        {"EngineAssociation": ["5.8"]},  # 非字符串（数组）
        {"EngineAssociation": None},  # 非字符串（null）
    ]
    for index, payload in enumerate(cases):
        upath = _write_uproject(tmp_path / f"Case{index}.uproject", payload)
        with pytest.raises(RagError) as excinfo:
            read_engine_identity(upath)
        assert excinfo.value.code is ErrorCode.INVALID_CONFIG, payload

    # 非 JSON 文件
    broken = _write_uproject(tmp_path / "Broken.uproject", "{ not json ]")
    with pytest.raises(RagError) as excinfo:
        read_engine_identity(broken)
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG

    # JSON 顶层不是对象
    array_file = _write_uproject(tmp_path / "Array.uproject", ["EngineAssociation"])
    with pytest.raises(RagError) as excinfo:
        read_engine_identity(array_file)
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG


def test_engine_identity_preserved_verbatim(tmp_path: Path) -> None:
    raw = "{0A1B2C3D-0000-0000-0000-000000000000}"
    upath = _write_uproject(tmp_path / "Guid.uproject", {"EngineAssociation": raw})
    assert read_engine_identity(upath) == raw
