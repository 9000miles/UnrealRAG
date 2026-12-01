"""P1 用户设置（02 §3.2）：T1-25。

测试先行：本文件先于 `unreal_rag.config.settings` 实现编写。
所有读写经 `load_settings(path=…)` 注入，绝不触碰本机 %LOCALAPPDATA%。
"""

from __future__ import annotations

import os

import yaml
import pytest

from unreal_rag.contracts.errors import ErrorCode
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
    with pytest.raises(Exception) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 未知键 → INVALID_CONFIG
    _write_settings(path, {**full, "telemetry": True})
    with pytest.raises(Exception) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # hosts 未知适配器名 → INVALID_CONFIG
    _write_settings(path, {**full, "hosts": {"vscode": "/x"}})
    with pytest.raises(Exception) as exc:
        st.load_settings(str(path))
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 中心 origin 非法形式 → INVALID_CONFIG
    _write_settings(
        path, {**full, "center": {"origin": "ftp://x", "query_text_policy": "vector_only"}}
    )
    with pytest.raises(Exception) as exc:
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
