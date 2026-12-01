"""P1 身份 e2e 串联（08 §4 B 矩阵中 P1 可覆盖的部分）。

与单元测试的分工：单元测试逐模块锁接口与边界；本目录只做**跨模块串联**，
断言「发现 → 读身份 → 写记录 → 配置 → 路径安全」整链行为，不重复单元断言。

范围裁决（task-6-brief 表，控制者已定，勿扩大）：
- B-2 结果信封标注、B-3 信封标注 → P5 检索；
- B-4 采集计数指标上报 → P4；
- B-6 卸载语义（`uninstall --purge` 后仍在）→ P7；
- B-7 真实采集计数 → P4。

证据纪律（01 不变量、05 §7）：断言只使用项目根相对形式与错误体，
不写入用户绝对路径、查询原文或向量数值。
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from unreal_rag.config import project_config as pc
from unreal_rag.contracts import frozen
from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.fsx.paths import (
    assert_safe_rel_path,
    case_key,
    dedupe_rel_paths,
    is_safe_rel_path,
    validate_glob_under_root,
)
from unreal_rag.fsx.reparse import WalkStats
from unreal_rag.identity.discovery import discover_project
from unreal_rag.identity.engine import read_engine_identity, storage_key
from unreal_rag.identity.project import (
    IDENTITY_SCHEMA,
    detect_identity_state,
    identity_path,
    read_identity,
    store_dir,
    write_identity,
)

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "projects"


# ---------------------------------------------------------------------- B-1


def test_b1_version_and_guid_identity_chain(tmp_path: Path, p1) -> None:
    """# B-1 版本串与 GUID 两种原始字符串：逐字节保存、身份/存储键可重算、两键不同。

    「无硬编码表」的断言依据是测试内独立重算（02 §1.2 公式），不与任何常量比对。
    """
    import base64
    import hashlib

    proj_ver = p1.make_project(tmp_path / "ver", assoc="5.8")
    proj_guid = p1.make_project(tmp_path / "guid", assoc=p1.GUID_A)

    keys: dict[str, str] = {}
    for raw, root in {"5.8": proj_ver, p1.GUID_A: proj_guid}.items():
        project = discover_project(project_root=str(root))
        assert read_engine_identity(project.uproject_path) == raw, (
            "身份必须逐字节保留（不解析、不规范化、不回退本机版本）"
        )
        record = write_identity(project)
        assert record.raw_engine_identity == raw
        assert record.relative_uproject_path == "Demo.uproject"
        assert record.schema == IDENTITY_SCHEMA
        assert read_identity(str(root)) == record
        keys[raw] = storage_key(raw)

    for raw, key in keys.items():
        recomputed = (
            base64.b32encode(hashlib.sha256(raw.encode("utf-8")).digest())
            .decode("ascii")
            .rstrip("=")
            .lower()
        )
        assert key == recomputed
        assert len(key) == 52 and key == key.lower() and "=" not in key

    assert keys["5.8"] != keys[p1.GUID_A]
    assert identity_path(str(proj_guid)).endswith(
        os.path.join(".rag", "unreal-rag", "identity.json")
    )


def test_b1_same_uproject_via_any_path_is_same_identity(tmp_path: Path, p1) -> None:
    """# B-1 补充：同一 `.uproject` 经不同书写路径发现 → 同一身份与同一存储（02 §2.1）。"""
    root = p1.make_project(tmp_path / "书写" / "Proj", assoc="5.8")
    project = discover_project(project_root=str(root))
    record = write_identity(project)

    # 冗余分隔符与 `..` 回折的书写变体（不新增任何越界读取）
    variant = str(root) + os.sep + ".." + os.sep + root.name
    again = discover_project(project_root=variant)
    assert case_key(again.root) == case_key(project.root)
    assert again.relative_uproject_path == project.relative_uproject_path
    other = read_identity(variant)
    assert other == record
    assert storage_key(other.raw_engine_identity) == storage_key(record.raw_engine_identity)
    # 身份内容逐字节：identity.json 原样保留原始字符串（不规范化）
    on_disk = json.loads(Path(identity_path(str(root))).read_text(encoding="utf-8"))
    assert on_disk["raw_engine_identity"] == "5.8"
    assert on_disk["relative_uproject_path"] == "Demo.uproject"


# ---------------------------------------------------------------------- B-2


