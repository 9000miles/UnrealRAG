"""P1 环境准备脚本 2/2：把 bge-m3 的 pytorch_model.bin 转成 model.safetensors 并重建两份 manifest.json。

依赖 torch（须先装好）。转换前后逐张量比对，确保数值一致；转换成功后删除 .bin 以省盘。
用法：python/.venv/Scripts/python.exe scripts/p1/p1_convert_weights.py
"""

from __future__ import annotations

import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "python", "src"))

from unreal_rag.contracts.frozen import (  # noqa: E402
    EMBEDDING_MODEL,
    RERANKER_MODEL,
)
from unreal_rag.embed.artifacts import (  # noqa: E402
    MANIFEST_BASENAME,
    MANIFEST_SCHEMA,
    default_model_dir,
    manifest_entry_for,
)

WEIGHT_BASENAME = "model.safetensors"
SOURCE_BIN = "pytorch_model.bin"
PROVENANCE = "provenance.json"
# A.5：manifest.files 只列权重与 tokenizer/config，按文件名升序
_MANIFEST_SUFFIXES = (".safetensors", ".json", ".model", ".txt")


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for block in iter(lambda: fh.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def convert_embedding() -> None:
    import torch
    from safetensors.torch import save_file

    target = default_model_dir("embedding")
    src = os.path.join(target, SOURCE_BIN)
    dst = os.path.join(target, WEIGHT_BASENAME)
    if not os.path.isfile(src):
        raise SystemExit(f"MISSING_SOURCE {src}")

    print("[convert] loading state dict (weights_only=True)", flush=True)
    state = torch.load(src, map_location="cpu", weights_only=True)
    tensors = {}
    for key, value in state.items():
        if not hasattr(value, "dtype"):
            print(f"[convert] drop non-tensor entry {key}: {type(value).__name__}", flush=True)
            continue
        tensors[key] = value.contiguous().clone()
    print(f"[convert] tensors={len(tensors)}", flush=True)

    save_file(tensors, dst, metadata={"format": "pt"})

    from safetensors.torch import load_file

    round_trip = load_file(dst)
    if set(round_trip) != set(tensors):
        raise SystemExit("CONVERT_KEY_MISMATCH")
    for key in tensors:
        if not torch.equal(round_trip[key], tensors[key]):
            raise SystemExit(f"CONVERT_VALUE_MISMATCH {key}")
    print("[convert] bit-exact round-trip verified", flush=True)

    source_digest = sha256_file(src)
    source_bytes = os.path.getsize(src)
    os.remove(src)
    with open(os.path.join(target, PROVENANCE), "w", encoding="utf-8", newline="\n") as fh:
        json.dump(
            {
                "note": "bge-m3 冻结修订未发布 safetensors 权重；由 pytorch_model.bin 本地转换而来（逐张量比特一致校验）",
                "source_repo_id": EMBEDDING_MODEL["repo_id"],
                "source_revision": EMBEDDING_MODEL["revision"],
                "source_file": SOURCE_BIN,
                "source_sha256": source_digest,
                "source_bytes": source_bytes,
                "converted_to": WEIGHT_BASENAME,
            },
            fh,
            ensure_ascii=False,
            indent=2,
        )
        fh.write("\n")
    print(f"[convert] done source_sha256={source_digest}", flush=True)


def rebuild_manifest(role: str, repo_id: str, revision: str) -> None:
    target = default_model_dir(role)
    entries = []
    for name in sorted(os.listdir(target)):
        path = os.path.join(target, name)
        if not os.path.isfile(path) or name in (MANIFEST_BASENAME, PROVENANCE):
            continue
        if not name.endswith(_MANIFEST_SUFFIXES):
            continue
        entry = manifest_entry_for(name, path)
        if entry is not None:
            entries.append(entry)
    if not any(entry["name"] == WEIGHT_BASENAME for entry in entries):
        raise SystemExit(f"MANIFEST_BLOCKED {role}: 缺少 {WEIGHT_BASENAME}")
    manifest = {
        "schema": MANIFEST_SCHEMA,
        "repo_id": repo_id,
        "revision": revision,
        "files": entries,
    }
    tmp = os.path.join(target, MANIFEST_BASENAME + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
        fh.write("\n")
    os.replace(tmp, os.path.join(target, MANIFEST_BASENAME))
    total = sum(entry["bytes"] for entry in entries)
    print(f"[manifest] {role}: files={len(entries)} bytes={total}", flush=True)
    for entry in entries:
        print(f"  {entry['bytes']:>13}  {entry['sha256'][:12]}  {entry['name']}", flush=True)


if __name__ == "__main__":
    if "--skip-convert" not in sys.argv:
        convert_embedding()
    rebuild_manifest("embedding", EMBEDDING_MODEL["repo_id"], EMBEDDING_MODEL["revision"])
    rebuild_manifest("reranker", RERANKER_MODEL["repo_id"], RERANKER_MODEL["revision"])
    print("[done]", flush=True)
