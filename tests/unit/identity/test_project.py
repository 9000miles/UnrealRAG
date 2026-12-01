"""身份记录与状态（02 §2.2–§2.3）：identity.json 读写 + 状态检测。

覆盖 T1-09。
"""

from __future__ import annotations

import json
import ntpath
import os
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.identity.discovery import Project
from unreal_rag.identity.project import (
    IDENTITY_SCHEMA,
    detect_identity_state,
    identity_path,
    read_identity,
    store_dir,
    write_identity,
)

RAW = "5.8"
RAW_NEW = "{0A1B2C3D-0000-0000-0000-000000000000}"


def norm(path: str) -> str:
    """绝对规范路径的规范化比较形（不依赖被测模块）。"""
    return ntpath.normcase(ntpath.normpath(os.path.abspath(path)))


def _make_project(root: Path, name: str = "Demo.uproject", raw: str = RAW) -> Project:
    (root / name).write_text(
        json.dumps({"EngineAssociation": raw, "Modules": []}), encoding="utf-8"
    )
    return Project(
        root=str(root), uproject_path=str(root / name), relative_uproject_path=name
    )


def _set_engine(uproject: Path, raw: str) -> None:
    payload = json.loads(uproject.read_text(encoding="utf-8"))
    payload["EngineAssociation"] = raw
    uproject.write_text(json.dumps(payload), encoding="utf-8")


# ---------------------------------------------------------------- T1-09


def test_identity_states(tmp_path: Path) -> None:
    project = _make_project(tmp_path)

    # 记录缺席不是状态（F-F：02 §2.3 只有四态）→ 返回 None，不写盘
    assert detect_identity_state(str(tmp_path)) is None
    assert not Path(identity_path(str(tmp_path))).exists()

    # matched
    record = write_identity(project)
    assert record.schema == IDENTITY_SCHEMA
    assert record.raw_engine_identity == RAW
    assert record.relative_uproject_path == "Demo.uproject"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", record.created_at)
    state = detect_identity_state(str(tmp_path))
    assert state.status == "matched"
    assert state.current_raw_engine_identity == RAW
    assert state.recorded == record

    # engine_changed
    _set_engine(tmp_path / "Demo.uproject", RAW_NEW)
    state = detect_identity_state(str(tmp_path))
    assert state.status == "engine_changed"
    assert state.current_raw_engine_identity == RAW_NEW

    # path_changed（改名，引擎不变）
    _set_engine(tmp_path / "Demo.uproject", RAW)
    (tmp_path / "Demo.uproject").rename(tmp_path / "Renamed.uproject")
    state = detect_identity_state(str(tmp_path))
    assert state.status == "path_changed"
    assert state.current_raw_engine_identity == RAW

    # engine_changed + path_changed 同时 → engine_changed 优先
    _set_engine(tmp_path / "Renamed.uproject", RAW_NEW)
    state = detect_identity_state(str(tmp_path))
    assert state.status == "engine_changed"

    # missing：.uproject 不存在，且不清除已写记录
    (tmp_path / "Renamed.uproject").unlink()
    state = detect_identity_state(str(tmp_path))
    assert state.status == "missing"
    assert state.recorded is not None


def test_detect_state_record_absent_is_not_a_status(tmp_path: Path) -> None:
    """F-F（02 §2.3 四态封闭）：无 identity.json → `detect_identity_state` 返回
    `None`，调用方不可能把「还没建记录」误读成任何一个漂移状态名。"""
    _make_project(tmp_path)
    state = detect_identity_state(str(tmp_path))
    assert state is None  # 缺席是显式信号，不是第 5 个 status
    # 有记录后状态恒在四态闭合集内
    write_identity(Project(root=str(tmp_path), uproject_path=str(tmp_path / "Demo.uproject"),
                           relative_uproject_path="Demo.uproject"))
    got = detect_identity_state(str(tmp_path))
    assert got is not None
    assert got.status in {"matched", "engine_changed", "path_changed", "missing"}
    assert got.status == "matched"


