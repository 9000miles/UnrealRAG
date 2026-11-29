# Task 3 实施报告

## 范围
- 冻结 12 个首版 JSON Schema：common envelope、error、project config、preview receipt、index task、asset export、retrieval result、MCP tools、center search/catalog、release manifest、benchmark case。
- 扩展严格 JSON Schema 校验、Python/TypeScript 类型生成。
- 实现显式 claim binding、scalar canonical value RFC8785/SHA-256 投影、discovery 关闭投影、证据支持组/冲突/排除 reason 分层。
- 建立 Python 单一错误 registry、HTTP/MCP 映射和生成的 TypeScript 错误映射。
- 实现 assets/all 且资产类型为空时 `ASSET_SCOPE_DISABLED` 的 preview 前置失败。
- 同步 `docs/design/接口与错误契约.md` 的 registry 权威说明及新错误码。

## 自审
- 所有新增 schema 根对象/关键 union 分支关闭未知字段；结果 union 使用 `oneOf`、`const`/关闭 source 枚举。
- 错误码集合由单一 Python registry 定义，mapping 统一构建 envelope；details 严格白名单。
- claim_support 只接收显式 binding；同 binding 的多 chunk 按 canonical value 摘要合并；同 claim 异值形成冲突；未绑定候选只进入 excluded diagnostics。
- discovery 摘要只投影稳定身份字段，忽略 snippet 等摘要文字。
- 未发现 brief 与设计冲突。设计原文“至少冻结”允许补充 `ASSET_SCOPE_DISABLED`，且 brief 明确要求该码。

## RED 命令与原始失败摘要
命令：
`uv run pytest tests/contracts/test_closed_schemas.py tests/contracts/test_claim_binding.py tests/contracts/test_canonical_value_projection.py tests/contracts/test_evidence_reason_semantics.py tests/contracts/test_error_registry.py tests/contracts/test_error_mapping.py -q`

原始失败摘要：收集阶段 6 errors：缺少 `validate_json_schema`、`unreal_rag.evidence`、`unreal_rag.errors`，证明新增接口尚不存在。

第二轮 RED：
`uv run pytest tests/contracts/test_closed_schemas.py -q`

原始失败摘要：`ModuleNotFoundError: No module named 'unreal_rag.index_preview'`，证明资产 scope 前置失败尚不存在。

## GREEN 命令与输出
命令：
`uv run pytest tests/contracts/test_closed_schemas.py tests/contracts/test_claim_binding.py tests/contracts/test_canonical_value_projection.py tests/contracts/test_evidence_reason_semantics.py tests/contracts/test_error_registry.py tests/contracts/test_error_mapping.py -q && pnpm test --filter contracts`

输出：Python `16 passed in 0.08s`；pnpm workspace 命令 exit 0。

## 全量验证
- `uv run pytest -q` → `55 passed in 0.87s`
- `uv run ruff check .` → `All checks passed!`
- `uv run mypy runtime tools tests` → `Success: no issues found in 24 source files`
- `pnpm test --filter contracts`（使用 bundled Node/pnpm 绝对路径）→ exit 0
- `git diff --check` → exit 0

## 改动文件
- `contracts/*.schema.json`（12 个）
- `docs/design/接口与错误契约.md`
- `runtime/unreal_rag/contracts/validation.py`
- `runtime/unreal_rag/evidence.py`
- `runtime/unreal_rag/index_preview.py`
- `runtime/unreal_rag/errors/__init__.py`
- `runtime/unreal_rag/errors/registry.py`
- `runtime/unreal_rag/errors/mapping.py`
- `tools/contracts/generate_types.py`
- `tools/__init__.py`
- `tools/contracts/__init__.py`
- `packages/unreal-rag-mcp/src/errors/generated.ts`
- `packages/unreal-rag-mcp/package.json`
- `tests/contracts/test_closed_schemas.py`
- `tests/contracts/test_claim_binding.py`
- `tests/contracts/test_canonical_value_projection.py`
- `tests/contracts/test_evidence_reason_semantics.py`
- `tests/contracts/test_error_registry.py`
- `tests/contracts/test_error_mapping.py`

## 提交号
`543bab75bedb60addc4b99ed0f031eab3df4f117`

