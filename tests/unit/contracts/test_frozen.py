"""T1-04：frozen.py 与 08 附录 A（A.1–A.8）逐项一致。

测试解析 `docs/design/08-验收与工程门禁.md` 附录 A 的表格行 `| \\`key\\` | value | ... |`：
- 单字面量值（数值/字符串）→ 与 `FROZEN[key]` 相等；
- 组合键（如 `top_k_default` / `top_k_max`）→ 拆成两个 FROZEN 键；
- 散文式条目 → 按本文件给出的“附录键 → 等价结构”逐项对照。
附录 A.9 不在范围；附录本身不得修改。
"""

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

from unreal_rag.contracts import frozen

DOC = Path(__file__).resolve().parents[3] / "docs" / "design" / "08-验收与工程门禁.md"

Handler = Callable[[str, str, str], None]


# ---------- 解析附录 A ----------


def _appendix_rows() -> list[tuple[str, str, str]]:
    """(键单元, 值单元, 说明单元)，从 `## 附录 A` 到 `### A.9`。"""
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, l in enumerate(lines) if l.startswith("## 附录 A"))
    end = next(i for i, l in enumerate(lines) if l.startswith("### A.9"))
    rows: list[tuple[str, str, str]] = []
    for line in lines[start:end]:
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.split("|")]
        key_cell, value_cell = cells[1], cells[2]
        if not key_cell.startswith("`"):
            continue  # 表头 / 分隔行
        # 说明列可能含 `|`（如 `structured|generic|fallback`），取余下全部单元
        rows.append((key_cell, value_cell, "|".join(cells[3:-1]).strip()))
    return rows


def _rows_by_key() -> dict[str, tuple[str, str]]:
    out: dict[str, tuple[str, str]] = {}
    for key_cell, value, desc in _appendix_rows():
        for key in re.findall(r"`([^`]+)`", key_cell):
            assert key not in out, f"附录键重复：{key}"
            out[key] = (value, desc)
    return out


def _tok(cell: str) -> tuple[str, ...]:
    return tuple(re.findall(r"`([^`]+)`", cell))


def _const_name(key: str) -> str:
    return re.sub(r"[^A-Z0-9]+", "_", key.upper()).strip("_")


# ---------- 散文式条目的等价结构对照 ----------


def _combo(index: int) -> Handler:
    def check(key: str, value: str, desc: str) -> None:
        tokens = _tok(value)
        assert len(tokens) == 2, value
        assert frozen.FROZEN[key] == int(tokens[index]), key

    return check


def _check_channel_weight(key: str, value: str, desc: str) -> None:
    assert "各通道等权" in desc
    pairs = re.findall(r"(\w+) ([\d.]+)", value)
    assert len(pairs) == 5
    assert frozen.CHANNEL_WEIGHT == {k: float(v) for k, v in pairs}
    assert set(frozen.CHANNEL_WEIGHT) == {"lexical", "dense", "symbol", "asset", "engine"}


def _check_file_key(key: str, value: str, desc: str) -> None:
    assert "sha256" in value and "UTF-8" in value and "小写" in value
    assert frozen.FROZEN[key] == int(_tok(value)[1]) == 40
    assert "dense/<file_key>.npy" in desc


def _check_build_lock(key: str, value: str, desc: str) -> None:
    mechanism, lock_file, byte_range = _tok(value)
    start, end = (int(x) for x in re.findall(r"\d+", byte_range))
    assert "独占" in value and "OS 释放" in value
    diag = tuple(re.findall(r'"(\w+)"', _tok(desc)[0]))
    assert frozen.BUILD_LOCK == {
        "mechanism": mechanism,
        "file": lock_file,
        "range_start": start,
        "range_end_exclusive": end,
        "diagnostic_fields": diag,
    }
    assert "仅供诊断" in desc


def _check_asset_object_path_pattern(key: str, value: str, desc: str) -> None:
    # 附录该行把正则写在双引号内（上一行 symbol_query_pattern 未加引号）；正则本身不含引号
    pattern = _tok(value)[0]
    assert pattern.startswith('"') and pattern.endswith('"')
    assert frozen.FROZEN[key] == pattern.strip('"')
    assert "references" in desc


