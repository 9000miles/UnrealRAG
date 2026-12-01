"""项目发现（02 §2.1）：显式 root、cwd 向上、歧义。

覆盖 T1-10 ~ T1-12。测试不从夹具 chdir，一律经 cwd/project_root 参数注入。
"""

from __future__ import annotations

import ntpath
import os
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.identity import discovery
from unreal_rag.identity.discovery import discover_project

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "projects"


def _norm(path: str | os.PathLike) -> str:
    return ntpath.normcase(ntpath.normpath(os.path.abspath(str(path))))


# ---------------------------------------------------------------- T1-10


def test_discovery_explicit_root_wins() -> None:
    single = FIXTURES / "single"
    project = discover_project(project_root=str(single))
    assert _norm(project.root) == _norm(single)
    assert _norm(project.uproject_path) == _norm(single / "Demo.uproject")
    assert project.relative_uproject_path == "Demo.uproject"

    # 显式目录无 .uproject → PROJECT_NOT_FOUND，不向上查找
    with pytest.raises(RagError) as excinfo:
        discover_project(project_root=str(FIXTURES / "none"))
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND

    # 显式路径不存在 → INVALID_REQUEST
    with pytest.raises(RagError) as excinfo:
        discover_project(project_root=str(FIXTURES / "does_not_exist"))
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST

    # 显式路径是文件而非目录 → INVALID_REQUEST
    with pytest.raises(RagError) as excinfo:
        discover_project(project_root=str(single / "Demo.uproject"))
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST


# ---------------------------------------------------------------- T1-11


def test_discovery_from_cwd_then_upward() -> None:
    # parent/Sub 无 .uproject，向上一层命中 parent/Parent.uproject
    project = discover_project(cwd=str(FIXTURES / "parent" / "Sub"))
    assert _norm(project.root) == _norm(FIXTURES / "parent")
    assert project.relative_uproject_path == "Parent.uproject"

    # cwd 本身命中即采用
    project = discover_project(cwd=str(FIXTURES / "single"))
    assert _norm(project.root) == _norm(FIXTURES / "single")


# ---------------------------------------------------------------- T1-12


def test_discovery_ambiguous() -> None:
    double = FIXTURES / "double"
    for kwargs in ({"cwd": str(double)}, {"project_root": str(double)}):
        with pytest.raises(RagError) as excinfo:
            discover_project(**kwargs)  # type: ignore[arg-type]
        err = excinfo.value
        assert err.code is ErrorCode.PROJECT_AMBIGUOUS
        candidates = err.details["candidates"]
        assert sorted(candidates) == ["One.uproject", "Two.uproject"]
        # details 只含文件名，不含目录路径
        assert all(sep not in name for name in candidates for sep in ("/", "\\"))


def test_discovery_not_found_at_stop_root(tmp_path: Path, monkeypatch) -> None:
    empty = tmp_path / "none"
    empty.mkdir()
    monkeypatch.setattr(discovery, "_ws_root", lambda path: str(tmp_path))
    with pytest.raises(RagError) as excinfo:
        discover_project(cwd=str(empty))
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND


def test_discovery_root_normalized() -> None:
    # 含 .. 与冗余分隔符的显式路径解析为同一项目根
    single = FIXTURES / "single"
    messy = str(single) + os.sep + ".." + os.sep + "single" + os.sep
    project = discover_project(project_root=messy)
    assert os.path.isabs(project.root)
    assert project.root == os.path.normpath(os.path.abspath(str(single)))
