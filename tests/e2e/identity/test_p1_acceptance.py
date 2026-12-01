"""P1 三条验收命令的等价物：跨模块冒烟串联（08 §2 证据要求）。

不重复单元断言：只做「发现 → 身份 → 存储键 → 配置 → 遍历安全（→ GPU 模型）」
的串联可用性冒烟。三条验收命令本身的完整输出存档在
`docs/evidence/P1/p1-evidence.md`（由参考机实跑产生）。
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest

from unreal_rag.config import project_config as pc
from unreal_rag.contracts import frozen
from unreal_rag.contracts.digest import canonical_sha256
from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import case_key, is_safe_rel_path
from unreal_rag.fsx.reparse import WalkStats
from unreal_rag.identity.discovery import discover_project
from unreal_rag.identity.engine import read_engine_identity, storage_key
from unreal_rag.identity.project import (
    IDENTITY_SCHEMA,
    detect_identity_state,
    identity_path,
    read_identity,
    write_identity,
)


def test_chain_discovery_identity_config_collection_view(
    tmp_path: Path, monkeypatch, p1
) -> None:
    """整链冒烟：发现（向上）→ 身份读写/状态 → 配置 → 遍历排除视图。"""
    p1.isolated_root(monkeypatch, tmp_path)
    root = p1.make_project(
        tmp_path / "Chain",
        assoc="5.8",
        source_files={
            "Source/Game/Actor.cpp": "// actor\n",
            "Config/DefaultEngine.ini": "[SystemSettings]\n",
            ".git/HEAD": "ref: refs/heads/main\n",
            "Intermediate/Bin/x.obj": "obj\n",
        },
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "x.cpp").write_text("//\n", encoding="utf-8")
    p1.make_junction(str(outside), str(root / "Source" / "Linked"))

    project = discover_project(cwd=str(root / "Source" / "Game"))
    assert case_key(project.root) == case_key(root)

    raw = read_engine_identity(project.uproject_path)
    assert raw == "5.8"
    key = storage_key(raw)
    record = write_identity(project)
    assert record.raw_engine_identity == raw and record.schema == IDENTITY_SCHEMA
    assert detect_identity_state(project.root).status == "matched"
    assert read_identity(project.root) == record

    cfg = pc.load_project_config(project.root)
    assert cfg.text.max_file_bytes == frozen.FROZEN["max_file_bytes"]
    assert cfg.config_digest == canonical_sha256(pc.config_to_dict(cfg))

    stats = WalkStats()
    rels = p1.walk_rel(Path(project.root), stats)
    assert stats.skipped_reparse == 1
    assert p1.find_rel(rels, "Source/Linked/x.cpp") is None
    assert all(is_safe_rel_path(r) for r in rels)

    collected = p1.collect_view(rels, pc.effective_exclude(cfg))
    assert p1.find_rel(collected, "Source/Game/Actor.cpp") is not None
    assert p1.find_rel(collected, "Config/DefaultEngine.ini") is not None
    assert p1.find_rel(collected, ".git/HEAD") is None
    assert p1.find_rel(collected, "Intermediate/Bin/x.obj") is None
    assert len(key) == 52

    # 身份变更后整链仍可用并进入新状态（信封标注顺延 P5）
    p1.patch_association(project.uproject_path, p1.GUID_A)
    assert detect_identity_state(project.root).status == "engine_changed"
    assert storage_key(p1.GUID_A) != key


def test_chain_identity_record_timestamp_is_utc(tmp_path: Path, p1) -> None:
    """串联的时间书写：`identity.json.created_at` 一律 UTC `Z` 格式（02 §2.2）。"""
    root = p1.make_project(tmp_path, assoc="5.8")
    project = discover_project(project_root=str(root))

    naive = dt.datetime(2026, 11, 30, 10, 0, 0)
    assert write_identity(project, now=naive).created_at == "2026-11-30T10:00:00Z"
    offset = dt.datetime(
        2026, 11, 30, 18, 0, 0, tzinfo=dt.timezone(dt.timedelta(hours=8))
    )
    assert write_identity(project, now=offset).created_at == "2026-11-30T10:00:00Z"
    on_disk = json.loads(Path(identity_path(str(root))).read_text(encoding="utf-8"))
    assert on_disk["created_at"] == "2026-11-30T10:00:00Z"
    assert on_disk["schema"] == IDENTITY_SCHEMA


def test_chain_error_bodies_leak_no_absolute_paths(tmp_path: Path, monkeypatch, p1) -> None:
    """不出本机（串联出错路径）：链路上每个 RagError 错误体不含绝对路径。"""
    p1.isolated_root(monkeypatch, tmp_path)

    empty = tmp_path / "nowhere"
    empty.mkdir()
    with pytest.raises(RagError) as nf:
        discover_project(cwd=str(empty))
    assert nf.value.code is ErrorCode.PROJECT_NOT_FOUND
    p1.assert_body_no_abs(nf.value.to_body(), tmp_path)

    multi = p1.make_project(tmp_path / "two", assoc="5.8")
    (multi / "Second.uproject").write_text(
        p1.uproject_body(p1.GUID_A), encoding="utf-8"
    )
    with pytest.raises(RagError) as amb:
        discover_project(cwd=str(multi))
    assert amb.value.code is ErrorCode.PROJECT_AMBIGUOUS
    p1.assert_body_no_abs(amb.value.to_body(), tmp_path)
    assert all(Path(c).name == c for c in amb.value.details["candidates"])

    bad_cfg = p1.make_project(tmp_path / "badcfg", assoc="5.8")
    p1.write_yaml(
        bad_cfg / ".rag" / "unreal-rag.yaml",
        'schema_version: 1\ntext:\n  include:\n    - "C:/Windows/**"\n',
    )
    with pytest.raises(RagError) as cfgerr:
        pc.load_project_config(str(bad_cfg))
    assert cfgerr.value.code is ErrorCode.INVALID_CONFIG
    body = cfgerr.value.to_body()
    p1.assert_body_no_abs(body, tmp_path)
    blob = json.dumps(body, ensure_ascii=False)
    assert "C:\\Windows" not in blob and "C:/Windows" not in blob


@pytest.mark.gpu
def test_chain_gpu_canary_smoke(tmp_path: Path, p1, embedding_model, reranker_model) -> None:
    """GPU 串联冒烟：项目身份整链 + 真实 chunk 走嵌入与重排各一次最小推理。

    维度/范数/golden 余弦/50 对耗时的逐项断言在 `tests/unit/embed`、
    `tests/unit/rerank`（-m gpu），此处只验串联可用，不重复。
    """
    import numpy as np

    root = p1.make_project(
        tmp_path / "GpuChain",
        assoc="5.8",
        source_files={"Source/Actor.cpp": "void AActor::Tick(float dt) {}\n"},
    )
    project = discover_project(project_root=str(root))
    record = write_identity(project)
    assert len(storage_key(record.raw_engine_identity)) == 52

    chunk = (Path(project.root) / "Source" / "Actor.cpp").read_text(encoding="utf-8")
    vectors = embedding_model.encode([chunk])
    assert vectors.shape == (1, frozen.FROZEN["embedding@1.0.0"]["dim"])
    assert vectors.dtype == np.float16
    assert np.isfinite(vectors.astype(np.float64)).all()

    scores = reranker_model.score("冒烟查询", [chunk, "与本查询无关的其它文本"])
    assert scores.shape == (2,)
    assert np.isfinite(scores).all()