def test_b2_engine_identity_changed_detected(tmp_path: Path, p1) -> None:
    """# B-2 引擎身份变更：`detect_identity_state` 返回 `engine_changed`。

    顺延：结果信封 `ENGINE_IDENTITY_CHANGED` 标注属 P5 检索。
    """
    root = p1.make_project(tmp_path, assoc="5.8")
    write_identity(discover_project(project_root=str(root)))
    assert detect_identity_state(str(root)).status == "matched"

    p1.patch_association(root / "Demo.uproject", "5.9")
    state = detect_identity_state(str(root))
    assert state.status == "engine_changed"
    assert state.current_raw_engine_identity == "5.9"
    assert state.recorded is not None
    assert state.recorded.raw_engine_identity == "5.8"
    # 检测无副作用：identity.json 不被改写
    assert read_identity(str(root)) is not None
    assert read_identity(str(root)).raw_engine_identity == "5.8"  # type: ignore[union-attr]
    # 引擎/文档域按当前原始身份分区，不存在回退旧键的路径（02 §1.3）
    assert storage_key("5.9") != storage_key("5.8")


def test_b2_engine_and_path_change_prefers_engine_changed(tmp_path: Path, p1) -> None:
    """# B-2 补充：`.uproject` 改名 + 引擎身份同变 → `engine_changed` 优先于
    `path_changed`（02 §2.3，产品分支 `identity/project.py` 的双变化路径）。

    可证伪性：若优先级规则被改成 `path_changed`，本用例即红。
    """
    root = p1.make_project(tmp_path, assoc="5.8", uproject_name="Old.uproject")
    write_identity(discover_project(project_root=str(root)))
    original = Path(identity_path(str(root))).read_bytes()
    stamp = os.stat(identity_path(str(root))).st_mtime_ns

    # 同时制造两种变化：引擎改版本 + `.uproject` 改名（记录的相对路径不再存在）
    p1.patch_association(root / "Old.uproject", "5.9")
    (root / "Old.uproject").rename(root / "New.uproject")

    state = detect_identity_state(str(root))
    assert state.status == "engine_changed"
    assert state.current_raw_engine_identity == "5.9"
    assert state.recorded is not None
    assert state.recorded.raw_engine_identity == "5.8"
    assert state.recorded.relative_uproject_path == "Old.uproject"
    # 检测无副作用：identity.json 字节与 mtime_ns 不变，记录引擎仍是 5.8
    assert Path(identity_path(str(root))).read_bytes() == original
    assert os.stat(identity_path(str(root))).st_mtime_ns == stamp
    assert read_identity(str(root)).raw_engine_identity == "5.8"  # type: ignore[union-attr]


def test_b2_record_absent_does_not_probe_or_write(tmp_path: Path, p1) -> None:
    """# B-2 边界：无 identity.json → 记录缺席（返回 `None`，不是状态，F-F），
    不写盘、不探测。"""
    root = p1.make_project(tmp_path / "fresh", assoc="5.8")
    assert detect_identity_state(str(root)) is None
    assert not os.path.isfile(identity_path(str(root)))


# ---------------------------------------------------------------------- B-3


def test_b3_uproject_rename_yields_path_changed_storage_readable(tmp_path: Path, p1) -> None:
    """# B-3 `.uproject` 改名 → `path_changed`；存储仍在且仍可读。

    顺延：信封 `PROJECT_IDENTITY_CHANGED` 标注属 P5 检索。
    """
    root = p1.make_project(tmp_path, assoc="5.8", uproject_name="Old.uproject")
    before = write_identity(discover_project(project_root=str(root)))
    assert before.relative_uproject_path == "Old.uproject"
    original = Path(identity_path(str(root))).read_bytes()
    stamp = os.stat(identity_path(str(root))).st_mtime_ns

    (root / "Old.uproject").rename(root / "New.uproject")

    state = detect_identity_state(str(root))
    assert state.status == "path_changed"
    assert state.current_raw_engine_identity == "5.8"
    assert state.recorded is not None
    assert state.recorded.relative_uproject_path == "Old.uproject"

    again = discover_project(project_root=str(root))
    assert again.relative_uproject_path == "New.uproject"
    assert read_identity(str(root)) == before
    # 发现与检测均不改写存储（不删、不覆盖）
    assert Path(identity_path(str(root))).read_bytes() == original
    assert os.stat(identity_path(str(root))).st_mtime_ns == stamp


