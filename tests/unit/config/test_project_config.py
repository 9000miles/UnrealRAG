"""P1 项目配置（02 §5 + 08 附录 A.3）：T1-17 ~ T1-22。

测试先行：本文件先于 `unreal_rag.config.project_config` 实现编写。

注：T1-22 的 `schema_version` 不符按 02 §5 归为 `INVALID_CONFIG`（简报正文
与 §5 冲突时以文档为准），不是 `INVALID_REQUEST`。
"""

from __future__ import annotations

import yaml
import pytest

from unreal_rag.contracts.errors import ErrorCode, RagError
from unreal_rag.contracts import frozen
from unreal_rag.config import project_config as pc


def _write_config(root, data):
    rag = root / ".rag"
    rag.mkdir(parents=True, exist_ok=True)
    (rag / pc.PROJECT_CONFIG_BASENAME).write_text(
        yaml.safe_dump(data, sort_keys=False), encoding="utf-8"
    )


def _make_root(tmp_path):
    root = tmp_path / "Proj"
    root.mkdir(parents=True, exist_ok=True)
    (root / "Proj.uproject").write_text("{}", encoding="utf-8")
    return str(root)


# ---------------------------------------------------------------------------
# T1-17 无配置文件 → 内置默认（不写盘）
# ---------------------------------------------------------------------------

def test_config_absent_uses_frozen_defaults(tmp_path):
    root = _make_root(tmp_path)
    cfg = pc.load_project_config(root)

    assert cfg.schema_version == 1
    assert cfg.text.include == tuple(frozen.FROZEN["text_include_default"])
    assert cfg.text.exclude == tuple(frozen.FROZEN["text_exclude_default"])
    # 0 = 使用冻结默认（附录 A.3 的 2 MiB）；默认配置展开为冻结值
    assert cfg.text.max_file_bytes == frozen.FROZEN["max_file_bytes"]
    assert cfg.assets.enabled is True
    assert cfg.assets.mounts == ("/Game",)
    assert cfg.assets.exclude == ()

    # 不自动写盘
    assert not (tmp_path / "Proj" / ".rag" / pc.PROJECT_CONFIG_BASENAME).exists()


# ---------------------------------------------------------------------------
# T1-18 未知字段与 center 键 → INVALID_CONFIG
# ---------------------------------------------------------------------------

def test_config_rejects_unknown_and_center_key(tmp_path):
    # 未知顶层字段
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "bogus_top": {}})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 未知嵌套字段
    root = _make_root(tmp_path)
    _write_config(
        tmp_path / "Proj",
        {"schema_version": 1, "text": {"include": ["Source/**"], "nope": 1}},
    )
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # center 键出现
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "center": {"origin": None}})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 空 include
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "text": {"include": []}})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # details 键必须合法（field/reason 之一），值不含绝对路径
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "extra": True})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    from unreal_rag.contracts.errors import details_keys_for

    assert set(exc.value.details.keys()) <= details_keys_for(ErrorCode.INVALID_CONFIG)
    assert root not in str(exc.value.to_body())


# ---------------------------------------------------------------------------
# T1-19 安全排除不可覆盖
# ---------------------------------------------------------------------------

def test_config_cannot_reinclude_safety_exclusions(tmp_path):
    root = _make_root(tmp_path)
    _write_config(
        tmp_path / "Proj",
        {
            "schema_version": 1,
            "text": {
                "include": [".git/**", "Intermediate/**", "node_modules/**", "Source/**"]
            },
        },
    )
    cfg = pc.load_project_config(root)
    eff = set(pc.effective_exclude(cfg))
    # SAFETY_EXCLUDE_PATTERNS 本身由 frozen 派生，逐项断言即可，不重写字面量
    for pat in pc.SAFETY_EXCLUDE_PATTERNS:
        assert pat in eff
    assert pc.SAFETY_EXCLUDE_PATTERNS == tuple(frozen.FROZEN["text_exclude_default"])


# ---------------------------------------------------------------------------
# T1-20 assets.mounts 规则
# ---------------------------------------------------------------------------

