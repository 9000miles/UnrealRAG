"""重排模型加载与打分（08 附录 A.5，reranker@1.0.0）。

契约：输入 `(query, candidate.content)` 对、fp16、最大 512 token（超长截断）、
输出 sigmoid 前 logits 作为 `score`、不归一化。
bge-reranker-v2-m3 为 Cross-Encoder
（`XLMRobertaForSequenceClassification`，单标签分类头 `num_labels=1`）：
`score = logits[:, 0]`（sigmoid 前、单调于官方概率）。
GPU 与工件摘要门槛不满足 → `RUNTIME_NOT_READY`。禁止任何 CPU 回退分支。
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN
from unreal_rag.embed.artifacts import default_model_dir, verify_manifest
from unreal_rag.embed.gpu import require_gpu

__all__ = ["RERANKER_CONTRACT_ID", "RerankerModel"]

RERANKER_CONTRACT_ID = "reranker@1.0.0"


class RerankerModel:
    """bge-reranker-v2-m3 点对点 Cross-Encoder 打分器（GPU fp16 常驻）。"""

    def __init__(self, tokenizer, model, device: str) -> None:
        self._tokenizer = tokenizer
        self._model = model
        self._device = device
        contract = FROZEN[RERANKER_CONTRACT_ID]
        self._max_tokens = int(contract["max_tokens"])
        self._batch = int(FROZEN["rerank_batch"])

    @classmethod
    def load(cls, dir: str | None = None) -> "RerankerModel":
        """加载冻结工件：先 GPU 门槛与 manifest 摘要校验，再 fp16 上卡常驻。"""
        # M-1: require_gpu() 在 import torch 之前调用，torch 缺失时走 RUNTIME_NOT_READY 而非 ModuleNotFoundError
        require_gpu()

        import torch
        from transformers import AutoModelForSequenceClassification, AutoTokenizer

        # fp16 常驻是冻结值 inference_dtype 的实现，非冻结值显式失败
        if FROZEN["inference_dtype"] != "float16":
            raise RagError(ErrorCode.RUNTIME_NOT_READY, "冻结推理 dtype 与本实现不符")

        target = dir if dir is not None else default_model_dir("reranker")
        verify_manifest(target)

        device = "cuda:0"
        tokenizer = AutoTokenizer.from_pretrained(target)
        model = AutoModelForSequenceClassification.from_pretrained(
            target, num_labels=1, dtype=torch.float16
        )
        model.to(device).eval()
        return cls(tokenizer, model, device)

    def score(self, query: str, passages: Sequence[str]) -> np.ndarray:
        """按对打分：float32 sigmoid 前单 logit，(query, passage) 成对编码，超长截断，不归一化。"""
        import torch

        passages = list(passages)
        out = np.zeros((len(passages),), dtype=np.float32)
        for start in range(0, len(passages), self._batch):
            batch = passages[start : start + self._batch]
            # 契约输入：(query, candidate.content) 对，交给 tokenizer 成对编码
            encoded = self._tokenizer(
                [query] * len(batch),
                batch,
                padding=True,
                truncation=True,
                max_length=self._max_tokens,
                return_tensors="pt",
            )
            encoded = {k: v.to(self._device) for k, v in encoded.items()}
            with torch.no_grad():
                logits = self._model(**encoded).logits
            values = logits[:, 0].to(torch.float32).cpu().numpy()
            out[start : start + len(batch)] = values
        return out
