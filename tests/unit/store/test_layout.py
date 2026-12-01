"""存储布局（02 §3.1）：`<项目>/.rag/unreal-rag/` 下的目录与文件路径钉死。

覆盖：路径形状、通道闭合集合、`build_id_dirname` 公式与冲突递增、
`ensure_store_dirs` 只建设计内目录、`store_dir` 委托后与 identity 侧零漂移。
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.identity import project as identity_project
from unreal_rag.store import layout

DIGEST_A = "1a2b3c4d" + "0" * 56
STAMP = "20261130T101500Z"  # 02 §3.1.1 示例形（非 built_at 的 ISO 形）


# ---------------------------------------------------------------- 路径形状


def test_store_dir_is_dot_rag_unreal_rag(tmp_path: Path) -> None:
    assert layout.store_dir(str(tmp_path)) == os.path.join(
        str(tmp_path), ".rag", "unreal-rag"
    )


def test_file_paths_under_store(tmp_path: Path) -> None:
    store = layout.store_dir(str(tmp_path))
    assert layout.state_path(str(tmp_path)) == os.path.join(store, "state.json")
    assert layout.lock_path(str(tmp_path)) == os.path.join(store, "lock")
    assert layout.channel_dir(str(tmp_path), "text") == os.path.join(store, "text")
    assert layout.channel_dir(str(tmp_path), "assets") == os.path.join(store, "assets")
    assert layout.build_dir(str(tmp_path), "text", "B-1") == os.path.join(
        store, "text", "B-1"
    )
    assert layout.staging_dir(str(tmp_path), "T-9") == os.path.join(
        store, "staging", "T-9"
    )
    assert layout.cache_dir(str(tmp_path)) == os.path.join(store, "cache")
    assert layout.embeddings_cache_path(str(tmp_path)) == os.path.join(
        store, "cache", "embeddings.sqlite"
    )
    assert layout.tmp_dir(str(tmp_path)) == os.path.join(store, "tmp")


def test_store_dir_normalizes_and_matches_identity_delegate(tmp_path: Path) -> None:
    """委托后 identity 侧与 layout 结果逐字符一致（含 `..`/分隔符混杂输入）。"""
    messy = os.path.join(str(tmp_path), "a", "..")
    assert layout.store_dir(messy) == identity_project.store_dir(messy)
    assert layout.store_dir(messy) == os.path.join(str(tmp_path), ".rag", "unreal-rag")


# ---------------------------------------------------------------- 通道闭合集


@pytest.mark.parametrize("bad", ["images", "TEXT", "text ", "", "all", None, 1])
def test_channel_dir_rejects_non_closed_channel(tmp_path: Path, bad: object) -> None:
    with pytest.raises(RagError) as excinfo:
        layout.channel_dir(str(tmp_path), bad)  # type: ignore[arg-type]
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("bad", ["..", "../evil", "a/b", "a\\b", "C:x", "CON", "", None])
def test_build_dir_rejects_unsafe_build_id(tmp_path: Path, bad: object) -> None:
    with pytest.raises(RagError) as excinfo:
        layout.build_dir(str(tmp_path), "text", bad)  # type: ignore[arg-type]
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST


@pytest.mark.parametrize("bad", ["..", "a/b", "", "NUL", None])
def test_staging_dir_rejects_unsafe_task_id(tmp_path: Path, bad: object) -> None:
    with pytest.raises(RagError) as excinfo:
        layout.staging_dir(str(tmp_path), bad)  # type: ignore[arg-type]
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST


def test_build_dir_accepts_real_build_id_form(tmp_path: Path) -> None:
    name = layout.build_id_dirname([], STAMP, DIGEST_A)
    assert layout.build_dir(str(tmp_path), "text", name) == os.path.join(
        layout.store_dir(str(tmp_path)), "text", "20261130T101500Z-1a2b3c4d"
    )


# ---------------------------------------------------------------- 目录创建


def test_ensure_store_dirs_creates_only_designed_dirs(tmp_path: Path) -> None:
    layout.ensure_store_dirs(str(tmp_path))
    store = Path(layout.store_dir(str(tmp_path)))
    assert store.is_dir()
    assert {p.name for p in store.iterdir()} == {"text", "assets", "cache", "staging", "tmp"}
    assert all(p.is_dir() for p in store.iterdir())  # 无设计外文件
    assert not (store / "builds").exists()
    assert not (store / "locks").exists()

    # 幂等
    layout.ensure_store_dirs(str(tmp_path))
    assert {p.name for p in store.iterdir()} == {"text", "assets", "cache", "staging", "tmp"}


# ---------------------------------------------------------------- build_id 公式


def test_build_id_dirname_formula() -> None:
    assert (
        layout.build_id_dirname([], STAMP, DIGEST_A)
        == "20261130T101500Z-1a2b3c4d"
    )


def test_build_id_dirname_conflict_increments() -> None:
    base = "20261130T101500Z-1a2b3c4d"
    assert layout.build_id_dirname([base], STAMP, DIGEST_A) == base + "-2"
    assert layout.build_id_dirname([base, base + "-2"], STAMP, DIGEST_A) == base + "-3"
    # 回填空洞、取首个可用：-2 空闲 → 取 -2（依序递增到首个未占用名，02 §3.1）
    assert layout.build_id_dirname([base, base + "-4"], STAMP, DIGEST_A) == base + "-2"


def test_build_id_dirname_conflict_is_case_insensitive() -> None:
    base = "20261130T101500Z-1a2b3c4d"
    assert layout.build_id_dirname([base.upper()], STAMP, DIGEST_A) == base + "-2"


@pytest.mark.parametrize(
    "stamp, digest",
    [
        ("2026-11-30T10:15:00Z", DIGEST_A),  # built_at 的 ISO 形，不是目录名形
        ("20261130T101500", DIGEST_A),  # 缺 Z
        (STAMP, "1a2b3c4d"),  # 摘要不足 64 hex
        (STAMP, DIGEST_A.upper()),  # 大写 hex 非规范形
        (STAMP, ""),
    ],
)
def test_build_id_dirname_rejects_bad_inputs(stamp: str, digest: str) -> None:
    with pytest.raises(RagError) as excinfo:
        layout.build_id_dirname([], stamp, digest)
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST
