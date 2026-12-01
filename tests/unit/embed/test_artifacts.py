"""T1-29：模型工件 manifest 与摘要校验（02 §3.2、08 附录 A.5）。"""

from __future__ import annotations

import json
import os
import shutil

import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts.frozen import FROZEN
from unreal_rag.embed import artifacts


def _make_artifact_dir(tmp_path, *, files: dict[str, bytes], manifest: dict):
    d = tmp_path / "model"
    d.mkdir()
    for name, data in files.items():
        p = d / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
    (d / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return str(d)


def _good_manifest(files: dict[str, bytes], repo_id: str, revision: str) -> dict:
    from unreal_rag.contracts.digest import sha256_hex

    return {
        "schema": "unreal-rag.artifact/1",
        "repo_id": repo_id,
        "revision": revision,
        "files": [
            {"name": n, "sha256": sha256_hex(b), "bytes": len(b)}
            for n, b in sorted(files.items())
        ],
    }


def test_user_data_root_reexport():
    # Task 4 的 config.settings.user_data_root 为唯一实现，本任务直接复用
    from unreal_rag.config.settings import user_data_root as settings_root

    assert artifacts.user_data_root is settings_root
    assert artifacts.user_data_root().endswith("UnrealRAG")


def test_model_dir_paths():
    base = os.path.join(artifacts.user_data_root(), "models")
    assert artifacts.model_dir("embedding", "x1") == os.path.join(base, "embedding", "x1")
    assert artifacts.model_dir("reranker", "x2") == os.path.join(base, "reranker", "x2")
    # 冻结工件目录（models/embedding/bge-m3-5617a9f6/ 等）与 model_dir 组合一致
    emb_dir = FROZEN["embedding_artifact"]["dir"].strip("/").replace("/", os.sep)
    assert os.path.join(artifacts.user_data_root(), emb_dir) == artifacts.model_dir(
        "embedding", os.path.basename(emb_dir)
    )
    rr_dir = FROZEN["reranker_artifact"]["dir"].strip("/").replace("/", os.sep)
    assert os.path.join(artifacts.user_data_root(), rr_dir) == artifacts.model_dir(
        "reranker", os.path.basename(rr_dir)
    )


@pytest.mark.parametrize("role", ["", "Embedding", "embed", "center", "../x", None, 1])
def test_model_dir_invalid_role(role):
    with pytest.raises(RagError) as excinfo:
        artifacts.model_dir(role, "x")
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG


@pytest.mark.parametrize("revision_dir", ["..", ".", "C:x", "D:fake"])
def test_model_dir_invalid_revision_dir(revision_dir):
    """M-2：revision_dir 含 `.`、`..`、盘符时抛 INVALID_CONFIG，防止越界拼接。"""
    with pytest.raises(RagError) as excinfo:
        artifacts.model_dir("embedding", revision_dir)
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG


def test_read_manifest_ok(tmp_path):
    files = {"config.json": b"{}", "model.safetensors": b"w"}
    manifest = _good_manifest(files, "R/r", "a" * 40)
    d = _make_artifact_dir(tmp_path, files=files, manifest=manifest)
    got = artifacts.read_manifest(d)
    assert got["schema"] == "unreal-rag.artifact/1"
    assert got["repo_id"] == "R/r"
    assert got["revision"] == "a" * 40
    assert [f["name"] for f in got["files"]] == ["config.json", "model.safetensors"]
    artifacts.verify_manifest(d)  # 一致时必须通过


@pytest.mark.parametrize("broken", ["missing", "bad_json", "bad_schema", "missing_field"])
def test_read_manifest_rejected(tmp_path, broken):
    files = {"model.safetensors": b"w"}
    manifest = _good_manifest(files, "R/r", "a" * 40)
    d = _make_artifact_dir(tmp_path, files=files, manifest=manifest)
    mpath = os.path.join(d, "manifest.json")
    if broken == "missing":
        os.remove(mpath)
    elif broken == "bad_json":
        with open(mpath, "w", encoding="utf-8") as fh:
            fh.write("{not json")
    elif broken == "bad_schema":
        manifest["schema"] = "unreal-rag.artifact/2"
        with open(mpath, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest))
    else:
        del manifest["revision"]
        with open(mpath, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(manifest))
    with pytest.raises(RagError) as excinfo:
        artifacts.read_manifest(d)
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY
    with pytest.raises(RagError) as excinfo:
        artifacts.verify_manifest(d)
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


def test_verify_digest_mismatch_rejected(tmp_path):
    files = {"model.safetensors": b"w", "tokenizer.json": b"t"}
    manifest = _good_manifest(files, "R/r", "a" * 40)
    d = _make_artifact_dir(tmp_path, files=files, manifest=manifest)
    mpath = os.path.join(d, "manifest.json")
    with open(mpath, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    raw["files"][0]["sha256"] = "0" * 64
    with open(mpath, "w", encoding="utf-8") as fh:
        json.dump(raw, fh)
    with pytest.raises(RagError) as excinfo:
        artifacts.verify_manifest(d)
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


def test_verify_missing_weight_rejected(tmp_path):
    files = {"model.safetensors": b"w", "tokenizer.json": b"t"}
    manifest = _good_manifest(files, "R/r", "a" * 40)
    d = _make_artifact_dir(tmp_path, files=files, manifest=manifest)
    os.remove(os.path.join(d, "model.safetensors"))
    with pytest.raises(RagError) as excinfo:
        artifacts.verify_manifest(d)
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


def test_verify_path_escape_rejected(tmp_path):
    files = {"model.safetensors": b"w"}
    manifest = _good_manifest(files, "R/r", "a" * 40)
    manifest["files"][0]["name"] = "../escape.safetensors"
    d = _make_artifact_dir(tmp_path, files=files, manifest=manifest)
    with pytest.raises(RagError) as excinfo:
        artifacts.verify_manifest(d)
    assert excinfo.value.code is ErrorCode.RUNTIME_NOT_READY


def test_manifest_error_messages_contain_no_paths(tmp_path):
    d = _make_artifact_dir(
        tmp_path, files={"model.safetensors": b"w"},
        manifest=_good_manifest({"model.safetensors": b"w"}, "R/r", "a" * 40),
    )
    os.remove(os.path.join(d, "manifest.json"))
    with pytest.raises(RagError) as excinfo:
        artifacts.verify_manifest(d)
    assert d not in str(excinfo.value.args)
    assert d not in str(excinfo.value)


@pytest.mark.gpu
def test_real_model_dirs_pass():
    for role in ("embedding", "reranker"):
        model = FROZEN[f"{role}_model"]
        art = FROZEN[f"{role}_artifact"]
        revision_dir = art["dir"].strip("/").split("/")[-1]
        d = artifacts.model_dir(role, revision_dir)
        manifest = artifacts.read_manifest(d)
        assert manifest["repo_id"] == model["repo_id"]
        assert manifest["revision"] == model["revision"]
        # manifest 只列 tokenizer 也照样过 verify——必须显式断言权重条目存在。
        # 冻结键中无权重量级下限（vram_min_bytes 语义是显存，不能挪用），
        # 故按简报退回 bytes > 0 + 条目数 >= 5，不新增冻结键。
        names = [f["name"] for f in manifest["files"]]
        assert len(names) >= 5
        weights = [f for f in manifest["files"] if f["name"].endswith(".safetensors")]
        assert weights, "manifest 未列出 safetensors 权重"
        assert all(f["bytes"] > 0 for f in weights)
        artifacts.verify_manifest(d)