def test_detect_state_path_changed_multi_candidate_is_ambiguous(
    tmp_path: Path,
) -> None:
    """F-G（02 §2.1 不猜测）：记录的 `.uproject` 已改名且目录内剩多个
    `.uproject` → `detect_identity_state` 抛 `PROJECT_AMBIGUOUS`，
    `details.candidates` 只列文件名（05 §7 闭合键，不含路径）。"""
    project = _make_project(tmp_path)
    write_identity(project)
    (tmp_path / "Demo.uproject").rename(tmp_path / "Renamed.uproject")
    (tmp_path / "Second.uproject").write_text(
        json.dumps({"EngineAssociation": RAW, "Modules": []}), encoding="utf-8"
    )

    with pytest.raises(RagError) as excinfo:
        detect_identity_state(str(tmp_path))
    err = excinfo.value
    assert err.code is ErrorCode.PROJECT_AMBIGUOUS
    assert sorted(err.details["candidates"]) == ["Renamed.uproject", "Second.uproject"]
    # candidates 为文件名（05 §7 闭合 details 键，绝不含绝对路径）
    assert all(
        sep not in c for c in err.details["candidates"] for sep in ("/", "\\")
    )


def test_write_identity_replace_failure_keeps_old_bytes(tmp_path: Path) -> None:
    """F-H 失败注入：`os.replace` 真失败 → `RagError(STORAGE_CORRUPT)`、
    旧 `identity.json` 字节不变、无临时文件残留、消息不含路径。

    前置断言证明注入手段真能阻断替换（Windows 独占句柄，与 T2-03 同一手段），
    绝不允许「写入意外成功」的空断言。
    """
    project = _make_project(tmp_path)
    write_identity(project)
    target = Path(identity_path(str(tmp_path)))
    old = target.read_bytes()

    decoy = tmp_path / "decoy-src"
    decoy.write_bytes(b"decoy")
    with target.open("rb"):  # 独占句柄：持有期间禁止 replace 落地
        try:
            os.replace(os.fspath(decoy), os.fspath(target))
        except OSError:
            pass
        else:
            pytest.fail("os.replace 未被独占句柄阻断：失败注入在本机无效")
        finally:
            decoy.unlink(missing_ok=True)

    _set_engine(tmp_path / "Demo.uproject", RAW_NEW)
    with target.open("rb"):
        with pytest.raises(RagError) as excinfo:  # 裸 OSError = 旧实现，F-H 即红
            write_identity(project)

    err = excinfo.value
    assert err.code is ErrorCode.STORAGE_CORRUPT
    body = err.to_body()
    assert "替换" in body["message"]  # 证明死在替换步而非临时文件创建步
    assert str(tmp_path) not in body["message"]
    assert target.read_bytes() == old
    residue = [p.name for p in Path(store_dir(str(tmp_path))).iterdir() if p != target]
    assert residue == []
    # 失败后记录仍可读且是旧值（未提交 = 旧字节，03 §3.4）
    assert read_identity(str(tmp_path)).raw_engine_identity == RAW  # type: ignore[union-attr]


def test_identity_json_has_no_absolute_paths(tmp_path: Path) -> None:
    """F-I #1（02 §3.1 存储内容路径纪律）：`identity.json` 整份序列化结果
    不含盘符绝对路径、不含用户目录前缀（`%LOCALAPPDATA%`）、不含中心地址字段。

    此前只有错误体被断言过，存储内容本身没有等价断言。
    """
    project = _make_project(tmp_path)
    write_identity(project)
    raw = Path(identity_path(str(tmp_path))).read_text(encoding="utf-8")
    # 盘符绝对路径（含 JSON 转义与非转义两种书写）
    assert re.search(r"[A-Za-z]:[\\/]", raw) is None
    # 用户目录前缀：LOCALAPPDATA 的实际值与变量名书写都不许出现
    local = os.environ.get("LOCALAPPDATA", "")
    assert local == "" or local.casefold() not in raw.casefold()
    assert "LOCALAPPDATA" not in raw
    # 中心地址/网络字段：存储只含身份四键
    assert "http" not in raw.lower()
    payload = json.loads(raw)
    assert set(payload) == {
        "schema",
        "raw_engine_identity",
        "relative_uproject_path",
        "created_at",
    }
    assert str(tmp_path).casefold() not in raw.casefold()


