"""T1-23 / T1-24：闭合错误码（05 §7）。

测试直接解析 `docs/design/05-检索证据与接口契约.md` §7 的两张表（分类码表、
`retryable` / `details` 键表），与 `errors.py` 逐项对照；文档是权威来源。
"""

import re
from pathlib import Path

import pytest

from unreal_rag.contracts import canonical
from unreal_rag.contracts.errors import ErrorCode, RagError, details_keys_for, retryable_for

DOC = Path(__file__).resolve().parents[3] / "docs" / "design" / "05-检索证据与接口契约.md"

BODY_KEYS = {"code", "message", "retryable", "details"}

# 05 §7 分类列（中文）→ errors.py 的 category
CATEGORY_CN = {
    "请求": "request",
    "配置/身份": "config",
    "构建": "build",
    "运行时": "runtime",
    "资产": "asset",
    "中心": "center",
    "检索": "retrieval",
}


def _section7_tables() -> list[list[list[str]]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("## 7. 错误码"))
    end = next(i for i, l in enumerate(lines) if l.startswith("## 8. "))
    tables: list[list[list[str]]] = []
    current: list[list[str]] = []
    for line in lines[start : end + 1]:
        if line.startswith("|"):
            current.append([c.strip() for c in line.strip().strip("|").split("|")])
        elif current:
            tables.append(current)
            current = []
    return tables


def _parse_code_table() -> dict[str, str]:
    """码表 → {码: 分类（中文）}"""
    table = _section7_tables()[0]
    assert table[0] == ["分类", "码"]
    out: dict[str, str] = {}
    for category, codes in table[2:]:
        for code in re.findall(r"`(\w+)`", codes):
            assert code not in out, f"码表重复：{code}"
            out[code] = category
    return out


def _parse_retryable_table() -> tuple[dict[str, tuple[bool, set[str]]], tuple[bool, set[str]]]:
    """retryable/details 表 → ({码: (retryable, 键集合)}, 其余行)"""
    table = _section7_tables()[1]
    assert table[0] == ["码", "`retryable`", "`details` 键"]
    out: dict[str, tuple[bool, set[str]]] = {}
    default: tuple[bool, set[str]] | None = None
    for code_cell, retryable, details in table[2:]:
        assert retryable in ("`true`", "`false`"), retryable
        flag = retryable == "`true`"
        # 去掉全角括注（如 reason（multiple_editors/different_project）），再取反引号键
        keys = set()
        for token in re.findall(r"`([^`]+)`", re.sub(r"（[^（）]*）", "", details)):
            if token == "{}":
                continue
            keys.add(token[:-2] if token.endswith("[]") else token)
        if code_cell == "其余":
            assert default is None
            default = (flag, keys)
            continue
        for code in re.findall(r"`(\w+)`", code_cell):
            out[code] = (flag, keys)
    assert default is not None, "缺少“其余”行"
    return out, default


def test_error_codes_closed_with_retryable():
    categories = _parse_code_table()
    explicit, default_row = _parse_retryable_table()

    # 闭合：枚举 = 码表；retryable 表 + “其余”行覆盖全部码
    names = set(ErrorCode.__members__)
    assert names == set(categories)
    assert default_row == (False, set())
    assert set(explicit) <= names

    for name, cn in categories.items():
        code = ErrorCode[name]
        assert code.category == CATEGORY_CN[cn], name

    for name in names - set(explicit):
        assert retryable_for(name) is False, name
        assert details_keys_for(name) == frozenset(), name

    for name, (flag, keys) in explicit.items():
        code = ErrorCode[name]
        assert retryable_for(code) is flag, name
        assert details_keys_for(code) == frozenset(keys), name
        # 表中每个键都能构造；多出的键属实现缺陷 → ValueError
        RagError(code, details={k: None for k in keys})
        with pytest.raises(ValueError):
            RagError(code, details={k: None for k in keys} | {"unexpected": 1})

    # 每码有非空中文默认描述
    for code in ErrorCode:
        assert re.search(r"[\u4e00-\u9fff]", code.default_message), code.name

    # 未知码不能构造
    for bad in ("NOT_A_CODE", "", "invalid_request", "INVALID-REQUEST"):
        with pytest.raises(ValueError):
            RagError(bad)
        with pytest.raises(ValueError):
            retryable_for(bad)
        with pytest.raises(ValueError):
            details_keys_for(bad)
    with pytest.raises(TypeError):
        RagError(42)
    with pytest.raises(TypeError):
        RagError(None)


