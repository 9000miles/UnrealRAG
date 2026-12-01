"""P1 环境准备脚本 1/2：从 hf-mirror 下载两个冻结修订的必需文件。

按显式文件名逐个 hf_hub_download（避免 snapshot_download 在仓库不可达时静默返回已有目录）。
每个文件下载后校验存在且非空，否则非零退出。权重转换见 p1_convert_weights.py。
用法：python/.venv/Scripts/python.exe scripts/p1/p1_fetch_models.py
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "python", "src"))

from unreal_rag.contracts.frozen import (  # noqa: E402
    EMBEDDING_MODEL,
    RERANKER_MODEL,
)
from unreal_rag.embed.artifacts import default_model_dir  # noqa: E402

# A.5 manifest 口径：权重 + tokenizer/config（顶层文件）
FILES = {
    "embedding": (
        EMBEDDING_MODEL,
        [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "sentencepiece.bpe.model",
            "modules.json",
            "pytorch_model.bin",
        ],
    ),
    "reranker": (
        RERANKER_MODEL,
        [
            "config.json",
            "tokenizer.json",
            "tokenizer_config.json",
            "special_tokens_map.json",
            "sentencepiece.bpe.model",
            "model.safetensors",
        ],
    ),
}


def main() -> None:
    from huggingface_hub import hf_hub_download

    for role, (model, names) in FILES.items():
        target = default_model_dir(role)
        os.makedirs(target, exist_ok=True)
        for name in names:
            path = hf_hub_download(
                repo_id=model["repo_id"],
                revision=model["revision"],
                filename=name,
                local_dir=target,
            )
            size = os.path.getsize(path)
            if size <= 0:
                raise SystemExit(f"EMPTY_FILE {role}/{name}")
            print(f"[fetch] {role} {name} bytes={size}", flush=True)
    print("[done] downloads complete", flush=True)


if __name__ == "__main__":
    main()
