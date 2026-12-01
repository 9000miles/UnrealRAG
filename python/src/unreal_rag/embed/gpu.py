"""GPU 推理后端探测（08 附录 A.5 `inference_backend`、A.7 `compute`/`windows`）。

首版仅 NVIDIA GPU + PyTorch cu128，无 CPU 路径（01 不变量）：
不可用 / 显存低于 `vram_min_bytes` / 驱动低于 `nvidia_driver_min` /
torch 非冻结后端 → `RagError(RUNTIME_NOT_READY)`。

`is_cuda_available()` 是唯一可用性判定入口，测试在此 monkeypatch。
错误信息不含路径与设备细节之外的敏感内容（日志纪律）。
"""

from __future__ import annotations

import ctypes
import subprocess
from dataclasses import dataclass

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN

__all__ = ["GpuInfo", "is_cuda_available", "probe", "require_gpu"]


@dataclass(frozen=True)
class GpuInfo:
    name: str
    driver_version: str
    total_memory_bytes: int
    torch_version: str
    cuda_version: str


def is_cuda_available() -> bool:
    """CUDA 是否可用（torch 唯一入口；无 torch / CUDA 初始化期错误 → False）。"""
    try:
        import torch
        return bool(torch.cuda.is_available())
    except (ImportError, RuntimeError):
        return False


def _driver_less_than(driver: str, minimum: str) -> bool:
    """点分数字版本比较；不可解析视为过旧（保守拒绝）。"""

    def parts(v: str) -> tuple[int, ...] | None:
        out: list[int] = []
        text = str(v).strip()
        if not text:
            return None
        for seg in text.split("."):
            # 段必须为纯数字：带前后缀（如 "R570.65"、"570.65-rel"）一律不可解析
            if not seg.isdigit():
                return None
            out.append(int(seg))
        return tuple(out) or None

    a, b = parts(driver), parts(minimum)
    if a is None or b is None:
        return True
    width = max(len(a), len(b))
    return a + (0,) * (width - len(a)) < b + (0,) * (width - len(b))


def _system_driver_version() -> str | None:
    """驱动版本：优先 NVML（torch 自带或系统 nvml），回退 nvidia-smi。"""
    for lib_name in ("nvml.dll", "nvml", "libnvidia-ml.so.1"):
        try:
            lib = getattr(ctypes.cdll, "LoadLibrary")(lib_name)
        except OSError:
            continue
        try:
            if lib.nvmlInit_v2() != 0:
                continue
            buf = ctypes.create_string_buffer(80)
            rc = lib.nvmlSystemGetDriverVersion(buf, ctypes.c_uint(80))
            if rc == 0:
                return buf.value.decode("ascii", "replace").strip() or None
        except (OSError, AttributeError):
            continue
        finally:
            try:
                lib.nvmlShutdown()
            except Exception:
                pass
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=driver_version", "--format=csv,noheader"],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode == 0:
        line = out.stdout.strip().splitlines()
        if line:
            return line[0].strip() or None
    return None


def probe() -> GpuInfo | None:
    """探测 GPU；无 CUDA → None。"""
    if not is_cuda_available():
        return None
    import torch

    props = torch.cuda.get_device_properties(0)
    driver = _system_driver_version() or ""
    return GpuInfo(
        name=torch.cuda.get_device_name(0),
        driver_version=driver,
        total_memory_bytes=int(getattr(props, "total_memory", 0)),
        torch_version=torch.__version__,
        cuda_version=torch.version.cuda or "",
    )


def require_gpu() -> GpuInfo:
    """GPU 硬门槛检查，全部通过才返回 `GpuInfo`；任一不满足 → `RUNTIME_NOT_READY`。"""
    info = probe()
    if info is None:
        raise RagError(ErrorCode.RUNTIME_NOT_READY, "CUDA 不可用：首版仅支持 NVIDIA GPU 推理，无 CPU 路径")

    if info.total_memory_bytes < FROZEN["vram_min_bytes"]:
        raise RagError(ErrorCode.RUNTIME_NOT_READY, "显存低于冻结下限")

    if _driver_less_than(info.driver_version, FROZEN["nvidia_driver_min"]):
        raise RagError(ErrorCode.RUNTIME_NOT_READY, "NVIDIA 驱动低于冻结下限或不可探测")

    if not info.torch_version.startswith(FROZEN["inference_backend"]["torch"] + "."):
        raise RagError(ErrorCode.RUNTIME_NOT_READY, "PyTorch 版本不符合冻结推理后端")

    return info
