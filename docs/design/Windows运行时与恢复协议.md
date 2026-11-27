# Windows 运行时与恢复协议

## 项目身份与 EngineAssociation 状态

### 项目身份

项目身份由打开后的项目根目录 `volume_serial + file_id` 和 `.uproject` 相对路径组成，不以绝对路径 hash 作为身份。移动/重命名语义：

- 同卷移动且根目录 file ID 保持：视为同一项目；重新验证配置和 `.uproject`；
- 跨卷复制或 file ID 改变：视为新项目，原 `.rag/unreal-rag/identity.json` 与新根不匹配时 fail-closed；必须显式 `adopt` 预览/确认，生成新 identity 并要求完整对账；
- `.uproject` 重命名：identity context 改变，必须 preview adopt；
- 同一根多个 `.uproject`：`PROJECT_AMBIGUOUS`，要求显式选择相对路径并写入配置。

### 引擎身份状态

```text
available | missing | invalid | changed
```

- 字段不存在、null、空字符串：`missing`；
- 非字符串、非法 `.uproject` JSON：`invalid`；
- 与当前 project generation manifest 不同：`changed`；
- 只有非空字符串为 `available`。

`missing/invalid` 时允许配置、项目 preview/build 和 project-only search，但禁止 engine/combined search，响应明确 `engine_status=unavailable`。项目 generation 保存该状态。身份从 A 变 B 时，既有项目 generation 的代码内容仍可 project-only 查询，但标 `ENGINE_IDENTITY_CHANGED`；组合检索停止，必须执行 reconcile/rebuild 激活绑定 B 的新 generation。绝不回退到 A 或其他库。

## Windows Owner、锁和 fencing

### 权威锁

每项目使用 `.rag/unreal-rag/locks/owner.lock` 的独占、不可共享 Windows file handle 作为唯一实时写权。锁文件内容不是权威锁，只保存诊断：schema、owner instance UUID、PID、process creation time、boot session ID、acquired time、fencing token。

`owner_epoch` 的唯一权威持久介质是 `.rag/unreal-rag/owner-state.sqlite`。它是与 generation 内的 `inventory.sqlite`、`asset-inventory.sqlite`、Qdrant Local 和其他索引组件分离的最小 SQLite 数据库，仅包含 schema metadata 与单行 epoch；不得存任务或索引数据。允许在获得 OS 锁后、打开其他项目存储前打开此数据库。连接必须启用完整性检查、事务、WAL/同步持久策略和 busy timeout；epoch 通过 `BEGIN IMMEDIATE` 事务读取、加一、commit，并在 commit 成功后重读验证。

获取和恢复顺序：

1. post-open 校验项目根和 lock 文件最终路径/file ID；
2. 以不共享读写删除的模式打开并获取 OS 独占 handle；失败即 `PROJECT_OWNER_BUSY`；
3. 在仅持有 OS 锁、尚未打开任何 generation 内的 `inventory.sqlite`、`asset-inventory.sqlite`、Qdrant Local、lexical/vector 或任务存储时，打开 `owner-state.sqlite`；执行 SQLite `quick_check`、schema/version 和单行约束检查；
4. 若检查通过，以 `BEGIN IMMEDIATE` 读取当前 `owner_epoch`，校验它是未溢出的非负整数，递增后 commit；执行 WAL checkpoint/同步持久化，关闭并重新打开数据库，重读确认新值；
5. 新值作为 fencing token 写入锁诊断并 flush；随后关闭 `owner-state.sqlite`，进入 `recovering` 启动阶段；
6. `recovering` 阶段不接受任何外部查询、取消或写任务，但允许按恢复表、以新 `owner_epoch` 和恢复专用 fencing 打开以下白名单介质：`journal/`、`tasks/` 中的持久任务记录、`current.json`、pointer temp、candidate/sealed generation 的 manifest，以及完成该 journal 状态恢复所必需的 candidate generation lexical/vector、`inventory.sqlite`、`asset-inventory.sqlite` 组件；允许只读枚举 generation/staging 目录，并允许执行恢复表明确要求的验证、close、原子 pointer/journal/task状态写入、flush、重读、candidate隔离或清理；
7. recovery 必须先联合读取持久 `IndexTask`、对应 journal、current pointer 和 manifest，再按本文“崩溃恢复表”与 [接口与错误契约](接口与错误契约.md) 的取消截止点作唯一决策。恢复模式打开 candidate 组件时，必须验证路径和 generation ID 与 journal 完全相符，禁止打开 current/previous 或无有效 journal 的其他 generation，禁止启动普通 worker或接受新任务；验证代码运行在 Owner 内并使用只读句柄，唯一允许的写入是恢复表明确列出的 candidate close/seal、控制面状态和清理动作；
8. 所有未终结 journal/task 已恢复到一致终态、candidate 句柄全部关闭、current pointer 已重读验证且恢复写入全部持久化后，退出 `recovering`；此时才允许按 current manifest 只读打开当前 generation 的 `inventory.sqlite`、`asset-inventory.sqlite`、Qdrant Local 与 lexical/vector 存储，校验它们的 generation ID、schema、摘要和逻辑计数，建立 reader lease，启动普通 worker，并开始接受查询或写任务；
9. 任一步无法在上述白名单和约束内证明安全，返回 `PROJECT_OWNER_RECOVERY_REQUIRED`；关闭所有恢复专用句柄、数据库和存储，释放 OS handle，不得接受任务或猜测状态。