def _check_tuple(key: str, value: str, desc: str) -> None:
    assert frozen.FROZEN[key] == _tok(value), key


def _check_decode_order(key: str, value: str, desc: str) -> None:
    steps = _tok(value)[0].split(" → ")
    # 附录步骤名 → frozen.py 标识符
    names = {
        "UTF-8 严格": "utf-8-strict",
        "BOM UTF-16": "utf-16-bom",
        "GBK(errors=replace, lossy)": "gbk-replace",
        "UTF-8(errors=replace, lossy)": "utf-8-replace",
        "跳过": "skip",
    }
    assert tuple(names[s] for s in steps) == frozen.DECODE_ORDER
    assert "前两步" in desc and frozen.DECODE_OK_STEPS == 2


_CODE_PARSERS = ("tree-sitter", "vue", "structured", "markdown", "generic")


def _check_file_type_parsers(key: str, value: str, desc: str) -> None:
    groups = value.split("：", 1)[1].split("；")
    assert len(groups) == 6
    structured: set[str] = set()
    generic: set[str] = set()
    for group, parser in zip(groups[:5], _CODE_PARSERS, strict=True):
        # 扩展名列表写在同一个反引号内（如 `.cpp .h …`），按空白拆分
        exts = [ext for token in _tok(group) for ext in token.split() if ext.startswith(".")]
        assert exts, group
        status = re.search(r"（`(structured|generic)`", group).group(1)
        for ext in exts:
            assert frozen.FILE_TYPE_PARSERS[ext] == parser, ext
            (structured if status == "structured" else generic).add(ext)
    assert frozen.STRUCTURED_EXT == frozenset(structured)
    assert frozen.GENERIC_EXT == frozenset(generic)
    assert set(frozen.FILE_TYPE_PARSERS) == structured | generic
    # 注册表外与无扩展名 → 只要可解码即通用切块，不跳过
    assert "不跳过" in groups[5] and _tok(groups[5]) == ("generic",)
    assert frozen.UNREGISTERED_EXT_STATUS == "generic"
    # 说明列：parse_status 闭合 structured|generic|fallback
    assert re.search(r"闭合 `structured\|generic\|fallback`", desc)
    assert frozen.PARSE_STATUS_CLOSED == ("structured", "generic", "fallback")


def _check_chunker(key: str, value: str, desc: str) -> None:
    c = frozen.CHUNKER_1_0_0
    code, fallback, markdown, structured, embed = value.split("；")

    def nums(segment: str) -> list[str]:
        return re.findall(r"\d+", segment)

    assert "每个顶层符号一个 chunk" in code
    assert nums(code) == [str(c["code"]["max_lines"])] * 2 + [str(c["code"]["overlap_lines"])]
    assert nums(fallback) == [str(c["fallback"]["max_chars"]), str(c["fallback"]["overlap_chars"])]
    assert "按标题分节" in markdown and nums(markdown) == [str(c["markdown"]["max_chars"])]
    assert "顶层键一个 chunk" in structured
    assert nums(structured) == [str(c["structured"]["array_chunk_elements"])]
    assert nums(embed)[0] == str(c["embed_max_tokens"]) and "截断" in embed
    # 嵌入输入截断与 embedding@1.0.0 上限一致
    assert c["embed_max_tokens"] == frozen.EMBEDDING_1_0_0["max_tokens"]


def _check_parser(key: str, value: str, desc: str) -> None:
    p = frozen.PARSER_1_0_0
    cpp, csharp, python, tsjs, overload = value.split("；")
    assert cpp.startswith("C++：") and _tok(cpp) == ("::",) and "不含模板参数" in cpp
    assert p["cpp"] == {"separator": "::", "template_params": False}
    assert csharp.startswith("C#：") and _tok(csharp) == ("Namespace.Outer.Inner.Member",)
    assert p["csharp"] == {"separator": "."}
    assert python.startswith("Python：")
    assert _tok(python) == ("module.path::Class::function", "/", ".")
    assert "相对路径去扩展名" in python
    assert p["python"] == {"separator": "::", "module_path": "relative-path-no-ext-dots"}
    assert tsjs.startswith("TypeScript/JavaScript：")
    assert _tok(tsjs) == ("module.path::Outer::function", "import")
    assert "模块路径规则同 Python" in tsjs and "按导出名解析" in tsjs
    assert p["tsjs"] == {
        "separator": "::",
        "module_path": "relative-path-no-ext-dots",
        "import_exports": "by-export-name",
    }
    assert "以参数类型消歧" in overload and "首个声明" in overload
    assert _tok(overload) == ("diagnostics.ambiguous_symbols",)
    assert p["overload_resolution"] == "param-types-else-first-declaration"
    assert p["ambiguous_counter"] == "diagnostics.ambiguous_symbols"


