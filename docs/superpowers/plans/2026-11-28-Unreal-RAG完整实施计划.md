# Unreal RAG 完整实施计划

> **状态**：待用户批准实施。本文不是产品代码实现许可。
>
> **执行约束**：仅在 `main` 工作；不创建其他分支或工作树；从零实现，不复制或复用 `D:/Github/UE58-RAG` 的代码、配置、脚本、测试、文档、产物或 Git 历史。

**目标：** 按已批准的 13 份设计文档，从零交付 Windows x64 首版 Unreal RAG：本地项目索引、公共引擎库、UE-MCP 资源采集、统一检索/关系/证据契约、stdio MCP、只读 8010 中心服务、npm 分发、DSH 集成以及可恢复、可验证的全链路工程门禁。

**实现形态：** Python 核心与中心服务位于 `runtime/unreal_rag/`，Node/npm 启动与安装层位于 `packages/unreal-rag-mcp/`，机器契约位于 `contracts/`，运行时构建工具位于 `tools/runtime-builder/`。本地项目 generation 始终是文本层与资源层的整体、不可变、自包含快照；UE-MCP 是唯一 UE 二进制资源采集通道。

**技术栈建议：** Python 3.12、uv/venv、Pydantic v2、jsonschema、SQLite/FTS5、Qdrant、tree-sitter、FastAPI/Uvicorn、httpx、PyYAML、watchfiles、cryptography；Node.js 22、TypeScript、pnpm、Vitest。仓库当前没有产品脚手架，因此版本与依赖先在任务 1 的可重复环境探针中验证，再由 lockfile 冻结；若建议依赖不满足契约，必须提交 ADR 与契约测试后替换。

---

## 全局执行规则

1. **main-only、单写者**：所有提交直接落在 `main`，不创建分支、工作树或 stash。任何时刻只允许一个实现者修改工作树；其他 agent 只能只读审查。每项任务开始和提交前都确认 `git branch --show-current` 为 `main`、前序提交存在且工作树无无关改动。
2. **TDD**：每个任务先写最小失败测试，运行并记录预期失败，再写实现，最后运行专项测试和受影响回归。
3. **契约优先**：JSON Schema 2020-12、`schema_version=1`、关闭未知字段；Python/TypeScript 类型从同一 schema 生成或由一致性测试约束，不维护彼此漂移的手写副本。
4. **不可跨越的边界**：不得离线解析 `.uasset/.umap`，不得自研 UE 插件或 Commandlet，不得在 `runtime_doctor`、`index_status` 或任何查询路径启动 Editor，不得把项目正文、资源导出或绝对路径发送到中心。
5. **证据而非回答**：所有检索请求显式携带 `EvidenceRequirements`；服务返回统一 `RetrievalResponse`，不生成自然语言答案、拒答文案或推理链。
6. **故障安全**：不能证明身份、契约、generation、摘要、snapshot 或恢复状态正确时 fail-closed；任何失败都必须保持旧 current 可查询，或保持已验证的新 current。
7. **提交粒度**：以下每个任务完成后独立中文提交；任务内不得顺手修改无关模块。推荐提交前缀为 `构建：`、`契约：`、`测试：`、`功能：`、`修复：`、`文档：`。
8. **命令说明**：任务 1 创建脚手架后，本文中的 `pnpm` 与 `python -m pytest` 命令成为正式命令；此前它们只是待创建的目标接口。

## 实施前已闭合的契约消歧

计划审查发现的证据语义张力已同步修订到 `接口与错误契约.md`：`excluded_evidence[].reason_codes` 完整保留 item-level 排除原因；全局 `reason_codes` 只汇总影响必需 claim 完整性的原因，所以无关 excluded item 不降低已满足要求的 `sufficient`。同次修订已冻结 claim_support 的显式 `evidence_bindings[]`、scalar canonical value 投影与 discovery 的关闭 locator 投影。任务 3 负责把这些已批准设计条款编码为 schema、fixture 和正反测试；未通过该门禁不得继续检索实现。

---

## 阶段一：仓库基线与机器契约

### Task 1：建立可重复的 monorepo 与验证入口

**文件：**
- 新建：`package.json`
- 新建：`pnpm-workspace.yaml`
- 新建：`pyproject.toml`
- 新建：`uv.lock`
- 新建：`packages/unreal-rag-mcp/package.json`
- 新建：`packages/unreal-rag-mcp/tsconfig.json`
- 新建：`runtime/unreal_rag/__init__.py`
- 新建：`tests/conftest.py`
- 新建：`tests/test_repository_layout.py`
- 新建：`.github/workflows/ci.yml`
- 新建：`.editorconfig`

**步骤：**
1. 写失败测试，断言规定目录、Python/Node 版本、LF、UTF-8 与禁止旧仓库引用。
2. 创建最小 Python package、pnpm workspace、lint/type/test 脚本与锁文件。
3. CI 固定 Windows runner；分别执行 schema、Python、TypeScript、文档链接与 `git diff --check`。
4. 增加来源/provenance 扫描：只检查实现代码、import/依赖清单、构建输入、artifact manifest 与 Git 来源记录是否指向旧仓库、旧 package 或旧产物；`docs/design/` 与本计划中用于声明禁止复用边界的文字进入显式 allowlist，测试必须证明约束文字不会导致自我失败。

**验证：**
```bash
python -m pytest tests/test_repository_layout.py -q
python -m ruff check .
python -m mypy runtime
pnpm install --frozen-lockfile
pnpm test
```

**提交：** `构建：建立 Unreal RAG 单仓库基线`

### Task 2：实现 canonical JSON、摘要、版本 envelope 与 schema 工具链

**文件：**
- 新建：`runtime/unreal_rag/contracts/canonical.py`
- 新建：`runtime/unreal_rag/contracts/registry.py`
- 新建：`runtime/unreal_rag/contracts/validation.py`
- 新建：`tools/contracts/generate_types.py`
- 新建：`tests/contracts/test_canonical_json.py`
- 新建：`tests/contracts/test_schema_registry.py`

**步骤：**
1. 先写 RFC 8785、UTF-8、SHA-256 lowercase hex、未知 schema/major/字段拒绝测试。
2. 实现单一 schema registry、`schema_version=1` envelope 与稳定错误路径。
3. 类型生成必须可重复；生成后工作树无差异。

**验证：** `python -m pytest tests/contracts/test_canonical_json.py tests/contracts/test_schema_registry.py -q`

**提交：** `契约：建立规范化 JSON 与版本校验基础`

### Task 3：冻结全部首版 JSON Schema 并消除证据歧义

**文件：**
- 新建：`contracts/common-envelope.schema.json`
- 新建：`contracts/error.schema.json`
- 新建：`contracts/project-config.schema.json`
- 新建：`contracts/preview-receipt.schema.json`
- 新建：`contracts/index-task.schema.json`
- 新建：`contracts/asset-export.schema.json`
- 新建：`contracts/retrieval-result.schema.json`
- 新建：`contracts/mcp-tools.schema.json`
- 新建：`contracts/center-search.schema.json`
- 新建：`contracts/center-catalog.schema.json`
- 新建：`contracts/release-manifest.schema.json`
- 新建：`contracts/benchmark-case.schema.json`
- 修改：`docs/design/接口与错误契约.md`
- 新建：`tests/contracts/test_closed_schemas.py`
- 新建：`runtime/unreal_rag/errors/registry.py`
- 新建：`runtime/unreal_rag/errors/mapping.py`
- 新建：`packages/unreal-rag-mcp/src/errors/generated.ts`
- 新建：`tests/contracts/test_error_registry.py`
- 新建：`tests/contracts/test_error_mapping.py`
- 新建：`tests/contracts/test_claim_binding.py`
- 新建：`tests/contracts/test_canonical_value_projection.py`
- 新建：`tests/contracts/test_evidence_reason_semantics.py`

