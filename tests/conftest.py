"""GPU canary 测试共享 fixture：模型会话内单例加载，压掉 transformers 噪音日志。"""

from __future__ import annotations

import pytest


@pytest.fixture(scope="session")
def embedding_model():
    import transformers.utils.logging as hf_logging

    hf_logging.set_verbosity_error()
    from unreal_rag.embed.model import EmbeddingModel

    return EmbeddingModel.load()


@pytest.fixture(scope="session")
def reranker_model():
    import transformers.utils.logging as hf_logging

    hf_logging.set_verbosity_error()
    from unreal_rag.rerank.model import RerankerModel

    return RerankerModel.load()
