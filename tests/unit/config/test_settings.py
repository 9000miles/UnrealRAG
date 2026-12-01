"""P1 用户设置（02 §3.2）：T1-25。

测试先行：本文件先于 `unreal_rag.config.settings` 实现编写。
所有读写经 `load_settings(path=…)` 注入，绝不触碰本机 %LOCALAPPDATA%。
"""

from __future__ import annotations

import os

import yaml
import pytest

from unreal_rag.contracts import frozen
from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.config import settings as st


def _write_settings(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")


def test_settings_schema(tmp_path):
    full = {
        "schema_version": 1,
        "runtime": {"python": "system", "compute": "cuda"},
        "center": {"origin": "http://host:8010", "query_text_policy": "allow_text"},
        "text_sync": {"watch": False},
        "hosts": {"claude-code": "C:/Users/u/.claude.json"},
    }
    path = tmp_path / "settings.yaml"
    _write_settings(path, full)
    s = st.load_settings(str(path))
    assert s.schema_version == 1
    assert s.runtime_python == "system"
    assert s.runtime_compute == "cuda"
    assert s.center.origin == "http://host:8010"
    assert s.center.query_text_policy == "allow_text"
    assert s.text_sync_watch is False
    assert s.hosts == {"claude-code": "C:/Users/u/.claude.json"}

    # compute: cpu → INVALID_CONFIG
    _write_settings(path, {**full, "runtime": {"python": "managed", "compute": "cpu"}})
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 未知键 → INVALID_CONFIG
    _write_settings(path, {**full, "telemetry": True})
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # hosts 未知适配器名 → INVALID_CONFIG
    _write_settings(path, {**full, "hosts": {"vscode": "/x"}})
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 中心 origin 非法形式 → INVALID_CONFIG
    _write_settings(
        path, {**full, "center": {"origin": "ftp://x", "query_text_policy": "vector_only"}}
    )
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG


def test_settings_absent_uses_defaults(tmp_path):
    path = tmp_path / "missing" / "settings.yaml"
    s = st.load_settings(str(path))
    assert s.schema_version == 1
    assert s.runtime_python == "managed"
    assert s.runtime_compute == "cuda"
    assert s.center.origin is None
    assert s.center.query_text_policy == "vector_only"
    assert s.text_sync_watch is True
    assert s.hosts == {}
    # 不创建文件
    assert not os.path.exists(str(path))


def test_settings_sets_derived_from_frozen():
    """修复项 1：宿主集合与 compute 值必须由 frozen 派生，不得硬编码字面量。"""
    assert st._ALLOWED_HOSTS == frozenset(frozen.FROZEN["host_config_paths"])
    assert st._COMPUTE_MODES == frozenset({frozen.FROZEN["compute"]})


def test_settings_accepts_frozen_derived_values(tmp_path):
    """行为面：frozen 的 compute 值与全部宿主键可被加载；默认值同样取自 frozen。"""
    path = tmp_path / "settings.yaml"
    hosts = {k: "C:/users/u/mcp.json" for k in frozen.FROZEN["host_config_paths"]}
    _write_settings(
        path,
        {"runtime": {"python": "managed", "compute": frozen.FROZEN["compute"]}, "hosts": hosts},
    )
    s = st.load_settings(str(path))
    assert s.runtime_compute == frozen.FROZEN["compute"]
    assert set(s.hosts) == frozenset(frozen.FROZEN["host_config_paths"])
    absent = st.load_settings(str(tmp_path / "missing.yaml"))
    assert absent.runtime_compute == frozen.FROZEN["compute"]


def test_settings_non_utf8_raises_invalid_config(tmp_path):
    """修复项 2：GBK 存的 settings.yaml → RagError(INVALID_CONFIG)，reason 固定、无内容/路径泄漏。"""
    path = tmp_path / "settings.yaml"
    path.write_bytes("# 中文注释：用户设置\ntext_sync:\n  watch: true\n".encode("gbk"))
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    assert exc.value.details["reason"] == "encoding"
    assert str(tmp_path) not in str(exc.value.to_body())


def test_settings_path_is_directory(tmp_path):
    """顺手修：settings.yaml 路径是目录 → INVALID_CONFIG（not_a_file）。"""
    d = tmp_path / "settings.yaml"
    d.mkdir()
    with pytest.raises(RagError) as exc:
        st.load_settings(str(d))
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    assert exc.value.details["reason"] == "not_a_file"


def test_settings_unknown_key_reason_truncated(tmp_path):
    """顺手修：reason 回显未知键名截断到 64 字符。"""
    path = tmp_path / "settings.yaml"
    _write_settings(path, {"k" * 100: True})
    with pytest.raises(RagError) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    reason = exc.value.details["reason"]
    assert "k" * 64 in reason
    assert "k" * 65 not in reason
