from __future__ import annotations

from pathlib import Path

import pytest
from unreal_rag.config.glob import PathPolicy, gitignore_match


@pytest.mark.parametrize(
    ("pattern", "path", "expected"),
    [
        ("*.cpp", "main.cpp", True),
        ("*.cpp", "Source/main.cpp", True),
        ("Source/*.cpp", "Source/Sub/main.cpp", False),
        ("Source/**/*.cpp", "Source/Sub/main.cpp", True),
        ("Source/**/main?.cpp", "Source/Sub/main1.cpp", True),
        ("/Source/*.cpp", "Source/main.cpp", True),
        ("/Source/*.cpp", "Nested/Source/main.cpp", False),
    ],
)
def test_gitignore_subset(pattern: str, path: str, expected: bool) -> None:
    assert gitignore_match(pattern, path) is expected


def test_exclude_wins_after_include() -> None:
    policy = PathPolicy(include=("**/*.cpp",), exclude=("Source/Private/**",))
    assert policy.accepts("Source/Public/Thing.cpp")
    assert not policy.accepts("Source/Private/Secret.cpp")


@pytest.mark.parametrize(
    "path",
    [
        ".git/config",
        ".rag/unreal-rag/index.sqlite",
        "Binaries/Game.dll",
        "Intermediate/file.cpp",
        "Saved/Log.txt",
        "DerivedDataCache/blob",
        "node_modules/pkg/index.js",
    ],
)
def test_mandatory_exclusions_cannot_be_reincluded(path: str) -> None:
    assert not PathPolicy(include=("**/*",), exclude=()).accepts(path)


def test_path_escape_and_reparse_are_rejected(tmp_path: Path) -> None:
    policy = PathPolicy(include=("**/*",), exclude=())
    with pytest.raises(ValueError, match="project-relative"):
        policy.accepts("../outside.cpp")
    assert not policy.accepts_path(tmp_path, tmp_path / "missing.cpp", is_reparse=True)