def test_b3_rename_multi_candidate_ambiguous_no_guess(tmp_path: Path, p1) -> None:
    """# B-3 F-G（02 §2.1）：记录 `.uproject` 真实改名后目录内有两个
    `.uproject` → `PROJECT_AMBIGUOUS`，不取排序首项猜测；identity.json 不动。"""
    root = p1.make_project(tmp_path, assoc="5.8", uproject_name="Old.uproject")
    write_identity(discover_project(project_root=str(root)))
    original = Path(identity_path(str(root))).read_bytes()

    (root / "Old.uproject").rename(root / "New.uproject")
    (root / "Extra.uproject").write_text(p1.uproject_body("5.8"), encoding="utf-8")

    with pytest.raises(RagError) as excinfo:
        detect_identity_state(str(root))
    assert excinfo.value.code is ErrorCode.PROJECT_AMBIGUOUS
    assert sorted(excinfo.value.details["candidates"]) == [
        "Extra.uproject",
        "New.uproject",
    ]
    p1.assert_body_no_abs(excinfo.value.to_body(), tmp_path)
    # 歧义判定无副作用：identity.json 字节不变
    assert Path(identity_path(str(root))).read_bytes() == original


def test_b3_project_directory_move_keeps_storage(tmp_path: Path, p1) -> None:
    """# B-3 项目目录整体移动：相对路径不变 → 存储随项目可用（`matched`）。"""
    src = p1.make_project(tmp_path / "before" / "Proj", assoc="5.8")
    record = write_identity(discover_project(project_root=str(src)))

    dst = tmp_path / "after" / "Proj"
    dst.parent.mkdir(parents=True, exist_ok=True)
    src.rename(dst)

    moved = discover_project(project_root=str(dst))
    assert moved.relative_uproject_path == record.relative_uproject_path
    assert read_identity(str(dst)) == record
    assert detect_identity_state(str(dst)).status == "matched"
    assert (dst / ".rag" / "unreal-rag" / "identity.json").is_file()


def test_b3_missing_uproject_state_and_error_code(tmp_path: Path, p1) -> None:
    """# B-3 边界：`.uproject` 被删 → 状态 `missing`，只读操作报 `PROJECT_NOT_FOUND`。"""
    root = p1.make_project(tmp_path, assoc="5.8")
    write_identity(discover_project(project_root=str(root)))
    (root / "Demo.uproject").unlink()

    assert detect_identity_state(str(root)).status == "missing"
    with pytest.raises(RagError) as excinfo:
        read_engine_identity(root / "Demo.uproject")
    assert excinfo.value.code is ErrorCode.PROJECT_NOT_FOUND
    # 不创建新存储，也不删既有身份（02 §2.3 missing 行）
    assert os.path.isfile(identity_path(str(root)))


# ---------------------------------------------------------------------- B-4