def _check_content_normalization(key: str, value: str, desc: str) -> None:
    line_endings, trailing, encoding = value.split("、")  # 值单元无反引号
    assert line_endings == "LF 行尾"
    assert trailing == "去除行尾空白"
    assert encoding == "UTF-8 无 BOM"
    assert frozen.CONTENT_NORMALIZATION == {
        "line_endings": "LF",
        "strip_trailing_whitespace": True,
        "encoding": "UTF-8",
        "bom": False,
    }


def _check_asset_semantic_sections(key: str, value: str, desc: str) -> None:
    assert value == "04 第 2.5.1 节表格"
    assert frozen.FROZEN[key] == {"ref": "04 §2.5.1", "contract": _tok(desc)[0]}
    assert _tok(desc)[0] == "extractor@1.0.0"


def _check_bridge_requirement(key: str, value: str, desc: str) -> None:
    protocol, api = re.findall(r"v(\d+)", value)
    assert frozen.BRIDGE_REQUIREMENT == {"bridge_protocol_min": int(protocol), "handler_api_min": int(api)}
    assert "get_bridge_capabilities" in desc


def _check_model(key: str, value: str, desc: str) -> None:
    repo, revision = _tok(value)
    assert re.fullmatch(r"[0-9a-f]{40}", revision)
    assert frozen.FROZEN[key] == {"repo_id": repo, "revision": revision}


def _check_embedding_1_0_0(key: str, value: str, desc: str) -> None:
    dim, normalize, pooling, max_tokens, prefix = value.split("、")
    assert _tok(dim) == (str(frozen.EMBEDDING_1_0_0["dim"]),)
    assert _tok(normalize) == (frozen.EMBEDDING_1_0_0["normalize"],)
    assert pooling == "CLS 池化" and frozen.EMBEDDING_1_0_0["pooling"] == "cls"
    assert _tok(max_tokens) == (str(frozen.EMBEDDING_1_0_0["max_tokens"]),)
    assert prefix == "无查询/文档前缀"
    assert frozen.EMBEDDING_1_0_0["query_prefix"] is None
    assert frozen.EMBEDDING_1_0_0["document_prefix"] is None


def _check_reranker_1_0_0(key: str, value: str, desc: str) -> None:
    r = frozen.RERANKER_1_0_0
    inputs, dtype, max_tokens, score, normalize = value.split("，")
    assert inputs == "输入 `(query, candidate.content)` 对" and r["input"] == "(query, candidate.content)"
    assert dtype == "fp16" and r["dtype"] == "float16"
    assert _tok(max_tokens) == (str(r["max_tokens"]),) and "超长截断" in max_tokens
    assert r["truncate_overlong"] is True
    assert score == "输出 sigmoid 前 logits 作为 `score`" and r["score"] == "pre-sigmoid-logits"
    assert normalize == "不归一化" and r["normalize"] is False


def _check_artifact(key: str, value: str, desc: str) -> None:
    tokens = _tok(value)
    dirs = {"embedding_artifact": tokens[0], "reranker_artifact": tokens[1]}
    assert "原始 safetensors 权重" in value and "SHA-256" in value
    manifest = tokens[2]
    assert manifest == "manifest.json"
    assert frozen.FROZEN[key] == {
        "format": "safetensors",
        "dir": dirs[key],
        "digest": "sha256-of-weight-files",
        "manifest": manifest,
    }
    assert frozen.FROZEN[key]["dir"].startswith("models/")
    assert "PyTorch + Transformers" in desc


def _check_inference_backend(key: str, value: str, desc: str) -> None:
    torch, wheel, platform, locked_by = _tok(value)
    assert frozen.INFERENCE_BACKEND == {
        "torch": torch,
        "wheel": wheel,
        "platform": platform,
        "transformers_version_locked_by": locked_by,
    }
    assert "CUDA 运行时随 wheel 分发" in value


