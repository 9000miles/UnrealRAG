"""嵌入模型加载与编码（08 附录 A.5，embedding@1.0.0）。

契约：`BAAI/bge-m3`、维度 1024、CLS 池化、L2 归一化、最大 8192 token、
无查询/文档前缀、fp16 常驻显存。批大小取冻结 `embed_batch`。
GPU 与工件摘要门槛不满足 → `RUNTIME_NOT_READY`（见 `embed.gpu` / `embed.artifacts`）。
禁止任何 CPU 回退分支。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN
from unreal_rag.embed.artifacts import default_model_dir, verify_manifest
from unreal_rag.embed.gpu import require_gpu

__all__ = ["EMBEDDING_CONTRACT_ID", "EmbeddingModel"]

EMBEDDING_CONTRACT_ID = "embedding@1.0.0"


class EmbeddingModel:
    """bge-m3 稠密编码器（GPU fp16 常驻）。"""

    def __init__(self, tokenizer, model, device: str) -> None:
        self._tokenizer = tokenizer
        self._model = model
        self._device = device
        contract = FROZEN[EMBEDDING_CONTRACT_ID]
        self.dim = int(contract["dim"])
        self._max_tokens = int(contract["max_tokens"])
        self._batch = int(FROZEN["embed_batch"])

    @classmethod
    def load(cls, dir: str | None = None) -> "EmbeddingModel":
        """加载冻结工件：先 GPU 门槛与 manifest 摘要校验，再 fp16 上卡常驻。"""
        # M-1: require_gpu() 在 import torch 之前调用，torch 缺失时走 RUNTIME_NOT_READY 而非 ModuleNotFoundError
        info = require_gpu()

        import torch
        from transformers import AutoModel, AutoTokenizer

        contract = FROZEN[EMBEDDING_CONTRACT_ID]
        # 契约校验放在加载期一次完成（`python -O` 下 assert 会静默失效）
        if contract["query_prefix"] is not None or contract["document_prefix"] is not None:
            raise RagError(ErrorCode.RUNTIME_NOT_READY, "冻结嵌入契约含前缀，与本实现不符")
        # fp16 常驻是冻结值 inference_dtype 的实现，非冻结值显式失败
        if FROZEN["inference_dtype"] != "float16":
            raise RagError(ErrorCode.RUNTIME_NOT_READY, "冻结推理 dtype 与本实现不符")

        target = dir if dir is not None else default_model_dir("embedding")
        verify_manifest(target)

        device = "cuda:0"
        tokenizer = AutoTokenizer.from_pretrained(target)
        model = AutoModel.from_pretrained(target, dtype=torch.float16)
        model.to(device).eval()
        del info  # 门槛已通过；设备名等不进日志
        return cls(tokenizer, model, device)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """(N, dim) float16，CLS 池化后 L2 归一；超长按 max_tokens 截断。"""
        import torch

        # M-3: str 入参显式拒绝（单条请走 encode_query），防止逐字符切分静默产出错误结果
        if isinstance(texts, str):
            raise RagError(
                ErrorCode.INVALID_REQUEST,
                "encode 不接受单个 str，请传入序列或调用 encode_query",
                details={"field": "texts"},
            )
        if not isinstance(texts, Sequence):
            texts = list(texts)
        out = np.zeros((len(texts), self.dim), dtype=np.float16)
        for start in range(0, len(texts), self._batch):
            batch = list(texts[start : start + self._batch])
            encoded = self._tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=self._max_tokens,
                return_tensors="pt",
            )
            encoded = {k: v.to(self._device) for k, v in encoded.items()}
            with torch.no_grad():
                hidden = self._model(**encoded).last_hidden_state
            vectors = hidden[:, 0, :].to(torch.float32)  # CLS 池化
            norms = vectors.norm(dim=1, keepdim=True).clamp_min(1e-12)  # l2 归一
            out[start : start + len(batch)] = (vectors / norms).cpu().numpy().astype(np.float16)
        return out

    def encode_query(self, text: str) -> np.ndarray:
        """查询编码：契约规定无查询前缀（加载期已校验），与 `encode` 单条结果一致。"""
        return self.encode([text])[0]
