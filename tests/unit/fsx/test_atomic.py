"""原子写入（03 §3 步骤 6、§3.4）：mkstemp + fsync + os.replace 与失败路径纪律。

覆盖 T2-03：替换失败时必须抛 RagError、原文件字节不变、目录内无 `.tmp-` 残留。
失败注入手段：目标文件被以独占句柄打开（Windows 下该句柄未授予 FILE_SHARE_DELETE，
`os.replace` 报 PermissionError）；本机目录 chmod 对 replace 无效，见 T2-03 前置断言。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.atomic import atomic_write_bytes, atomic_write_json

_TMP_PREFIX = ".tmp-"


def _residue(directory: Path) -> list[str]:
    return [n for n in os.listdir(directory) if n.startswith(_TMP_PREFIX)]


def _assert_replace_blockade(tmp_dir: Path, target: Path) -> None:
    """前置断言：证明本手段确实能让 os.replace 失败。

    若裸 `os.replace` 在该手段下仍然成功，说明注入无效，测试必须直接失败——
    绝不允许「写入意外成功」导致的空过（brief T2-03）。
    """
    decoy = tmp_dir / "decoy-src"
    decoy.write_bytes(b"decoy")
    with target.open("rb"):  # 独占句柄：持有期间禁止 replace 落地
        try:
            os.replace(os.fspath(decoy), os.fspath(target))
        except OSError:
            pass
        else:
            pytest.fail("os.replace 未被独占句柄阻断：T2-03 失败注入手段在本机无效")
        finally:
            decoy.unlink(missing_ok=True)


# ---------------------------------------------------------------- 正常路径


def test_atomic_write_bytes_creates_then_replaces(tmp_path: Path) -> None:
    target = tmp_path / "state.json"
    atomic_write_bytes(str(target), b'{"v": 1}')
    assert target.read_bytes() == b'{"v": 1}'
    assert _residue(tmp_path) == []

    atomic_write_bytes(str(target), b'{"v": 2}')
    assert target.read_bytes() == b'{"v": 2}'
    assert _residue(tmp_path) == []


def test_atomic_write_json_is_utf8_without_ascii_escape(tmp_path: Path) -> None:
    target = tmp_path / "note.json"
    atomic_write_json(str(target), {"说明": "状态", "build_id": "B-1"})
    text = target.read_text(encoding="utf-8")
    assert "说明" in text  # ensure_ascii=False
    assert json.loads(text) == {"说明": "状态", "build_id": "B-1"}


def test_atomic_write_json_preserves_key_order(tmp_path: Path) -> None:
    target = tmp_path / "ordered.json"
    obj = {"schema": "s", "channels": {"text": {}, "assets": {}}}
    atomic_write_json(str(target), obj)
    text = target.read_text(encoding="utf-8")
    assert list(text.index(k) for k in ("schema", "channels")) == sorted(
        text.index(k) for k in ("schema", "channels")
    )
    assert text.index('"text"') < text.index('"assets"')


# ---------------------------------------------------------------- T2-03


def test_atomic_replace_failure_keeps_old_state(tmp_path: Path) -> None:
    """T2-03：替换失败 → RagError；旧 state.json 字节不变；无 .tmp- 残留。"""
    target = tmp_path / "state.json"
    old_bytes = b'{"build_id": "B-OLD"}'
    target.write_bytes(old_bytes)
    _assert_replace_blockade(tmp_path, target)

    with target.open("rb"):  # 同一手段下执行被测写入
        with pytest.raises(RagError) as excinfo:
            atomic_write_json(str(target), {"build_id": "B-NEW"})

    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT
    body = excinfo.value.to_body()
    assert body["retryable"] is False
    # F-J #1：必须死在「替换」步——否则用例可能因 mkstemp 分支失败而空转通过
    assert "替换" in body["message"]
    # 错误信息不得含绝对路径（01 不变量「不出本机」纪律）
    assert str(tmp_path) not in body["message"]
    assert target.read_bytes() == old_bytes
    assert _residue(tmp_path) == []


def test_atomic_replace_failure_keeps_old_bytes_for_raw_bytes(tmp_path: Path) -> None:
    """atomic_write_bytes 走同一失败路径：旧字节不变、无残留、抛同一码。"""
    target = tmp_path / "blob.bin"
    target.write_bytes(b"old")
    _assert_replace_blockade(tmp_path, target)

    with target.open("rb"):
        with pytest.raises(RagError) as excinfo:
            atomic_write_bytes(str(target), b"new")

    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT
    assert target.read_bytes() == b"old"
    assert _residue(tmp_path) == []


def test_missing_directory_raises_storage_corrupt_without_traceback_leak(
    tmp_path: Path,
) -> None:
    """父目录不存在 → mkstemp 失败：同样归一为 STORAGE_CORRUPT 且消息不含路径。"""
    ghost_dir = tmp_path / "no-such-dir"
    with pytest.raises(RagError) as excinfo:
        atomic_write_bytes(str(ghost_dir / "x.json"), b"x")
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT
    assert str(tmp_path) not in excinfo.value.to_body()["message"]
    assert not ghost_dir.exists()
