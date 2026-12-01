"""Windows 路径安全（02 §4）：规范化、保留名/非法字符、根约束、判重。

规则逐条对应 02 §4：

1. 重解析点拒绝在 `unreal_rag.fsx.reparse`；本模块纯字符串处理，不做文件系统访问。
2. 保留名（`CON`/`PRN`/`AUX`/`NUL`/`COM1..9`/`LPT1..9`，含带扩展名形式）、
   非法字符 `< > : " | ? *` 与控制字符 U+0000–U+001F、段尾空格/点一律拒绝。
3. 备用数据流：相对路径任何位置出现 `:` 即拒（相对路径不可能含合法卷标冒号）。
4. 内部统一绝对规范路径（`normalize_abs`），必要时加 `\\?\\` 前缀（`long_path_prefix`）。
5. 比较一律大小写不敏感（`case_key`）；写入前用规范化相对路径判重（`dedupe_rel_paths`）。
6. 配置 glob 必须解析到项目根内（`validate_glob_under_root`）。
7. 对外/存储统一 `/` 分隔的相对路径（`to_rel_posix`）。

错误体纪律（05 §7）：`INVALID_CONFIG` 的 `details` 只含合法键 `field`/`reason`，
值只允许出现项目内相对路径或模式字符串，绝不写绝对路径。
"""

from __future__ import annotations

import ntpath
import os
from typing import Iterable

from unreal_rag.contracts.errors import ErrorCode, RagError

__all__ = [
    "RESERVED_NAMES",
    "ILLEGAL_CHARS",
    "LONG_PATH_THRESHOLD",
    "LONG_PREFIX",
    "normalize_abs",
    "to_rel_posix",
    "case_key",
    "split_root",
    "long_path_prefix",
    "invalid_name_reason",
    "is_safe_rel_path",
    "assert_safe_rel_path",
    "dedupe_rel_paths",
    "validate_glob_under_root",
]

# `\\?\` 长路径前缀（Python 字面量：反斜杠转义）
LONG_PREFIX = "\\\\?\\"
LONG_PATH_THRESHOLD = 260

RESERVED_NAMES: frozenset[str] = frozenset(
    {"CON", "PRN", "AUX", "NUL"}
    | {f"COM{i}" for i in range(1, 10)}
    | {f"LPT{i}" for i in range(1, 10)}
)

ILLEGAL_CHARS: frozenset[str] = frozenset('< > : " | ? *'.split()) | frozenset(
    chr(c) for c in range(0x20)  # U+0000–U+001F 控制字符
)

# glob 元字符（`**` 由 `*` 覆盖）；字面段 = 不含这些字符的段
_GLOB_METACHARS = frozenset("*?[")


def normalize_abs(path: str) -> str:
    """绝对规范路径：abspath + normpath，折叠 `..`/`.`，反斜杠分隔，
    去结尾分隔符（盘符根除外），保留 `\\?\\` 前缀。不做文件系统访问。
    """
    p = os.fspath(path) if not isinstance(path, str) else path
    if p.startswith(LONG_PREFIX):
        # 前缀后按原样规范（不去前缀，Win32 对 \\?\ 跳过解释）
        return LONG_PREFIX + ntpath.normpath(p[len(LONG_PREFIX) :])
    return ntpath.normpath(ntpath.abspath(p))


def to_rel_posix(rel: str) -> str:
    """项目内相对路径统一 `/` 分隔：`\\`→`/`、去前导 `./`、折叠重复分隔符。
    不做存在性检查、不折叠 `..`（安全性由 `assert_safe_rel_path` 负责）。
    """
    s = rel.replace("\\", "/")
    while "//" in s:
        s = s.replace("//", "/")
    while s.startswith("./"):
        s = s[2:]
    return s


def case_key(path: str) -> str:
    """大小写不敏感比较键（02 §4.5）：规范化 → 分隔符统一 `/` → casefold。

    绝对路径按 `normalize_abs`；相对路径仅 normpath（不拼 cwd，保持项目内语义）。
    """
    p = os.fspath(path) if not isinstance(path, str) else path
    if p.startswith(LONG_PREFIX):
        p = ntpath.normpath(p[len(LONG_PREFIX) :])
    elif ntpath.isabs(p):
        p = normalize_abs(p)
    else:
        p = ntpath.normpath(p)
    return p.replace("\\", "/").casefold()


def split_root(path: str) -> str:
    """根目录（盘符根如 `'D:\\'`，UNC 为 `\\\\server\\share\\`）。"""
    p = normalize_abs(path)
    body = p[len(LONG_PREFIX) :] if p.startswith(LONG_PREFIX) else p
    drive, _ = ntpath.splitdrive(body)
    return drive + "\\"


def long_path_prefix(abs_path: str) -> str:
    """长度 > 260 的绝对路径加 `\\?\\` 前缀；已带前缀或短路径原样返回。"""
    if abs_path.startswith(LONG_PREFIX):
        return abs_path
    if len(abs_path) > LONG_PATH_THRESHOLD:
        return LONG_PREFIX + abs_path
    return abs_path