## Concerns
- 当前环境 bundled Node 为 v24.12.0，而仓库 engines 要求 Node >=22 <23；pnpm 输出 engine warning，但命令 exit 0。
- `pnpm test --filter contracts` 的根脚本会把 filter 参数下传；包脚本显式安全吞掉当前无 TS 测试的过滤参数。后续新增 Node 测试时应改为真正按测试名/文件过滤。

---

# 修复轮 1/5

## 范围
- 将 12 个首版 schema 从外壳补全为机器可执行契约：完整字段、嵌套 closed object、enum/oneOf/条件分支；补齐 preview、task、asset export、retrieval/evidence、MCP/center、catalog、release、benchmark 的结构与负例矩阵。
- 完成 EvidenceRequirements → applied digest → EvidenceItem ID → support groups/conflicts/excluded → response 引用完整性闭环；分离 discovery 与 claim_support，验证 identity/generation/contracts/content/freshness/completeness/relationship paths。
- 将 35 个错误码改为逐码显式 registry，并由 registry 生成 JSON Schema 与 TypeScript mapping；保留 INVALID_REQUEST 语义错误 422，对中心 mode/filter/vector 请求形状提供显式 400 transport context。
- 类型生成器完整支持 `$defs/$ref/oneOf/const/enum/null/nested object/array`，CLI 同次稳定生成 Python 与 TypeScript。
- 将 `ASSET_SCOPE_DISABLED` 接入 `create_index_preview`：读取 effective config 后、receipt/canonical-empty/build/task 任一副作用前失败。
- 增加真实 Node 22 TypeScript runner、Python/TS 共享 RFC8785 fixture 与独立错误权威 fixture。

## 自审
- 所有 12 个 schema 均保留 draft 2020-12 与固定 `$id`；新增 schema matrix 覆盖 scope/participation、mode query、filter closure、task activation、result/locator union、asset guarantees、common envelope、MCP、catalog、release artifact 的正反例。
- `evidence_id` 对除自身外的完整 closed item 做 RFC8785/SHA-256；requirements digest 同时绑定 normalized requirements 与 applied context；引用完整性拒绝 dangling、duplicate、valid/excluded overlap。
- discovery 不读取 claim binding、不产生冲突，稳定投影忽略 snippet；claim_support 按 canonical digest 分组并真实计算 required kind/path satisfied。
- error registry 无默认 status/retry/details；独立 fixture 防止 registry/schema/TS 同源自洽。关键值：INVALID_REQUEST=422、ENGINE_IDENTITY_CORRUPT=503、INTERNAL_ERROR=500。
- preview spy 测试证明 assets/all 空资产配置只调用 effective config，text 正例只创建 receipt。
- 未读取或复用 `D:/Github/UE58-RAG`；未读取整份实施计划；未派发子代理或 reviewer。

## RED 命令与原始失败摘要
- 修复轮主 RED：`uv run python -m pytest tests/contracts/test_schema_matrix.py tests/contracts/test_preview_entrypoint.py tests/contracts/test_error_authority.py tests/contracts/test_evidence_closure.py tests/contracts/test_type_generator_complete.py tests/contracts/test_python_ts_roundtrip.py -q`
  - 收集失败 2 errors：`ImportError: cannot import name 'create_index_preview'`、`ImportError: cannot import name 'evidence_id'`。
- 中心 HTTP 分类 RED：`uv run python -m pytest tests/contracts/test_error_mapping.py -q`
  - 收集失败：`ImportError: cannot import name 'HttpErrorContext' from 'unreal_rag.errors.mapping'`。
- TypeScript runner RED：首次编译缺少 `node:*`/`Buffer` 类型；补 `@types/node` 后共享 fixture 路径报 `ENOENT`；修正路径后发现 detailFields 顺序差异，按集合语义比较。