def test_b4_path_safety_chain_rejects_or_skips_with_counts(tmp_path: Path, p1) -> None:
    """# B-4 真实项目树造危险条目：保留名/尾点尾空格/ADS/重解析点被拒或跳过并计数。

    顺延：计数指标的诊断上报属 P4；本测试断言「有计数、越界内容不外漏、违规名被拒」。
    """
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "Secret.cpp").write_text("secret\n", encoding="utf-8")

    root = p1.make_project(
        tmp_path / "proj",
        assoc="5.8",
        source_files={"Source/Hello.cpp": "int main() { return 0; }\n"},
    )
    src = root / "Source"
    for bad in ("CON.cpp", "NUL.h", "bad.txt.", "trail.cpp "):
        p1.create_raw_name(src / bad)
    with open(os.path.join(str(src), "Hello.cpp") + ":notes", "w", encoding="utf-8") as fh:
        fh.write("stream\n")
    p1.make_junction(str(outside), str(src / "LinkDir"))

    # 遍历层：重解析点跳过并计数，被指向内容不出现在结果里
    stats = WalkStats()
    rels = p1.walk_literal_rel(root, stats)
    assert stats.skipped_reparse == 1
    assert not any(seg == "linkdir" for r in rels for seg in r.split("/")[:-1])
    assert p1.find_rel(rels, "Secret.cpp") is None
    # ADS 不是目录项：流名不出现在遍历结果；含冒号的路径字符串被名字层拒绝
    assert all(":notes" not in r for r in rels)
    assert is_safe_rel_path("Source/Hello.cpp:notes") is False

    # 危险名字按字面真实落盘并被遍历列出（前提；字面遍历不经 relpath 规范化，
    # 尾点/尾空格原样保留——本机实测 os.path.relpath 会把 'bad.txt.' 剪成
    # 'bad.txt'，该掩盖风险记入证据报告），采集前的名字校验层逐个拒绝
    for bad in ("Source/CON.cpp", "Source/NUL.h", "Source/bad.txt.", "Source/trail.cpp "):
        assert p1.find_rel(rels, bad) is not None, f"前提：{bad} 未被字面遍历列出"
        with pytest.raises(RagError) as excinfo:
            assert_safe_rel_path(bad)
        assert excinfo.value.code is ErrorCode.INVALID_CONFIG
        p1.assert_body_no_abs(excinfo.value.to_body(), tmp_path)

    for good in ("Source/Hello.cpp", "Demo.uproject"):
        assert p1.find_rel(rels, good) is not None
        assert_safe_rel_path(good)

    # 大小写判重（02 §4.5）：同一文件多种书写只留一份
    dupes = dedupe_rel_paths(
        ["Source/hello.cpp", "Source/Hello.cpp", "Source/HELLO.CPP", "Source/Other.cpp"]
    )
    assert [d.casefold() for d in dupes] == ["source/hello.cpp", "source/other.cpp"]

    # 根约束（02 §4.6）：`..`、绝对路径、盘符一律 INVALID_CONFIG
    for pattern in ("../evil/**", "Source/../../evil/**", "/abs/**", str(root) + os.sep + "**"):
        with pytest.raises(RagError) as excinfo:
            validate_glob_under_root(pattern, str(root))
        assert excinfo.value.code is ErrorCode.INVALID_CONFIG
        p1.assert_body_no_abs(excinfo.value.to_body(), tmp_path)

    # 全链路：同一违规在配置加载处同样被拒
    p1.write_yaml(
        root / ".rag" / "unreal-rag.yaml",
        'schema_version: 1\ntext:\n  include:\n    - "../evil/**"\n',
    )
    with pytest.raises(RagError) as excinfo:
        pc.load_project_config(str(root))
    assert excinfo.value.code is ErrorCode.INVALID_CONFIG
    p1.assert_body_no_abs(excinfo.value.to_body(), tmp_path)


def test_b4_clean_tree_fully_enumerable(tmp_path: Path, p1) -> None:
    """# B-4 对照组：干净树全部可枚举且全部通过名字校验（证明上一条不是空转）。"""
    root = p1.make_project(
        tmp_path / "clean",
        assoc="5.8",
        source_files={
            "Source/Hello.cpp": "int main(){}\n",
            "Source/Deep/Nested.cpp": "// nested\n",
            "Config/Game.ini": "[A]\n",
        },
    )
    stats = WalkStats()
    rels = p1.walk_rel(root, stats)
    assert stats.skipped_reparse == 0 and stats.skipped_other == 0
    for want in (
        "Source/Hello.cpp",
        "Source/Deep/Nested.cpp",
        "Config/Game.ini",
        "Demo.uproject",
    ):
        assert p1.find_rel(rels, want) is not None
    for rel in rels:
        assert_safe_rel_path(rel)


# ---------------------------------------------------------------------- B-5


def test_b5_discovery_three_states_with_project_root(tmp_path: Path, p1) -> None:
    """# B-5 显式 `project_root`：零 / 一 / 多三态；路径不存在 → INVALID_REQUEST。"""
    with pytest.raises(RagError) as zero:
        discover_project(project_root=str(FIXTURES / "none"))
    assert zero.value.code is ErrorCode.PROJECT_NOT_FOUND

    single = discover_project(project_root=str(FIXTURES / "single"))
    assert single.relative_uproject_path == "Demo.uproject"
    assert read_engine_identity(single.uproject_path) == "5.8"

    with pytest.raises(RagError) as multi:
        discover_project(project_root=str(FIXTURES / "double"))
    assert multi.value.code is ErrorCode.PROJECT_AMBIGUOUS
    candidates = multi.value.details["candidates"]
    assert sorted(candidates) == ["One.uproject", "Two.uproject"]
    # 错误体只列文件名，不含路径（05 §7 闭合键 + 隐私纪律）
    assert all(os.sep not in c and "/" not in c for c in candidates)
    p1.assert_body_no_abs(multi.value.to_body(), tmp_path)

    with pytest.raises(RagError) as bad:
        discover_project(project_root=str(tmp_path / "nope"))
    assert bad.value.code is ErrorCode.INVALID_REQUEST