**步骤：**
1. 为每个对象写 unknown-field、missing-field、错误枚举与交叉 union 失败测试。
2. 用同步后的设计语义写正反证据测试：claim_support 显式 binding；同值多 chunk 合并；异值有效绑定冲突；无绑定候选只作诊断；discovery 关闭投影且不因摘要不同冲突；无关 excluded 但必需 claim 完整；excluded 导致 required evidence 缺失。
3. 先同步设计原文，再实现 schema；冻结 `EvidenceRequirements.claims[].evidence_bindings[]`、`binding_key`、scalar `canonical_value` 投影、discovery 投影、`evidence_items[]`、无 dangling ID 与 item/global reason 分层语义。
4. 建立单一错误 registry：完整覆盖设计冻结的全部稳定错误码、details 字段白名单、retryable、HTTP 状态与 MCP error envelope；从 registry 生成 Python/TypeScript 映射，并以全枚举正反 fixture 证明无缺码、无未知 details、映射唯一。
5. 生成其余 Python/TypeScript 类型并用 round-trip fixture 证明一致；资产类型为空时 `scope=assets|all` 必须在 preview 返回 `ASSET_SCOPE_DISABLED`，不得进入 canonical-empty build。

**验证：** `python -m pytest tests/contracts/test_closed_schemas.py tests/contracts/test_claim_binding.py tests/contracts/test_canonical_value_projection.py tests/contracts/test_evidence_reason_semantics.py tests/contracts/test_error_registry.py tests/contracts/test_error_mapping.py -q && pnpm test --filter contracts`

**提交：** `契约：冻结首版机器接口与证据语义`

### Task 4：实现 EngineAssociation、source identity 与未冻结契约结构

**文件：**
- 新建：`runtime/unreal_rag/identity/engine.py`
- 新建：`runtime/unreal_rag/identity/source.py`
- 新建：`runtime/unreal_rag/contracts/retrieval.py`
- 新建：`runtime/unreal_rag/contracts/relationship.py`
- 新建：`tests/identity/test_engine_identity.py`
- 新建：`tests/contracts/test_retrieval_contract.py`
- 新建：`tests/contracts/test_relationship_contract.py`

**步骤：**
1. 测试原始 `EngineAssociation` 的数字、GUID、大小写、空值和非法值完全保真。
2. 实现完整 SHA-256 lowercase Base32 52 字符 storage key，不做别名折叠。
3. 为 Parser/Chunker 定义关闭、可规范化和可计算 ID 的契约结构模板，但标记为 `baseline_unfrozen`，不得臆造尚未由实际 parser/chunker 实现与 fixture 验证的首版参数；在 Task 10/11 实现并验证 parser/chunker 后冻结其完整参数与正式 ID。为 Embedding/Retrieval/Relationship 定义关闭的参数结构、canonicalization 与 ID 算法，此时只生成明确标记为 `baseline_unfrozen` 的测试 contract，禁止用于可发布 generation。Source identity按设计固定为项目/source-kind身份，不含relative_path；文件路径由文件/符号locator区分。
4. 测试九类关系、端点/SourceLocation、正反向边、路径稳定排序、跨 identity/generation 禁止拼接；source identity 固定为 Windows 项目身份（`volume_serial + root_file_id + .uproject` 相对路径）与 source kind，不含 relative_path；任务 23 冻结模型 revision 后产生正式 EmbeddingContract，任务 40 冻结检索/路径参数后产生正式 Retrieval/Relationship contract 并强制重建。

**验证：** `python -m pytest tests/identity tests/contracts/test_retrieval_contract.py tests/contracts/test_relationship_contract.py -q`

**提交：** `契约：实现引擎身份与不可变检索契约`

---

## 阶段二：项目发现、配置与 Windows Owner
### Task 5：实现项目发现与项目身份

**文件：**
- 新建：`runtime/unreal_rag/project/detect.py`
- 新建：`runtime/unreal_rag/project/identity.py`
- 新建：`tests/project/test_detect.py`
- 新建：`tests/project/test_project_identity.py`

**步骤：**
1. 测试优先级：显式 root、可信 cwd、向上唯一 `.uproject`；无/多项目返回稳定错误。
2. 解析原始 EngineAssociation，冻结 ProjectDetection 各 state 的关闭枚举。
3. 项目身份使用 volume serial、file ID、uproject 相对路径；同卷目录移动/重命名且根 file ID 与 `.uproject` 相对身份保持时仍是同一项目并重验配置；跨卷复制、file ID 改变或 `.uproject` 重命名才走 adopt preview/confirm。fixture 必须覆盖同卷移动、目录改名、跨卷复制、file ID 变化和 uproject 改名。
4. post-open containment 与 file ID 复核，拒绝 reparse/越界。

**验证：** `python -m pytest tests/project/test_detect.py tests/project/test_project_identity.py -q`

**提交：** `功能：实现项目发现与稳定身份`

### Task 6：实现配置 schema、glob 与原子 apply

**文件：**
- 新建：`runtime/unreal_rag/config/model.py`
- 新建：`runtime/unreal_rag/config/glob.py`
- 新建：`runtime/unreal_rag/config/service.py`
- 新建：`tests/config/test_config_roundtrip.py`
- 新建：`tests/config/test_glob.py`
- 新建：`tests/config/test_atomic_apply.py`

**步骤：**
1. 测试完整候选、unknown 字段、局部 patch、无配置只返回模板。
2. 实现 gitignore 子集：`*`、`**`、`?`、前导 `/`；include 后 exclude 且 exclude 胜。
3. 强制排除 `.git/`、`.rag/unreal-rag/`、`Binaries/`、`Intermediate/`、`Saved/`、`DerivedDataCache/`、`node_modules/` 与 reparse/越界。
4. apply 执行 schema→规范 diff→确认 receipt→temp flush→原子替换→重读。

**验证：** `python -m pytest tests/config -q`

**提交：** `功能：实现项目配置预览与原子应用`

### Task 7：实现 Windows 独占 Owner 与 epoch 权威

**文件：**
- 新建：`runtime/unreal_rag/owner/windows_lock.py`
- 新建：`runtime/unreal_rag/owner/state.py`
- 新建：`runtime/unreal_rag/owner/service.py`
- 新建：`tests/owner/test_windows_lock.py`
- 新建：`tests/owner/test_owner_epoch.py`

**步骤：**
1. 先测两个进程争用、PID 重用、休眠、损坏 state、非法 epoch、commit 后重开复核失败。
2. `owner.lock` 使用 Windows 不共享 handle；PID/mtime 仅诊断。
3. `owner-state.sqlite` 只含 schema 与单行 epoch；`BEGIN IMMEDIATE` 严格递增并关闭重开复核。
4. 非全新空项目缺失/损坏 state 返回 `PROJECT_OWNER_RECOVERY_REQUIRED`，绝不猜测或重置。

**验证：** `python -m pytest tests/owner -q`

**提交：** `功能：实现 Windows Owner 与 fencing epoch`

### Task 8：冻结恢复打开顺序与 repair 机器契约

**文件：**
- 新建：`runtime/unreal_rag/owner/recovery_policy.py`
- 新建：`tests/owner/fixtures/recovery_states.py`
- 新建：`tests/owner/test_recovery_policy.py`
- 新建：`tests/owner/test_repair_contract.py`

**步骤：**
1. 只实现不打开真实索引组件的恢复策略纯函数与 fixture：输入 task/journal/current/manifest 摘要状态，输出允许打开的白名单和预期决策。
2. 冻结 recovering 阶段只能打开 journal/tasks/current pointer/temp/sealed manifest 与必要 candidate 只读组件；普通 worker、查询、新任务一律禁止。
3. 冻结 repair 的 preview→用户确认→备份原件→receipt 契约，以及新 epoch 必须严格大于可证明历史的规则。
4. 真实文件/数据库打开、恢复和 repair 执行必须等任务 17 至 20 的 task/journal/current/manifest 已实现后，统一在任务 20 完成；本任务不得用空壳伪造恢复成功。

**验证：** `python -m pytest tests/owner/test_recovery_policy.py tests/owner/test_repair_contract.py -q`

**提交：** `契约：冻结恢复白名单与修复协议`

---

## 阶段三：文本采集与关系事实

### Task 9：实现安全文件枚举、读取与编码规范化

**文件：**
- 新建：`runtime/unreal_rag/ingest/filesystem.py`
- 新建：`runtime/unreal_rag/ingest/encoding.py`
- 新建：`tests/ingest/test_file_safety.py`
- 新建：`tests/ingest/test_encoding.py`

**步骤：**
1. 覆盖 TOCTOU 替换、junction/symlink/reparse、循环、越界、大小写与 file ID 去重。
2. 打开前检查 containment/扩展/大小/排除；打开后重验最终路径、volume serial、file ID、reparse。
3. 支持 UTF-8/BOM 与 UTF-16LE/BE BOM；拒绝其他非法编码、NUL/二进制与超限文件。
4. LF canonicalization 保留原始行号映射，只落相对 POSIX 路径。

**验证：** `python -m pytest tests/ingest/test_file_safety.py tests/ingest/test_encoding.py -q`

**提交：** `功能：实现安全文件读取与编码规范化`

### Task 10：实现语言识别、专用 parser 与受限 fallback

**文件：**
- 新建：`runtime/unreal_rag/parsers/base.py`
- 新建：`runtime/unreal_rag/parsers/registry.py`
- 新建：`runtime/unreal_rag/parsers/cpp.py`
- 新建：`runtime/unreal_rag/parsers/angelscript.py`
- 新建：`runtime/unreal_rag/parsers/csharp.py`
- 新建：`runtime/unreal_rag/parsers/web.py`
- 新建：`runtime/unreal_rag/parsers/config.py`
- 新建：`runtime/unreal_rag/parsers/markup.py`
- 新建：`runtime/unreal_rag/parsers/fallback.py`
- 新建：`tests/parsers/`

**步骤：**
1. 为设计列出的扩展名建立 fixture 和行号 golden test。
2. 专用 parser 优先；失败保留结构化诊断后使用受限通用 chunk，标记 `fallback=true`。
3. fallback 绝不产关系边；Vue 分 template/script/style 并保留区域与原始行号。
4. C++ 解析必须基于可靠 parser，不得用正则/括号计数模拟语义。

**验证：** `python -m pytest tests/parsers -q`

**提交：** `功能：实现多语言结构解析与安全回退`

### Task 11：实现文本 inventory、稳定 chunk 与增量判定

**文件：**
- 新建：`runtime/unreal_rag/inventory/text.py`
- 新建：`runtime/unreal_rag/chunking/text.py`
- 新建：`tests/inventory/test_text_inventory.py`
- 新建：`tests/chunking/test_text_chunk_identity.py`

**步骤：**
1. 冻结 inventory 字段与 SQLite schema migration。
2. mtime/size 只快筛，`content_sha256` 决定内容变化。
3. `chunk_identity` 绑定路径、语言、semantic identity、parser/chunker contract；content hash 独立控制重嵌入。
4. 测试相同逻辑身份正文变化、mtime 误报、删除与重命名。

**验证：** `python -m pytest tests/inventory/test_text_inventory.py tests/chunking/test_text_chunk_identity.py -q`

**提交：** `功能：实现文本清单与稳定切块`

### Task 12：实现结构化文本关系事实与反向边

**文件：**
- 新建：`runtime/unreal_rag/relationships/builder.py`
- 新建：`runtime/unreal_rag/relationships/store.py`
- 新建：`tests/relationships/test_text_edges.py`
- 新建：`tests/relationships/test_reverse_edges.py`

**步骤：**
1. parser 成功时才允许 `calls|inherits|overrides|declared_in|implemented_in|references` 正向边。
2. 无唯一 symbol identity 只记诊断，不入索引。
3. `called_by|referenced_by` 仅按契约派生；修改文件先替换其全部正向边，再重建反向边。
4. 测试注释、名称共现和关键词模板不得生成边。

**验证：** `python -m pytest tests/relationships -q`

**提交：** `功能：实现可验证文本关系索引`

---

## 阶段四：UE-MCP 资源采集

### Task 13：实现 UE-MCP transport 与项目匹配门禁

**文件：**
- 新建：`runtime/unreal_rag/uemcp/client.py`
- 新建：`runtime/unreal_rag/uemcp/gate.py`
- 新建：`tests/uemcp/test_transport.py`
- 新建：`tests/uemcp/test_project_match.py`

**步骤：**
1. 以 mock UE-MCP 测 Editor 未运行、断连、协议不兼容、项目/root file ID不匹配。
2. 门禁顺序固定为 transport→项目身份→协议/schema→capability→dirty package。
3. 不得启动 Editor，不得调用离线资产解析器；文本层可独立继续。

**验证：** `python -m pytest tests/uemcp/test_transport.py tests/uemcp/test_project_match.py -q`

**提交：** `功能：实现 UE-MCP 连接与项目门禁`

### Task 14：实现 CapabilityInventory 与兼容判定

**文件：**
- 新建：`runtime/unreal_rag/uemcp/capabilities.py`
- 新建：`runtime/unreal_rag/contracts/pointer_template.py`
- 新建：`tests/uemcp/test_capability_compatibility.py`
- 新建：`tests/contracts/test_pointer_template.py`

**步骤：**
1. 冻结 15 类资产到必需/可选 capability 与 RFC 6901 Pointer Template 映射。
2. 实现 exact/compatible/incompatible、关闭 guarantees 强度、保守 schema diff 与测试向量。
3. capability 缺失返回 `UE_MCP_CAPABILITY_MISSING` 与 type completeness unsupported，不做弱动作降级。

**验证：** `python -m pytest tests/uemcp/test_capability_compatibility.py tests/contracts/test_pointer_template.py -q`

**提交：** `契约：实现 UE-MCP 能力发现与兼容判定`

### Task 15：实现完整 snapshot 分页与摘要证明

**文件：**
- 新建：`runtime/unreal_rag/uemcp/snapshot.py`
- 新建：`runtime/unreal_rag/uemcp/digests.py`
- 新建：`tests/uemcp/test_inventory_pagination.py`
- 新建：`tests/uemcp/test_dependency_pagination.py`
- 新建：`tests/uemcp/test_snapshot_fail_closed.py`

**步骤：**
1. 测 cursor 重复/回退、逆序/重复 identity、错误终页、count/digest错、session/project/capability/dirty变化。
2. inventory 与 dependency 域分别使用设计冻结的关闭投影、排序、RFC 8785+SHA-256。
3. 任一错误标记 `ASSET_EXPORT_PARTIAL`，只留 staging/诊断；不得更新 inventory、激活或删除旧资产。
4. 生成 `AssetSnapshotProof` 并在分页边界、build 与激活前重验。

**验证：** `python -m pytest tests/uemcp/test_inventory_pagination.py tests/uemcp/test_dependency_pagination.py tests/uemcp/test_snapshot_fail_closed.py -q`

**提交：** `功能：实现 UE 资源完整快照协议`

### Task 16：规范化 AssetDocument、资源清单与依赖关系

**文件：**
- 新建：`runtime/unreal_rag/assets/document.py`
- 新建：`runtime/unreal_rag/assets/chunking.py`
- 新建：`runtime/unreal_rag/inventory/assets.py`
- 新建：`runtime/unreal_rag/relationships/assets.py`
- 新建：`tests/assets/`

**步骤：**
1. 原始 UE-MCP 响应只存在任务内存；落盘仅保留契约字段并删敏感/未知字段。
2. 稳定资源 chunk ID 绑定 asset identity/type/section/contracts；`source_digest` 控制重嵌入。
3. 资源只产 `depends_on` 正向边；`referenced_by` 仅派生；边绑定同 complete snapshot 的端点摘要与 proof。
4. 只有完整清单才能全量替换 inventory 与删除消失边。