`owner-state.sqlite` 不属于第8步所称的项目索引存储，它是取得 fencing token 所必需的前置控制面介质；`journal/`、`tasks/`、pointer 与 manifest 则是 `recovering` 阶段可按白名单打开的控制面/只读元数据，不等于已对外开放项目存储。进程崩溃时 OS 自动释放 handle。PID、mtime、超时都不能单独证明锁失效，因此 PID 重用、休眠和重启不会绕过 OS 锁。获得锁的新 Owner 必须先取得新的 epoch，再以该 epoch 执行 recovery；旧 Owner 或 worker 的所有结果因 epoch 不匹配而失效。

如果 `owner-state.sqlite` 缺失，仅在项目从未成功取得 Owner、且没有 current pointer、journal、generation、任何文本/资源 inventory、任务或备份时允许原子创建并初始化 `owner_epoch=0`，随后按上述事务递增。若已有任何项目状态而该数据库缺失、损坏、schema 不兼容、epoch 非法或持久化复核失败，必须返回 `PROJECT_OWNER_RECOVERY_REQUIRED` 并 fail-closed：不得从 PID、锁文件内容、inventory、journal或时间戳猜测 epoch，不得自动重置或回退。显式 repair 必须先 preview，备份可读原件，生成包含项目身份和全部状态摘要的确认 receipt；apply 在持有 OS 独占锁时创建全新的控制面数据库，并选择严格大于所有可证明历史 epoch 的新值。若无法证明该值严格更大，则只能恢复受信任备份或重建项目索引，不能原地接管。

若无法获取 OS 锁，永不“强制删除锁文件”。若已获得 OS 锁但 epoch/journal/存储损坏，返回 `PROJECT_OWNER_RECOVERY_REQUIRED`；repair 必须是显式 preview→确认流程，保留当前可恢复数据并禁止双开。

### Worker fencing

任务下发包含 `{owner_epoch, task_id, candidate_generation}`。Owner 接收结果时重新核对三者与任务状态；任何不匹配丢弃。worker 永不直接写 SQLite/Qdrant/current pointer。

### Reader lease

首版本机查询与 Owner 同进程，reader lease 由 Owner 内存引用计数 + generation ID 管理；进程崩溃后引用自然消失。它不作为跨进程写权。GC 必须持 Owner 锁，并确认引用为零。未来若支持跨进程 reader，必须升级存储 schema 和 lease 协议，不可复用内存 lease 假装安全。

## Journal 最小 schema

每次激活有单独 append-only journal：

```text
journal_id
schema_version
owner_epoch
task_id
candidate_generation
previous_generation?
baseline_generation?
baseline_manifest_sha256?
build_scope
text_participation
asset_participation
text_source_generation?
asset_source_generation?
text_source_manifest_sha256?
asset_source_manifest_sha256?
state
state_sequence
manifest_sha256
text_inventory_sha256
asset_inventory_sha256
text_inventory_schema_version
asset_inventory_schema_version
candidate_path
pointer_temp_sha256?
created_at
updated_at
last_error_code?
```

