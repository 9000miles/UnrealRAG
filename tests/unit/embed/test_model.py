"""T1-27：嵌入模型 canary（08 附录 A.5，embedding@1.0.0）。"""

from __future__ import annotations

import datetime as dt
import json
import os
import sys

import numpy as np
import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN

GOLDEN_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "golden", "embedding_reference.json")

FIXED_INPUTS = [
    "Unreal Engine 中 AActor::Tick 的作用是什么？",
    "void AActor::Tick(float DeltaTime) { Super::Tick(DeltaTime); }",
]


def test_load_without_torch_raises_runtime_not_ready(monkeypatch):
    """M-1：torch 不可用时 load() 抛 RagError(RUNTIME_NOT_READY)，而非 ModuleNotFoundError。"""
    monkeypatch.setitem(sys.modules, "torch", None)
    from unreal_rag.embed.model import EmbeddingModel

    with pytest.raises(RagError) as excinfo:
        EmbeddingModel.load()
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


@pytest.mark.gpu
def test_encode_rejects_bare_str(embedding_model):
    """M-3：encode(str) 抛出 INVALID_REQUEST，而非静默逐字符切分。"""
    with pytest.raises(RagError) as excinfo:
        embedding_model.encode("单条字符串")
    assert excinfo.value.code is ErrorCode.INVALID_REQUEST


@pytest.mark.gpu
def test_embedding_canary(embedding_model):
    contract = FROZEN["embedding@1.0.0"]
    model = embedding_model
    assert model.dim == contract["dim"]

    vecs = model.encode(FIXED_INPUTS)
    assert vecs.shape == (len(FIXED_INPUTS), contract["dim"])
    assert vecs.dtype == np.float16
    norms = np.linalg.norm(vecs.astype(np.float64), axis=1)
    assert np.all(np.abs(norms - 1.0) < 1e-3)

    # 无前缀契约：encode_query 与 encode 单条结果近似一致。
    # 批内填充长度不同会让 fp16 归约顺序产生末位差异（契约允许），故用余弦而非逐位比较。
    qvec = model.encode_query(FIXED_INPUTS[0])
    assert qvec.dtype == np.float16
    cos = _cosine(qvec.astype(np.float64), vecs[0].astype(np.float64))
    assert cos > 0.9999

    # golden 对照（float64 计算余弦）
    golden = _load_golden()
    if golden is None:
        _write_golden(vecs)
        pytest.skip("golden 首次生成：第二次运行起必须对照")

    assert golden["model"] == FROZEN["embedding_model"]["repo_id"]
    assert golden["revision"] == FROZEN["embedding_model"]["revision"]
    ref = np.asarray(golden["vectors"], dtype=np.float64)
    assert ref.shape == vecs.shape
    got = vecs.astype(np.float64)
    for i in range(ref.shape[0]):
        cos = _cosine(ref[i], got[i])
        assert cos > 0.999


def _cosine(a: "np.ndarray", b: "np.ndarray") -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def _load_golden():
    if not os.path.isfile(GOLDEN_PATH):
        return None
    with open(GOLDEN_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_golden(vecs):
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    payload = {
        "schema": "unreal-rag.embedding-golden/1",
        "model": FROZEN["embedding_model"]["repo_id"],
        "revision": FROZEN["embedding_model"]["revision"],
        "created_at": now,
        "inputs": FIXED_INPUTS,
        "dtype": "float32",
        "vectors": vecs.astype(np.float32).tolist(),
    }
    os.makedirs(os.path.dirname(GOLDEN_PATH), exist_ok=True)
    with open(GOLDEN_PATH, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=1)


@pytest.mark.gpu
def test_encode_batching_and_truncation(embedding_model):
    contract = FROZEN["embedding@1.0.0"]
    batch = FROZEN["embed_batch"]
    texts = ["hello world 测试"] * (batch + 1)
    a = embedding_model.encode(texts)
    assert a.shape == (len(texts), contract["dim"])
    # 批间一致：同文本在不同批量下应给出近似一致向量。
    # 填充虽一致，但 fp16 GEMM 核选择随批量变化，逐位比较在真机上会 flake，用余弦锁定。
    single = embedding_model.encode([texts[0]])
    cos = _cosine(single[0].astype(np.float64), a[0].astype(np.float64))
    assert cos > 0.9999
    # M-6：超长输入按 max_tokens 截断。
    # 证明一：模型的截断上限来自冻结契约（若 _max_tokens 被改成别的数字则变红）。
    assert embedding_model._max_tokens == contract["max_tokens"]
    long_text = "AActor Tick " * 6000
    # 证明二：该输入确实超出截断上限（否则截断测试是空断言）。
    raw_len = len(embedding_model._tokenizer(long_text, truncation=False)["input_ids"])
    assert raw_len > contract["max_tokens"]
    v = embedding_model.encode([long_text])
    assert v.shape == (1, contract["dim"])
