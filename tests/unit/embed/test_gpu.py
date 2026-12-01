"""T1-26：GPU 后端探测与门槛（08 附录 A.5/A.7）。"""

from __future__ import annotations

import sys
import types

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN


def test_is_cuda_available_false_without_torch(monkeypatch):
    """torch 缺失（ImportError）时返回 False 而非抛异常。"""
    from unreal_rag.embed import gpu

    # sys.modules 中的 None 使 `import torch` 抛 ImportError
    monkeypatch.setitem(sys.modules, "torch", None)
    assert gpu.is_cuda_available() is False
    assert gpu.probe() is None


def test_is_cuda_available_false_on_runtime_error(monkeypatch):
    """M-7：CUDA 初始化期 RuntimeError（如驱动故障）时 is_cuda_available() 返回 False，而非裸抛。"""
    from unreal_rag.embed import gpu

    def _raise_runtime() -> bool:
        raise RuntimeError("CUDA driver initialization failure")

    fake_cuda = types.ModuleType("torch.cuda")
    fake_cuda.is_available = _raise_runtime
    fake_torch = types.ModuleType("torch")
    fake_torch.cuda = fake_cuda
    monkeypatch.setitem(sys.modules, "torch", fake_torch)
    assert gpu.is_cuda_available() is False


@pytest.mark.gpu
def test_gpu_backend_loads(monkeypatch):
    from unreal_rag.embed import gpu

    info = gpu.require_gpu()
    assert isinstance(info, gpu.GpuInfo)
    assert info.name  # 设备名非空
    assert info.total_memory_bytes >= FROZEN["vram_min_bytes"]
    # torch 主.次版本 = 冻结 inference_backend.torch（附录 A.5：PyTorch 2.11 + cu128）
    assert info.torch_version.startswith(FROZEN["inference_backend"]["torch"] + ".")
    assert info.cuda_version
    assert info.driver_version

    # CUDA 不可用 → RUNTIME_NOT_READY（monkeypatch 子用例，不依赖真 GPU）
    monkeypatch.setattr(gpu, "is_cuda_available", lambda: False)
    with pytest.raises(RagError) as excinfo:
        gpu.require_gpu()
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


@pytest.mark.gpu
def test_probe_returns_gpu_info():
    from unreal_rag.embed import gpu

    info = gpu.probe()
    assert info is not None
    assert info.total_memory_bytes >= FROZEN["vram_min_bytes"]


def test_probe_none_without_cuda(monkeypatch):
    from unreal_rag.embed import gpu

    monkeypatch.setattr(gpu, "is_cuda_available", lambda: False)
    assert gpu.probe() is None


@pytest.mark.parametrize(
    ("cuda_ok", "memory", "driver", "torch_ver"),
    [
        (False, 1 << 40, "999.99", "2.11.0"),  # 无 CUDA
        (True, FROZEN["vram_min_bytes"] - 1, "999.99", "2.11.0"),  # 显存不足
        (True, 1 << 40, "570.64", "2.11.0"),  # 驱动低于下限
        (True, 1 << 40, "560.00", "2.11.0"),  # 驱动低于下限（次版本更早）
        (True, 1 << 40, "999.99", "2.10.0"),  # torch 非冻结后端
    ],
)
def test_require_gpu_rejects_scenarios(monkeypatch, cuda_ok, memory, driver, torch_ver):
    from dataclasses import replace

    from unreal_rag.embed import gpu

    monkeypatch.setattr(gpu, "is_cuda_available", lambda: cuda_ok)
    ok_info = gpu.GpuInfo(
        name="fake",
        driver_version=driver,
        total_memory_bytes=memory,
        torch_version=torch_ver,
        cuda_version="12.8",
    )
    monkeypatch.setattr(gpu, "probe", lambda: None if not cuda_ok else replace(ok_info))
    with pytest.raises(RagError) as excinfo:
        gpu.require_gpu()
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


@pytest.mark.parametrize(
    ("driver", "expected"),
    [
        ("570.64", True),  # 低于下限
        ("570.65", False),  # 恰等于下限
        ("571.00", False),
        ("560.99", True),
        ("570", True),  # 缺次版本段：补零后 570.00 < 570.65
        ("570.65.02", False),  # 三段纯数字可解析
        ("R570.65", True),  # 带前缀字母段 → 不可解析 → 保守判定过旧
        ("570.65-rel", True),  # 带后缀字母段 → 不可解析 → 保守判定过旧
        ("", True),  # 空串
        ("   ", True),  # 纯空白
        ("not-a-version", True),  # 完全不可解析
    ],
)
def test_driver_less_than(driver, expected):
    from unreal_rag.embed.gpu import _driver_less_than

    assert _driver_less_than(driver, "570.65") is expected


@pytest.mark.gpu
def test_driver_less_than_real_machine_value_parses():
    """nvidia-smi/NVML 实际返回的驱动串必须可解析（不可解析会被保守拒绝）。"""
    from unreal_rag.embed.gpu import _driver_less_than, _system_driver_version

    driver = _system_driver_version()
    assert driver
    assert _driver_less_than(driver, FROZEN["nvidia_driver_min"]) is False
