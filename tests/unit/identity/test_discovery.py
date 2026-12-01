"""项目发现（02 §2.1）：显式 root、cwd 向上、歧义。

覆盖 T1-10 ~ T1-12。测试不从夹具 chdir，一律经 cwd/project_root 参数注入。
"""

from __future__ import annotations

import ntpath
import os
from pathlib import Path

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import normalize_abs as fsx_normalize_abs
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


# ---------------------------------------------------- F-B（I-2）：规范化单一所有者

# 回归测试（简报 F-B #4）：identity 私有规范化删除，收敛到 fsx.paths。


def test_identity_normalization_is_fsx_reexport() -> None:
    """identity 侧不再自带规范化实现：`normalize_path`/`case_key` 就是 fsx 本体。

    结构性断言（本修正的落点）：若有人重新引入第二套实现，本用例即红。
    """
    from unreal_rag.fsx import paths as fsx_paths

    assert discovery.normalize_path is fsx_paths.normalize_abs
    assert discovery.case_key is fsx_paths.case_key
    assert {"normalize_path", "case_key"} <= set(discovery.__all__)


def test_identity_and_config_chains_same_normalized_root() -> None:
    """F-B 真正目的：identity `store_dir` 链与 config `.rag/unreal-rag.yaml` 链
    对同一个 project root 得到相等的规范形（02 §3.1 同一存储根，不留两条链）。
    """
    from unreal_rag.config import project_config as pc
    from unreal_rag.identity import project as ip

    single = str(FIXTURES / "single")
    for root in (
        single,
        single + os.sep,
        os.path.join(os.path.dirname(single), "parent", "..", "single") + os.sep,
    ):
        store = ip.store_dir(root)
        cfg = pc.config_path(root)
        # 两条链的 `.rag` 基目录逐字符相等（同一条 fsx 规范化产出）
        assert os.path.dirname(store) == os.path.dirname(cfg)
        # 且都等于 fsx.paths.normalize_abs 的规范形拼出的目录
        expected_base = os.path.join(fsx_normalize_abs(root), ".rag")
        assert os.path.dirname(store) == expected_base
        assert store == os.path.join(expected_base, "unreal-rag")


def test_case_key_relative_semantics_not_cwd_joined() -> None:
    """fsx `case_key` 语义（02 §4.5 项目内）：相对路径只 normpath，不拼 cwd。

    可证伪性：旧 identity 私有实现先 `abspath`（拼 cwd），本用例对旧实现即红。
    """
    assert discovery.case_key("Source" + os.sep + "Hello.cpp") == "source/hello.cpp"
    assert discovery.case_key("a\\..\\b") == "b"


def test_long_prefix_root_behavior_difference_recorded() -> None:
    r"""带 `\\?\` 前缀的 root 与普通绝对路径的行为差异必须被显式记录（fsx 有意保留
    前缀、不再重锚 cwd；比较键则剥前缀归一，两书写同键）。"""
    from unreal_rag.fsx.paths import case_key as fsx_case_key

    plain = os.path.normpath(os.path.abspath(str(FIXTURES / "single")))
    prefixed = "\\\\?\\" + plain
    assert discovery.normalize_path(prefixed) == prefixed  # 前缀原样保留
    assert discovery.normalize_path(plain) == plain
    # 差异记录：规范形不同（前缀保留是 fsx 有意行为，不许悄悄抹平）
    assert discovery.normalize_path(prefixed) != discovery.normalize_path(plain)
    # 但 fsx case_key 剥前缀比较：同一目录的两种书写同键（发现身份不受书写影响）
    assert fsx_case_key(prefixed) == fsx_case_key(plain)


def test_case_key_call_sites_receive_only_absolute(
    tmp_path: Path, monkeypatch
) -> None:
    """fsx `case_key` 对相对路径不拼 cwd：identity 调用点输入恒为绝对（F-B #2/#3）。

    探针法：包装 `discovery.case_key`，任何非绝对输入当场断言失败。
    """
    seen: list[str] = []
    real_case_key = discovery.case_key

    def spy(path: str) -> str:
        seen.append(path)
        assert ntpath.isabs(path), "case_key 调用点收到相对路径（fsx 语义不拼 cwd）"
        return real_case_key(path)

    proj = tmp_path / "P"
    (proj / "Source").mkdir(parents=True)
    (proj / "Demo.uproject").write_text('{"EngineAssociation": "5.8"}', encoding="utf-8")
    monkeypatch.setattr(discovery, "case_key", spy)
    monkeypatch.setattr(discovery, "_ws_root", lambda _p: str(tmp_path))

    found = discovery.discover_project(cwd=str(proj / "Source"))
    assert seen, "探针未被触发：调用点断言是空转"
    assert discovery.case_key(found.root) == real_case_key(str(proj))