def invalid_name_reason(segment: str) -> str | None:
    """单个路径名的违规原因：'reserved' | 'illegal_char' |
    'trailing_dot_or_space' | 'empty' | None（合法）。
    """
    if segment == "":
        return "empty"
    stem = segment.split(".", 1)[0].upper()
    if stem in RESERVED_NAMES:
        return "reserved"
    if any(c in ILLEGAL_CHARS for c in segment):
        return "illegal_char"
    if segment[-1] in ". ":
        return "trailing_dot_or_space"
    return None


def _rel_violation(rel: str) -> str | None:
    """相对路径违规原因（None = 安全）；含 'absolute'/'escape' 等路径级原因。"""
    if rel == "":
        return "empty"
    if rel.startswith(("/", "\\")) or ntpath.isabs(rel):
        return "absolute"
    if ":" in rel:
        # 相对路径不可能含合法卷标冒号；任何 ':' 视为 ADS 或盘符残留（02 §4.3）
        return "illegal_char"
    for seg in rel.replace("\\", "/").split("/"):
        if seg == "." or seg == "":
            if seg == "":
                return "empty"
            continue
        if seg == "..":
            return "escape"
        reason = invalid_name_reason(seg)
        if reason is not None:
            return reason
    return None


def is_safe_rel_path(rel: str) -> bool:
    """项目内相对路径是否安全（无保留名/非法字符/控制字符/`..`/绝对形式）。"""
    return _rel_violation(rel) is None


def _config_error(reason: str, detail: str | None) -> RagError:
    """构造 INVALID_CONFIG；details 只用合法键 field/reason，值不含绝对路径。"""
    details: dict[str, str] = {"field": "path"}
    if detail is not None:
        details["reason"] = f"{reason}：{detail}"
    else:
        details["reason"] = reason
    return RagError(ErrorCode.INVALID_CONFIG, message=f"路径无效：{reason}", details=details)


def assert_safe_rel_path(rel: str) -> None:
    """违规 → RagError(INVALID_CONFIG)。错误体只携带相对路径，绝不携带绝对路径。"""
    reason = _rel_violation(rel)
    if reason is None:
        return
    # 绝对形式的原因值本身含绝对路径，不能写入错误体（05 §7 纪律）
    include_value = reason not in {"absolute"}
    raise _config_error(reason, rel if include_value else None)


def dedupe_rel_paths(paths: Iterable[str]) -> list[str]:
    """按 `case_key` 判重（02 §4.5），保留首次出现的原始写法，稳定顺序。"""
    seen: set[str] = set()
    out: list[str] = []
    for p in paths:
        key = case_key(p)
        if key in seen:
            continue
        seen.add(key)
        out.append(p)
    return out


def _validate_pattern_segment(seg: str) -> str | None:
    """glob 段的违规原因（None = 可接受）。含元字符的段只查非 glob 的非法字符。"""
    if seg == "..":
        return "escape"
    if seg == "." or seg == "":
        return "empty_segment" if seg == "" else None
    if any(c in ILLEGAL_CHARS for c in seg if c not in "*?["):
        return "illegal_char"
    if _GLOB_METACHARS.intersection(seg):
        return None  # 含通配：保留名/结尾点检查不适用，展开期再校验实体
    reason = invalid_name_reason(seg)
    return reason


def validate_glob_under_root(pattern: str, root: str) -> str:
    """校验配置 glob 必须解析到项目根内（02 §4.6），返回规范化后的绝对字面前缀路径。

    - 绝对模式（盘符开头、`/` 或 `\\` 开头、UNC）→ INVALID_CONFIG。
    - 任何 `..` 段（即使在根内）→ INVALID_CONFIG。
    - 字面段拼到 `normalize_abs(root)` 上 normpath，逃逸根 → INVALID_CONFIG。
    - 纯字符串推理，不做文件系统访问。
    """
    if pattern == "":
        raise _config_error("empty_pattern", None)
    p = pattern.replace("\\", "/")
    if (
        pattern.startswith(("/", "\\"))
        or ntpath.isabs(pattern)
        or ":" in pattern  # 卷标/ADS 一律拒（02 §4.3 + §4.6 盘符切换）
    ):
        raise _config_error("absolute_pattern", None)
    if not (ntpath.isabs(root) or root.startswith(LONG_PREFIX) or ntpath.splitdrive(root)[0]):
        raise _config_error("root_not_absolute", None)

    root_abs = normalize_abs(root)
    literal: list[str] = []
    literal_zone = True
    for seg in p.split("/"):
        reason = _validate_pattern_segment(seg)
        if reason is not None:
            # 错误体只携带模式字符串
            raise _config_error(reason, pattern)
        if _GLOB_METACHARS.intersection(seg):
            literal_zone = False  # 字面段到此为止，其余段仍逐段校验
        elif literal_zone and seg != ".":
            literal.append(seg)

    joined = ntpath.normpath(ntpath.join(root_abs, *literal)) if literal else root_abs
    prefix = case_key(root_abs) + "/"
    if case_key(joined) != case_key(root_abs) and not case_key(joined).startswith(prefix):
        raise _config_error("escapes_root", pattern)
    return joined
