# Task 22 实施报告

## 状态

DONE

## 改动

- 新增 `runtime/unreal_rag/index/leases.py`：实现 Owner 进程内 reader lease 引用计数；获取 current pointer 与引用递增共用 Owner 决策锁，查询在激活后仍固定读取原 generation；释放幂等。
- 新增 `runtime/unreal_rag/index/gc.py`：GC 全程持 Owner 决策锁，只删除显式 eligible、非 current、零 reader lease 且无 receipt/journal/task/backup/carry source 引用的 generation；删除前二次检查 reader 引用，并限制删除路径位于 generations 根目录。
- 新增 `runtime/unreal_rag/backup/service.py` 与 package：仅备份 sealed、自包含 generation；生成闭合 `BACKUP-INDEX.json`（路径、大小、SHA-256）；安全解包拒绝 traversal、绝对路径、反斜杠、ADS/冒号、尾随点/空格、Windows 设备名、symlink、加密条目及大小写碰撞，并执行文件数、单文件、总展开量限制。
- 恢复流程在 staging 中验证归档索引、manifest、所有组件、inventory、relationship、schema/count；确定性重写新 generation ID、inventory/relationship 绑定，清除跨 generation provenance，重算 manifest、reseal 并复验后移入 generations，再通过 current pointer prepare/replace 原子激活。
- 将 relationship generation 重写能力公开为 `rewrite_relationship_generation(...)`，供 carry-forward 和 restore 共用。
- `OwnerTaskControl` 新增 reader lease、GC、backup service typed factory，三者复用唯一真实 Owner lease 与决策锁。
- 新增/强化测试，覆盖 reader lease 跨激活、Owner fencing、所有 GC 引用、GC 临删竞争、unsealed、恶意路径/设备名/大小写碰撞、缺组件、摘要篡改、恢复崩溃、archive limits、restore/reseal/atomic activation。

## TDD 证据

### RED

仓库锁定环境执行：

`uv run python -m pytest tests/index/test_reader_leases.py tests/index/test_gc_references.py tests/backup -q`

初次 collection 按预期失败：

- `ModuleNotFoundError: No module named 'unreal_rag.index.gc'`
- `ModuleNotFoundError: No module named 'unreal_rag.backup'`

说明测试先于实现并对缺失能力形成 RED。

brief 原始 `python -m pytest ...` 在本机系统 Python 3.14 无法运行：`C:\Python314\python.exe: No module named pytest`。项目约束 Python `>=3.12,<3.13`，因此使用仓库 `uv` 锁定环境执行等价命令。

### GREEN

最终核心验证：

`uv run python -m pytest tests/index/test_reader_leases.py tests/index/test_gc_references.py tests/backup -q`

结果：`10 passed in 9.45s`。

## 命令结果

- `uv run ruff check runtime tests`：通过，`All checks passed!`
- `uv run mypy runtime`：通过，`Success: no issues found in 83 source files`
- `uv run python -m pytest tests/index/test_reader_leases.py tests/index/test_gc_references.py tests/backup -q`：通过，`10 passed in 9.45s`
- `uv run python -m pytest -q`：通过，`591 passed, 8 skipped in 55.58s`
- `git diff --check`：通过（exit 0）

## Commit

提交：`功能：实现 generation 生命周期与备份恢复`（本报告由该提交承载；最终 SHA 见交付回复）

## 关注点

- brief 未冻结 archive limits 的产品数值；实现提供可覆盖的安全默认值：100,000 entries、单文件 4 GiB、总展开 16 GiB。部署配置如需收紧，应在后续产品配置任务中明确，不属于 Task 22。
- 因用户明确禁止派生任何 subagent，未派独立 reviewer；已执行人工逐文件安全审查及全量自动门禁。
