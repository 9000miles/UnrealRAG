### Task 4：实现 EngineAssociation、source identity 与未冻结契约结构

**文件：**
- 新建：`runtime/unreal_rag/identity/engine.py`
- 新建：`runtime/unreal_rag/identity/source.py`
- 新建：`runtime/unreal_rag/contracts/baseline.py`
- 新建：`runtime/unreal_rag/contracts/retrieval.py`
- 新建：`runtime/unreal_rag/contracts/relationship.py`
- 新建：`tests/identity/test_source_identity.py`
- 新建：`tests/identity/test_engine_identity.py`
- 新建：`tests/contracts/test_unfrozen_contracts.py`
- 新建：`tests/contracts/test_retrieval_contract.py`
- 新建：`tests/contracts/test_relationship_contract.py`

**步骤：**
1. 测试原始 `EngineAssociation` 的数字、GUID、大小写、空值和非法值完全保真。
2. 实现完整 SHA-256 lowercase Base32 52 字符 storage key，不做别名折叠。
3. 为 Parser/Chunker 定义关闭、可规范化和可计算 ID 的契约结构模板，但标记为 `baseline_unfrozen`，不得臆造尚未由实际 parser/chunker 实现与 fixture 验证的首版参数；在 Task 10/11 实现并验证 parser/chunker 后冻结其完整参数与正式 ID。为 Embedding/Retrieval/Relationship 定义关闭的参数结构、canonicalization 与 ID 算法，此时只生成明确标记为 `baseline_unfrozen` 的测试 contract，禁止用于可发布 generation。
4. 测试九类关系、端点/SourceLocation、正反向边、路径稳定排序、跨 identity/generation 禁止拼接；source identity 固定为 Windows 项目身份（`volume_serial + root_file_id + .uproject` 相对路径）与 source kind，不含 relative_path；任务 23 冻结模型 revision 后产生正式 EmbeddingContract，任务 40 冻结检索/路径参数后产生正式 Retrieval/Relationship contract 并强制重建。

**验证：** `python -m pytest tests/identity tests/contracts/test_retrieval_contract.py tests/contracts/test_relationship_contract.py -q`

**提交：** `契约：实现引擎身份与不可变检索契约`

---

## 阶段二：项目发现、配置与 Windows Owner