def test_retryable_rows_are_parsed_from_doc():
    """I-1/F-A：三码的可重试性来自 05 §7 表的显式行，不是硬编码常量。

    这里既断言实现（`retryable_for`），也断言文档表本身含该行（`code in explicit`）：
    把 05 §7 的对应行删掉，本测试即红——证明读的是文档而不是常量副本。
    与 04:208、08:116 的「`EDITOR_CLOSED` 信封 `retryable=true`」口径一致。
    """
    explicit, default_row = _parse_retryable_table()

    for name in ("EDITOR_CLOSED", "CENTER_BUSY", "CENTER_UNAVAILABLE"):
        assert name in explicit, f"{name} 必须在 05 §7 表中显式列出，否则不算解析所得"
        assert explicit[name] == (True, set()), name
        assert retryable_for(name) is True, name
        assert RagError(name).to_body()["retryable"] is True, name

    # 05:226 明文 BUILD_IN_PROGRESS 不可重试；请求/配置类同样不可重试
    for name in ("BUILD_IN_PROGRESS", "INVALID_REQUEST", "INVALID_CONFIG"):
        assert name in explicit, name
        assert explicit[name][0] is False, name
        assert retryable_for(name) is False, name
        assert RagError(name).to_body()["retryable"] is False, name

    # 三码 details 无允许键（表中写作 `{}`）
    for name in ("EDITOR_CLOSED", "CENTER_BUSY", "CENTER_UNAVAILABLE"):
        assert details_keys_for(name) == frozenset(), name
    assert default_row == (False, set())


def test_error_body_has_no_path_or_query():
    # 构造：str 或枚举成员等价；默认 message 为常量表描述；details 默认为空对象
    by_name = RagError("INVALID_REQUEST", details={"field": "limit"})
    by_enum = RagError(ErrorCode.INVALID_REQUEST, details={"field": "limit"})
    assert by_name.to_body() == by_enum.to_body() == {
        "code": "INVALID_REQUEST",
        "message": ErrorCode.INVALID_REQUEST.default_message,
        "retryable": False,
        "details": {"field": "limit"},
    }
    assert RagError(ErrorCode.CENTER_UNAVAILABLE).to_body() == {
        "code": "CENTER_UNAVAILABLE",
        "message": ErrorCode.CENTER_UNAVAILABLE.default_message,
        "retryable": True,
        "details": {},
    }
    assert RagError("EDITOR_DIRTY").retryable is True

    # 任意错误：错误体只有四个键，API 不自动加入路径、查询文本或其它内容
    for code in ErrorCode:
        body = RagError(code).to_body()
        assert set(body) == BODY_KEYS
        assert body["code"] == code.name
        assert body["retryable"] is retryable_for(code)
        assert body["details"] == {}
        assert RagError(code, message="m").to_body()["message"] == "m"

    # details 原样透传（不增补）；返回体是副本，改 body 不影响异常对象
    details = {"holder_pid": 1, "holder_started_at": 2}
    err = RagError("BUILD_IN_PROGRESS", details=details)
    body = err.to_body()
    assert body["details"] == details
    body["details"]["holder_pid"] = 999
    assert err.details == {"holder_pid": 1, "holder_started_at": 2}
    assert err.to_body() is not body

    # 序列化后不含路径或查询文本
    text = canonical.canonical_json(RagError("BUILD_IN_PROGRESS", details={"holder_pid": 1}).to_body())
    assert "\\" not in text and "/" not in text and "?" not in text

    # details 必须是对象，键必须是 str
    with pytest.raises(TypeError):
        RagError("INVALID_REQUEST", details=[("field", "x")])
    with pytest.raises(TypeError):
        RagError("INVALID_REQUEST", details={1: "x"})
