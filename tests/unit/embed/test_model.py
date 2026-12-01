"""T1-27：嵌入模型 canary（08 附录 A.5，embedding@1.0.0）。

golden 对照的纪律（复审 M-1）：`tests/golden/embedding_reference.json` 缺失即失败，
不再「首跑生成 + skip」；重生成只在显式设置 `UNREAL_RAG_REGENERATE_GOLDEN=1` 时发生。
"""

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
GOLDEN_REGEN_ENV = "UNREAL_RAG_REGENERATE_GOLDEN"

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

    # golden 对照（float64 计算余弦）：缺失即失败，不自举
    if os.environ.get(GOLDEN_REGEN_ENV) == "1":
        _write_golden(vecs)
        pytest.skip(f"已按显式授权（{GOLDEN_REGEN_ENV}=1）重生成 golden：本次不对照")
    _assert_matches_golden(vecs)


def _cosine(a: "np.ndarray", b: "np.ndarray") -> float:
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def _assert_matches_golden(vecs) -> None:
    """canary 的 golden 分支：读盘 + 逐条余弦对照（缺文件即失败，绝不首跑自举）。"""
    golden = _load_golden()
    assert golden["model"] == FROZEN["embedding_model"]["repo_id"]
    assert golden["revision"] == FROZEN["embedding_model"]["revision"]
    ref = np.asarray(golden["vectors"], dtype=np.float64)
    assert ref.shape == vecs.shape
    got = vecs.astype(np.float64)
    for i in range(ref.shape[0]):
        cos = _cosine(ref[i], got[i])
        assert cos > 0.999


def _load_golden():
    """golden 缺失 → 用例失败（复审 M-1）。

    旧实现在文件缺失时「生成 + skip」一轮：删掉库内 golden 工件就能让 canary
    静默转绿一次，P8 全量回归时这层保护等于没有。重写只允许显式环境变量触发。
    """
    if not os.path.isfile(GOLDEN_PATH):
        pytest.fail(
            "golden 工件缺失，需显式重生成（仅当 "
            f"{GOLDEN_REGEN_ENV}=1 时才会写盘；默认永不自举）"
        )
    with open(GOLDEN_PATH, "r", encoding="utf-8") as fh:
        return json.load(fh)


def _write_golden(vecs):
    """显式重生成入口：必须 `UNREAL_RAG_REGENERATE_GOLDEN=1` 才生效。"""
    if os.environ.get(GOLDEN_REGEN_ENV) != "1":
        raise AssertionError(
            f"golden 写出未授权：重生成必须显式设置 {GOLDEN_REGEN_ENV}=1"
        )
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


def test_missing_golden_fails_and_never_self_bootstraps(monkeypatch, tmp_path):
    """复审 M-1：golden 缺失时 canary 必须红，且默认永不自举写盘。

    用 monkeypatch 把 `GOLDEN_PATH` 指到不存在的文件，不动库内工件。
    """
    mod = sys.modules[__name__]
    missing = tmp_path / "golden" / "embedding_reference.json"
    monkeypatch.setattr(mod, "GOLDEN_PATH", str(missing))
    monkeypatch.delenv(mod.GOLDEN_REGEN_ENV, raising=False)
    vectors = np.zeros((len(FIXED_INPUTS), 8), dtype=np.float16)

    with pytest.raises(pytest.fail.Exception):
        mod._assert_matches_golden(vectors)
    assert not missing.exists(), "缺失 golden 时默认路径绝不写盘（不得自举）"
    with pytest.raises(AssertionError):
        mod._write_golden(vectors)
    assert not missing.exists(), "未显式授权时 _write_golden 必须拒绝写盘"


def test_golden_regen_entry_requires_explicit_env(monkeypatch, tmp_path):
    """重生成入口只在显式环境变量下生效，写出内容与库内 golden 同构。"""
    mod = sys.modules[__name__]
    target = tmp_path / "golden" / "embedding_reference.json"
    monkeypatch.setattr(mod, "GOLDEN_PATH", str(target))
    vectors = np.zeros((len(FIXED_INPUTS), 8), dtype=np.float16)

    monkeypatch.setenv(mod.GOLDEN_REGEN_ENV, "1")
    mod._write_golden(vectors)
    assert target.is_file()
    payload = mod._load_golden()
    assert payload["schema"] == "unreal-rag.embedding-golden/1"
    assert payload["model"] == FROZEN["embedding_model"]["repo_id"]
    assert payload["revision"] == FROZEN["embedding_model"]["revision"]
    assert np.asarray(payload["vectors"]).shape == vectors.shape

    monkeypatch.setenv(mod.GOLDEN_REGEN_ENV, "0")
    with pytest.raises(AssertionError):
        mod._write_golden(vectors)