def test_config_mounts_rules(tmp_path):
    # 不以 / 开头
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "assets": {"mounts": ["Source"]}})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 禁用挂载
    for mount in ("/Engine", "/Script", "/Temp"):
        root = _make_root(tmp_path)
        _write_config(tmp_path / "Proj", {"schema_version": 1, "assets": {"mounts": [mount]}})
        with pytest.raises(RagError) as exc:
            pc.load_project_config(root)
        assert exc.value.code is ErrorCode.INVALID_CONFIG

    # 合法
    root = _make_root(tmp_path)
    _write_config(
        tmp_path / "Proj", {"schema_version": 1, "assets": {"mounts": ["/Game", "/MyMount"]}}
    )
    cfg = pc.load_project_config(root)
    assert cfg.assets.mounts == ("/Game", "/MyMount")

    # enabled=False 时其余 assets 字段仍需合法
    root = _make_root(tmp_path)
    _write_config(
        tmp_path / "Proj",
        {"schema_version": 1, "assets": {"enabled": False, "mounts": ["/Engine"]}},
    )
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG


# ---------------------------------------------------------------------------
# T1-21 config_digest 稳定
# ---------------------------------------------------------------------------

def test_config_digest_stable(tmp_path):
    data_a = {
        "schema_version": 1,
        "text": {"include": ["Source/**", "*.ini"], "exclude": ["**/Saved/**"], "max_file_bytes": 123},
        "assets": {"enabled": True, "mounts": ["/Game"], "exclude": []},
    }
    # 同一配置、不同键序
    data_b = {
        "assets": {"exclude": [], "mounts": ["/Game"], "enabled": True},
        "text": {"max_file_bytes": 123, "exclude": ["**/Saved/**"], "include": ["Source/**", "*.ini"]},
        "schema_version": 1,
    }
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", data_a)
    digest_a = pc.load_project_config(root).config_digest

    (tmp_path / "Proj" / ".rag" / pc.PROJECT_CONFIG_BASENAME).write_text(
        yaml.safe_dump(data_b, sort_keys=False), encoding="utf-8"
    )
    digest_b = pc.load_project_config(root).config_digest
    assert digest_a == digest_b

    # 改变 include 顺序 → 不同
    data_c = dict(data_a)
    data_c["text"] = dict(data_a["text"])
    data_c["text"]["include"] = ["*.ini", "Source/**"]
    _write_config(tmp_path / "Proj", data_c)
    digest_c = pc.load_project_config(root).config_digest
    assert digest_c != digest_a

    # 改变 max_file_bytes → 不同
    data_d = dict(data_a)
    data_d["text"] = dict(data_a["text"])
    data_d["text"]["max_file_bytes"] = 456
    _write_config(tmp_path / "Proj", data_d)
    digest_d = pc.load_project_config(root).config_digest
    assert digest_d != digest_a

    # digest 与 canonical_sha256(config_to_dict) 一致
    from unreal_rag.contracts.digest import canonical_sha256

    cfg = pc.load_project_config(root)
    assert cfg.config_digest == canonical_sha256(pc.config_to_dict(cfg))


# ---------------------------------------------------------------------------
# T1-22 模板闭合字段
# ---------------------------------------------------------------------------

def test_config_template_closed_fields(tmp_path):
    tmpl = pc.config_template()
    assert tmpl["schema_version"] == 1
    paths = {f["path"] for f in tmpl["fields"]}
    assert paths == {
        "schema_version",
        "text.include",
        "text.exclude",
        "text.max_file_bytes",
        "assets.enabled",
        "assets.mounts",
        "assets.exclude",
    }

    # 模板 yaml 可被 safe_load 且再加载为合法默认配置
    loaded = yaml.safe_load(tmpl["yaml"])
    assert isinstance(loaded, dict)
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", loaded)
    cfg = pc.load_project_config(root)
    assert cfg.text.include == tuple(frozen.FROZEN["text_include_default"])

    # schema_version: 2 / "1"（字符串）→ INVALID_CONFIG（02 §5）
    for bad in (2, "1"):
        root = _make_root(tmp_path)
        _write_config(tmp_path / "Proj", {"schema_version": bad, "text": {"include": ["Source/**"]}})
        with pytest.raises(RagError) as exc:
            pc.load_project_config(root)
        assert exc.value.code is ErrorCode.INVALID_CONFIG


# ---------------------------------------------------------------------------
# 修复轮 1
# ---------------------------------------------------------------------------