每个状态转换顺序为：验证前置条件 → 写新 journal 记录到临时文件 → flush → 原子替换 journal 当前记录 → 重读 → 执行动作。`state_sequence` 单调递增；同一状态恢复动作幂等。journal 中的 `baseline_*`、`build_scope`、两层 `participation/source_generation/source_manifest_sha256` 必须与 PreviewReceipt 和 candidate manifest 完全一致；首次无 current 时 baseline/source 字段为 null，未参与层只能是版本化 `canonical_empty`。这些字段一经进入 `building` 不得改变。

### 崩溃恢复表

| 最后持久状态 | 权威事实 | 恢复动作 |
|---|---|---|
| `created` | 仅任务/目录占位 | 删除空 candidate 或恢复 build；首版选择删除并重排任务 |
| `building` | candidate 不可信 | 删除/隔离 candidate，任务 failed；当前不变 |
| `validating` | candidate 未 sealed | 以恢复模式只读打开该 candidate 的 lexical/vector、`inventory.sqlite`、`asset-inventory.sqlite`，从头执行与正常构建相同的完整验证；核对两份 inventory 的 schema、摘要、generation ID、逻辑计数及索引关联，并核对 `build_scope` 与两层 `participation`。`rebuild` 层必须有本任务的完整成功证明；`carry_forward` 层必须重算候选摘要并与 journal 记录的 source generation/manifest 和 candidate provenance 一致；`canonical_empty` 必须匹配对应契约版本的固定空摘要。恢复时还须重读 current：若 journal 有 baseline，它必须仍等于 `baseline_generation + baseline_manifest_sha256`，否则隔离 candidate、任务 failed 并要求重新 preview；通过后继续 seal/close，失败则关闭句柄、隔离 candidate、任务 failed，current 不变 |
| `sealed` | manifest 和所有 generation 组件逻辑完整 | 按 manifest 逐组件打开 candidate，校验 lexical/vector 与两份 inventory 的大小、摘要、schema、generation ID、行数/文档数/资产数及引用关联和 canary；再次核对 journal/manifest 的 scope、baseline、participation、source provenance，重读 current 并验证 baseline 未变化；通过后关闭全部 candidate 存储句柄并持久化 `storage_closed`；任一层缺失、来源/摘要不一致，或 `scope=all` 任一 `rebuild` 层不完整，都隔离 candidate、任务 failed，current 不变 |
| `storage_closed` | candidate 可激活且无写句柄 | 在生成 pointer temp 前重读 current 和 carry-forward source 摘要，证明仍匹配 journal baseline/provenance；不匹配则隔离 candidate、任务 failed并要求重新 preview；匹配才重新生成 pointer temp并继续 |
| `pointer_prepared` | temp 可能完整 | 校验 temp 摘要；无效则重写；继续 replace |
| `pointer_replaced` | current 可能已指向 candidate | 重读 current；若匹配且 candidate sealed，继续 verify；若 current 仍 previous，重做 replace；其他值 fail-closed repair |
| `pointer_reread_verified` | candidate 已成为 current | 先将 journal 原子推进为 `journal_completed` 并重读，再把对应持久 `IndexTask` 从 `activating` 原子置为 `completed`、写入 current generation/finished_at 并重读；不得回滚 current |
| `journal_completed` | 激活完成，current 已权威指向 candidate | 核对对应 `IndexTask`；仅当任务恰为 `activating` 且 candidate/current generation 与 journal 完全一致时，才幂等补写为 `completed` 并重读；若已为匹配同一 generation 的 `completed` 则无动作；若为 `queued|running|validating|cancel_requested|cancelled|failed`、缺失、或指向不同 generation，均视为控制面矛盾并 fail-closed repair，绝不改写为成功；完成后进入保留/GC |

