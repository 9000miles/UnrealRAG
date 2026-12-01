"""T1-30：无 CPU 回退静态断言（01 不变量、08 附录 A.7 compute=cuda）。"""

from __future__ import annotations

import pathlib

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError

SRC_ROOT = pathlib.Path(__file__).resolve().parents[3] / "python" / "src" / "unreal_rag"

FORBIDDEN = (
    'device="cpu"',
    "device='cpu'",
    'map_location="cpu"',
    "map_location='cpu'",
    "cpu_only",
    "use_cpu",
)


def _module_sources():
    for pkg in ("embed", "rerank"):
        for py in sorted((SRC_ROOT / pkg).rglob("*.py")):
            yield py


def test_no_cpu_literals_in_sources():
    checked: set[str] = set()
    for py in _module_sources():
        text = py.read_text(encoding="utf-8")
        for token in FORBIDDEN:
            assert token not in text, f"源码包含被禁止的 CPU 回退字面量（{token}）"
        checked.add(f"{py.parent.name}/{py.name}")
    # 覆盖性断言：四个实现模块必须全部被扫描到，防止少扫一个包也“通过”
    assert {
        "embed/__init__.py",
        "embed/artifacts.py",
        "embed/gpu.py",
        "embed/model.py",
        "rerank/__init__.py",
        "rerank/model.py",
    } <= checked


def test_require_gpu_raises_when_cuda_missing(monkeypatch):
    from unreal_rag.embed import gpu

    monkeypatch.setattr(gpu, "is_cuda_available", lambda: False)
    with pytest.raises(RagError) as excinfo:
        gpu.require_gpu()
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY
