"""T1-01 / T1-02：规范 JSON（08 附录 A 之外的基础契约，按实施计划 P1 实施要点）。"""

import pytest

from unreal_rag.contracts import canonical


def test_canonical_json_sorts_keys_by_codepoint():
    assert canonical.canonical_json({"b": 1, "a": "é"}) == '{"a":"é","b":1}'

    # 码位升序：大写 < 小写 < 拉丁扩展 < CJK；嵌套对象同样排序
    obj = {"中": 1, "z": 2, "é": 3, "Z": 4, "nested": {"β": 1, "a": 2}}
    assert canonical.canonical_json(obj) == '{"Z":4,"nested":{"a":2,"β":1},"z":2,"é":3,"中":1}'

    # 紧凑分隔符：列表与对象内没有空格
    assert canonical.canonical_json({"a": [1, 2], "b": {"c": None}}) == '{"a":[1,2],"b":{"c":null}}'

    # UTF-8 无 BOM
    data = canonical.canonical_bytes({"a": "é"})
    assert isinstance(data, bytes)
    assert not data.startswith(b"\xef\xbb\xbf")
    assert data == '{"a":"é"}'.encode("utf-8")
    assert data.decode("utf-8") == canonical.canonical_json({"a": "é"})


def test_canonical_float_shortest_roundtrip():
    assert canonical.canonical_json({"v": 1.0}) == '{"v":1.0}'
    assert canonical.canonical_json(0.1 + 0.2) == "0.30000000000000004"
    assert canonical.canonical_json([1e-7, 1e21, -0.0]) == "[1e-07,1e+21,-0.0]"
    for v in (1.0, 0.1 + 0.2, 1e-7, 3.14159, -0.0):
        assert float(canonical.canonical_json(v)) == v


def test_canonical_rejects_nan_inf_and_non_string_keys():
    # allow_nan=False：NaN/Inf 拒绝
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValueError):
            canonical.canonical_json({"v": bad})

    # 键必须是 str：混合键类型拒绝（避免 1 与 "1" 规范化后碰撞）
    with pytest.raises(TypeError):
        canonical.canonical_json({"a": 1, 1: 2})
    with pytest.raises(TypeError):
        canonical.canonical_json({"a": {None: 1}})
    with pytest.raises(TypeError):
        canonical.canonical_json({b"a": 1})
    # 元组按数组序列化是合法的，不在此拒绝
    assert canonical.canonical_json({"a": (1, 2)}) == '{"a":[1,2]}'