`current.json.tmp` 永不单独作为权威；损坏 `current.json` 时依据最后完成/可证明已 replace 的 journal 和 sealed manifest恢复。若存在多个 sealed candidate，只处理有有效 journal 且最高合法 state_sequence 的一个，其余隔离等待 GC；不能按时间猜。journal 与任务采用“先 journal 完成、后任务完成”的固定提交顺序；因此唯一允许的跨记录崩溃窗口是 `journal_completed + task activating`，恢复表必须幂等补齐任务。禁止先把任务写成 `completed` 再完成 journal。

Windows 无通用父目录 fsync 保证时，必须记录 `durability_level=windows_replace_write_through | best_effort`，使用可用的 write-through/FlushFileBuffers/原子 replace，重读验证。测试通过故障注入证明每个状态恢复到“旧 current 或已验证新 current”，绝不能指向半成品。

## 配置匹配语义与安全默认

### Glob 语义

配置路径统一为相对项目根的 POSIX 风格。模式使用明确的 gitignore-style 子集：`*` 不跨 `/`，`**` 可跨目录，`?` 匹配单字符，前导 `/` 从项目根锚定；不支持 `!` 否定、brace expansion 或平台相关 glob。规则先应用 include，再应用 exclude；exclude 胜出。

Windows 路径与扩展名匹配大小写不敏感，但保留磁盘原始大小写用于展示。重复路径按 post-open file ID 去重。

### 安全不可覆盖排除

以下排除只约束 Unreal RAG 自己的文本文件扫描器，不约束 UE-MCP 在 Editor 内按资产对象路径枚举和读取当前项目资源。

默认且不可由项目配置重新包含：

```text
.git/
.rag/unreal-rag/
Binaries/
Intermediate/
Saved/
DerivedDataCache/
node_modules/
任何 reparse/junction/symlink 入口
任何超出项目根 post-open containment 的文件
```

普通默认排除还包括 `.vs/`、构建缓存和用户配置的 vendor/generated 目录；普通默认项可通过完整配置 preview 明确调整，但安全不可覆盖项不可调整。

首版一律拒绝扫描 reparse/junction/symlink，即使目标仍在根内，以减少 TOCTOU 和循环表面。未来放宽必须作为新安全契约版本。

### 编码和文件诊断

- UTF-8/UTF-8 BOM 优先；明确支持 UTF-16 LE/BE BOM；
- 无 BOM 非 UTF-8 文本不猜系统代码页，标 `UNSUPPORTED_ENCODING` 并不索引；
- canonicalization 统一换行为 LF，但 line map 保存原始行定位；
- NUL/二进制启发检测命中则标 `text_scan_binary_excluded`；UE 资源必须交给 UE-MCP，不能因此被离线解析；
- 超文件大小标 `FILE_TOO_LARGE`，计入 preview/status；
- 所有诊断只存相对路径和安全字段。

## Runtime、索引和回滚兼容

版本维度：CLI version、runtime version、MCP schema、storage schema、journal schema、text inventory schema、asset inventory schema、每类 Contract ID、model artifact version。

兼容规则：

1. runtime manifest 声明可读/可写的 schema 范围和支持的 contract IDs；
2. 打开项目先只读 compatibility check，任何写入前决定 `compatible | read_only | rebuild_required | unsupported`；
3. 新 runtime 可以读取旧 schema 但需迁移时，迁移作为新的 staging generation/inventory 副本完成并原子激活，不原地破坏；
4. contract ID 改变默认 `rebuild_required`；旧 runtime 与旧模型保留时仍可查询旧库；
5. upgrade 不得在项目写任务运行时切换 runtime；CLI 等待、取消或拒绝，由用户选择；
6. runtime 与模型 artifact 作为一个激活集合，rollback 必须成对恢复；
7. 启动器的 current runtime 损坏时，只能选择本地 manifest 验证通过且与项目兼容的 retained runtime；不能盲启最新目录；
8. downgrade 面对新 schema 不在声明可读范围时 fail-closed，不写任何状态；
9. rebuild requirement 必须保留旧 generation 可用性，直到新 runtime 的新 generation 完成；若旧 runtime 已被用户删除，则明确不可查询而不自动转换。

具体版本范围与迁移矩阵由实施计划在契约文件中冻结并以 upgrade/rollback E2E 覆盖。