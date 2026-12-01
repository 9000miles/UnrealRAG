"""项目发现（02 §2.1）。

优先级（前一条成立即停止）：
1. 显式 `project_root`（必须是存在的目录，否则 `INVALID_REQUEST`）：直接子项恰有一个
   `.uproject` → 采用；零个 → `PROJECT_NOT_FOUND`；多个 → `PROJECT_AMBIGUOUS`。不向上。
2. 从进程工作目录开始：每层只看直接子项（不递归）。恰一个 → 采用；多个 → `PROJECT_AMBIGUOUS`
   （不再向上）；零个 → 上一层。
3. 到盘符根仍零个 → `PROJECT_NOT_FOUND`。
"""

from __future__ import annotations

import os
from dataclasses import dataclass

from unreal_rag.contracts.errors import ErrorCode, RagError

__all__ = ["Project", "discover_project", "normalize_path", "case_key"]

_UPROJECT_EXT = ".uproject"


@dataclass(frozen=True)
class Project:
    root: str  # 绝对规范路径
    uproject_path: str  # 绝对路径
    relative_uproject_path: str  # 仅文件名（.uproject 在直接子项）


def normalize_path(path: str | os.PathLike) -> str:
    """绝对规范路径（解析 `..`，反斜杠分隔符，盘符大写），不跟随重解析点。

    本任务用 `abspath` + `normpath`；重解析点/长路径前缀处理在 Task 3。
    """
    return os.path.normpath(os.path.abspath(os.fspath(path)))


def case_key(path: str | os.PathLike) -> str:
    """大小写不敏感比较键：规范路径 → 分隔符统一为 `/` → casefold（02 §4.5）。"""
    return normalize_path(path).replace("\\", "/").casefold()


def _ws_root(path: str | os.PathLike) -> str:
    """`path` 所在文件系统的最上层根（盘符根）。测试以此为截断缝（seam）。"""
    drive = os.path.splitdrive(normalize_path(path))[0]
    return drive + os.sep if drive else os.sep


def _uprojects_in(dir_path: str) -> list[str]:
    """列出目录直接子项中的 `.uproject` 文件名（大小写不敏感扩展名，排序）。"""
    try:
        names = os.listdir(dir_path)
    except OSError:
        return []
    found = [
        n
        for n in names
        if n.lower().endswith(_UPROJECT_EXT)
        and os.path.isfile(os.path.join(dir_path, n))
    ]
    return sorted(found)


def _project_at(dir_path: str, uproject_name: str) -> Project:
    root = normalize_path(dir_path)
    return Project(
        root=root,
        uproject_path=os.path.join(root, uproject_name),
        relative_uproject_path=uproject_name,
    )


def _ambiguous(dir_path: str, names: list[str]) -> RagError:
    # details 只含候选 .uproject 的文件名，不含目录路径
    return RagError(
        ErrorCode.PROJECT_AMBIGUOUS,
        details={"candidates": [os.path.basename(n) for n in names]},
    )


def _ancestor_chain(start: str) -> list[str]:
    """起点到文件系统根（`_ws_root`）的目录序列（含起点、含根）。

    到顶即停：命中 `_ws_root(start)` 或 `dirname` 无法再上升时终止。
    测试通过 monkeypatch `_ws_root` 截断向上搜索。
    """
    cur = normalize_path(start)
    stop = case_key(_ws_root(cur))
    chain: list[str] = []
    while True:
        chain.append(cur)
        if case_key(cur) == stop:
            break
        parent = os.path.dirname(cur)
        if parent == cur:  # 无法再上升（盘符根兜底）
            break
        cur = parent
    return chain


def _adopt_single(candidates: list[str], dir_path: str) -> Project | None:
    """恰一个 → 返回 Project；零个 → None；多个 → 抛 PROJECT_AMBIGUOUS。"""
    if not candidates:
        return None
    if len(candidates) > 1:
        raise _ambiguous(dir_path, candidates)
    return _project_at(dir_path, candidates[0])


def discover_project(
    project_root: str | None = None,
    cwd: str | None = None,
) -> Project:
    """按 02 §2.1 优先级确定项目根；显式 `project_root` 不向上查找。"""
    if project_root is not None:
        if not os.path.isdir(project_root):
            raise RagError(
                ErrorCode.INVALID_REQUEST, details={"field": "project_root"}
            )
        root = normalize_path(project_root)
        found = _adopt_single(_uprojects_in(root), root)
        if found is None:
            raise RagError(ErrorCode.PROJECT_NOT_FOUND)
        return found

    start = cwd if cwd is not None else os.getcwd()
    for dir_path in _ancestor_chain(start):
        found = _adopt_single(_uprojects_in(dir_path), dir_path)
        if found is not None:
            return found
    raise RagError(ErrorCode.PROJECT_NOT_FOUND)