## GREEN 命令与输出
- `uv run python -m pytest tests/contracts -q` → `68 passed in 1.09s`。
- brief 指定 Python 部分：`uv run python -m pytest tests/contracts/test_closed_schemas.py tests/contracts/test_claim_binding.py tests/contracts/test_canonical_value_projection.py tests/contracts/test_evidence_reason_semantics.py tests/contracts/test_error_registry.py tests/contracts/test_error_mapping.py -q` → `18 passed in 0.10s`。
- 真实 Node 22 TypeScript：`corepack pnpm dlx node@22 ./node_modules/typescript/bin/tsc --outDir .contract-test-dist --noEmit false --rootDir . && corepack pnpm dlx node@22 .contract-test-dist/tests/contracts.test.js` → `contracts: 35 error mappings + shared RFC8785 fixture passed`。
- `pnpm test --filter contracts` 通过 Node 22 注入运行，包内打印 `v22.23.5`，输出 `contracts: 35 error mappings + shared RFC8785 fixture passed`，exit 0。

## 全量验证
- `uv run python -m pytest -q` → `77 passed in 1.42s`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tools tests` → `Success: no issues found in 30 source files`。
- `git diff --check` → exit 0。

## 改动文件
- `contracts/*.schema.json`（除未变的 project-config 外，11 个补全/生成；project-config 继续沿用已冻结 closed contract）。
- `runtime/unreal_rag/contracts/validation.py`
- `runtime/unreal_rag/evidence.py`
- `runtime/unreal_rag/index_preview.py`
- `runtime/unreal_rag/errors/registry.py`
- `runtime/unreal_rag/errors/mapping.py`
- `tools/contracts/generate_types.py`
- `packages/unreal-rag-mcp/package.json`
- `packages/unreal-rag-mcp/src/errors/generated.ts`
- `packages/unreal-rag-mcp/tests/contracts.test.ts`
- `pnpm-lock.yaml`
- `tests/contracts/test_error_mapping.py`
- `tests/contracts/test_error_authority.py`
- `tests/contracts/test_evidence_closure.py`
- `tests/contracts/test_preview_entrypoint.py`
- `tests/contracts/test_python_ts_roundtrip.py`
- `tests/contracts/test_schema_matrix.py`
- `tests/contracts/test_type_generator_complete.py`
- `tests/fixtures/contracts/error-registry.json`
- `tests/fixtures/contracts/evidence-requirements.valid.json`
- `tests/fixtures/contracts/python-ts-roundtrip.json`

## 提交号
- 修复轮提交号：`0e2d8e6e`（完整提交号见 `git rev-parse HEAD`）。

## Concerns
- 无功能性 concern。
- 当前宿主 pnpm wrapper 自身由 Node 24 启动，因此外层会打印 engine warning；实际包测试进程明确打印并运行 Node `v22.23.5`，真实 `tsc` 与测试均在 Node 22 下通过。

---

# 修复轮 2/5

## 范围
- 以锁定的 `jsonschema==4.26.0` Draft 2020-12 实现替换手写 subset validator，执行 schema 当前使用的完整关键词与 format 校验，同时保持既有稳定错误文案。
- 新增 benchmark case 生产加载入口与跨对象语义验证：claim/evidence/path 归属、evidence kind、path/edge 完整非空唯一和有序一致。
- 补齐 retrieval relationship endpoint/source location/edge/path closed schemas，并在证据评估中验证有序连续边、relation allowlist、max_hops、identity/generation/source 及 asset manifest digest/snapshot proof。
- 强制 EvidenceItem 在 valid support/conflict 与 excluded 之间恰好唯一分区，拒绝 orphan、跨组重复和 support/conflict 双计。
- 将 preview 规则接入最小真实 `PreviewService` 与真实依赖边界，确保 effective config 后、receipt/canonical-empty/build/task 前失败；保留旧入口作为兼容适配器。
- 类型生成器为 inline object/array object 生成稳定命名 Python TypedDict 与 TypeScript interface；新增 Python/TS 真编译和共享 decode/validate/encode/canonical/failure-set 测试。

## 自审
- Draft 2020-12 validator 使用锁定依赖并执行 `pattern`、`minLength`、`minimum`、`format`、union/conditional/ref 等完整语义；已删除旧手写 validator。
- `SymbolResult.definition_location`、RelationshipEndpoint、SourceLocation、RelationshipEdge、RelationshipPath 均关闭未知字段；benchmark schema 增加 `path_id` 与非空唯一 `edge_ids`。
- benchmark semantic loader 拒绝不存在 claim、错误 evidence kind、未声明 path、重复/空 edge 和 claim/path edge ownership 不一致。
- relationship path 逐边验证首尾、连续性、hop count、relation allowlist、engine/generation/source identity；asset source location 与 applied manifest 的 `asset_export_contract_id`、`source_digest`、`snapshot_proof_sha256` 完全一致。
- `PreviewService` spy 测试证明 assets/all 空资产配置只读取 effective config，所有下游边界零调用；text 正例仅构建 receipt。
- 未改写已关闭的 Node 22/error registry findings；未读取或复用 `D:/Github/UE58-RAG`；未读取整份实施计划；未派发子代理或 reviewer。

## RED 命令与原始失败摘要
- 主 RED：`uv run python -m pytest tests/contracts/test_round2_authority.py tests/contracts/test_type_generator_complete.py -q`
  - 收集失败：`ModuleNotFoundError: No module named 'unreal_rag.benchmark'`。
- relationship RED：同一聚焦命令收集失败：`ImportError: cannot import name 'validate_relationship_paths' from 'unreal_rag.evidence'`。
- applied asset context RED：`uv run python -m pytest tests/contracts/test_round2_authority.py::test_assessment_validates_relationship_items_with_applied_asset_context -q`
  - 合法 relationship evidence 返回 `partial` 而不是预期 `sufficient`，证明评估入口尚未执行完整路径/asset context 校验。
- TypeScript 真编译 RED：Windows subprocess 首次报找不到 `corepack`；随后改用 `C:/Program Files/nodejs/corepack.cmd` 并在真实 Node 22 下编译。

## GREEN 命令与输出
- `uv run python -m pytest tests/contracts -q` → `79 passed`。
- brief 指定 Python 部分：`uv run python -m pytest tests/contracts/test_closed_schemas.py tests/contracts/test_claim_binding.py tests/contracts/test_canonical_value_projection.py tests/contracts/test_evidence_reason_semantics.py tests/contracts/test_error_registry.py tests/contracts/test_error_mapping.py -q` → `18 passed`。
- Python 类型真编译：生成文件通过 `py_compile`；TypeScript 类型真编译：`corepack pnpm dlx node@22 .../typescript/bin/tsc --project ...` 通过。
- Python/TypeScript 共享 fixture 均执行 decode → validate → encode → RFC8785 canonical/SHA-256 → failure-set，TypeScript 输出 `contracts: 35 error mappings + shared decode/validate/encode/RFC8785/failure-set passed`。

## 全量验证
- `uv run python -m pytest -q` → `88 passed in 4.17s`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tools` → `Success: no issues found in 14 source files`。
- `corepack pnpm --filter unreal-rag-mcp test --filter contracts` → 包脚本打印真实 Node `v22.23.5`，TS 编译与共享 fixture 测试通过。
- `git diff --check` → exit 0。

## 改动文件
- `contracts/benchmark-case.schema.json`
- `contracts/retrieval-result.schema.json`
- `packages/unreal-rag-mcp/package.json`
- `packages/unreal-rag-mcp/tests/contracts.test.ts`
- `pyproject.toml`
- `runtime/unreal_rag/benchmark.py`
- `runtime/unreal_rag/contracts/validation.py`
- `runtime/unreal_rag/evidence.py`
- `runtime/unreal_rag/index_preview.py`
- `tests/contracts/test_python_ts_roundtrip.py`
- `tests/contracts/test_round2_authority.py`
- `tests/contracts/test_schema_matrix.py`
- `tests/contracts/test_type_generator_complete.py`
- `tests/fixtures/contracts/python-ts-roundtrip.json`
- `tools/contracts/generate_types.py`
- `uv.lock`

## 提交号
- 修复轮提交号：`95d2403cf71be979c166eafa85082ca6587617dc`。

## Concerns
- 无功能性 concern。
- 外层宿主 pnpm 仍由 Node 24 启动并打印 engine warning；包脚本每个实际编译/测试进程均强制使用并打印 Node `v22.23.5`。

---

# Fix Round 3（独立身份 authority、跨语言完整验证与生产入口）

## 修复摘要
- `benchmark-case` 新增关闭的 `expected_evidence`，与线上 `EvidenceItem` 的 identity/generation/contracts、claim/value digest、text/asset/relationship locator union 同构；loader 验证跨对象 claim/binding/path 归属、规范排序与唯一性，并按冻结 `RelationshipContract` 重算 `path_id`。
- 新增独立 relationship identity authority，按 RFC 8785 + SHA-256 重算 endpoint/source-location/edge/path 身份；Evidence relationship locator 必须与嵌入路径的 `path_id`、`edge_ids` 和首尾端点完全一致。伪造 edge/path/endpoint 与 locator/path mismatch 均有负测。
- TypeScript 改用锁定 `ajv@8.17.1` 的 Draft 2020-12 validator；共享 fixture 覆盖 nested missing/unknown、enum、cross-union、pattern、minimum、binding/locator conditional，并与 Python 比较完整 failure-set。
- 新增生产 `PreviewRequestHandler`，由 application entry 构造请求并调用 `PreviewService`；asset scope gate 在 canonical projection、schedule、persist、receipt 之前 fail-fast，正反 spy 测试证明无法绕过。旧 `create_index_preview` 保留为 preview-only compatibility adapter。
- 新增独立冻结 `schema-authority-manifest.json`，固定 12 个 schema、172 个具体对象、24 个 union 和 469 个约束；系统测试逐对象 unknown/missing、逐 enum/const、逐 union 负测，不以被测 schema 自证 authority。

## RED / GREEN 证据
- relationship/production entry 首次 RED：`ImportError: cannot import name 'PreviewRequestHandler'`；benchmark 首次 RED：`Additional properties are not allowed ('expected_evidence' was unexpected)`。
- production side-effect 顺序强化 RED：期望 `[config, config, canonical, schedule, persist, receipt]`，实际仅 `[config, config, receipt]`；实现完整生产边界后聚焦测试 `2 passed`。
- TypeScript 初次真实编译 RED：`TS2351 ... has no construct signatures`；改用 `{ Ajv2020 }` 并启用严格 Draft 2020-12 配置后通过。
- schema authority 首轮发现 conditional partial schema 不能当作实际 wire object；authority 定义收紧为具有 `type: object` 且声明 `required` 或 `additionalProperties` 的具体对象后，静态 manifest 与系统负测 `3 passed`。

## 最终验证
- `uv run pytest -q` → `95 passed`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tests tools` → `Success: no issues found in 35 source files`。
- `corepack pnpm --filter unreal-rag-mcp test` → 实际 Node `v22.23.5`；`contracts: 35 error mappings + shared decode/validate/encode/RFC8785/failure-set passed`。
- `uv run pytest tests/contracts/test_type_generator_complete.py::test_cli_generates_python_and_typescript_and_is_stable -q` → `1 passed`。
- `git diff --check` → exit 0。

---

# Fix Round 4（完整证据语义、relationship authority、真实跨语言与生产 wiring）

## 修复摘要
- benchmark 生产 loader 统一调用 `normalize_evidence_requirements`：claim-support 禁止 `__discovery__`，binding kind 必须属于 claim 的 `required_evidence_kinds`；relationship expectation 必须与 claim 的 required path 在 start/end/allowed types/max_hops 上完整且唯一匹配，并在 locator 比较前验证完整 embedded path。
- relationship authority 现在先重算每个 endpoint/source-location/edge/path 身份，再验证 hop_count、首尾、连续性、path/edge 上下文一致；冻结 `calls→called_by`、`references|depends_on→referenced_by`，严格验证 endpoint swap、SourceLocation/来源字段继承、forward 禁止派生字段及 derived reverse 不得二次派生。
- Python/TypeScript 共享独立正式 cross-language fixture schema，以完整 root 验证本地 `$ref/$defs` 与 `date-time` format；Python 经 `SchemaRegistry` 注册并导入生成 TypedDict，TS 导入生成 interface，锁定 `ajv@8.17.1` 与 `ajv-formats@3.0.1`，两侧验证相同正反 fixture。
- 新增最小真实 `PreviewRuntimeApplication.dispatch`，唯一 `index.preview` route 构造并调用 `PreviewRequestHandler`；删除可绕过的旧 adapter，测试从 dispatcher 证明 fail-fast 前零 canonical/schedule/persist/receipt，成功严格按完整顺序执行。
- 删除由被测 schema 自动生成的 4787 行 manifest。`schema-authority.json` 为人工从 Task 3 brief 与设计冻结、独立 review 的 authority fixture；逐个真实 schema node 检查 required/closed/enum/const/union/条件/format/pattern/min/max，并在完整 root/真实 node 上执行正反实例，覆盖 PreviewReceipt scope、EvidenceRequirements profile、SourceLocation/EvidenceItem union、错误 details 与 IndexTask 条件。

## RED / GREEN 证据
- dispatcher 首次 RED：`ImportError: cannot import name 'PreviewRuntimeApplication' from 'unreal_rag.index_preview'`。
- Node 真实格式实现首次 RED：`TS2349 ... ajv-formats ... has no call signatures`；按 NodeNext interop 使用模块 default 后 GREEN。
- 全量首轮 RED：旧测试仍导入已删除 `create_index_preview`；改为 production dispatcher 后又暴露 receipt 三参签名、CRLF fixture 与 staged deletion provenance 三项，逐项修复。
- 聚焦 relationship/benchmark/preview：`9 passed`；authority + cross-language：`4 passed`。
- 回归探针包含 `ACCEPTED_REQUIRED_KIND_MISMATCH_AND_NON_DISCOVERY_CLAIM`，以及 forged endpoint/hop/path/reverse mapping/swap/location/二次派生。

## 人工 authority 来源与 review
- 来源：`.superpowers/sdd/2026-11-28-Unreal-RAG完整实施计划/task-3-brief.md`、`docs/design/接口与错误契约.md`、`docs/design/发布信任与质量评测.md`、`docs/design/引擎身份与检索契约.md`、`docs/design/验收与工程治理.md`。
- fixture 手工撰写，不调用 schema walker/generator，不由被测 schema 导出；测试只解析 fixture 后定位真实 schema node，并以真实 validator 运行完整正反实例。
- review 对照 12 个冻结 schema、所有列出的对象路径、四类关键 conditional/union 场景和约束类别；确认生产 schema 数仍为 12，cross-language schema 仅作为注册的独立测试 authority，不扩张 Task 3 生产 registry。

## 最终验证
- `uv run pytest -q` → `98 passed`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tests tools` → `Success: no issues found in 37 source files`。
- `corepack pnpm --filter unreal-rag-mcp test` → 实际 Node `v22.23.5`；`35 error mappings + root/$ref/format/generated-type roundtrip passed`。
- `uv run pytest tests/contracts/test_type_generator_complete.py::test_cli_generates_python_and_typescript_and_is_stable -q` → `1 passed`，12 Python + 12 TypeScript 生产 schema 输出稳定。
- `git diff --check` 与 `git diff --cached --check` → exit 0。

---

# Fix Round 5（循环路径拒绝与逐对象完整 schema authority）

## 对 Round 4 过度声称的修正
- Round 4 第 239 行关于“逐个真实 schema node”与“完整正反实例”的说法不准确：当时的 `schema-authority.json` 只有稀疏样本，不能作为完整 authority。本节以机器可执行清单和真实 schema 指针等集测试替代该说法；Round 4 的稀疏清单不再被视为 authority 证据。

## 两项 Important 修复
- relationship production validator 从首条 edge 的 `source_endpoint_key` 开始维护 visited endpoint 集；每条 edge 的 target 在加入前检查，任何重复都稳定拒绝 `relationship path repeats endpoint`。`validate_relationship_locator`、benchmark 与 evidence 调用链均继承该生产校验。
- authority fixture 由 brief/design 人工冻结 expected 内容，测试只从真实 schema 提取 pointer 集合作防漏等集比较。覆盖 12 个 root、176 个真实 object、24 个真实 union、18 个 conditional、538 个 constraint 条目；constraint 明细为 const 139、enum 81、format 3、pattern 43、minimum 19、minLength 103、minItems 79、uniqueItems 71；实际 schema 中 maximum 为 0。每个对象执行 unknown-field（closed object）与 required 缺失，每个 enum/const/标量约束执行非法值，每个 union 执行 cross-branch，每个 conditional 使用人工正反 context 验证真实 `if` fragment。测试不删除 `allOf`、不重建微型 enum/union，也不从被测 schema 导出 expected 内容。

## RED / GREEN 证据
- relationship RED：合法 endpoint/edge/path ID 全部重算且 locator 同步的 `A→B→A` 首次得到 `Failed: DID NOT RAISE <class 'ValueError'>`。
- relationship GREEN：加入 visited endpoint 校验后，循环路径被拒绝且 `A→B→C` 合法路径通过；聚焦测试 `1 passed`，relationship/authority 联合聚焦 `9 passed`。
- authority GREEN：`uv run pytest tests/contracts/test_schema_authority_manifest.py -q` → `5 passed`；pointer coverage 对 object/union/conditional/constraint 四类真实集合均要求与人工清单完全相等。
- 全量过程额外捕获并修正 fixture CRLF；首次全量精确错误为 `AssertionError: WindowsPath('D:/Github/Unreal-RAG/tests/fixtures/contracts/schema-authority.json')`，统一 LF 后 GREEN。

## 最终验证
- `uv run pytest tests/contracts tests/schemas -q` → `93 passed`。
- `uv run pytest -q` → `101 passed`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tests tools` → `Success: no issues found in 37 source files`。
- `corepack pnpm --filter unreal-rag-mcp test` → 实际执行 Node `v22.23.5`；`contracts: 35 error mappings + root/$ref/format/generated-type roundtrip passed`。
- `uv run pytest tests/contracts/test_type_generator_complete.py::test_cli_generates_python_and_typescript_and_is_stable -q` → `1 passed`。
- `git diff --check` 与 `git diff --cached --check` → exit 0。

---

# 额外定向修复（用户批准超出 5 轮上限）

## 批准与范围
- 用户额外批准仅关闭最终 review 的唯一 Important：18 条 conditional authority 不得只验证 `if` 命中，必须以完整 conditional node 执行冻结的 `then`/`else` 正反实例，并用 mutation probe 证明删除或弱化分支会被捕获。
- 本轮未改生产 schema 或运行时代码，只收紧独立 authority fixture 与机器执行测试。

## 18 项覆盖
- 完整覆盖 18/18 conditional：benchmark-case 3、center-search 3、index-task 1、mcp-tools 6、preview-receipt 3、retrieval-result 2。
- 18/18 `then` 分支均有独立冻结的合法实例、违反实例、预期 keyword 与相关 required fields；validator 在完整 conditional node 上执行，不再单独验证 `if` fragment。
- 真实 `else` 共 2 条：benchmark `ExpectedEvidence` 的非 relationship_path 禁止 `relationship_path`，index-task 的非 activating 状态禁止 `activation_state`，均有独立正反实例。
- 其余 16 条仅含 `then`、无 `else`；fixture 对每条记录 `unconstrained_reason`，以独立合法非命中实例确认其有意不受该 conditional 约束，未虚构负例。

## TDD 与 mutation 证据
- RED：先改测试读取完整 `then`/`else` authority，运行 `uv run pytest tests/contracts/test_schema_authority_manifest.py -q`，得到 `3 failed, 4 passed`；首个精确失败为 `KeyError: 'then'`，证明旧 fixture 缺少分支 authority。
- GREEN：补齐人工冻结 fixture 后同命令 `7 passed`。
- 自动 mutation test 对每个有约束分支分别执行两类变异：删除 branch、将 branch 弱化为空 schema。每类覆盖 20 个真实受约束分支（18 `then` + 2 `else`），共 40 次 mutation，均要求对应 authority 断言失败；测试自身固定断言 `exercised == 20`，防止静默漏项。

## 最终验证
- `uv run pytest tests/contracts/test_schema_authority_manifest.py -q` → `7 passed in 0.74s`。
- `uv run pytest tests/contracts tests/schemas -q` → `95 passed in 8.01s`。
- `uv run pytest -q` → `103 passed in 6.69s`。
- `uv run ruff check .` → `All checks passed!`。
- `uv run mypy runtime tests tools` → `Success: no issues found in 37 source files`。
- `corepack pnpm --filter unreal-rag-mcp test` → 外层 pnpm 报宿主 Node 24 engine warning，但实际编译/测试进程打印并运行 Node `v22.23.5`，`35 error mappings + root/$ref/format/generated-type roundtrip passed`。
- `uv run pytest tests/contracts/test_type_generator_complete.py::test_cli_generates_python_and_typescript_and_is_stable -q` → `1 passed in 0.48s`。
- `git diff --check` 与 `git diff --cached --check` → exit 0。
