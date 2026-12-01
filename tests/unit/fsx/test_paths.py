"""P1 路径安全（02 §4）：T1-13 / T1-14 / T1-15 + 长路径、规范化辅助。

测试先行：本文件先于 `unreal_rag.fsx.paths` 实现编写。
"""

from __future__ import annotations

import json
import re

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import (
    ILLEGAL_CHARS,
    RESERVED_NAMES,
    assert_safe_rel_path,
    case_key,
    dedupe_rel_paths,
    invalid_name_reason,
    is_safe_rel_path,
    long_path_prefix,
    normalize_abs,
    split_root,
    to_rel_posix,
    validate_glob_under_root,
)

ABSOLUTE_RE = re.compile(r"[A-Za-z]:[\\/]")

# ---------------------------------------------------------------------------
# T1-13 保留名与非法字符
# ---------------------------------------------------------------------------

UNSAFE_RELS = [
    "CON",
    "CON.txt",
    "con",
    "PRN.log",
    "COM1",
    "LPT9",
    "a<b>",
    "a:b",
    "a*b",
    "a?.c",
    "a.",
    "a ",
    "a\x01b",
]

SAFE_RELS = ["Source/Main.cpp", "a_b-c.d.md", "中文文件.cpp"]


@pytest.mark.parametrize("rel", UNSAFE_RELS)
def test_reject_reserved_and_illegal_names(rel: str) -> None:
    assert is_safe_rel_path(rel) is False
    with pytest.raises(RagError) as excinfo:
        assert_safe_rel_path(rel)
    err = excinfo.value
    assert err.code is ErrorCode.INVALID_CONFIG
    body = err.to_body()
    # 错误体只允许合法键（field/reason），且绝不携带绝对路径
    assert set(body["details"]) <= {"field", "reason"}
    assert not ABSOLUTE_RE.search(json.dumps(body, ensure_ascii=False))


@pytest.mark.parametrize("rel", SAFE_RELS)
def test_accept_safe_rel_paths(rel: str) -> None:
    assert is_safe_rel_path(rel) is True
    assert_safe_rel_path(rel)  # 不抛异常


def test_reject_absolute_and_escaping_rels() -> None:
    for rel in ["C:\\Windows\\explorer.exe", "D:/Secret", "/etc/passwd", "\\\\server\\share\\x", "../up/one.txt", "a/../../b", ""]:
        assert is_safe_rel_path(rel) is False
    assert invalid_name_reason("CON") == "reserved"
    assert invalid_name_reason("nul.txt") == "reserved"
    assert invalid_name_reason("a\x00b") == "illegal_char"
    assert invalid_name_reason("bad.") == "trailing_dot_or_space"
    assert invalid_name_reason("bad ") == "trailing_dot_or_space"
    assert invalid_name_reason("") == "empty"
    assert invalid_name_reason("Main.cpp") is None


def test_reserved_and_illegal_sets() -> None:
    assert {"CON", "PRN", "AUX", "NUL"} <= RESERVED_NAMES
    assert {"COM1", "COM9", "LPT1", "LPT9"} <= RESERVED_NAMES
    assert "COM0" not in RESERVED_NAMES and "LPT0" not in RESERVED_NAMES
    assert set('< > : " | ? *'.split()) <= ILLEGAL_CHARS
    assert all(chr(c) in ILLEGAL_CHARS for c in range(0x20))


# ---------------------------------------------------------------------------
# T1-14 glob 根约束
# ---------------------------------------------------------------------------

ROOT = "D:\\EngineProject"

BAD_PATTERNS = ["../Secret/**", "C:/Windows/**", "/etc/**", "Source/../../X/**", "D:Source/**", "\\\\server\\share\\*"]


@pytest.mark.parametrize("pattern", BAD_PATTERNS)
def test_reject_escape_from_root(pattern: str) -> None:
    with pytest.raises(RagError) as excinfo:
        validate_glob_under_root(pattern, ROOT)
    err = excinfo.value
    assert err.code is ErrorCode.INVALID_CONFIG
    assert not ABSOLUTE_RE.search(json.dumps(err.to_body(), ensure_ascii=False))


@pytest.mark.parametrize("pattern", ["Source/**", "Plugins/*/Source/**", "*.uproject"])
def test_accept_in_root_patterns(pattern: str) -> None:
    out = validate_glob_under_root(pattern, ROOT)
    assert isinstance(out, str)
    # 返回前缀在根内：等于根（如 "*.uproject"）或位于根之下
    assert case_key(out) == case_key(ROOT) or case_key(out).startswith(case_key(ROOT) + "/")


def test_validate_glob_returns_literal_prefix() -> None:
    assert normalize_abs(validate_glob_under_root("Source/**", ROOT)) == normalize_abs(ROOT) + "\\Source"
    assert normalize_abs(validate_glob_under_root("*.uproject", ROOT)) == normalize_abs(ROOT)
    assert normalize_abs(validate_glob_under_root("Plugins/X/Source/**", ROOT)) == normalize_abs(ROOT) + "\\Plugins\\X\\Source"


# ---------------------------------------------------------------------------
# T1-15 大小写不敏感判重
# ---------------------------------------------------------------------------


def test_case_insensitive_dedupe() -> None:
    out = dedupe_rel_paths(["A.cpp", "a.cpp", "Sub/B.cpp"])
    assert out == ["A.cpp", "Sub/B.cpp"]
    assert case_key("D:\\X\\A.CPP") == case_key("d:/x/a.cpp")
    # 稳定顺序 + 保留首次出现的原始写法
    assert dedupe_rel_paths(["z", "Y", "Z", "y"]) == ["z", "Y"]
    assert dedupe_rel_paths(iter([])) == []


# ---------------------------------------------------------------------------
# 补充：长路径前缀 / 规范化辅助
# ---------------------------------------------------------------------------


def test_long_path_prefix() -> None:
    long_abs = "C:\\Project\\" + "a" * 300
    assert len(long_abs) > 260
    out = long_path_prefix(long_abs)
    assert out.startswith("\\\\?\\")
    assert out == "\\\\?\\" + long_abs
    short_abs = "C:\\Project\\Source\\Main.cpp"
    assert long_path_prefix(short_abs) == short_abs
    # 已带前缀的路径不重复添加
    assert long_path_prefix("\\\\?\\" + long_abs) == "\\\\?\\" + long_abs


def test_normalize_abs_and_helpers() -> None:
    assert normalize_abs("D:\\proj\\a\\..\\b") == "D:\\proj\\b"
    assert normalize_abs("D:\\proj\\sub\\") == "D:\\proj\\sub"
    assert normalize_abs("D:\\") == "D:\\"
    assert normalize_abs("D:\\proj\\.\\a") == "D:\\proj\\a"
    # \\?\ 前缀保留，且参与折叠
    assert normalize_abs("\\\\?\\D:\\proj\\a\\..\\b") == "\\\\?\\D:\\proj\\b"
    # 相对路径基于 cwd 变绝对
    import os

    assert normalize_abs("a\\b") == os.path.normpath(os.path.join(os.getcwd(), "a", "b"))
    assert normalize_abs("a\\b") == normalize_abs(normalize_abs("a\\b"))

    assert to_rel_posix("Source\\Main.cpp") == "Source/Main.cpp"
    assert to_rel_posix("./a//b") == "a/b"
    assert to_rel_posix(".\\a\\b") == "a/b"
    assert to_rel_posix("a/b/c") == "a/b/c"

    assert split_root("D:\\proj\\a") == "D:\\"
    assert split_root("c:/x/y") == "C:\\" or split_root("c:/x/y") == "c:\\"
