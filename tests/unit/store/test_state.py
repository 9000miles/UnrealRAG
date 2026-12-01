"""`state.json`（02 §3.1.1、03 §2.2）：默认态、三态读取、只改本通道、freshness 映射。

覆盖 T2-01（缺失 → empty 默认）、T2-02（只改写本通道，另一通道逐字节不变）、
T2-17（不可解析/结构非法 → STATE_UNREADABLE，绝不回退猜最新构建）。
"""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.store import layout, state

RAW = "5.8"
D1 = "1" * 64
D2 = "2" * 64
D2B = "a" * 63 + "b"
D3 = "3" * 64
BUILD_ID = "20261130T101500Z-1a2b3c4d"

TEXT_CONTRACTS = {
    "embedding": "embedding@1.0.0",
    "parser": "parser@1.0.0",
    "chunker": "chunker@1.0.0",
}
ASSETS_CONTRACTS = {
    "embedding": "embedding@1.0.0",
    "chunker": "chunker@1.0.0",
    "extractor": "extractor@1.0.0",
}


def _realistic_state() -> dict:
    """两通道均有真实值的合法 state（键序按 02 §3.1.1）。"""
    return {
        "schema": state.STATE_SCHEMA,
        "raw_engine_identity": RAW,
        "channels": {
            "text": {
                "build_id": BUILD_ID,
                "built_at": "2026-11-30T10:15:00Z",
                "status": "ready",
                "build_mode": "incremental",
                "config_digest": D1,
                "source_digest": D2,
                "inventory_sha256": D3,
                "contracts": dict(TEXT_CONTRACTS),
                "last_error": None,
            },
            "assets": {
                "build_id": None,
                "built_at": None,
                "status": "failed",
                "snapshot_at": None,
                "contracts": dict(ASSETS_CONTRACTS),
                "last_error": {"code": "UE_MCP_UNAVAILABLE", "at": "2026-11-30T10:20:00Z"},
            },
        },
    }


def _put_state(root: Path, obj: object) -> str:
    path = Path(layout.state_path(str(root)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, indent=2), encoding="utf-8")
    return str(path)


# ---------------------------------------------------------------- T2-01


def test_state_defaults_when_missing(tmp_path: Path) -> None:
    """T2-01：无 state.json → read_state 报缺失；default_state 两通道 empty。"""
    read = state.read_state(str(tmp_path))
    assert read.state is None
    assert read.reason is None  # 缺失不是不可用
    assert state.load_state(str(tmp_path)) is None

    default = state.default_state(RAW)
    for channel in ("text", "assets"):
        ch = default["channels"][channel]
        assert ch["status"] == "empty"
        assert ch["build_id"] is None
        assert ch["last_error"] is None
    assert default["channels"]["text"]["contracts"] == TEXT_CONTRACTS
    assert default["channels"]["assets"]["contracts"] == ASSETS_CONTRACTS
    # default_state 自身必须通过结构校验（否则提交点会写入非法态）
    state.save_state(str(tmp_path), default)
    assert state.read_state(str(tmp_path)).state == default


# ---------------------------------------------------------------- T2-02


def test_build_rewrites_only_own_channel(tmp_path: Path) -> None:
    """T2-02：只改写 text 通道；assets 子树在重新落盘的文件中逐字节、按键序不变。"""
    original = _realistic_state()
    state.save_state(str(tmp_path), original)  # 基线与改动后都经产品写手落盘（字节可比）
    path = Path(layout.state_path(str(tmp_path)))
    old_bytes = path.read_bytes()

    loaded = state.load_state(str(tmp_path))
    assert loaded is not None
    updated = state.write_channel(
        loaded,
        "text",
        {
            "build_id": "20261201T080000Z-" + D2B[:8],
            "built_at": "2026-12-01T08:00:00Z",
            "build_mode": "full",
            "source_digest": D2B,
            "inventory_sha256": D1,
            "status": "ready",
        },
    )
    state.save_state(str(tmp_path), updated)
    new_bytes = path.read_bytes()

    # 整体确实变了（text 通道被改写）
    assert new_bytes != old_bytes

    # 逐字节对比 assets 片段：从 `"assets":` 到文件尾（含通道闭合结构）
    marker = b'"assets":'
    assert old_bytes.count(marker) == 1 and new_bytes.count(marker) == 1
    old_tail = old_bytes[old_bytes.index(marker) :]
    new_tail = new_bytes[new_bytes.index(marker) :]
    assert old_tail == new_tail  # 字节级 + 键序级一致，不用 dict 相等糊弄

    # 键插入序显式核对（json 解析保留文件序）
    def _keys(data: bytes) -> list[str]:
        return list(json.loads(data.decode("utf-8"))["channels"]["assets"].keys())

    assert _keys(old_bytes) == _keys(new_bytes) == [
        "build_id",
        "built_at",
        "status",
        "snapshot_at",
        "contracts",
        "last_error",
    ]

    # 纯函数：入参不被改动，返回对象不与入参共享 assets 子树
    assert loaded["channels"]["text"]["build_id"] == BUILD_ID
    assert updated["channels"]["assets"] is not loaded["channels"]["assets"]