**验证：** `python -m pytest tests/assets -q`

**提交：** `功能：实现资源文档、清单与依赖关系`

---

## 阶段五：generation、任务、恢复与生命周期

### Task 17：实现 PreviewReceipt、HMAC 与任务幂等

**文件：**
- 新建：`runtime/unreal_rag/index/preview.py`
- 新建：`runtime/unreal_rag/tasks/model.py`
- 新建：`runtime/unreal_rag/tasks/store.py`
- 新建：`tests/index/test_preview_receipt.py`
- 新建：`tests/tasks/test_idempotency.py`

**步骤：**
1. receipt 冻结 baseline、scope、两层 participation/source/component摘要、contracts、freshness/completeness、epochs、配置、capability、成本、nonce、过期与 HMAC。
2. build/seal/commit 前重读；变化返回 `PREVIEW_STALE` 并隔离 candidate。
3. idempotency key 同请求返回同 task；不同请求冲突 fail-closed。

**验证：** `python -m pytest tests/index/test_preview_receipt.py tests/tasks/test_idempotency.py -q`

**提交：** `功能：实现索引预览收据与任务幂等`

### Task 18：实现整体 candidate 与 scoped generation 合成

**文件：**
- 新建：`runtime/unreal_rag/index/generation.py`
- 新建：`runtime/unreal_rag/index/manifest.py`
- 新建：`runtime/unreal_rag/index/carry_forward.py`
- 新建：`tests/index/test_generation_layout.py`
- 新建：`tests/index/test_scoped_build.py`

**步骤：**
1. candidate 始终包含 text/assets lexical/vector/relationships、两 inventory、状态/epoch/诊断/contracts。
2. `all` 两层 rebuild；`text|assets` 未参与层只能经验证物化 carry-forward 或合法 canonical_empty。
3. 禁止跨 generation 路径/连接/未声明硬链接；candidate 内所有边重写 generation。
4. manifest 记录 provenance、component SHA、逻辑计数、schema/contracts/epochs。

**验证：** `python -m pytest tests/index/test_generation_layout.py tests/index/test_scoped_build.py -q`

**提交：** `功能：实现自包含整体 generation`

### Task 19：实现 journal 状态机与 current 原子激活

**文件：**
- 新建：`runtime/unreal_rag/index/journal.py`
- 新建：`runtime/unreal_rag/index/activation.py`
- 新建：`tests/index/test_journal_transitions.py`
- 新建：`tests/index/test_activation_faults.py`

**步骤：**
1. 冻结九阶段状态、`state_sequence` 与最小字段。
2. 每次转换执行前置验证→temp journal flush→原子替换→重读→动作。
3. 激活前校验 manifest、两 inventory、组件、canary、carry source、baseline；关闭写句柄后再进入 pointer protocol。
4. 针对每个 flush/replace/reread 窗口做故障注入，证明 current 不半成品。

**验证：** `python -m pytest tests/index/test_journal_transitions.py tests/index/test_activation_faults.py -q`

**提交：** `功能：实现索引日志与原子激活`

### Task 20：实现恢复决策表

**文件：**
- 新建：`runtime/unreal_rag/index/recover.py`
- 新建：`tests/index/test_recovery_matrix.py`

**步骤：**
1. 为 created/building/validating/sealed/storage_closed/pointer_prepared/pointer_replaced/pointer_reread_verified/journal_completed 各写崩溃 fixture。
2. 联合 task+journal+current+manifest 决策；`current.tmp` 永不权威。
3. 多 sealed candidate 只处理有合法 journal 且最高 state sequence 的一个；矛盾状态进入 repair。

**验证：** `python -m pytest tests/index/test_recovery_matrix.py -q`

**提交：** `功能：实现逐阶段崩溃恢复矩阵`

### Task 21：实现取消、晚 worker fencing 与任务查询

**文件：**
- 新建：`runtime/unreal_rag/tasks/service.py`
- 新建：`runtime/unreal_rag/tasks/worker.py`
- 新建：`tests/tasks/test_cancel_races.py`
- 新建：`tests/tasks/test_worker_fencing.py`

**步骤：**
1. 测 queued/running/validating/activating 的取消竞争。
2. `pointer_prepared` journal 原子持久化并重读成功前允许取消；之后固定 `TASK_CANCEL_TOO_LATE` 且继续激活。
3. worker 结果必须匹配 `{owner_epoch,task_id,candidate_generation}`，否则丢弃并记录安全诊断。
4. journal 完成先于 task completed。

**验证：** `python -m pytest tests/tasks -q`

**提交：** `功能：实现任务取消与 worker fencing`

### Task 22：实现 reader lease、GC、备份与恢复

**文件：**
- 新建：`runtime/unreal_rag/index/leases.py`
- 新建：`runtime/unreal_rag/index/gc.py`
- 新建：`runtime/unreal_rag/backup/service.py`
- 新建：`tests/index/test_reader_leases.py`
- 新建：`tests/index/test_gc_references.py`
- 新建：`tests/backup/test_backup_restore.py`

**步骤：**
1. 查询先取得 generation+Owner 内存 lease；激活不切换已开始查询。
2. GC 仅在 Owner 锁下删除满足全部条件的非 current generation，并保护 receipt/journal/task/backup/carry source 引用。
3. 备份只接受 sealed 自包含 generation；恢复安全解包、验证、重写新 generation 绑定、reseal 后原子激活。
4. 测恶意包、缺组件、摘要错、恢复崩溃和 GC 竞争。

**验证：** `python -m pytest tests/index/test_reader_leases.py tests/index/test_gc_references.py tests/backup -q`

**提交：** `功能：实现 generation 生命周期与备份恢复`

---

## 阶段六：向量、检索、关系路径与证据

### Task 23：实现 embedding/reranker backend 与本地索引适配器

**文件：**
- 新建：`runtime/unreal_rag/models/embedding.py`
- 新建：`runtime/unreal_rag/models/reranker.py`
- 新建：`runtime/unreal_rag/index/lexical.py`
- 新建：`runtime/unreal_rag/index/vector.py`
- 新建：`tests/models/`
- 新建：`tests/index/test_lexical_vector.py`

**步骤：**
1. 先通过受控模型探针选择并冻结首版 model/tokenizer immutable revision、artifact SHA-256 与后端组合；正式 EmbeddingContract 固定 dimension=1024、max_length=2048、normalize 与 Cosine。未冻结或摘要不符时禁止构建 generation。
2. 实现批量、取消、缓存 key、OOM/timeout 降级与 CPU/CUDA capability reporting。
3. SQLite FTS/Qdrant payload 必须带 identity/generation/contracts/source scope；普通查询强制过滤。
4. 不在单元测试下载真实大模型；单元测试使用确定性 fake，独立集成测试只使用冻结 manifest 中的模型 artifact。
5. 用真实 SQLite/FTS 与 Qdrant 适配器重跑任务 18 至 22 的 candidate、seal、activation、recovery、GC/backup 集成测试，替换此前端口/fake 证明；失败必须回修一致性主链，不能推迟到最终 E2E。

**验证：** `python -m pytest tests/models tests/index/test_lexical_vector.py tests/index/test_generation_layout.py tests/index/test_activation_faults.py tests/index/test_recovery_matrix.py tests/backup -q`

**提交：** `功能：实现模型与混合索引适配器`

### Task 24：实现单库候选、关系遍历与 Weighted RRF

**文件：**
- 新建：`runtime/unreal_rag/retrieval/channels.py`
- 新建：`runtime/unreal_rag/retrieval/relationships.py`
- 新建：`runtime/unreal_rag/retrieval/fusion.py`
- 新建：`tests/retrieval/test_channels.py`
- 新建：`tests/retrieval/test_relationship_paths.py`
- 新建：`tests/retrieval/test_weighted_rrf.py`

