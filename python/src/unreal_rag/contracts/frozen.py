"""冻结值：08 附录 A.1–A.8 的唯一实现侧来源。

约定：
- 模块常量名 = 附录键名的大写蛇形形式（`rrf_k` → `RRF_K`，`chunker@1.0.0` → `CHUNKER_1_0_0`）；
  `FROZEN` 以附录键名（小写原样）索引同一对象，供测试逐项对照。
- 数值逐字。散文式条目用等价结构表达：
  - `decode_order`：`DECODE_ORDER` 步骤标识符元组；
  - `file_type_parsers`：`FILE_TYPE_PARSERS` 扩展名（带点、小写）→ 解析器名，
    `STRUCTURED_EXT` / `GENERIC_EXT` 为 `parse_status` 两个集合；
  - `module_topic_map`：`MODULE_TOPIC_MAP` 为 `(模式, 专题键)` 有序元组，首条命中，
    未命中走 `MODULE_TOPIC_FALLBACK`；
  - `chunker@1.0.0` / `parser@1.0.0` / `embedding@1.0.0` / `reranker@1.0.0`：契约内容的结构化字典；
  - A.8 的门槛为 `(比较符, 值)`，百分比换算为小数（`100%` → `1.0`）；
  - `asset_object_path_pattern` 去掉附录该行的外层双引号（正则本身不含引号）。
- A.9（UE-MCP golden）不在本文件范围。

冻结值变更 = 设计变更：先改 08 附录 A，再改本文件并重跑受影响阶段与 E2E。
"""

from __future__ import annotations

from typing import Any

__all__ = ["FROZEN"]

# ---------------------------------------------------------------- A.1 检索

RRF_K = 60  # RRF 常数
CHANNEL_WEIGHT: dict[str, float] = {
    "lexical": 1.0,
    "dense": 1.0,
    "symbol": 1.0,
    "asset": 1.0,
    "engine": 1.0,
}  # 各通道等权；关系通道不参与 RRF
CANDIDATES_PER_CHANNEL = 100  # 每通道进入融合的候选上限
TOP_K_DEFAULT = 10  # limit 默认值（重排后生效）
TOP_K_MAX = 50  # limit 上限 = rerank_pool
PROJECT_QUERY_TIMEOUT_S = 5  # 项目域查询总预算
CENTER_CONNECT_TIMEOUT_S = 3  # 中心请求连接超时
CENTER_TOTAL_TIMEOUT_S = 10  # 中心请求总超时
CLAIMS_MAX = 20  # 单请求 claims 条数上限
CONTENT_MAX_BYTES = 4096  # 单项 content 字节上限（按字符边界截断）
RESPONSE_MAX_BYTES = 262144  # 响应总字节上限（256 KiB）
PATH_FANOUT_PER_ENDPOINT = 32  # 路径遍历每端点每跳的出边上限
PATHS_MAX_PER_CLAIM = 20  # 单个路径 claim 的路径条数上限
TRAVERSAL_STEPS_MAX = 5000  # 单请求总遍历步数上限
SYMBOL_FIND_LIMIT_DEFAULT = 20
SYMBOL_FIND_LIMIT_MAX = 200
SYMBOL_PREFIX_MAX = 200  # 符号前缀匹配返回上限
DENSE_SEARCH = "exact"  # 精确暴力点积，不引入近似索引
FTS5_TOKENIZER = "unicode61"
RERANK_POOL = 50  # 进入重排的融合结果条数
RERANK_TIMEOUT_MS = 1000  # 超时按融合顺序返回并置 rerank_status=timeout
RERANK_BATCH = 50  # 重排单批 (query, candidate) 对数

# ---------------------------------------------------------------- A.2 存储

RECONCILE_INTERVAL_S = 60  # 对账扫描节流间隔
RECONCILE_OVERDUE_S = 300  # checked_at 超过该秒数 → CHECK_OVERDUE
STAGING_TMP_RETENTION = "无时间保留"  # 仅在锁可得时清理
EMBEDDINGS_CACHE_MAX_ENTRIES = 500000  # 超出按最近使用时间淘汰
TRACE_RING_SIZE = 1000  # 轨迹环形缓冲条数
WATCH_DEBOUNCE_S = 2  # 脏集静默后触发自动增量的等待
WATCH_QUEUE_MAX = 4096  # 监视器事件队列上限
PROJECT_IDLE_S = 1800  # 项目连续无调用后释放索引显存与监视器

#: file_key = sha256(UTF-8(规范化相对路径，小写)) 的 hex 前 40 字符；
#: 也是 `dense/<file_key>.npy` 的文件名。值为 hex 前缀字符数
FILE_KEY = 40

