"""tests/e2e/identity 共享夹具：最小 Unreal 项目树与遍历/排除视图辅助。

只做夹具与观测辅助；行为断言全部在 test_*.py 内。
证据纪律：辅助函数不返回/不打印用户绝对路径以外的敏感内容（tmp_path 由 pytest 管理）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from types import SimpleNamespace

import pytest

from unreal_rag.fsx.paths import case_key, to_rel_posix
from unreal_rag.fsx.reparse import WalkStats, is_reparse_point, walk_nofollow
from unreal_rag.identity import discovery

GUID_A = "{8F2E4A3B-1C5D-4E6F-9A0B-3C4D5E6F7A8B}"

#: `\\?\` 前缀：绕过 Win32 名字规范化，让尾点/保留名条目按字面落盘（02 §4.4）
_LONG_PREFIX = "\\\\?\\"


def uproject_body(assoc: str) -> str:
    return (
        json.dumps(
            {"FileVersion": 3, "EngineAssociation": assoc, "Modules": []},
            indent=2,
            ensure_ascii=False,
        )
        + "\n"
    )


def make_project(
    root,
    *,
    assoc: str = "5.8",
    uproject_name: str = "Demo.uproject",
    source_files: dict[str, str] | None = None,
):
    """造最小 Unreal 项目树：`<root>/<uproject_name>` + 指定相对文本文件。"""
    from pathlib import Path

    root = Path(root)
    root.mkdir(parents=True, exist_ok=True)
    (root / uproject_name).write_text(uproject_body(assoc), encoding="utf-8")
    files = (
        {"Source/Hello.h": "class AHello {};\n"}
        if source_files is None
        else source_files
    )
    for rel, text in files.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
    return root


def create_raw_name(path) -> None:
    r"""以字面名字创建文件（尾点/保留名必须 `\?\` 系前缀才不被 NTFS 规范化）。"""
    with open(_LONG_PREFIX + str(path), "w", encoding="utf-8") as fh:
        fh.write("x\n")


def remove_raw_name(path) -> None:
    """尽力删除 `create_raw_name` 造出的字面条目（rmtree 走 Win32 规范化清不掉尾点/尾空格名）。"""
    try:
        os.remove(_LONG_PREFIX + str(path))
    except OSError:
        pass


def patch_association(uproject, assoc: str) -> None:
    from pathlib import Path

    path = Path(uproject)
    data = json.loads(path.read_text(encoding="utf-8"))
    data["EngineAssociation"] = assoc
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def write_yaml(path, text: str) -> None:
    from pathlib import Path

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def make_junction(target: str, link: str) -> None:
    """`cmd /c mklink /J`：仅权限不足时 skip（与 fsx 单元测试同一规则）。"""
    proc = subprocess.run(
        ["cmd", "/c", "mklink", "/J", link, target], capture_output=True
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
        if any(m in text.lower() for m in ("拒绝访问", "access is denied")):
            pytest.skip(f"创建 junction 权限不足：{text.strip()}")
        pytest.fail(f"创建 junction 失败（rc={proc.returncode}）：{text.strip()}")
    assert is_reparse_point(link)


def walk_rel(root, stats: WalkStats) -> list[str]:
    """遍历项目树 → 采集侧消费形态：大小写归一的根相对 posix 路径。

    注意：内部经 `os.path.relpath`（Win32 规范化），尾点/尾空格字面名会被静默
    修剪（本机实测 `'bad.txt.' → 'bad.txt'`）；需要保留字面名时用
    :func:`walk_literal_rel`。
    """
    out: list[str] = []
    for _dirpath, files in walk_nofollow(str(root), stats):
        for name in files:
            rel = to_rel_posix(os.path.relpath(name, str(root)))
            out.append(case_key(rel).replace("\\", "/"))
    return out


def walk_literal_rel(root, stats: WalkStats) -> list[str]:
    """遍历 → 不做 Win32 名字规范化的根相对路径（casefold、posix 分隔）。

    `os.path.relpath` 会把 `bad.txt.`/`trail.cpp ` 的尾点/尾空格剪掉，掩盖字面
    危险名；本函数对 `DirectoryEntry.path` 只做纯文本去前缀，保留字面名，供
    B-4 验证「危险名确实按字面出现在遍历结果、随后被名字层拒绝」。
    """
    root_s = str(root)
    n = len(root_s)
    out: list[str] = []
    for _dirpath, files in walk_nofollow(root_s, stats):
        for path in files:
            rel = path[n:]
            if rel[:1] in ("\\", "/"):
                rel = rel[1:]
            out.append(rel.replace("\\", "/").casefold())
    return out


def find_rel(rels: list[str], needle: str) -> str | None:
    want = case_key(needle).replace("\\", "/")
    for rel in rels:
        if rel == want:
            return rel
    return None


def literal_segments(pattern: str) -> list[str]:
    """模式中的字面目录段（`**`/`*` 不计）。"""
    return [
        s
        for s in pattern.replace("\\", "/").split("/")
        if s not in ("", "**", "*")
    ]


def excluded_by(rel: str, pattern: str) -> bool:
    """最小 glob 语义（只覆盖本目录用到的 `**/<目录名>/**` 形态）：路径任一
    目录段与模式字面段大小写不敏感相等即命中。正式匹配器与真实采集属 P4。
    """
    segments = [s.casefold() for s in rel.split("/")]
    return any(seg.casefold() in segments[:-1] for seg in literal_segments(pattern))


def collect_view(rels: list[str], exclude_patterns: tuple[str, ...] | list[str]) -> list[str]:
    """采集视图：遍历结果 ∖ 排除模式（P4 采集器的 P1 等价替身）。"""
    return [r for r in rels if not any(excluded_by(r, p) for p in exclude_patterns)]


def isolated_root(monkeypatch, tmp_path):
    """把向上发现的截断缝（`discovery._ws_root`）钉在 tmp_path，避免触达真实盘符根。"""
    stop = tmp_path.resolve()
    monkeypatch.setattr(discovery, "_ws_root", lambda _p: str(stop))
    return stop


def assert_body_no_abs(body: dict, abs_prefix: str) -> None:
    """错误体纪律（05 §7 / 01 不出本机）：序列化后不得含任何盘符的绝对路径或 UNC 路径。

    检查与 `abs_prefix` 所在盘符无关（参数仅为兼容既有调用方保留）：
    - 盘符：JSON 转义不影响 `X:` 部分，`[A-Za-z]:[\\\\/]` 同时覆盖
      `"C:\\\\x"`（转义反斜杠）与 `"C:/x"` 两种书写；
    - UNC：源码里的 `\\\\server\\share` 经 json.dumps 后反斜杠逐倍转义，
      blob 中「连续 4 个反斜杠」即源文本含相邻双反斜杠（UNC 前缀特征）；
      单个路径分隔符只生成 2 连，不会误报普通相对路径。
    """
    blob = json.dumps(body, ensure_ascii=False)
    assert re.search(r"[A-Za-z]:[\\/]", blob) is None, "错误体泄漏含盘符绝对路径"
    assert re.search(r"\\{4}", blob) is None, "错误体泄漏 UNC 路径"


@pytest.fixture
def p1(request) -> SimpleNamespace:
    """共享命名空间；`create_raw_name` 造出的字面条目在 teardown 主动删除
    （pytest 的 rmtree 走 Win32 规范化，删不掉尾点/尾空格名，会残留 tmp 目录）。"""
    raw_created: list[str] = []

    def create_raw(path) -> None:
        create_raw_name(path)
        raw_created.append(str(path))

    def _cleanup() -> None:
        for p in raw_created:
            remove_raw_name(p)

    request.addfinalizer(_cleanup)
    return SimpleNamespace(
        GUID_A=GUID_A,
        make_project=make_project,
        create_raw_name=create_raw,
        patch_association=patch_association,
        write_yaml=write_yaml,
        make_junction=make_junction,
        walk_rel=walk_rel,
        walk_literal_rel=walk_literal_rel,
        find_rel=find_rel,
        excluded_by=excluded_by,
        collect_view=collect_view,
        isolated_root=isolated_root,
        assert_body_no_abs=assert_body_no_abs,
        uproject_body=uproject_body,
    )