def test_b5_upward_search_is_layer_by_layer_non_recursive(
    tmp_path: Path, monkeypatch, p1
) -> None:
    """# B-5 省略 `project_root`：从工作目录逐层向上，每层只看直接子项。"""
    stop = p1.isolated_root(monkeypatch, tmp_path)

    empty = tmp_path / "empty" / "deeper"
    empty.mkdir(parents=True)
    with pytest.raises(RagError) as zero:
        discover_project(cwd=str(empty))
    assert zero.value.code is ErrorCode.PROJECT_NOT_FOUND

    # 只有孙目录含 .uproject：不递归，故本层仍算零
    nested = tmp_path / "nested"
    (nested / "a" / "b").mkdir(parents=True)
    (nested / "a" / "b" / "Deep.uproject").write_text(
        p1.uproject_body("5.8"), encoding="utf-8"
    )
    with pytest.raises(RagError) as too_deep:
        discover_project(cwd=str(nested / "a"))
    assert too_deep.value.code is ErrorCode.PROJECT_NOT_FOUND

    proj = p1.make_project(tmp_path / "Found", assoc="5.8")
    found = discover_project(cwd=str(proj / "Source"))
    assert case_key(found.root) == case_key(proj)
    assert found.relative_uproject_path == "Demo.uproject"
    assert case_key(stop) == case_key(tmp_path)


def test_b5_multi_project_ambiguity_when_project_root_omitted(
    tmp_path: Path, monkeypatch, p1
) -> None:
    """# B-5 多项目且省略 `project_root` → `PROJECT_AMBIGUOUS`，当前层即停不向上猜。"""
    p1.isolated_root(monkeypatch, tmp_path)
    multi = p1.make_project(tmp_path / "two", assoc="5.8")
    (multi / "Second.uproject").write_text(
        p1.uproject_body(p1.GUID_A), encoding="utf-8"
    )
    with pytest.raises(RagError) as excinfo:
        discover_project(cwd=str(multi / "Source"))
    assert excinfo.value.code is ErrorCode.PROJECT_AMBIGUOUS
    assert sorted(excinfo.value.details["candidates"]) == [
        "Demo.uproject",
        "Second.uproject",
    ]

    # 父层恰有一个也不回退
    parent = tmp_path / "outer"
    parent.mkdir()
    (parent / "One.uproject").write_text(p1.uproject_body("5.8"), encoding="utf-8")
    child = parent / "child"
    child.mkdir()
    (child / "A.uproject").write_text(p1.uproject_body("5.8"), encoding="utf-8")
    (child / "B.uproject").write_text(p1.uproject_body(p1.GUID_A), encoding="utf-8")
    with pytest.raises(RagError) as nested:
        discover_project(cwd=str(child))
    assert nested.value.code is ErrorCode.PROJECT_AMBIGUOUS


# ---------------------------------------------------------------------- B-6


