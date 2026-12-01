"""T1-28：重排模型 canary（08 附录 A.5，reranker@1.0.0）。"""

from __future__ import annotations

import pathlib
import time

import numpy as np
import pytest

from unreal_rag.contracts.frozen import FROZEN

QUERY = "如何绑定蓝图事件？"
POSITIVE = "Blueprint Event Bind 与 UFUNCTION(BlueprintCallable) 的用法"
NEGATIVE = "渲染管线中的 Nanite 网格体实例化"

RERANK_MODEL_SRC = (
    pathlib.Path(__file__).resolve().parents[3]
    / "python"
    / "src"
    / "unreal_rag"
    / "rerank"
    / "model.py"
)


def test_cross_encoder_architecture_static_guard():
    """冻结工件是 XLMRobertaForSequenceClassification Cross-Encoder。

    源码不得再出现生成式（causal LM / yes-no 词元）路线字样，
    防止后续阶段被“生成式重排”说法带偏（非 gpu 静态断言）。
    """
    text = RERANK_MODEL_SRC.read_text(encoding="utf-8")
    for forbidden in (
        "CausalLM",
        '"Yes"',
        "'Yes'",
        '"No"',
        "'No'",
        "yes_id",
        "no_id",
        "_INSTRUCTION",
        "<Query>:",
        "<Document>:",
    ):
        assert forbidden not in text, f"重排源码残留生成式路线字样（{forbidden}）"
    assert "AutoModelForSequenceClassification" in text


@pytest.mark.gpu
def test_reranker_canary(reranker_model):
    scores = reranker_model.score(QUERY, [POSITIVE, NEGATIVE])
    assert scores.shape == (2,)
    assert scores.dtype == np.float32
    assert scores[0] > scores[1]


@pytest.mark.gpu
def test_reranker_50_pairs_under_1s(reranker_model):
    batch = FROZEN["rerank_batch"]
    passages = [POSITIVE, NEGATIVE] * (batch // 2)
    assert len(passages) == batch

    # 预热一批，再对 50 对计时
    reranker_model.score(QUERY, passages)
    t0 = time.perf_counter()
    out = reranker_model.score(QUERY, passages)
    elapsed = time.perf_counter() - t0
    assert out.shape == (batch,)
    assert elapsed < 1.0


@pytest.mark.gpu
def test_reranker_truncation_and_no_normalize(reranker_model):
    long_doc = "Nanite " * 4000
    s = reranker_model.score(QUERY, [long_doc, POSITIVE])
    assert s.shape == (2,)
    assert np.isfinite(s).all()
    # score 为 sigmoid 前 logits：不受 [0,1] 约束（不归一化断言在 canary 值域之外验证）
    assert s[1] > s[0]