**步骤：**
1. 实现 lexical/dense/symbol/relationship 四通道与稳定候选排序。
2. 关系路径按 hop、edge ID 序列稳定遍历，禁止循环与跨 identity/generation；达到预算只标截断。
3. 初始仅使用设计候选值 `rrf_k=60`、权重 1.0/1.0/1.2/1.0，并标记为未冻结 baseline，不作为最终质量参数。

**验证：** `python -m pytest tests/retrieval/test_channels.py tests/retrieval/test_relationship_paths.py tests/retrieval/test_weighted_rrf.py -q`

**提交：** `功能：实现单库混合检索与关系路径`

### Task 25：实现项目/中心融合、去重、rerank 与降级

**文件：**
- 新建：`runtime/unreal_rag/retrieval/orchestrator.py`
- 新建：`runtime/unreal_rag/retrieval/dedup.py`
- 新建：`runtime/unreal_rag/retrieval/degraded.py`
- 新建：`tests/retrieval/test_combined_search.py`
- 新建：`tests/retrieval/test_dedup_conflicts.py`
- 新建：`tests/retrieval/test_degraded_modes.py`

**步骤：**
1. 并行查询本地 project 与已授权 center，只传 query/filters/identity/contracts，不传项目正文、资产数据、绝对路径。
2. 稳定等价键去重，但不同来源和有效冲突均保留。
3. rerank timeout 回退融合排序并返回原因；中心不可用、本地缺失等按设计降级表执行。
4. source calibration 参数留给 benchmark 冻结。

**验证：** `python -m pytest tests/retrieval/test_combined_search.py tests/retrieval/test_dedup_conflicts.py tests/retrieval/test_degraded_modes.py -q`

**提交：** `功能：实现项目与中心组合检索`

### Task 26：实现 EvidenceAssessment 四态判定

**文件：**
- 新建：`runtime/unreal_rag/evidence/validate.py`
- 新建：`runtime/unreal_rag/evidence/assess.py`
- 新建：`tests/evidence/test_assessment.py`
- 新建：`tests/evidence/test_traceability.py`

**步骤：**
1. 先锁定并回显 `EvidenceRequirements` 与 digest，不从 query/意图/结果猜要求。
2. 对每项全量验证identity、generation、contracts、digest、freshness/completeness/proof；claim_support仅接受`applied_evidence_requirements`中的显式binding并验证`binding_key`与scalar canonical投影，discovery仅使用关闭locator投影，绝不从query/snippet/相似度推断claim或语义值。
3. 同值多chunk归入同组；同claim下不同canonical value只有在各自显式binding均有效时才conflicting；无binding候选只进入诊断/excluded，不影响已满足的required claim。
4. 实现sufficient/partial/insufficient/conflicting、冲突保留、excluded无dangling ID与任务3的item/global reason语义；`answerable=true`仅sufficient，不生成答案。

**验证：** `python -m pytest tests/evidence -q`

**提交：** `功能：实现可追溯证据充分性判定`

---

## 阶段七：动态同步与本地 MCP

### Task 27：实现 watcher、epoch、水位与完整对账

**文件：**
- 新建：`runtime/unreal_rag/sync/text.py`
- 新建：`runtime/unreal_rag/sync/assets.py`
- 新建：`runtime/unreal_rag/sync/state.py`
- 新建：`tests/sync/test_text_watcher.py`
- 新建：`tests/sync/test_asset_reconcile.py`
- 新建：`tests/sync/test_overflow_recovery.py`

**步骤：**
1. 文本同文件默认 2 秒防抖；查询前补偿默认 200ms；每项目任务串行。
2. 持久 dirty/observed/indexed epoch、watermark、queue overflow；无法证明连续时 full inventory reconcile。
3. 资源 watcher 只记脏，不解释二进制；UE-MCP 有界增量与周期 complete snapshot 收敛。
4. 冻结 freshness/completeness 聚合、空启用类型与 scope=text 语义。

**验证：** `python -m pytest tests/sync -q`

**提交：** `功能：实现动态同步与补偿对账`

### Task 28：实现 stdio MCP 工具与统一 envelope

**文件：**
- 新建：`runtime/unreal_rag/mcp/server.py`
- 新建：`runtime/unreal_rag/mcp/tools/project.py`
- 新建：`runtime/unreal_rag/mcp/tools/config.py`
- 新建：`runtime/unreal_rag/mcp/tools/index.py`
- 新建：`runtime/unreal_rag/mcp/tools/search.py`
- 新建：`runtime/unreal_rag/mcp/tools/runtime.py`
- 新建：`tests/mcp/`

**步骤：**
1. 注册冻结的 19 个工具名；输入输出必须通过 schema registry。
2. 实现 project/config/index/search/runtime 工具，所有检索显式要求 EvidenceRequirements。
3. `runtime_doctor`、`index_status`、查询均不得启动 Editor；diagnostics 走 stderr，stdout 只传 stdio protocol。
4. 用真实子进程 smoke 测 tools/list 与每个工具的成功/错误 envelope。

**验证：** `python -m pytest tests/mcp -q`

**提交：** `功能：实现本地 stdio MCP 工具集`

### Task 29：实现 runtime idle、trace 与隐私诊断

**文件：**
- 新建：`runtime/unreal_rag/runtime/lifecycle.py`
- 新建：`runtime/unreal_rag/diagnostics/store.py`
- 新建：`runtime/unreal_rag/diagnostics/redaction.py`
- 新建：`tests/runtime/test_idle_release.py`
- 新建：`tests/diagnostics/test_privacy.py`

**步骤：**
1. 默认 idle 10 分钟进入释放状态：停止 watcher，关闭本地 Qdrant/SQLite，释放 Owner 项目锁与内存状态，不删除文件且不卸载共享模型。
2. 下一次使用必须重新验证根目录/file ID与配置、重新竞争 Owner 锁、取得新 epoch、执行恢复表、打开 current、轻量对账后再启动 watcher；补双进程竞争、重获锁失败、idle 期间变化与恢复失败测试。
3. query trace 不保存项目正文、原始资源导出、绝对路径、密钥或完整 query；稳定 redaction。
4. 实现 diagnostics list/purge，禁止删除 current generation 或配置。

**验证：** `python -m pytest tests/runtime tests/diagnostics -q`

**提交：** `功能：实现运行时生命周期与隐私诊断`

---

## 阶段八：公共语料、中心与发布信任

### Task 30A：用探针冻结前置非质量运行参数

**文件：**
- 新建：`benchmarks/runtime/limits.yaml`
- 新建：`benchmarks/runtime/retention.yaml`
- 新建：`benchmarks/runtime/platform-matrix.yaml`
- 新建：`benchmarks/runtime/crawler.yaml`
- 新建：`benchmarks/runtime/artifact-limits.yaml`
- 新建：`tools/probes/measure_runtime_limits.py`
- 新建：`docs/operations/frozen-parameters.md`
- 新建：`tests/contracts/test_frozen_parameters.py`

**步骤：**
1. 在隔离探针和恶意/边界 fixture 上测量 ServerLimits、artifact 解包、crawler、watcher/queue、generation/lease、诊断/task/journal/staging/trace、receipt/idempotency/completed-task 保留；探针不得作为生产服务，也不得使用临时生产默认值。
2. 冻结 Python、Windows、CPU、CUDA/driver 支持矩阵以及任务23的model/tokenizer revision与摘要；每个值记录环境、实验、风险、选择理由、schema版本和调整流程。
3. 将冻结配置作为任务30至35、38的只读输入；消费者启动时必须校验schema和摘要，缺失或不匹配fail-closed。

**验证：** `python -m pytest tests/contracts/test_frozen_parameters.py -q && python tools/probes/measure_runtime_limits.py --verify-fixtures`

**提交：** `配置：冻结前置运行限制与支持矩阵`

### Task 30：实现公共来源描述、源码/文档采集与覆盖证明

**文件：**
- 新建：`runtime/unreal_rag/public/source_descriptor.py`
- 新建：`runtime/unreal_rag/public/source_builder.py`
- 新建：`runtime/unreal_rag/public/docs_crawler.py`
- 新建：`tests/public/test_source_identity.py`
- 新建：`tests/public/test_docs_coverage.py`