BUILD_LOCK: dict[str, Any] = {
    "mechanism": "LockFileEx",
    "file": "store/lock",
    "range_start": 0,
    "range_end_exclusive": 1,  # 字节范围 [0, 1) 独占；进程死亡由 OS 释放
    "diagnostic_fields": ("pid", "started_at"),  # 文件内 JSON 仅供诊断
}

SYMBOL_QUERY_PATTERN = r"^[A-Za-z_][A-Za-z0-9_]*(::[A-Za-z_][A-Za-z0-9_]*)*$"
ASSET_OBJECT_PATH_PATTERN = r"/[A-Za-z0-9_]+(?:/[A-Za-z0-9_]+)+"  # 文本中资产引用字面量

# ---------------------------------------------------------------- A.3 采集

TEXT_INCLUDE_DEFAULT: tuple[str, ...] = (
    "Source/**",
    "Plugins/*/Source/**",
    "Config/**",
    "*.uproject",
    "*.uplugin",
    "*.ini",
    "**/*.md",
)
#: 同时是不可覆盖的安全排除
TEXT_EXCLUDE_DEFAULT: tuple[str, ...] = (
    "**/.git/**",
    "**/.rag/**",
    "**/Binaries/**",
    "**/Intermediate/**",
    "**/Saved/**",
    "**/DerivedDataCache/**",
    "**/node_modules/**",
)
MAX_FILE_BYTES = 2097152  # 2 MiB；配置 0 即取此值
INVENTORY_HASH_THREADS = 8  # 盘点与哈希并发
PARSE_THREADS = 4  # 解析并发

#: 解码顺序：UTF-8 严格 → BOM UTF-16 → GBK(errors=replace, lossy) → UTF-8(errors=replace, lossy) → 跳过
DECODE_ORDER: tuple[str, ...] = ("utf-8-strict", "utf-16-bom", "gbk-replace", "utf-8-replace", "skip")
DECODE_OK_STEPS = 2  # 前两步成功为 ok

#: 解析器注册表（数据表，扩展名不区分大小写，键带点且小写）
FILE_TYPE_PARSERS: dict[str, str] = {
    # tree-sitter（structured）
    ".cpp": "tree-sitter",
    ".h": "tree-sitter",
    ".hpp": "tree-sitter",
    ".hh": "tree-sitter",
    ".c": "tree-sitter",
    ".cc": "tree-sitter",
    ".cxx": "tree-sitter",
    ".inl": "tree-sitter",
    ".cs": "tree-sitter",
    ".py": "tree-sitter",
    ".ts": "tree-sitter",
    ".tsx": "tree-sitter",
    ".js": "tree-sitter",
    ".jsx": "tree-sitter",
    ".mjs": "tree-sitter",
    ".cjs": "tree-sitter",
    # 区域拆分 + script 按 TS/JS 解析（structured）
    ".vue": "vue",
    # 结构解析（structured）
    ".json": "structured",
    ".uproject": "structured",
    ".uplugin": "structured",
    ".yaml": "structured",
    ".yml": "structured",
    ".ini": "structured",
    ".toml": "structured",
    ".xml": "structured",
    ".config": "structured",
    # 标题切分（structured）
    ".md": "markdown",
    ".markdown": "markdown",
    # 通用切块（generic，无符号无边）
    ".txt": "generic",
    ".rst": "generic",
    ".as": "generic",
    ".html": "generic",
    ".htm": "generic",
    ".css": "generic",
    ".scss": "generic",
    ".sass": "generic",
    ".less": "generic",
    ".ps1": "generic",
    ".bat": "generic",
    ".cmd": "generic",
    ".sh": "generic",
    ".lua": "generic",
    ".csv": "generic",
    ".tsv": "generic",
    ".sql": "generic",
    ".go": "generic",
    ".java": "generic",
    ".kt": "generic",
    ".rs": "generic",
    ".rb": "generic",
    ".php": "generic",
    ".swift": "generic",
    ".m": "generic",
    ".mm": "generic",
}
STRUCTURED_EXT: frozenset[str] = frozenset(
    ext for ext, parser in FILE_TYPE_PARSERS.items() if parser != "generic"
)
GENERIC_EXT: frozenset[str] = frozenset(
    ext for ext, parser in FILE_TYPE_PARSERS.items() if parser == "generic"
)
PARSE_STATUS_CLOSED: tuple[str, ...] = ("structured", "generic", "fallback")
#: 注册表外的任何扩展名与无扩展名文件 → 只要可解码为文本即通用切块，不跳过
UNREGISTERED_EXT_STATUS = "generic"

CHUNKER_1_0_0: dict[str, Any] = {
    # 代码：每个顶层符号一个 chunk，超 400 行按 400 行切、重叠 20 行
    "code": {"max_lines": 400, "overlap_lines": 20},
    # 非结构与回退：≤ 2000 字符、重叠 200 字符
    "fallback": {"max_chars": 2000, "overlap_chars": 200},
    # Markdown：按标题分节，超 3000 字符再切
    "markdown": {"max_chars": 3000},
    # 结构化文件：顶层键一个 chunk（数组顶层每 20 个元素一个 chunk）
    "structured": {"array_chunk_elements": 20},
    # 嵌入输入截断（与 embedding@1.0.0 上限一致）
    "embed_max_tokens": 8192,
}
SEMANTIC_SECTION_MAX_CHARS = 2000  # 资产语义段单段上限

#: content_sha256 与语义段 content 的规范形式
CONTENT_NORMALIZATION: dict[str, Any] = {
    "line_endings": "LF",
    "strip_trailing_whitespace": True,
    "encoding": "UTF-8",
    "bom": False,
}

PARSER_1_0_0: dict[str, Any] = {
    # C++：命名空间与外围类以 :: 连接，不含模板参数
    "cpp": {"separator": "::", "template_params": False},
    # C#：Namespace.Outer.Inner.Member
    "csharp": {"separator": "."},
    # Python：module.path::Class::function；模块路径为相对路径去扩展名、/ 换 .
    "python": {"separator": "::", "module_path": "relative-path-no-ext-dots"},
    # TypeScript/JavaScript：module.path::Outer::function；import 的导出符号按导出名解析
    "tsjs": {
        "separator": "::",
        "module_path": "relative-path-no-ext-dots",
        "import_exports": "by-export-name",
    },
    # 重载以参数类型消歧，无法区分时取首个声明并计入 diagnostics.ambiguous_symbols
    "overload_resolution": "param-types-else-first-declaration",
    "ambiguous_counter": "diagnostics.ambiguous_symbols",
}

#: 语义段定义在 04 §2.5.1 的表格（extractor@1.0.0 内容，P3/P4 落地）
ASSET_SEMANTIC_SECTIONS: dict[str, str] = {"ref": "04 §2.5.1", "contract": "extractor@1.0.0"}

# ---------------------------------------------------------------- A.4 资产

UE_MCP_INSTALL_DIR = "%LOCALAPPDATA%/UnrealRAG/ue-mcp/"  # setup 安装位置；资产通道唯一拉起位置
UE_MCP_VERSION = "1.4.15"  # 精确；不符 → UE_MCP_INCOMPATIBLE
#: 桥接协议 ≥ v2 且 handler API ≥ v3；以 get_bridge_capabilities 实测为准
BRIDGE_REQUIREMENT: dict[str, int] = {"bridge_protocol_min": 2, "handler_api_min": 3}
PAGE_SIZE = 500  # asset.list_assets 分页
DEPENDENCY_BATCH = 50  # asset.get_asset_dependencies 每批资产数
GRAPH_NODES_MAX = 2000  # 单图读取节点上限，触及即 SNAPSHOT_PARTIAL
PROPERTY_DEPTH_MAX = 3  # 属性展开深度上限
EXPANDED_OBJECTS_MAX = 500  # 单次读取展开对象数上限
SNAPSHOT_TTL = 86400  # 快照年龄上限（秒，24 小时）
UE_MCP_INIT_TIMEOUT_S = 60  # 拉起 ue-mcp 并完成 MCP 初始化的上限

# ---------------------------------------------------------------- A.5 索引与模型

