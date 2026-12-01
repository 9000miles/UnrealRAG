"""P1 重解析点（02 §4.1）：T1-16 + 不可读目录容忍。

测试先行：本文件先于 `unreal_rag.fsx.reparse` 实现编写。
"""

from __future__ import annotations

import os
import subprocess

import pytest

from unreal_rag.fsx.reparse import FILE_ATTRIBUTE_REPARSE_POINT, WalkStats, is_reparse_point, walk_nofollow

_DENIED_MARKERS = ("拒绝访问", "access is denied")


def _make_junction(target: str, link: str) -> None:
    """用 cmd /c mklink /J 建 junction；仅权限不足时跳过测试。"""
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", link, target],
        capture_output=True,
    )
    raw = proc.stdout + proc.stderr
    text = ""
    for enc in ("utf-8", "gbk", "mbcs"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    text = text or raw.decode("utf-8", errors="replace")
    if proc.returncode != 0:
        lowered = text.lower()
        if any(marker in lowered for marker in _DENIED_MARKERS):
            pytest.skip(f"创建 junction 权限不足：{text.strip()}")
        pytest.fail(f"创建 junction 失败（rc={proc.returncode}）：{text.strip()}")
    assert os.path.isdir(link)


def test_reparse_point_skipped_and_counted(tmp_path) -> None:
    real = tmp_path / "real"
    real.mkdir()
    (real / "a.txt").write_text("hello", encoding="utf-8")
    link = tmp_path / "link"
    _make_junction(str(real), str(link))

    assert is_reparse_point(str(link)) is True
    assert is_reparse_point(str(real)) is False

    stats = WalkStats()
    yielded: list[tuple[str, list[str]]] = list(walk_nofollow(str(tmp_path), stats))

    files = [f for _, fs in yielded for f in fs]
    assert stats.skipped_reparse == 1
    assert stats.files == 1
    assert files == [str(real / "a.txt")]
    assert all("link" not in f.lower() for f in files)
    # 只有 tmp_path 与 real 被进入，link 目录未被遍历
    dirs = [d for d, _ in yielded]
    assert str(link) not in dirs
    assert stats.visited_dirs == 2


def test_walk_survives_unreadable_dir(tmp_path, monkeypatch) -> None:
    good = tmp_path / "good"
    good.mkdir()
    (good / "x.txt").write_text("x", encoding="utf-8")
    bad = tmp_path / "bad"
    bad.mkdir()
    (bad / "secret.txt").write_text("s", encoding="utf-8")

    real_scandir = os.scandir

    def fake_scandir(path, *args, **kwargs):  # noqa: ANN001, ANN002, ANN003
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(bad)):
            raise OSError(13, "Permission denied")
        return real_scandir(path, *args, **kwargs)

    monkeypatch.setattr(os, "scandir", fake_scandir)

    stats = WalkStats()
    yielded = list(walk_nofollow(str(tmp_path), stats))  # 不抛异常
    assert stats.skipped_other == 1
    assert stats.skipped_reparse == 0
    assert stats.files == 1
    files = [f for _, fs in yielded for f in fs]
    assert files == [str(good / "x.txt")]


def test_walk_defaults_and_missing_path() -> None:
    # stats 参数可省略；不存在的路径 scandir 抛 OSError → skipped_other，不抛
    stats = WalkStats()
    assert list(walk_nofollow("__no_such_dir__", stats)) == []
    assert stats.skipped_other == 1
    assert is_reparse_point("__no_such_file__") is False
    assert FILE_ATTRIBUTE_REPARSE_POINT == 0x400