**步骤：**
1. descriptor 冻结 raw identity、source kind、revision、origin/path scope、contracts 与摘要。
2. 源码本地构建；文档仅允许配置的 HTTPS origin/path，canonical URL 规范化并防越界/SSRF。
3. crawler 只读取任务 30A 已冻结并版本化的并发/速率/retry/User-Agent，不接受未登记临时值；每次构建记录配置摘要。
4. source/docs coverage 不完整默认只生成 partial candidate、不激活；管理员可在 preview 明示 partial 风险后，以 `--allow-partial`、短期绑定descriptor/candidate摘要的 `--confirm-receipt` 或交互独立确认例外激活。manifest 必须 `partial=true` 并列出缺失范围、操作者、receipt与审计摘要；重复执行幂等，`unknown`不得冒充ready。

**验证：** `python -m pytest tests/public -q`

**提交：** `功能：实现公共语料采集与覆盖校验`

### Task 31：实现中心 generation 管理 CLI 与安全 artifact 导入

**文件：**
- 新建：`runtime/unreal_rag/center/cli.py`
- 修改：`pyproject.toml`（注册 `unreal-rag-center` console script）
- 新建：`runtime/unreal_rag/center/generation.py`
- 新建：`runtime/unreal_rag/center/artifact.py`
- 新建：`tests/center/test_engine_cli.py`
- 新建：`tests/center/test_artifact_import.py`

**步骤：**
1. 实现 `engine build|update|rebuild|import|status|backup|restore` 与完整 preview→confirm receipt→generation；禁止裸 `--yes`。`--allow-partial` 仅接受任务30生成的partial风险并把审计字段写入manifest，receipt stale、参数变化和重复idempotency key冲突必须稳定失败。
2. 安全解包拒绝 zip-slip、绝对路径、ADS、设备名、reparse、文件数/单文件/总展开超限。
3. 完整预检 manifest、identity、contracts、component摘要和 canary 后才创建 collection/激活，失败不留半成品。

**验证：** `python -m pytest tests/center/test_engine_cli.py tests/center/test_artifact_import.py -q`

**提交：** `功能：实现公共引擎库管理与安全导入`

### Task 32：实现 8010 只读中心 API 与 ServerLimits

**文件：**
- 新建：`runtime/unreal_rag/center/app.py`
- 新建：`runtime/unreal_rag/center/__main__.py`
- 新建：`runtime/unreal_rag/center/limits.py`
- 新建：`tests/center/test_readonly_api.py`
- 新建：`tests/center/test_limits.py`

**步骤：**
1. 实现 `POST /v1/engine/search`、`GET /v1/engine/indexes`、`POST /v1/engine/manifest`、live/ready。
2. 不提供管理/写路由，不暴露 Qdrant；默认 TCP 8010、无 token/来源网段限制。
3. 对 headers/body/query/filter/response/deadline/concurrency/queue/candidates 强制版本化 limits；超限使用稳定错误和安全 Retry-After。
4. 测 deadline/cancel、partial 截断、慢客户端、未知字段与资源释放。

**验证：** `python -m pytest tests/center/test_readonly_api.py tests/center/test_limits.py -q`

**提交：** `功能：实现受限只读中心服务`

### Task 33：实现中心授权配置与 SSRF 防护

**文件：**
- 新建：`packages/unreal-rag-mcp/src/settings.ts`
- 新建：`packages/unreal-rag-mcp/src/center.ts`
- 新建：`packages/unreal-rag-mcp/tests/center.test.ts`
- 新建：`packages/unreal-rag-mcp/tests/settings.test.ts`
- 新建：`runtime/unreal_rag/center/origins.py`
- 新建：`tests/center/test_origin_authorization.py`
- 新建：`tests/center/test_ssrf.py`

**步骤：**
1. 注册 Node `center preview|apply|remove`；只有本机CLI可修改`settings.yaml`，MCP/项目配置/远端响应不能改。preview显示规范origin、DNS地址、TLS/redirect/proxy和SSRF判定；apply需要独立确认、短期receipt和idempotency key，temp+flush+原子替换后由doctor重读；remove同样preview/confirm且只移除自有字段。
2. 规范化 scheme/host/port/path；解析后阻止 loopback/link-local/private/metadata、DNS rebinding 与重定向越界，RFC1918/企业DNS/自定义CA仅按本机allowlist例外。
3. 测 settings损坏、并发变化、重复apply/remove、receipt stale、IPv4/IPv6、整数/混合编码、用户信息、DNS变化与redirect chain。Python origins只提供运行时验证，不拥有写配置入口。

**验证：** `python -m pytest tests/center/test_origin_authorization.py tests/center/test_ssrf.py -q && pnpm --filter unreal-rag-mcp test -- center settings`

**提交：** `功能：实现中心来源授权与 SSRF 防护`

### Task 34：实现发布签名、防降级与回滚账本

**文件：**
- 新建：`runtime/unreal_rag/release/manifest.py`
- 新建：`runtime/unreal_rag/release/trust.py`
- 新建：`runtime/unreal_rag/release/ledger.py`
- 新建：`tests/release/`

**步骤：**
1. Ed25519 验签覆盖 RFC 8785 canonical manifest；artifact SHA/bytes/contracts 独立验证。
2. 实现内置 trust root、key rotation/revocation、sequence watermark、防降级与本地 rollback ledger。
3. rollback 仅允许此前已验签安装且在账本中的版本；网络旧 manifest 不重新接受。

**验证：** `python -m pytest tests/release -q`

**提交：** `功能：实现发布信任与防降级账本`

---

## 阶段九：npm、DSH 与安装生命周期

### Task 34A：构建、签名并验证自包含 runtime artifact

**文件：**
- 新建：`tools/runtime-builder/package_runtime.py`
- 新建：`tools/runtime-builder/build_manifest.py`
- 新建：`tools/runtime-builder/verify_reproducible.py`
- 新建：`tools/runtime-builder/README.md`
- 新建：`tests/runtime_builder/test_package_runtime.py`
- 新建：`tests/runtime_builder/test_reproducible_manifest.py`

**步骤：**
1. 以冻结的 Python/平台/model manifest 为输入，构建 Windows x64 CPU 与批准的 CUDA 变体；构建器必须产出文件清单、字节数、SHA-256、SBOM、licenses、contracts、model/tokenizer revision 与 provenance。
2. 私钥只从发布环境注入，绝不进入仓库；输出 Ed25519 签名的 RFC 8785 release manifest，并由独立验证进程从空目录验签、解包、启动 smoke。
3. 同输入重复构建必须得到相同受控内容摘要；不可复现字段放入签名但不参与受控内容摘要的独立 envelope。
4. 生成供任务 35 使用的本地测试 release channel；正式发布仍需任务 40 后用最终 contract ID 重建、重签和重新验证。

**验证：** `python -m pytest tests/runtime_builder -q`

**提交：** `构建：实现可验证 runtime artifact 流水线`

### Task 35：实现小型 Node CLI、bootstrap 信任与显式 setup

**文件：**
- 新建：`packages/unreal-rag-mcp/src/cli.ts`
- 新建：`packages/unreal-rag-mcp/src/runtime.ts`
- 新建：`packages/unreal-rag-mcp/src/setup.ts`
- 新建：`packages/unreal-rag-mcp/src/download.ts`
- 新建：`packages/unreal-rag-mcp/src/trust/canonical.ts`
- 新建：`packages/unreal-rag-mcp/src/trust/verify.ts`
- 新建：`packages/unreal-rag-mcp/src/trust/ledger.ts`
- 修改：`packages/unreal-rag-mcp/package.json`（注册 `unreal-rag-mcp` bin）
- 新建：`packages/unreal-rag-mcp/tests/`

**步骤：**
1. 包安装不执行大型 postinstall；CLI 未 setup 时给稳定机器错误和人类提示。
2. 在 Python 尚未安装时，由 Node bootstrap 独立实现 RFC 8785、Ed25519 trust root/rotation/revocation、sequence watermark、manifest/artifact SHA 校验；用跨语言固定向量证明与 Python trust 实现逐字节一致。
3. 显式 setup 仅接受任务 34A 生成且 Node 已验签的 artifact，支持托管 runtime 与隔离用户 Python venv、断点/取消、staging、原子激活；安装后的 Python runtime 再次独立复验。
4. 启动器只定位已验证 runtime 并转发 stdio/signals/exit code；不吞 stderr。
5. 发布前重新查询 npm 名称可用性，不能把历史 404 当保留。

**验证：** `pnpm --filter unreal-rag-mcp test && pnpm --filter unreal-rag-mcp pack --dry-run`

**提交：** `功能：实现 npm 启动器与显式安装`

### Task 36：实现升级、回滚、卸载与项目数据保留

**文件：**
- 新建：`packages/unreal-rag-mcp/src/compatibility.ts`
- 新建：`packages/unreal-rag-mcp/src/migration.ts`
- 新建：`packages/unreal-rag-mcp/src/upgrade.ts`
- 新建：`packages/unreal-rag-mcp/src/uninstall.ts`
- 新建：`packages/unreal-rag-mcp/tests/lifecycle.test.ts`
- 新建：`tests/distribution/test_runtime_lifecycle.py`

**步骤：**
1. 每次启动/升级先只读 compatibility check，按冻结矩阵判 `compatible|read_only|rebuild_required|unsupported`；任何写入前完成判定，downgrade遇不可读新schema fail-closed。
2. 需要迁移时以copy-on-write staging generation/inventory执行、完整验证后原子激活；旧generation保持可用，禁止原地破坏。写任务运行期间upgrade必须等待、取消或由用户选择拒绝，不能切换runtime。
3. runtime与model作为一个激活集合成对升级/回滚；current损坏只能选择本地验签、ledger允许且与项目兼容的retained pair，不得盲启最新目录。
4. rollback遵守sequence ledger；uninstall默认不删项目`.rag/unreal-rag/`与用户配置。中断安装/升级后旧pair仍可用，重启可清理未激活staging。
5. 迁移矩阵测试覆盖每个schema/contract/model组合、read_only、rebuild_required、unsupported、写中升级、中断、配对回滚和防降级。

**验证：** `pnpm --filter unreal-rag-mcp test && python -m pytest tests/distribution/test_runtime_lifecycle.py -q`

**提交：** `功能：实现 runtime 升级回滚与卸载`

### Task 37：实现 DSH 配置 preview/apply/remove

**文件：**
- 新建：`packages/unreal-rag-mcp/src/commands.ts`
- 修改：`packages/unreal-rag-mcp/src/cli.ts`
- 新建：`packages/unreal-rag-mcp/tests/commands.test.ts`
- 新建：`packages/unreal-rag-mcp/src/integrations/dsh.ts`
- 新建：`packages/unreal-rag-mcp/tests/dsh.test.ts`
- 新建：`docs/operations/dsh.md`

**步骤：**
1. 注册并逐项集成测试完整Node命令：`setup|doctor|start|upgrade|uninstall|host preview dsh|host apply dsh|host remove dsh|center preview|center apply|center remove`；未知命令/字段稳定失败，帮助文本与机器exit code冻结。
2. DSH preview展示精确diff；apply独立确认后备份、原子写、重读验证和stdio smoke；remove只删本工具拥有的配置。不覆盖或修改既有`ue-mcp`，重复apply/remove幂等。
3. doctor重读runtime pair、settings.yaml、center origin和DSH entry，报告摘要/兼容状态且不修复或启动Editor。
4. 测损坏配置、并发变化、路径含空格、receipt stale、回滚和命令路由。

**验证：** `pnpm --filter unreal-rag-mcp test -- dsh`

**提交：** `功能：实现 DSH 集成配置生命周期`

---

## 阶段十：benchmark、数值冻结与最终验收

### Task 38：把前置运行参数编码进正式契约

**文件：**
- 修改：`benchmarks/runtime/limits.yaml`
- 修改：`benchmarks/runtime/retention.yaml`
- 修改：`benchmarks/runtime/platform-matrix.yaml`
- 修改：`docs/operations/frozen-parameters.md`
- 修改：`contracts/project-config.schema.json`
- 修改：`contracts/preview-receipt.schema.json`
- 修改：`contracts/index-task.schema.json`
- 修改：`contracts/center-search.schema.json`
- 修改：`contracts/center-catalog.schema.json`
- 修改：`contracts/release-manifest.schema.json`
- 修改：`runtime/unreal_rag/config/model.py`
- 修改：`runtime/unreal_rag/center/limits.py`
- 修改：`runtime/unreal_rag/release/manifest.py`
- 修改：`tests/contracts/test_frozen_parameters.py`

**步骤：**
1. 将任务30A已冻结的ServerLimits、artifact解包、watcher/queue、generation/lease、保留策略、catalog与crawler配置逐项编码进schema和runtime；不得再次调参或引入临时值。
2. 确认任务23冻结的model/tokenizer revision与摘要、任务30A的平台支持矩阵和所有配置摘要进入release manifest；任何变更都必须新manifest与相应contract ID。
3. 运行消费者一致性测试，证明center、crawler、builder、Node setup与runtime读取同一冻结值，未知版本或摘要不符均fail-closed。
4. 更新实验、环境、风险、选择理由与调整流程的可追溯记录。

**验证：** `python -m pytest tests/contracts/test_frozen_parameters.py -q`

**提交：** `配置：冻结首版运行限制与支持矩阵`

### Task 39：实现 benchmark fixture、scorer 与数据集隔离

**文件：**
- 新建：`benchmarks/cases/`
- 新建：`benchmarks/fixtures/`
- 新建：`runtime/unreal_rag/benchmark/loader.py`
- 新建：`runtime/unreal_rag/benchmark/scorer.py`
- 新建：`tests/benchmark/`

**步骤：**
1. loader 严格校验 `benchmark-case.schema.json`、fixture generation/contracts/snapshot摘要。
2. 建立 tune/test/regression 互斥摘要，禁止同 case/同近重复泄漏。
3. 十域 `core|gameplay|gas|networking|rendering|animation|blueprint|ai|ui|assets` 每域覆盖 symbol、关系路径、证据、正确/错误引擎、可/不可回答与 freshness 前置。
4. scorer还必须逐项实现 symbol exact、source attribution、degraded correctness、rerank timeout、资产节点与依赖召回；性能报告逐项覆盖cold/warm、本机/中心/组合、CPU/CUDA、全构建、单文件增量、峰值内存、throughput与对账收敛。
5. case schema、scorer和report对每个指标冻结字段、profile、样本数、分位数算法、missing/skip处理和失败条件；test任何空域、缺失指标或skip均失败。

**验证：** `python -m pytest tests/benchmark -q && python -m unreal_rag.benchmark.loader --validate benchmarks/cases`

**提交：** `测试：建立领域化检索与证据评测集`

### Task 40：运行基线、调参并冻结最终检索门禁

**文件：**
- 新建：`benchmarks/reports/baseline.json`
- 新建：`benchmarks/reports/test.json`
- 修改：`runtime/unreal_rag/contracts/retrieval.py`
- 修改：`runtime/unreal_rag/contracts/relationship.py`
- 修改：`runtime/unreal_rag/center/limits.py`
- 修改：`contracts/center-search.schema.json`
- 修改：`contracts/release-manifest.schema.json`
- 修改：`docs/operations/frozen-parameters.md`
- 新建：`tests/benchmark/test_release_gates.py`
- 新建：`tests/benchmark/test_contract_rebuild.py`