EMBEDDING_MODEL: dict[str, str] = {
    "repo_id": "BAAI/bge-m3",
    "revision": "5617a9f61b028005a4858fdac845db406aefb181",  # Hugging Face 修订
}
#: 维度 1024、归一化 l2、CLS 池化、最大 8192 token、无查询/文档前缀
EMBEDDING_1_0_0: dict[str, Any] = {
    "dim": 1024,
    "normalize": "l2",
    "pooling": "cls",
    "max_tokens": 8192,
    "query_prefix": None,
    "document_prefix": None,
}
RERANKER_MODEL: dict[str, str] = {
    "repo_id": "BAAI/bge-reranker-v2-m3",
    "revision": "953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e",  # Hugging Face 修订
}
#: 输入 (query, candidate.content) 对，fp16，最大 512 token（超长截断），
#: 输出 sigmoid 前 logits 作为 score，不归一化
RERANKER_1_0_0: dict[str, Any] = {
    "input": "(query, candidate.content)",
    "dtype": "float16",
    "max_tokens": 512,
    "truncate_overlong": True,
    "score": "pre-sigmoid-logits",
    "normalize": False,
}
#: 原始 safetensors 权重；摘要为权重文件 SHA-256，写入该目录 manifest.json
EMBEDDING_ARTIFACT: dict[str, str] = {
    "format": "safetensors",
    "dir": "models/embedding/bge-m3-5617a9f6/",
    "digest": "sha256-of-weight-files",
    "manifest": "manifest.json",
}
RERANKER_ARTIFACT: dict[str, str] = {
    "format": "safetensors",
    "dir": "models/reranker/bge-reranker-v2-m3-953dc6f6/",
    "digest": "sha256-of-weight-files",
    "manifest": "manifest.json",
}
#: PyTorch 2.11 + cu128 wheel（x86_64-pc-windows）；CUDA 运行时随 wheel 分发；
#: Transformers 版本由 artifacts.json 锁定；推理后端为 PyTorch + Transformers
INFERENCE_BACKEND: dict[str, str] = {
    "torch": "2.11",
    "wheel": "cu128",
    "platform": "x86_64-pc-windows",
    "transformers_version_locked_by": "artifacts.json",
}
INFERENCE_DTYPE = "float16"  # 嵌入与重排均 fp16；向量存储 float16
EMBED_BATCH = 64  # 嵌入批次大小（按 token 数自适应缩小）
VRAM_MIN_BYTES = 4294967296  # 4 GiB
NVIDIA_DRIVER_MIN = "570.65"  # cu128 wheel 的驱动下限

# ---------------------------------------------------------------- A.6 中心

REQUEST_BODY_MAX_BYTES = 65536  # 请求体上限（64 KiB）
LIMIT_MAX = 50  # limit 上限
TOPICS_MAX = 8  # filters.topics 数量
TOPIC_NAME_MAX_CHARS = 64  # filters.topics 单项长度
#: 28 个闭合英文键；filters.topics 只接受其中的键（core 不接受）
TOPICS: tuple[str, ...] = (
    "getting_started",
    "editor",
    "content_assets",
    "gameplay_framework",
    "cpp",
    "blueprint",
    "build_release",
    "platforms",
    "networking",
    "rendering",
    "materials",
    "lighting",
    "animation",
    "physics",
    "audio",
    "ai",
    "ui",
    "world_building",
    "landscape",
    "pcg",
    "niagara",
    "sequencer",
    "xr",
    "data_management",
    "plugins",
    "automation_testing",
    "performance",
    "collaboration",
)
PARTS: tuple[str, ...] = ("engine_source", "official_docs")  # filters.part 闭合枚举；省略 = 两部分
ENGINE_SOURCE_GLOBS: tuple[str, ...] = (
    "Engine/Source/**/*.{h,hpp,cpp,cs}",
    "Engine/Plugins/**/*.{h,hpp,cpp,cs,uplugin}",
    "Engine/Build/Build.version",
)
#: immutable_snapshot 或完整 VCS commit；时间戳不参与摘要
ENGINE_SOURCE_INVENTORY: dict[str, Any] = {
    "modes": ("immutable_snapshot", "vcs_commit"),
    "timestamp_in_digest": False,
}
#: 版本未知的页面不进入库，计入 coverage.version_unknown_pages
DOCS_VERSION_UNKNOWN: dict[str, Any] = {"ingested": False, "coverage_counter": "coverage.version_unknown_pages"}
#: 分类路径不匹配的页面不进入库，计入 coverage.unmapped_pages
DOCS_UNMAPPED: dict[str, Any] = {"ingested": False, "coverage_counter": "coverage.unmapped_pages"}
DOCS_LOCALES: dict[str, Any] = {"required": True, "default": None}  # 显式 locale；不回退

#: 源码 chunk 的 topic；有序、首条命中，未命中走 MODULE_TOPIC_FALLBACK。
#: 本表随中心分发包版本化，P6 按真实引擎目录复核后冻结。
MODULE_TOPIC_MAP: tuple[tuple[str, str], ...] = (
    ("Engine/Source/Runtime/Engine", "gameplay_framework"),
    ("Engine/Source/Runtime/Core", "core"),
    ("Engine/Source/Runtime/UObject", "gameplay_framework"),
    ("Engine/Source/Runtime/EngineSettings", "build_release"),
    ("Engine/Source/Editor/**", "editor"),
    ("Engine/Plugins/**/Blueprint*", "blueprint"),
    ("Engine/Source/Editor/BlueprintGraph", "blueprint"),
    ("Engine/Source/Editor/Kismet", "blueprint"),
    ("Engine/Plugins/Animation/**", "animation"),
    ("Engine/Source/Runtime/Engine/Animation", "animation"),
    ("Engine/Source/Editor/Animation", "animation"),
    ("Engine/Plugins/Renderer/**", "rendering"),
    ("Engine/Source/Runtime/RenderCore", "rendering"),
    ("Engine/Source/Runtime/RHI", "rendering"),
    ("Engine/Source/Runtime/OpenColorIO", "rendering"),
    ("Engine/Plugins/Editor/ModelingToolsEditorMode", "rendering"),
    ("Engine/Source/Runtime/Engine/Materials", "materials"),
    ("Engine/Source/Runtime/Engine/Private/Materials", "materials"),
    ("Engine/Source/Editor/MaterialEditor", "materials"),
    ("Engine/Source/Runtime/Lights", "lighting"),
    ("Engine/Source/Runtime/Engine/Private/Lights", "lighting"),
    ("Engine/Source/Runtime/PhysicsCore", "physics"),
    ("Engine/Source/Runtime/Physics", "physics"),
    ("Engine/Plugins/Experimental/Chaos*", "physics"),
    ("Engine/Source/Runtime/AudioMixer", "audio"),
    ("Engine/Source/Runtime/Audio", "audio"),
    ("Engine/Plugins/Runtime/Sound*", "audio"),
    ("Engine/Source/Runtime/Sound", "audio"),
    ("Engine/Source/Runtime/AIModule", "ai"),
    ("Engine/Plugins/AI*", "ai"),
    ("Engine/Source/Runtime/StateTree", "ai"),
    ("Engine/Source/Runtime/UMG", "ui"),
    ("Engine/Source/Runtime/Slate", "ui"),
    ("Engine/Source/Runtime/SlateCore", "ui"),
    ("Engine/Source/Editor/UMGEditor", "ui"),
    ("Engine/Plugins/Experimental/PCG*", "pcg"),
    ("Engine/Source/Runtime/PCG*", "pcg"),
    ("Engine/Plugins/FX/Niagara/**", "niagara"),
    ("Engine/Source/Runtime/MovieScene*", "sequencer"),
    ("Engine/Plugins/MovieScene/**", "sequencer"),
    ("Engine/Source/Editor/Sequencer", "sequencer"),
    ("Engine/Plugins/Runtime/OpenXR/**", "xr"),
    ("Engine/Source/Runtime/XR*", "xr"),
    ("Engine/Plugins/XR*", "xr"),
    ("Engine/Source/Runtime/Landscape", "landscape"),
    ("Engine/Source/Runtime/Foliage", "landscape"),
    ("Engine/Source/Runtime/NetCore", "networking"),
    ("Engine/Source/Runtime/Online*", "networking"),
    ("Engine/Plugins/Online*", "networking"),
    ("Engine/Source/Runtime/DeveloperSettings", "data_management"),
    ("Engine/Source/Runtime/DataRegistry", "data_management"),
    ("Engine/Source/Runtime/DataTable", "data_management"),
    ("Engine/Source/Runtime/Projects", "build_release"),
    ("Engine/Source/Runtime/ProjectPackaging", "build_release"),
    ("Engine/Source/Developer", "build_release"),
    ("Engine/Source/Runtime/Windows*", "platforms"),
    ("Engine/Source/Runtime/Apple*", "platforms"),
    ("Engine/Source/Runtime/Android*", "platforms"),
    ("Engine/Source/Runtime/Linux*", "platforms"),
    ("Engine/Source/Runtime/IOS*", "platforms"),
    ("Engine/Source/Runtime/Consoles", "platforms"),
    ("Engine/Source/Runtime/*Test*", "automation_testing"),
    ("Engine/Source/Developer/**/Automation*", "automation_testing"),
    ("Engine/Source/Runtime/ProfilingDebugging", "performance"),
    ("Engine/Source/Runtime/TraceLog", "performance"),
    ("Engine/Plugins/Developer/Concert*", "collaboration"),
    ("Engine/Source/Runtime/Concert*", "collaboration"),
    ("Engine/Plugins/Developer/SourceControl*", "collaboration"),
    ("Engine/Plugins/*/Content*", "content_assets"),
    ("Engine/Source/Runtime/Engine/Private/Assets", "content_assets"),
    ("Engine/Plugins/Plugin*", "plugins"),
    ("Engine/Source/Runtime/Engine/Classes/**", "gameplay_framework"),
)
MODULE_TOPIC_FALLBACK = "core"  # 其余 → core
DOCS_TOPIC_MAP = "docs_topic_map.yaml"  # 分类路径模式 → topics 键；P6 首次抓取后冻结
LIBRARIES_MAX = 8  # 首版中心承载上限
LIBRARY_CHUNKS_MAX = 5000000  # 超出 → build --apply 拒绝
RESPONSE_BODY_MAX_BYTES = 1048576  # 响应体上限（1 MiB）
REQUEST_BUDGET_S = 2  # 单请求处理上限；超出 → 503 BUDGET_EXHAUSTED
CONCURRENCY = 4  # 同时处理数
QUEUE = 32  # 等待队列；满 → 429 BUSY
FETCH_FILE_MAX_BYTES = 10485760  # 单文件上限（10 MiB）
FETCH_TOTAL_MAX_BYTES = 2147483648  # 单次构建总量上限（2 GiB）
FETCH_CONNECT_TIMEOUT_S = 10
FETCH_READ_TIMEOUT_S = 60
FETCH_USER_AGENT = "unreal-rag-center/<version>"  # 固定 UA
FETCH_REDIRECT_MAX = 5  # 仅同主机；跨主机重定向拒绝
TOPIC_READY_MIN_CHUNKS = 100  # 与 TOPIC_READY_MIN_DOCUMENTS 同时满足为 ready
TOPIC_READY_MIN_DOCUMENTS = 20

# ---------------------------------------------------------------- A.7 运行时与发布

#: CPython 3.12（python-build-standalone，x86_64-pc-windows）；补丁号由 artifacts.json 的摘要锁定
MANAGED_PYTHON: dict[str, str] = {
    "implementation": "CPython",
    "version": "3.12",
    "build": "python-build-standalone",
    "platform": "x86_64-pc-windows",
    "patch_locked_by": "artifacts.json",
}
SYSTEM_PYTHON_RANGE = ">=3.12,<3.13"  # 不合规明确失败，不回退
NODE_MIN = 20  # 与 ue-mcp 的 engines 一致
COMPUTE = "cuda"  # 首版仅 NVIDIA GPU（PyTorch cu128）；无 CPU 路径
#: 平台矩阵；NVIDIA GPU ≥ 4 GiB 显存，驱动 ≥ 570.65
WINDOWS: dict[str, Any] = {
    "os": ("Windows 10 22H2+", "Windows 11"),
    "arch": "x64",
    "vram_min_bytes": 4294967296,
    "driver_min": "570.65",
}
#: 唯一可执行 unreal-rag-mcp；不含中心
NPM_PACKAGE: dict[str, Any] = {
    "name": "unreal-rag-mcp",
    "bin": ("unreal-rag-mcp",),
    "includes_center": False,
}
#: 中心独立于 npm；项目侧托管运行时安装同一包（不含 [center]）
CENTER_DISTRIBUTION: dict[str, str] = {
    "package": "unreal-rag",
    "optional_group": "center",
    "script": "unreal-rag-center",
}
#: 工件经本项目 GitHub Releases；npm 包首版经团队私有 registry，公开发布前补签名
RELEASE_CHANNEL: dict[str, str] = {
    "project_artifacts": "GitHub Releases",
    "npm": "team-private-registry",
}
#: 内置宿主适配器与固定路径；不支持自定义
HOST_CONFIG_PATHS: dict[str, str] = {
    "claude-code": "%USERPROFILE%/.claude.json",
    "cursor": "%USERPROFILE%/.cursor/mcp.json",
    "dsh": "%USERPROFILE%/.dsh/mcp.json",
}
CENTER_PROBE_FILE = "%LOCALAPPDATA%/UnrealRAG/center_probe.json"  # 最近一次 center set 探测结果

# ---------------------------------------------------------------- A.8 评测与性能预算

#: tune 调参用；test 只用于门禁（每领域至少 1 组成对负例）；regression 按缺陷追加
GOLDEN_SPLIT: dict[str, Any] = {
    "tune": {"domains": 10, "per_domain": 5, "total": 50},
    "test": {"domains": 10, "per_domain": 10, "total": 100},
    "regression": "append-on-defect",
}
RECALL_AT_10: tuple[str, float] = (">=", 0.85)
MRR_AT_10: tuple[str, float] = (">=", 0.65)
NDCG_AT_10: tuple[str, float] = (">=", 0.75)
#: sufficient 但依赖不合格证据的次数必须为 0
EVIDENCE_ACCURACY: dict[str, tuple[str, float]] = {
    "accuracy": (">=", 0.98),
    "false_certainty_count": ("==", 0),
}
RELATIONSHIP_PATH_HIT_RATE: tuple[str, float] = (">=", 0.85)
TRACEABILITY: tuple[str, float] = (">=", 1.0)
CROSS_VERSION_POLLUTION: tuple[str, float] = ("==", 0)
CONFLICT_RETENTION: tuple[str, float] = (">=", 1.0)
ASSET_SEMANTIC_RECALL_AT_10: tuple[str, float] = (">=", 0.8)  # assets 领域子集
#: 重排后 nDCG@10 − 融合顺序 nDCG@10 ≥ 0（不得劣化排序）
RERANK_NDCG_GAIN: tuple[str, float] = (">=", 0.0)
QUERY_P50_MS = 100  # 10 万 chunk 项目库（含 GPU 重排），参考机 RTX 5060 Ti；warm 状态
QUERY_P95_MS = 300
COLD_PROCESS_READY_S: tuple[str, float] = ("<=", 15)  # 进程启动到模型加载完成、首个可查询
CENTER_SEARCH_P95_MS = 200  # 本机 serve，单库 250 万 chunk
COMBINED_QUERY_P95_MS = 500  # domain=all
#: 改 1 个文件（含模型已加载）
INCREMENTAL_BUILD_S: dict[str, Any] = {"files_changed": 1, "max_seconds": ("<=", 5)}
#: 10000 chunk ≤ 5 min；写入交付说明
BUILD_TIME_BUDGET: dict[str, Any] = {"chunks": 10000, "max_seconds": ("<=", 300)}
INCREMENTAL_EQUIVALENCE: tuple[str, float] = (">=", 1.0)  # 增量结果与紧随全量逐项一致

# ---------------------------------------------------------------- 汇总

#: 附录键名（小写原样）→ 值；测试逐项断言与 08 附录 A 一致
FROZEN: dict[str, Any] = {
    # A.1
    "rrf_k": RRF_K,
    "channel_weight": CHANNEL_WEIGHT,
    "candidates_per_channel": CANDIDATES_PER_CHANNEL,
    "top_k_default": TOP_K_DEFAULT,
    "top_k_max": TOP_K_MAX,
    "project_query_timeout_s": PROJECT_QUERY_TIMEOUT_S,
    "center_connect_timeout_s": CENTER_CONNECT_TIMEOUT_S,
    "center_total_timeout_s": CENTER_TOTAL_TIMEOUT_S,
    "claims_max": CLAIMS_MAX,
    "content_max_bytes": CONTENT_MAX_BYTES,
    "response_max_bytes": RESPONSE_MAX_BYTES,
    "path_fanout_per_endpoint": PATH_FANOUT_PER_ENDPOINT,
    "paths_max_per_claim": PATHS_MAX_PER_CLAIM,
    "traversal_steps_max": TRAVERSAL_STEPS_MAX,
    "symbol_find_limit_default": SYMBOL_FIND_LIMIT_DEFAULT,
    "symbol_find_limit_max": SYMBOL_FIND_LIMIT_MAX,
    "symbol_prefix_max": SYMBOL_PREFIX_MAX,
    "dense_search": DENSE_SEARCH,
    "fts5_tokenizer": FTS5_TOKENIZER,
    "rerank_pool": RERANK_POOL,
    "rerank_timeout_ms": RERANK_TIMEOUT_MS,
    "rerank_batch": RERANK_BATCH,
    # A.2
    "reconcile_interval_s": RECONCILE_INTERVAL_S,
    "reconcile_overdue_s": RECONCILE_OVERDUE_S,
    "staging_tmp_retention": STAGING_TMP_RETENTION,
    "embeddings_cache_max_entries": EMBEDDINGS_CACHE_MAX_ENTRIES,
    "trace_ring_size": TRACE_RING_SIZE,
    "watch_debounce_s": WATCH_DEBOUNCE_S,
    "watch_queue_max": WATCH_QUEUE_MAX,
    "project_idle_s": PROJECT_IDLE_S,
    "file_key": FILE_KEY,
    "build_lock": BUILD_LOCK,
    "symbol_query_pattern": SYMBOL_QUERY_PATTERN,
    "asset_object_path_pattern": ASSET_OBJECT_PATH_PATTERN,
    # A.3
    "text_include_default": TEXT_INCLUDE_DEFAULT,
    "text_exclude_default": TEXT_EXCLUDE_DEFAULT,
    "max_file_bytes": MAX_FILE_BYTES,
    "inventory_hash_threads": INVENTORY_HASH_THREADS,
    "parse_threads": PARSE_THREADS,
    "decode_order": DECODE_ORDER,
    "file_type_parsers": FILE_TYPE_PARSERS,
    "chunker@1.0.0": CHUNKER_1_0_0,
    "semantic_section_max_chars": SEMANTIC_SECTION_MAX_CHARS,
    "content_normalization": CONTENT_NORMALIZATION,
    "parser@1.0.0": PARSER_1_0_0,
    "asset_semantic_sections": ASSET_SEMANTIC_SECTIONS,
    # A.4
    "ue_mcp_install_dir": UE_MCP_INSTALL_DIR,
    "ue_mcp_version": UE_MCP_VERSION,
    "bridge_requirement": BRIDGE_REQUIREMENT,
    "page_size": PAGE_SIZE,
    "dependency_batch": DEPENDENCY_BATCH,
    "graph_nodes_max": GRAPH_NODES_MAX,
    "property_depth_max": PROPERTY_DEPTH_MAX,
    "expanded_objects_max": EXPANDED_OBJECTS_MAX,
    "snapshot_ttl": SNAPSHOT_TTL,
    "ue_mcp_init_timeout_s": UE_MCP_INIT_TIMEOUT_S,
    # A.5
    "embedding_model": EMBEDDING_MODEL,
    "embedding@1.0.0": EMBEDDING_1_0_0,
    "reranker_model": RERANKER_MODEL,
    "reranker@1.0.0": RERANKER_1_0_0,
    "embedding_artifact": EMBEDDING_ARTIFACT,
    "reranker_artifact": RERANKER_ARTIFACT,
    "inference_backend": INFERENCE_BACKEND,
    "inference_dtype": INFERENCE_DTYPE,
    "embed_batch": EMBED_BATCH,
    "vram_min_bytes": VRAM_MIN_BYTES,
    "nvidia_driver_min": NVIDIA_DRIVER_MIN,
    # A.6
    "request_body_max_bytes": REQUEST_BODY_MAX_BYTES,
    "limit_max": LIMIT_MAX,
    "topics_max": TOPICS_MAX,
    "topic_name_max_chars": TOPIC_NAME_MAX_CHARS,
    "topics": TOPICS,
    "parts": PARTS,
    "engine_source_globs": ENGINE_SOURCE_GLOBS,
    "engine_source_inventory": ENGINE_SOURCE_INVENTORY,
    "docs_version_unknown": DOCS_VERSION_UNKNOWN,
    "docs_unmapped": DOCS_UNMAPPED,
    "docs_locales": DOCS_LOCALES,
    "module_topic_map": MODULE_TOPIC_MAP,
    "docs_topic_map": DOCS_TOPIC_MAP,
    "libraries_max": LIBRARIES_MAX,
    "library_chunks_max": LIBRARY_CHUNKS_MAX,
    "response_body_max_bytes": RESPONSE_BODY_MAX_BYTES,
    "request_budget_s": REQUEST_BUDGET_S,
    "concurrency": CONCURRENCY,
    "queue": QUEUE,
    "fetch_file_max_bytes": FETCH_FILE_MAX_BYTES,
    "fetch_total_max_bytes": FETCH_TOTAL_MAX_BYTES,
    "fetch_connect_timeout_s": FETCH_CONNECT_TIMEOUT_S,
    "fetch_read_timeout_s": FETCH_READ_TIMEOUT_S,
    "fetch_user_agent": FETCH_USER_AGENT,
    "fetch_redirect_max": FETCH_REDIRECT_MAX,
    "topic_ready_min_chunks": TOPIC_READY_MIN_CHUNKS,
    "topic_ready_min_documents": TOPIC_READY_MIN_DOCUMENTS,
    # A.7
    "managed_python": MANAGED_PYTHON,
    "system_python_range": SYSTEM_PYTHON_RANGE,
    "node_min": NODE_MIN,
    "compute": COMPUTE,
    "windows": WINDOWS,
    "npm_package": NPM_PACKAGE,
    "center_distribution": CENTER_DISTRIBUTION,
    "release_channel": RELEASE_CHANNEL,
    "host_config_paths": HOST_CONFIG_PATHS,
    "center_probe_file": CENTER_PROBE_FILE,
    # A.8
    "golden_split": GOLDEN_SPLIT,
    "recall_at_10": RECALL_AT_10,
    "mrr_at_10": MRR_AT_10,
    "ndcg_at_10": NDCG_AT_10,
    "evidence_accuracy": EVIDENCE_ACCURACY,
    "relationship_path_hit_rate": RELATIONSHIP_PATH_HIT_RATE,
    "traceability": TRACEABILITY,
    "cross_version_pollution": CROSS_VERSION_POLLUTION,
    "conflict_retention": CONFLICT_RETENTION,
    "asset_semantic_recall_at_10": ASSET_SEMANTIC_RECALL_AT_10,
    "rerank_ndcg_gain": RERANK_NDCG_GAIN,
    "query_p50_ms": QUERY_P50_MS,
    "query_p95_ms": QUERY_P95_MS,
    "cold_process_ready_s": COLD_PROCESS_READY_S,
    "center_search_p95_ms": CENTER_SEARCH_P95_MS,
    "combined_query_p95_ms": COMBINED_QUERY_P95_MS,
    "incremental_build_s": INCREMENTAL_BUILD_S,
    "build_time_budget": BUILD_TIME_BUDGET,
    "incremental_equivalence": INCREMENTAL_EQUIVALENCE,
}