def test_config_max_file_bytes_zero_normalizes_before_digest(tmp_path):
    """修复项 3（控制者裁决）：无文件 / 省略键 / 显式 0 → 同一 config_digest。

    除 max_file_bytes 外的字段一律取默认（省略或等于冻结值），隔离摘要差异来源。
    """
    default_text = {
        "include": list(frozen.FROZEN["text_include_default"]),
        "exclude": list(frozen.FROZEN["text_exclude_default"]),
    }
    root = _make_root(tmp_path)
    digest_none = pc.load_project_config(root).config_digest

    _write_config(tmp_path / "Proj", {"schema_version": 1, "text": dict(default_text)})
    digest_key_omitted = pc.load_project_config(root).config_digest

    _write_config(
        tmp_path / "Proj",
        {"schema_version": 1, "text": {**default_text, "max_file_bytes": 0}},
    )
    cfg_zero = pc.load_project_config(root)
    assert cfg_zero.text.max_file_bytes == frozen.FROZEN["max_file_bytes"]

    assert digest_none == digest_key_omitted == cfg_zero.config_digest

    # config_template() 的 YAML 落盘后摘要 == 无文件默认摘要
    _write_config(tmp_path / "Proj", yaml.safe_load(pc.config_template()["yaml"]))
    assert pc.load_project_config(root).config_digest == digest_none


def test_config_non_utf8_raises_invalid_config(tmp_path):
    """修复项 2：GBK 存的 unreal-rag.yaml → RagError(INVALID_CONFIG)，reason 固定、无泄漏。"""
    root = tmp_path / "Proj"
    rag = root / ".rag"
    rag.mkdir(parents=True)
    (rag / pc.PROJECT_CONFIG_BASENAME).write_bytes(
        "# 中文注释：项目配置\ntext:\n  include:\n    - \"Source/**\"\n".encode("gbk")
    )
    with pytest.raises(RagError) as exc:
        pc.load_project_config(str(root))
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    assert exc.value.details["reason"] == "encoding"
    assert str(root) not in str(exc.value.to_body())


def test_config_path_is_directory(tmp_path):
    """顺手修：.rag/unreal-rag.yaml 是目录 → INVALID_CONFIG（not_a_file）。"""
    root = _make_root(tmp_path)
    (tmp_path / "Proj" / ".rag" / pc.PROJECT_CONFIG_BASENAME).mkdir(parents=True)
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    assert exc.value.details["reason"] == "not_a_file"


def test_config_unknown_key_reason_truncated(tmp_path):
    """顺手修：reason 回显未知键名截断到 64 字符。"""
    root = _make_root(tmp_path)
    _write_config(tmp_path / "Proj", {"schema_version": 1, "q" * 100: {}})
    with pytest.raises(RagError) as exc:
        pc.load_project_config(root)
    assert exc.value.code is ErrorCode.INVALID_CONFIG
    reason = exc.value.details["reason"]
    assert "q" * 64 in reason
    assert "q" * 65 not in reason


def test_config_digest_stable_across_different_absolute_roots(tmp_path):
    """F-I #3（P2 `CONFIG_CHANGED` 增量降级的前提）：同一份配置分别落在两个
    不同绝对根（不同目录名/层级）下，`config_digest` 必须相等——证明摘要
    不含绝对路径成分，漏了会导致无谓全量重建。"""
    data = {
        "schema_version": 1,
        "text": {"include": ["Source/**"], "exclude": ["**/Saved/**"], "max_file_bytes": 456},
        "assets": {"enabled": True, "mounts": ["/Game", "/Custom"], "exclude": ["X/Y"]},
    }
    root_a = tmp_path / "alpha" / "ProjOne"
    root_b = tmp_path / "deep" / "nested" / "路径不同" / "ProjTwo"
    for root in (root_a, root_b):
        (root / ".rag").mkdir(parents=True)
        (root / "Proj.uproject").write_text("{}", encoding="utf-8")
        _write_config(root, data)
    digest_a = pc.load_project_config(str(root_a)).config_digest
    digest_b = pc.load_project_config(str(root_b)).config_digest
    assert digest_a == digest_b

    # 无文件默认态同样跨根稳定（默认摘要与本机 tmp 前缀无关）
    default_a = pc.load_project_config(str(tmp_path / "bare" / "A"))
    default_b = pc.load_project_config(str(tmp_path / "其它层" / "B"))
    assert default_a.config_digest == default_b.config_digest