def test_b6_foreign_entries_under_rag_untouched(tmp_path: Path, p1) -> None:
    """# B-6 `.rag/` 下无关文件与子目录：不改、不删（「不读」需文件打开计数，
    随 P4 采集器落地复证）；`.rag/` 本身不被删除。

    顺延：`uninstall --purge` 语义属 P7。
    """
    root = p1.make_project(tmp_path, assoc="5.8")
    rag = root / ".rag"
    foreign = {
        rag / "notes.txt": b"foreign notes\n",
        rag / "vendor" / "tool.cfg": b"vendor=1\n",
        rag / "vendor" / "data" / "blob.bin": bytes(range(64)),
    }
    for path, payload in foreign.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(payload)
    p1.write_yaml(
        rag / "unreal-rag.yaml",
        'schema_version: 1\ntext:\n  include:\n    - "Source/**"\n',
    )
    before = {pp: (pp.read_bytes(), os.stat(pp).st_mtime_ns) for pp in foreign}
    entries_before = sorted(os.listdir(rag))
    project = discover_project(project_root=str(root))

    # 跑发现 + 配置加载 + 身份写入（各两次：读路径同样不得改写/删除无关条目）
    cfg = pc.load_project_config(str(root))
    record = write_identity(project)
    pc.load_project_config(str(root))
    write_identity(project)
    detect_identity_state(str(root))

    assert cfg.text.include == ("Source/**",)
    assert record.raw_engine_identity == "5.8"
    assert os.path.isdir(rag), ".rag/ 本身不得被删除"
    assert set(entries_before) <= set(os.listdir(rag))
    for pp, (payload, mtime_ns) in before.items():
        assert pp.is_file(), "无关条目被删除"
        st = os.stat(pp)
        assert st.st_size == len(payload) and st.st_mtime_ns == mtime_ns

    assert store_dir(str(root)) == os.path.join(str(root), ".rag", "unreal-rag")
    assert (rag / "unreal-rag" / "identity.json").is_file()


def test_b6_first_identity_write_only_touches_store_dir(tmp_path: Path, p1) -> None:
    """# B-6 补充：无 `.rag/` 时首次写身份只创建 `unreal-rag/identity.json`。"""
    root = p1.make_project(tmp_path, assoc="5.8")
    assert not os.path.isdir(root / ".rag")
    write_identity(discover_project(project_root=str(root)))
    assert sorted(os.listdir(root / ".rag")) == ["unreal-rag"]
    assert sorted(os.listdir(root / ".rag" / "unreal-rag")) == ["identity.json"]


# ---------------------------------------------------------------------- B-7


def test_b7_safety_exclude_wins_over_explicit_reinclude(tmp_path: Path, p1) -> None:
    """# B-7 `include` 显式重新包含安全排除目录 → `effective_exclude` 仍覆盖，
    采集视图（遍历结果 ∖ effective_exclude）不含这些路径。

    顺延：真实采集计数属 P4。
    """
    forbidden = (
        ".git/config",
        "Intermediate/Bin/x.obj",
        "node_modules/pkg/index.js",
        "Saved/state.txt",
        "DerivedDataCache/blob.txt",
        "Binaries/Win64/App.manifest",
        "Plugins/Mod/Intermediate/y.obj",
    )
    files = {f"{rel}": "content\n" for rel in forbidden}
    files["Source/Hello.cpp"] = "int main(){}\n"
    root = p1.make_project(tmp_path, assoc="5.8", source_files=files)
    p1.write_yaml(
        root / ".rag" / "unreal-rag.yaml",
        "schema_version: 1\ntext:\n"
        "  include:\n"
        '    - "**/.git/**"\n'
        '    - "**/Intermediate/**"\n'
        '    - "**/node_modules/**"\n'
        '    - "Source/**"\n'
        "  exclude: []\n",
    )
    cfg = pc.load_project_config(str(root))
    # 前提成立：用户确实显式重新包含了（否则本测试是空断言）
    assert "**/.git/**" in cfg.text.include

    eff = pc.effective_exclude(cfg)
    for pattern in frozen.FROZEN["text_exclude_default"]:
        assert pattern in eff, f"安全排除被重新包含覆盖：{pattern}"
    assert set(pc.SAFETY_EXCLUDE_PATTERNS) <= set(eff)
    assert "**/.git/**" in eff  # exclude 优先于 include（采集侧由视图断言）

    stats = WalkStats()
    rels = p1.walk_rel(root, stats)
    for rel in forbidden:
        assert p1.find_rel(rels, rel) is not None, f"前提：夹具未生成 {rel}"
    assert p1.find_rel(rels, "Source/Hello.cpp") is not None

    collected = p1.collect_view(rels, eff)
    assert p1.find_rel(collected, "Source/Hello.cpp") is not None
    for rel in forbidden:
        assert p1.find_rel(collected, rel) is None, f"重新包含后仍被采集：{rel}"

    # 默认配置（无文件）同样带全套安全排除（digest 重算已由 tests/unit/config 覆盖）
    plain = p1.make_project(tmp_path / "plain", assoc="5.8")
    default_cfg = pc.load_project_config(str(plain))
    assert set(pc.effective_exclude(default_cfg)) >= set(pc.SAFETY_EXCLUDE_PATTERNS)