def _check_topics(key: str, value: str, desc: str) -> None:
    count = int(re.match(r"(\d+)", value).group(1))
    assert frozen.TOPICS == _tok(value)
    assert len(frozen.TOPICS) == count == len(set(frozen.TOPICS))
    assert "core" not in frozen.TOPICS


def _check_engine_source_inventory(key: str, value: str, desc: str) -> None:
    assert _tok(value) == ("immutable_snapshot",)
    assert "完整 VCS commit" in value and "时间戳不参与摘要" in value
    assert frozen.ENGINE_SOURCE_INVENTORY == {
        "modes": ("immutable_snapshot", "vcs_commit"),
        "timestamp_in_digest": False,
    }


def _coverage_counter(key: str, value: str, desc: str) -> None:
    assert value.startswith("不进入库，计入 ")
    assert frozen.FROZEN[key] == {"ingested": False, "coverage_counter": _tok(value)[0]}


def _check_docs_locales(key: str, value: str, desc: str) -> None:
    assert value == "必填、无默认值" and "不回退" in desc
    assert frozen.DOCS_LOCALES == {"required": True, "default": None}


def _check_module_topic_map(key: str, value: str, desc: str) -> None:
    assert value.startswith("有序，首条命中：")
    pairs: list[tuple[str, str]] = []
    fallback = None
    for group in value.split("：", 1)[1].split("；"):
        if group.startswith("其余"):
            fallback = _tok(group)[0]
            continue
        tokens = _tok(group)
        pairs.extend((pattern, tokens[-1]) for pattern in tokens[:-1])
    assert tuple(pairs) == frozen.MODULE_TOPIC_MAP
    assert len(frozen.MODULE_TOPIC_MAP) > 0
    assert fallback == frozen.MODULE_TOPIC_FALLBACK == "core"
    # 专题必须在 topics 闭合集合内，或为兜底 core
    assert {topic for _, topic in pairs} <= set(frozen.TOPICS) | {fallback}


def _check_docs_topic_map(key: str, value: str, desc: str) -> None:
    assert frozen.FROZEN[key] == _tok(value)[0] == "docs_topic_map.yaml"
    assert "P6 首次抓取后" in value


def _check_golden_split(key: str, value: str, desc: str) -> None:
    g = frozen.GOLDEN_SPLIT
    for name, domains, per_domain, total in re.findall(
        r"`(\w+)` (\d+) 领域 × (\d+) = `(\d+)`", value
    ):
        assert g[name] == {"domains": int(domains), "per_domain": int(per_domain), "total": int(total)}
        assert int(domains) * int(per_domain) == int(total)
    assert "regression" in g and "按缺陷追加" in value
    assert set(g) == {"tune", "test", "regression"}


def _threshold(op: str) -> Handler:
    def check(key: str, value: str, desc: str) -> None:
        token = _tok(value)[0]
        m = re.fullmatch(rf"{re.escape(op)}\s*([\d.]+)", token)
        assert m, value
        assert frozen.FROZEN[key] == (op, float(m.group(1))), key

    return check


def _percent(key: str, value: str, desc: str) -> None:
    m = re.fullmatch(r"(\d+(?:\.\d+)?)%", _tok(value)[0])
    assert m, value
    assert frozen.FROZEN[key] == (">=", float(m.group(1)) / 100), key


def _check_evidence_accuracy(key: str, value: str, desc: str) -> None:
    acc, false_certainty = _tok(value)
    assert frozen.EVIDENCE_ACCURACY == {
        "accuracy": (">=", float(acc.split()[1])),
        "false_certainty_count": ("==", int(false_certainty)),
    }
    assert "必须为 0" in desc


def _exact_zero(key: str, value: str, desc: str) -> None:
    """“0” 即必须恰好为 0。"""
    assert _tok(value) == ("0",)
    assert frozen.FROZEN[key] == ("==", 0), key


def _check_rerank_ndcg_gain(key: str, value: str, desc: str) -> None:
    assert value == "重排后 nDCG@10 不低于融合顺序"
    assert frozen.RERANK_NDCG_GAIN == (">=", 0.0)  # 重排 nDCG@10 − 融合顺序 nDCG@10 ≥ 0
    assert "不得劣化" in desc