**步骤：**
1. 在记录的 Windows/CPU/GPU/RAM/模型环境运行 baseline，cold/warm P50/P95 分开。
2. 只在 tune 选择 RRF、source calibration、relationship weight、max hop/fan-out/path/candidate budget 与 reranker 参数。
3. 冻结十域每域最低case数、Recall/MRR/nDCG、symbol exact、source attribution、关系路径/逐边、Evidence Status/Traceability/Exact、Conflict Preservation、degraded correctness、rerank timeout、资产节点/依赖召回，以及cold/warm、CPU/CUDA、本机/中心/组合、全构建/单文件增量、峰值内存、throughput、收敛的阈值与回归容差，再只运行test。每项都有report字段和release-gate失败断言。
4. Wrong Engine Contamination Rate 与 Stale/Partial Certainty Violation 必须为0，不得调宽。
5. 把冻结值写入不可变 Retrieval/Relationship/ServerLimits contract，改变即新 contract ID。
6. 用新 contract ID 全量重建并 reseal tune/test/regression fixtures 与公共/项目测试 generation；旧 ID 的 candidate、receipt、artifact 和 benchmark report 必须被拒绝。重新执行关系路径、恢复、备份导入和任务 34A artifact 构建/跨语言验签，产出最终签名测试 artifact 后再运行 test suite。

**验证：** `python -m pytest tests/benchmark/test_release_gates.py tests/benchmark/test_contract_rebuild.py tests/runtime_builder -q && python -m unreal_rag.benchmark.scorer --suite test`

**提交：** `质量：冻结首版检索参数与发布门禁`

### Task 41：执行故障注入与完整 E2E 矩阵

**文件：**
- 新建：`tests/e2e/mock/`
- 新建：`tests/e2e/real/test_windows_clean_install.py`
- 新建：`tests/e2e/real/test_uemcp_editor.py`
- 新建：`tests/e2e/real/test_stdio_and_query.py`
- 新建：`tests/e2e/real/test_cpu_cuda_profiles.py`
- 新建：`tests/e2e/evidence_manifest.py`
- 新建：`tests/e2e/test_local_project.py`
- 新建：`tests/e2e/test_uemcp_assets.py`
- 新建：`tests/e2e/test_center.py`
- 新建：`tests/e2e/test_crash_recovery.py`
- 新建：`tests/e2e/test_distribution.py`
- 新建：`tests/e2e/test_privacy.py`

**步骤：**
1. 将mock回归与真实验收分开；mock不能替代真实UE-MCP。真实suite冻结Windows build、干净VM映像摘要、真实UE工程/`.uproject`摘要、Editor版本、UE-MCP版本、runtime/model artifact、CPU profile和批准的CUDA profile。
2. real suite从clean install启动真实Node CLI与Python子进程，通过真实stdio执行tools/list和全部工具，记录输入schema摘要、库/current/generation/component摘要、查询trace、relationship/evidence结果和退出码；资产测试必须连接已启动Editor/UE-MCP并覆盖15类资产、dirty/partial/session change、依赖分页和full reconcile，禁止离线fallback。
3. 先决条件检查是硬失败：真实套件不得skip、xfail或在缺Editor/VM/GPU时退化为mock。CPU为必过；CUDA只对批准profile为必过，但该profile一旦列入release manifest就不得skip。
4. 在journal每阶段、cancel cutoff、worker late return、GC/reader、carry-forward baseline变化注入崩溃/竞争；覆盖8010 limits/timeout/cancel/partial、错误identity、中心离线与项目隐私。
5. 覆盖npm clean install、托管/用户Python、compatibility/migration、runtime+model配对upgrade/rollback/uninstall、DSH/center settings，项目数据保留。
6. 每个real run生成签名或摘要锁定的`e2e-evidence-manifest.json`，包含环境、命令、测试ID、stdio transcript摘要、fixture/库/query摘要、pass/fail和artifact路径；缺证据manifest即release gate失败。

**验证：** `python -m pytest tests/e2e/mock -q && python -m pytest tests/e2e/real -q --strict-markers && python -m tests.e2e.evidence_manifest --verify artifacts/e2e/e2e-evidence-manifest.json`

**提交：** `测试：完成 Unreal RAG 全链路故障验收`

### Task 42：最终文档、SBOM、发布候选与独立审查

**文件：**
- 新建：`README.md`
- 新建：`docs/operations/install.md`
- 新建：`docs/operations/project-index.md`
- 新建：`docs/operations/center.md`
- 新建：`docs/operations/backup-restore.md`
- 新建：`docs/operations/troubleshooting.md`
- 新建：`docs/security/threat-model.md`
- 新建：`docs/release/checklist.md`
- 新建：`artifacts/sbom.spdx.json`

**步骤：**
1. 文档逐条对应真实命令、错误码、状态与数据路径，不写尚未实现的能力。
2. 调用 `tools/runtime-builder/package_runtime.py` 重新生成 Python/npm/runtime/model SBOM、licenses、最终签名 manifest 与可重复构建证据；禁止在文档任务中手工拼装 artifact。
3. 运行全套测试、类型、lint、schema、链接、pack、artifact 导入、benchmark test 与 E2E。
4. 独立 reviewer 按 13 份设计做 requirements trace；Blocker/High 全部关闭后才形成 release candidate。
5. 发布、npm publish、公共部署仍需用户单独明确批准，不包含在本计划实施授权中。

**验证：**
```bash
git diff --check
python -m ruff check .
python -m mypy runtime
python -m pytest -q
pnpm lint
pnpm test
pnpm --filter unreal-rag-mcp pack --dry-run
python -m unreal_rag.benchmark.scorer --suite test
```

**提交：** `文档：完成 Unreal RAG 发布候选验收`

---

## 依赖 DAG 与执行批次

- **main-only 执行规则**：下列箭头表达依赖，不授权并发写入。即使逻辑上可并行，实际也由单写者在 main 上逐任务完成、验证、提交；只读审查可并行。
- **契约与控制面链**：1→2→3→4→5→6→7→8。
- **采集链**：9→10→11→12，然后 13→14→15→16；两域都完成后才能进入 candidate。
- **一致性主链**：17→18→19→20→21→22。任务 20 同时实现任务 8 冻结的真实 recovery/repair；任务 18 至22先以明确端口和 fault-injection fake 验证状态机，不宣称真实存储集成完成。
- **真实存储与检索链**：23 必须用真实 FTS/Qdrant 回验18至22，之后 24→25→26。
- **本地运行链**：27→28→29，依赖21、23、26。
- **中心与发布链**：23→30A→30→31→32→33→34→34A，依赖22、26；任务30A的冻结文件是30至35的前置只读输入。
- **分发链**：35→36→37，依赖28、34、34A与30A；Node bootstrap 不依赖已安装 Python。
- **参数与验收链**：38（编码30A参数）→39→40→41→42。任务40产生新 contract ID 后必须重建/reseal全部fixture、测试generation与最终runtime artifact，才允许进入E2E。
- **阶段审查门禁**：任务3、8、16、23、29、30A、34A、37、40、41完成后各执行一次独立只读审查；发现Blocker/High必须在进入下一链前修复并重验。

## 每个任务的完成定义

每项任务只有同时满足以下条件才可标记完成：

1. 先看见与目标行为对应的失败测试，再看见实现后的通过结果；
2. 专项测试与受影响回归通过，命令和结果写入提交说明或任务记录；
3. schema、Python、TypeScript、文档术语和错误registry一致；全部冻结错误码的details白名单、retryable、HTTP和MCP映射测试通过；
4. `git diff --check` 通过，改动范围只覆盖该任务；
5. 没有 TODO 占位、静默 fallback、未版本化持久格式或实现者临时决定的数值；
6. 中文提交已落 `main`，工作树清晰，才进入下一任务。

## 实施批准边界

用户批准本计划后，可以开始任务 1 至任务 42 的本地实现、测试和中文提交。以下动作不随实施批准自动获得授权，必须另行明确批准：npm publish、公开 release、中心服务对外部署、修改生产 DSH profile、删除用户现有项目索引或备份、下载未在冻结 manifest 中列出的模型或 runtime。