# ---------------------------------------------------------------- T2-17


def test_state_unreadable_is_unknown(tmp_path: Path) -> None:
    """T2-17：非法 JSON → (None, STATE_UNREADABLE)，不猜最新、不回退默认。"""
    path = Path(layout.state_path(str(tmp_path)))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("{ not json", encoding="utf-8")

    read = state.read_state(str(tmp_path))
    assert read.state is None
    assert read.reason == "STATE_UNREADABLE"

    with pytest.raises(RagError) as excinfo:
        state.load_state(str(tmp_path))
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT


@pytest.mark.parametrize(
    "doc",
    [
        ["schema"],  # 顶层不是对象
        {"raw_engine_identity": RAW, "channels": {}},  # schema 缺失
        {"schema": "unreal-rag.state/2", "raw_engine_identity": RAW, "channels": {}},  # 版本不符
        {"schema": state.STATE_SCHEMA, "raw_engine_identity": 58, "channels": {}},  # 身份类型错
        {"schema": state.STATE_SCHEMA, "raw_engine_identity": RAW},  # channels 缺失
        {"schema": state.STATE_SCHEMA, "raw_engine_identity": RAW, "channels": []},  # channels 非对象
    ],
)
def test_state_top_level_invalid_is_unreadable(tmp_path: Path, doc: object) -> None:
    _put_state(tmp_path, doc)
    read = state.read_state(str(tmp_path))
    assert (read.state, read.reason) == (None, "STATE_UNREADABLE")


def _broken_state(mutate) -> dict:
    st = _realistic_state()
    mutate(st)
    return st


@pytest.mark.parametrize(
    "mutate",
    [
        lambda st: st["channels"].pop("assets"),  # 通道缺失
        lambda st: st["channels"].update({"other": {}}),  # 多出未知通道
        lambda st: st["channels"]["text"].pop("source_digest"),  # 通道字段缺失
        lambda st: st["channels"]["assets"].update({"build_mode": "full"}),  # 串通道字段
        lambda st: st["channels"]["text"].update({"status": "completed"}),  # status 非闭合集
        lambda st: st["channels"]["text"].update({"status": 2}),  # status 类型错
        lambda st: st["channels"]["text"].update({"build_id": "../escape"}),  # 越界目录名
        lambda st: st["channels"]["text"].update({"contracts": {"embedding": TEXT_CONTRACTS["embedding"]}}),  # 契约角色缺失
        lambda st: st["channels"]["assets"]["contracts"].update({"extractor": "extractor"}),  # 契约 ID 非 `名@版本` 形
        lambda st: st["channels"]["text"].update({"source_digest": "XYZ"}),  # 摘要非 64 hex
        lambda st: st["channels"]["assets"].update({"status": "failed", "last_error": None}),  # failed 无 last_error
        lambda st: st["channels"]["assets"]["last_error"].update({"code": "NOT_A_CODE"}),  # 错误码不在闭合集
        lambda st: st["channels"]["assets"]["last_error"].update({"at": None}),  # last_error.at 类型错
    ],
)
def test_state_structurally_invalid_is_unreadable(tmp_path: Path, mutate) -> None:
    st = _broken_state(mutate)
    _put_state(tmp_path, st)
    read = state.read_state(str(tmp_path))
    assert read.state is None, "非法结构绝不回退成 empty 或默认态"
    assert read.reason == "STATE_UNREADABLE"


def test_state_path_is_directory_is_corrupt_not_missing(tmp_path: Path) -> None:
    """F-J #3（T2-17 绝不猜测）：`state.json` 位置上是目录 → 不可用（corrupt），
    不得因 `isfile` 判成「缺失」而落进空状态默认。"""
    path = Path(layout.state_path(str(tmp_path)))
    path.mkdir(parents=True)

    read = state.read_state(str(tmp_path))
    assert read.state is None
    assert read.reason == "STATE_UNREADABLE"  # 不是 (None, None) 的「缺失」
    with pytest.raises(RagError) as excinfo:
        state.load_state(str(tmp_path))
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT
    assert str(tmp_path) not in excinfo.value.to_body()["message"]


def test_valid_reset_still_readable(tmp_path: Path) -> None:
    """反向保护：合法的 text 复位 empty 态不被误判死。"""

    def mutate(st: dict) -> None:
        st["channels"]["text"].update(
            {"status": "empty", "build_id": None, "built_at": None, "last_error": None}
        )

    st = _broken_state(mutate)
    _put_state(tmp_path, st)
    read = state.read_state(str(tmp_path))
    assert (read.state, read.reason) == (st, None)


# ---------------------------------------------------------------- write_channel 守门