def _check_incremental_build_s(key: str, value: str, desc: str) -> None:
    m = re.fullmatch(r"改 (\d+) 个文件 ≤ `(\d+)`", value)
    assert m, value
    assert frozen.INCREMENTAL_BUILD_S == {
        "files_changed": int(m.group(1)),
        "max_seconds": ("<=", int(m.group(2))),
    }
    assert "含模型已加载" in desc


def _check_build_time_budget(key: str, value: str, desc: str) -> None:
    m = re.fullmatch(r"`(\d+) chunk ≤ (\d+) min`", value)
    assert m, value
    assert frozen.BUILD_TIME_BUDGET == {"chunks": int(m.group(1)), "max_seconds": ("<=", int(m.group(2)) * 60)}


def _check_managed_python(key: str, value: str, desc: str) -> None:
    assert value.startswith("CPython ")
    assert _tok(value) == (frozen.MANAGED_PYTHON["version"],)
    assert "python-build-standalone" in value and "x86_64-pc-windows" in value
    assert frozen.MANAGED_PYTHON == {
        "implementation": "CPython",
        "version": "3.12",
        "build": "python-build-standalone",
        "platform": "x86_64-pc-windows",
        "patch_locked_by": _tok(desc)[0],
    }
    assert _tok(desc) == ("artifacts.json",)


def _check_windows(key: str, value: str, desc: str) -> None:
    os_tokens = _tok(value)[:2]
    assert "x64" in value and "4 GiB" in value
    assert frozen.WINDOWS == {
        "os": os_tokens,
        "arch": "x64",
        "vram_min_bytes": 4 * 1024**3,
        "driver_min": _tok(value)[2],
    }
    # 与 A.5 同值
    assert frozen.WINDOWS["vram_min_bytes"] == frozen.VRAM_MIN_BYTES
    assert frozen.WINDOWS["driver_min"] == frozen.NVIDIA_DRIVER_MIN


def _check_npm_package(key: str, value: str, desc: str) -> None:
    tokens = _tok(value)
    assert "不含中心" in value and len(set(tokens)) == 1
    assert frozen.NPM_PACKAGE == {"name": tokens[0], "bin": (tokens[1],), "includes_center": False}


def _check_version(key: str, value: str, desc: str) -> None:
    """带全角括注的精确版本串：`1.4.15`（精确）、`570.65`（Windows）。"""
    m = re.fullmatch(r"`([^`]+)`（[^（）]*）", value)
    assert m, value
    assert frozen.FROZEN[key] == m.group(1)


def _check_center_distribution(key: str, value: str, desc: str) -> None:
    package, group, script, again = _tok(value)
    assert group == again == "[center]" and "中心独立于 npm" in desc
    assert frozen.CENTER_DISTRIBUTION == {
        "package": package,
        "optional_group": group.strip("[]"),
        "script": script,
    }


def _check_release_channel(key: str, value: str, desc: str) -> None:
    assert "GitHub Releases" in value and "团队私有 registry" in value and "补签名" in value
    assert frozen.RELEASE_CHANNEL == {"project_artifacts": "GitHub Releases", "npm": "team-private-registry"}


def _check_host_config_paths(key: str, value: str, desc: str) -> None:
    tokens = _tok(value)
    assert len(tokens) % 2 == 0
    assert frozen.HOST_CONFIG_PATHS == dict(zip(tokens[0::2], tokens[1::2], strict=True))


# 组合键：值单元形如 `10` / `50`，拆成两个 FROZEN 键
_COMBO_INDEX = {
    "top_k_default": 0,
    "top_k_max": 1,
    "center_connect_timeout_s": 0,
    "center_total_timeout_s": 1,
    "symbol_find_limit_default": 0,
    "symbol_find_limit_max": 1,
    "topics_max": 0,
    "topic_name_max_chars": 1,
    "libraries_max": 0,
    "library_chunks_max": 1,
    "concurrency": 0,
    "queue": 1,
    "fetch_connect_timeout_s": 0,
    "fetch_read_timeout_s": 1,
    "topic_ready_min_chunks": 0,
    "topic_ready_min_documents": 1,
    "query_p50_ms": 0,
    "query_p95_ms": 1,
}