def test_store_paths(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    write_identity(project)
    expected_store = norm(os.path.join(str(tmp_path), ".rag", "unreal-rag"))
    assert norm(store_dir(str(tmp_path))) == expected_store
    assert norm(identity_path(str(tmp_path))) == norm(
        os.path.join(expected_store, "identity.json")
    )
    payload = json.loads(Path(identity_path(str(tmp_path))).read_text(encoding="utf-8"))
    assert payload == {
        "schema": IDENTITY_SCHEMA,
        "raw_engine_identity": RAW,
        "relative_uproject_path": "Demo.uproject",
        "created_at": payload["created_at"],
    }


# ---------------------------------------------------------------- 其它


def test_read_identity_absent_and_invalid(tmp_path: Path) -> None:
    assert read_identity(str(tmp_path)) is None

    os.makedirs(store_dir(str(tmp_path)))
    bad = identity_path(str(tmp_path))
    Path(bad).write_text("{not json", encoding="utf-8")
    with pytest.raises(RagError) as excinfo:
        read_identity(str(tmp_path))
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG

    Path(bad).write_text(json.dumps({"schema": "other/9"}), encoding="utf-8")
    with pytest.raises(RagError) as excinfo:
        read_identity(str(tmp_path))
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG

    Path(bad).write_text(
        json.dumps({"schema": IDENTITY_SCHEMA, "raw_engine_identity": RAW}),
        encoding="utf-8",
    )
    with pytest.raises(RagError) as excinfo:
        read_identity(str(tmp_path))
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG


def test_write_identity_created_at_and_overwrite(tmp_path: Path) -> None:
    project = _make_project(tmp_path)
    now = datetime(2026, 11, 30, 10, 0, 0, tzinfo=timezone.utc)
    record = write_identity(project, now=now)
    assert record.created_at == "2026-11-30T10:00:00Z"

    # naive now 视为 UTC
    naive = datetime(2026, 11, 30, 12, 0, 0)
    record = write_identity(project, now=naive)
    assert record.created_at == "2026-11-30T12:00:00Z"

    # 带偏移的 now 归一到 UTC
    shifted = (now + timedelta(minutes=30)).astimezone(timezone(timedelta(minutes=-60)))
    record = write_identity(project, now=shifted)
    assert record.created_at == "2026-11-30T10:30:00Z"

    # 覆盖写：原子替换后目录中只留 identity.json
    _set_engine(tmp_path / "Demo.uproject", RAW_NEW)
    record = write_identity(project)
    assert record.raw_engine_identity == RAW_NEW
    assert read_identity(str(tmp_path)) == record
    leftovers = [
        p for p in Path(store_dir(str(tmp_path))).iterdir()
        if p.name != "identity.json"
    ]
    assert leftovers == []


def test_write_identity_requires_uproject(tmp_path: Path) -> None:
    project = Project(
        root=str(tmp_path),
        uproject_path=str(tmp_path / "Ghost.uproject"),
        relative_uproject_path="Ghost.uproject",
    )
    with pytest.raises(RagError) as excinfo:
        write_identity(project)
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND


def test_detect_state_path_compare_case_insensitive(tmp_path: Path) -> None:
    # 记录中的相对路径大小写与实际文件名不同仍视为 matched（02 §4.5 Windows 语义）
    project = _make_project(tmp_path)
    write_identity(project)
    bad = identity_path(str(tmp_path))
    payload = json.loads(Path(bad).read_text(encoding="utf-8"))
    payload["relative_uproject_path"] = "demo.UPROJECT"
    Path(bad).write_text(json.dumps(payload), encoding="utf-8")
    state = detect_identity_state(str(tmp_path))
    assert state.status == "matched"
