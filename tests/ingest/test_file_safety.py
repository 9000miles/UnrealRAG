from __future__ import annotations

import os
from pathlib import Path

import pytest
from unreal_rag.config.glob import PathPolicy
from unreal_rag.ingest.filesystem import SafeFileScanner


def _scanner(root: Path, *, max_bytes: int = 4096) -> SafeFileScanner:
    return SafeFileScanner(
        root,
        policy=PathPolicy(include=("**/*.cpp",), exclude=()),
        allowed_extensions=frozenset({".cpp"}),
        max_bytes=max_bytes,
    )


def test_scanner_returns_only_relative_posix_paths_and_deduplicates_file_identity(tmp_path: Path) -> None:
    source = tmp_path / "Source"
    source.mkdir()
    original = source / "Main.CPP"
    original.write_text("alpha", encoding="utf-8")
    alias = source / "Alias.cpp"
    os.link(original, alias)
    (source / "Skip.txt").write_text("skip", encoding="utf-8")

    results = _scanner(tmp_path).scan()

    assert len(results) == 1
    assert results[0].relative_path in {"Source/Main.CPP", "Source/Alias.cpp"}
    assert results[0].content == "alpha"
    assert not Path(results[0].relative_path).is_absolute()


def test_opened_file_is_revalidated_after_preopen_check(tmp_path: Path) -> None:
    path = tmp_path / "Race.cpp"
    path.write_text("safe", encoding="utf-8")
    scanner = _scanner(tmp_path)

    def replace_after_check(candidate: Path) -> None:
        replacement = candidate.with_suffix(".replacement")
        replacement.write_text("changed", encoding="utf-8")
        os.replace(replacement, candidate)

    with pytest.raises(ValueError, match="FILE_CHANGED_DURING_SCAN"):
        scanner.read(path, after_preopen_check=replace_after_check)


def test_symlink_or_reparse_and_escape_are_rejected(tmp_path: Path) -> None:
    outside = tmp_path.parent / f"{tmp_path.name}-outside.cpp"
    outside.write_text("outside", encoding="utf-8")
    try:
        with pytest.raises(ValueError, match="FILE_OUTSIDE_PROJECT"):
            _scanner(tmp_path).read(outside)
        link = tmp_path / "Link.cpp"
        try:
            link.symlink_to(outside)
        except OSError:
            pytest.skip("symlink creation is unavailable")
        with pytest.raises(ValueError, match="FILE_REPARSE_POINT"):
            _scanner(tmp_path).read(link)
    finally:
        outside.unlink(missing_ok=True)



def test_project_root_replacement_is_rejected(tmp_path: Path) -> None:
    root = tmp_path / "Project"
    root.mkdir()
    (root / "Safe.cpp").write_text("safe", encoding="utf-8")
    scanner = _scanner(root)
    root.rename(tmp_path / "Original")
    root.mkdir()
    (root / "Evil.cpp").write_text("evil", encoding="utf-8")

    with pytest.raises(ValueError, match="PROJECT_ROOT_CHANGED"):
        scanner.scan()



def test_root_handle_blocks_replacement_for_entire_read(tmp_path: Path) -> None:
    root = tmp_path / "Project"
    root.mkdir()
    path = root / "Safe.cpp"
    path.write_text("safe", encoding="utf-8")
    scanner = _scanner(root)

    def attempt_root_replacement(_: Path) -> None:
        with pytest.raises(PermissionError):
            root.rename(tmp_path / "Original")

    assert scanner.read(path, after_preopen_check=attempt_root_replacement).content == "safe"


def test_binary_and_unsupported_encoding_do_not_abort_other_files(tmp_path: Path) -> None:
    (tmp_path / "a.cpp").write_bytes(b"bad\x00data")
    (tmp_path / "b.cpp").write_bytes(b"\x80\x81bad")
    (tmp_path / "c.cpp").write_text("good", encoding="utf-8")

    results = _scanner(tmp_path).scan()

    assert [(result.relative_path, result.content) for result in results] == [("c.cpp", "good")]


def test_opened_file_size_limit_is_authoritative(tmp_path: Path) -> None:
    path = tmp_path / "Large.cpp"
    path.write_bytes(b"12345")
    with pytest.raises(ValueError, match="FILE_TOO_LARGE"):
        _scanner(tmp_path, max_bytes=4).read(path)