# 散文式条目：附录键 → 对照函数
_STRUCTURE: dict[str, Handler] = {
    "channel_weight": _check_channel_weight,
    "file_key": _check_file_key,
    "build_lock": _check_build_lock,
    "asset_object_path_pattern": _check_asset_object_path_pattern,
    "text_include_default": _check_tuple,
    "text_exclude_default": _check_tuple,
    "decode_order": _check_decode_order,
    "file_type_parsers": _check_file_type_parsers,
    "chunker@1.0.0": _check_chunker,
    "content_normalization": _check_content_normalization,
    "parser@1.0.0": _check_parser,
    "asset_semantic_sections": _check_asset_semantic_sections,
    "bridge_requirement": _check_bridge_requirement,
    "ue_mcp_version": _check_version,
    "nvidia_driver_min": _check_version,
    "embedding_model": _check_model,
    "reranker_model": _check_model,
    "embedding@1.0.0": _check_embedding_1_0_0,
    "reranker@1.0.0": _check_reranker_1_0_0,
    "embedding_artifact": _check_artifact,
    "reranker_artifact": _check_artifact,
    "inference_backend": _check_inference_backend,
    "topics": _check_topics,
    "parts": _check_tuple,
    "engine_source_globs": _check_tuple,
    "engine_source_inventory": _check_engine_source_inventory,
    "docs_version_unknown": _coverage_counter,
    "docs_unmapped": _coverage_counter,
    "docs_locales": _check_docs_locales,
    "module_topic_map": _check_module_topic_map,
    "docs_topic_map": _check_docs_topic_map,
    "golden_split": _check_golden_split,
    "recall_at_10": _threshold(">="),
    "mrr_at_10": _threshold(">="),
    "ndcg_at_10": _threshold(">="),
    "evidence_accuracy": _check_evidence_accuracy,
    "relationship_path_hit_rate": _threshold(">="),
    "traceability": _percent,
    "conflict_retention": _percent,
    "incremental_equivalence": _percent,
    "cross_version_pollution": _exact_zero,
    "asset_semantic_recall_at_10": _threshold(">="),
    "rerank_ndcg_gain": _check_rerank_ndcg_gain,
    "cold_process_ready_s": _threshold("<="),
    "incremental_build_s": _check_incremental_build_s,
    "build_time_budget": _check_build_time_budget,
    "managed_python": _check_managed_python,
    "windows": _check_windows,
    "npm_package": _check_npm_package,
    "center_distribution": _check_center_distribution,
    "release_channel": _check_release_channel,
    "host_config_paths": _check_host_config_paths,
}
for _key, _index in _COMBO_INDEX.items():
    _STRUCTURE[_key] = _combo(_index)


def _literal(value_cell: str) -> Any:
    """单字面量值单元：整数按 int，其余（含版本号、模式串、正则、路径模板）逐字字符串。"""
    tokens = _tok(value_cell)
    assert len(tokens) == 1, f"值单元不是单字面量：{value_cell!r}"
    token = tokens[0]
    assert value_cell == f"`{token}`"
    return int(token) if re.fullmatch(r"-?\d+", token) else token


# ---------- 主测试 ----------


def test_frozen_matches_appendix_a():
    rows = _rows_by_key()
    assert len(rows) > 100, "附录 A 解析异常"

    # 每个附录键都在 FROZEN 中；FROZEN 不含附录外的键
    missing = sorted(set(rows) - set(frozen.FROZEN))
    assert not missing, f"FROZEN 缺少附录键：{missing}"
    extra = sorted(set(frozen.FROZEN) - set(rows))
    assert not extra, f"FROZEN 含附录外键：{extra}"

    for key, (value, desc) in rows.items():
        # 大写蛇形模块常量与 FROZEN 同值
        assert getattr(frozen, _const_name(key)) == frozen.FROZEN[key], key
        handler = _STRUCTURE.get(key)
        if handler is None:
            expected = _literal(value)
            assert type(frozen.FROZEN[key]) is type(expected), (key, frozen.FROZEN[key], expected)
            assert frozen.FROZEN[key] == expected, key
        else:
            handler(key, value, desc)
            assert frozen.FROZEN[key] == getattr(frozen, _const_name(key)), key