def test_write_channel_rejects_unknown_channel_and_fields() -> None:
    st = _realistic_state()
    for bad_channel in ("images", "TEXT", "all", None):
        with pytest.raises(RagError) as excinfo:
            state.write_channel(st, bad_channel, {})
        assert excinfo.value.code is ErrorCode.INVALID_REQUEST

    with pytest.raises(RagError) as excinfo:  # assets 专有字段不能写进 text
        state.write_channel(st, "text", {"snapshot_at": "2026-11-30T10:00:00Z"})
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST
    with pytest.raises(RagError) as excinfo:  # 未知字段名
        state.write_channel(st, "assets", {"bogus": 1})
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST

    # 合并后自相矛盾（ready 但无 build_id）→ 拒绝，不落盘
    empty = state.default_state(RAW)
    with pytest.raises(RagError) as excinfo:
        state.write_channel(empty, "text", {"status": "ready"})
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST

    # 非法 state 入参 → STORAGE_CORRUPT
    with pytest.raises(RagError) as excinfo:
        state.write_channel({"schema": "?"}, "text", {})
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT


def test_write_channel_status_rules() -> None:
    """failed 必须带 last_error；empty 必须清 build_id；disabled 允许保留。"""
    st = _realistic_state()
    failed = state.write_channel(
        st,
        "text",
        {
            "status": "failed",
            "last_error": {"code": "BUILD_FAILED", "at": "2026-12-01T09:00:00Z"},
        },
    )
    assert failed["channels"]["text"]["status"] == "failed"
    assert failed["channels"]["text"]["build_id"] == BUILD_ID  # 失败仍指向旧索引（02 §3.1.1）

    with pytest.raises(RagError):
        state.write_channel(st, "text", {"status": "failed", "last_error": None})
    with pytest.raises(RagError):
        state.write_channel(st, "text", {"status": "empty", "build_id": BUILD_ID})

    # 只改 status 也要与既有字段自洽：ready → ready 允许
    assert state.write_channel(st, "text", {"status": "ready"})["channels"]["text"]["status"] == "ready"


# ---------------------------------------------------------------- freshness


def test_freshness_mapping(tmp_path: Path) -> None:
    empty = state.default_state(RAW)
    assert state.freshness(empty, "text") == (None, "NEVER_BUILT")
    assert state.freshness(empty, "assets") == (None, "NEVER_BUILT")

    disabled = copy.deepcopy(empty)
    disabled["channels"]["assets"]["status"] = "disabled"
    assert state.freshness(disabled, "assets") == (None, "ASSET_SCOPE_DISABLED")

    ready = _realistic_state()
    assert state.freshness(ready, "text") == (None, None)  # 由调用方经对账提供
    assert state.freshness(ready, "assets") == (None, "UE_MCP_UNAVAILABLE")

    with pytest.raises(RagError) as excinfo:
        state.freshness(ready, "images")
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST
    with pytest.raises(RagError) as excinfo:
        state.freshness({"schema": "?"}, "text")
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT


def test_state_json_has_no_absolute_paths(tmp_path: Path) -> None:
    """F-I #1（02 §3.1 存储内容路径纪律）：`state.json` 整份序列化结果不含
    盘符绝对路径、不含用户目录前缀、不含中心地址字段。"""
    import os
    import re

    st = _realistic_state()
    state.save_state(str(tmp_path), st)
    raw = Path(layout.state_path(str(tmp_path))).read_text(encoding="utf-8")
    assert re.search(r"[A-Za-z]:[\\/]", raw) is None  # 时间戳的 `T10:15` 不是路径冒号
    local = os.environ.get("LOCALAPPDATA", "")
    assert local == "" or local.casefold() not in raw.casefold()
    assert "LOCALAPPDATA" not in raw
    assert "http" not in raw.lower()
    assert str(tmp_path).casefold() not in raw.casefold()
    payload = json.loads(raw)
    assert set(payload) == {"schema", "raw_engine_identity", "channels"}
    assert payload == st  # 落盘即内存态，无附加路径字段


# ---------------------------------------------------------------- save/load


def test_save_state_creates_store_dirs_and_roundtrips(tmp_path: Path) -> None:
    st = _realistic_state()
    state.save_state(str(tmp_path), st)
    path = Path(layout.state_path(str(tmp_path)))
    assert path.is_file()
    assert {p.name for p in path.parent.iterdir()} == {
        "text",
        "assets",
        "cache",
        "staging",
        "tmp",
        "state.json",
    }
    assert state.load_state(str(tmp_path)) == st

    with pytest.raises(RagError) as excinfo:  # 非法态不落盘
        state.save_state(str(tmp_path), {"schema": state.STATE_SCHEMA})
    assert excinfo.value.code is ErrorCode.STORAGE_CORRUPT
    assert state.load_state(str(tmp_path)) == st


def test_default_state_rejects_bad_identity() -> None:
    for bad in ("", 58, None):
        with pytest.raises(RagError) as excinfo:
            state.default_state(bad)  # type: ignore[arg-type]
        assert excinfo.value.code is ErrorCode.INVALID_REQUEST


def test_state_read_is_small_result_object() -> None:
    read = state.StateRead(state=None, reason=None)
    assert read.state is None and read.reason is None
