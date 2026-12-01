# P1 验收证据（08 §3 / §4 / 附录 A.5，02 §1–§5）

- 执行日期：2026-12-01（本机时间）
- 机器：参考机（Windows 11 x64，工作目录 `<项目根>`，解释器 `python/.venv/Scripts/python.exe`）
- 基线 HEAD（本轮 e2e 测试提交前）：`0a90df1`
- 纪律声明：以下所有输出均为真实命令的原始输出（仅剥行尾 CR）；不含用户绝对路径、查询原文、向量数值。

## 1. 三条验收命令（`docs/plan/实施计划.md` P1 门禁原文）

### 1.1 单元：契约 + 身份 + 路径安全 + 配置

```text
$ python -m pytest tests/unit/contracts tests/unit/identity tests/unit/fsx tests/unit/config -q
........................................................................ [ 97%]
..                                                                       [100%]
74 passed in 0.65s
```

### 1.2 GPU 推理后端（参考机默认执行 `gpu` 标记）

```text
$ python -m pytest tests/unit/embed tests/unit/rerank -m gpu -q
..........                                                               [100%]
10 passed, 46 deselected in 16.28s
```

（46 项为被 `-m gpu`  deselect 的非 GPU 单测；GPU canary 10 项全过。）

### 1.3 e2e：08 §4 B 矩阵（本任务 Task 6 产物）

```text
$ python -m pytest tests/e2e/identity -q
...................                                                      [100%]
19 passed in 12.82s
```

### 1.4 全量回归（零警告基线保持）

```text
$ python -m pytest -q
........................................................................ [ 48%]
........................................................................ [ 96%]
.....                                                                    [100%]
149 passed in 18.35s
```

（130 基线 + 19 新增 e2e；无 warning 汇总行，即零警告。）

## 2. 冻结值与 08 附录 A 一致性

```text
$ python -m pytest tests/unit/contracts/test_frozen.py -q
.                                                                        [100%]
1 passed in 0.02s
```

结论：`unreal_rag/contracts/frozen.py` 的冻结表逐键对照 08 附录 A 通过（含
`embedding@1.0.0` dim=1024 / max_tokens=8192 / 无前后缀、`reranker@1.0.0`
max_tokens=512、`inference_dtype=float16`、embed/rerank batch、text_exclude_default、
三根布局与 identity schema）。A.9（协议层）不在 P1 范围，属设计内不涉及。

## 3. GPU 事实（真实探测，一次性脚本 + `nvidia-smi`）

```text
gpu.device: NVIDIA GeForce RTX 5060 Ti
gpu.total_memory_bytes: 17102864384
gpu.cuda(torch.version.cuda): 12.8
gpu.torch: 2.11.0+cu128
gpu.transformers: 4.57.6
$ nvidia-smi --query-gpu=name,driver_version,memory.total --format=csv,noheader
NVIDIA GeForce RTX 5060 Ti, 610.88, 16311 MiB
```

## 4. 模型工件清单（`%LOCALAPPDATA%\UnrealRAG\models\...` 真实 manifest.json 转录）

### 4.1 embedding：`%LOCALAPPDATA%\UnrealRAG\models\embedding\bge-m3-5617a9f6\manifest.json`

schema `unreal-rag.artifact/1`；repo `BAAI/bge-m3`；revision `5617a9f61b028005a4858fdac845db406aefb181`；7 个文件：

| 文件 | SHA-256 | 字节数 |
| --- | --- | --- |
| config.json | `26159e7ad065073448460117eb24b7a4572f6f4e78eadff65dc0a11c052449fa` | 687 |
| model.safetensors | `993b2248881724788dcab8c644a91dfd63584b6e5604ff2037cb5541e1e38e7e` | 2271064456 |
| modules.json | `84e40c8e006c9b1d6c122e02cba9b02458120b5fb0c87b746c41e0207cf642cf` | 349 |
| sentencepiece.bpe.model | `cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865` | 5069051 |
| special_tokens_map.json | `8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835` | 964 |
| tokenizer.json | `21106b6d7dab2952c1d496fb21d5dc9db75c28ed361a05f5020bbba27810dd08` | 17098108 |
| tokenizer_config.json | `a62b2b6784f990259fddef5f16388693a8043be4f69179e6a5257eeb3f9abac4` | 444 |

目录内另有 `provenance.json`（不进 manifest，记录 §7 偏差的源文件指纹）。

### 4.2 reranker：`%LOCALAPPDATA%\UnrealRAG\models\reranker\bge-reranker-v2-m3-953dc6f6\manifest.json`

schema `unreal-rag.artifact/1`；repo `BAAI/bge-reranker-v2-m3`；revision `953dc6f6f85a1b2dbfca4c34a2796e7dde08d41e`；6 个文件：

| 文件 | SHA-256 | 字节数 |
| --- | --- | --- |
| config.json | `13dcd6c31d9fec9d1d8e158702072f62d7fa7d312a64b9fe057bec9a08cfe41a` | 795 |
| model.safetensors | `d9e3e081faff1eefb84019509b2f5558fd74c1a05a2c7db22f74174fcedb5286` | 2271071852 |
| sentencepiece.bpe.model | `cfc8146abe2a0488e9e2a0c56de7952f7c11ab059eca145a0a727afce0db2865` | 5069051 |
| special_tokens_map.json | `8c785abebea9ae3257b61681b4e6fd8365ceafde980c21970d001e834cf10835` | 964 |
| tokenizer.json | `69564b696052886ed0ac63fa393e928384e0f8caada38c1f4864a9bfbf379c15` | 17098273 |
| tokenizer_config.json | `7e4c1cc848840aeccdd763458c18dd525eb0f795c992e00ebe9c28554e7db2d4` | 1173 |

加载门槛：`embed.artifacts.verify_manifest` 逐文件重算 SHA-256 与 manifest 比对，
任一不符 → `RUNTIME_NOT_READY`，无 CPU 回退（`tests/unit/embed/test_no_cpu.py` 锁定）。

## 5. Canary 汇总（一次性真实运行；只记录汇总量，无查询原文、无向量数值）

嵌入（`EmbeddingModel.load()`，输入 = `tests/golden/embedding_reference.json` 的固定 inputs）：

```text
dim/shape/dtype: 1024, (2, 1024), float16
L2 范数区间: [1.0000021, 1.0000029]（契约要求 1±1e-3）
cos(encode_query 单条 vs encode 批内): 0.999998（门槛 >0.9999）
cos vs golden（两条输入各自）: 1.000000 / 1.000000（门槛 >0.999）
```

重排（`RerankerModel.load()`，输入 = `tests/unit/rerank/test_model.py` 的固定 QUERY/POSITIVE/NEGATIVE 常量）：

```text
正例 > 负例: True（margin 11.046，sigmoid 前 logits）
dtype: float32；min = -10.297，absmax = 10.297（证明未套 sigmoid/归一化）
50 对候选端到端（预热一批后计时）: 0.030 s（门槛 <1 s）
```

## 6. 提交序列（`git log --oneline b844f30..HEAD`，录至 e2e 测试提交 `02e1fe3`）

```text
02e1fe3 test(identity): P1 e2e——08 §4 B 矩阵（B-1…B-7）与三命令串联验收
0a90df1 fix(embed): P1 评审修复轮 1（08 附录 A.5 契约断言与门槛顺序）
c259faa feat(embed): P1 GPU 推理后端、模型加载与 canary（08 附录 A.5）
6140c63 docs(plan): 修正 T1-22 错误码并补记 max_file_bytes 归一化用例
825cb1a fix(config): P1 配置评审修复轮 1（02 §5、08 附录 A.3/A.7）
0247f8b feat(config): P1 项目配置与用户设置（02 §3.2/§5、08 附录 A.3）
458e57c feat(fsx): P1 Windows 路径安全——paths 与 reparse（02 §4）
89600ef feat(identity): P1 引擎身份、项目发现与身份状态（02 §1–§2）
dc30c76 feat(contracts): P1 基础契约——包骨架、规范 JSON、摘要、闭合错误码与冻结值
```

注：本证据文件自身的提交是 P1 最后一个提交，其哈希在写入时尚不存在，不在上表；
以 `git log --oneline b844f30..HEAD` 在 P1 收口时复核为准。

## 7. 已知缺口与偏差（如实记录，非达成项）

### 7.1 模型权重 safetensors 偏差（控制者裁决，重要）

08 附录 A.5 表述为使用「原始 safetensors 权重」。事实核对：`BAAI/bge-m3@5617a9f6`
上游不发布 safetensors。本工件 `model.safetensors` 是由官方 `pytorch_model.bin`
本地转换而来，转换经逐张量比特一致校验（391 个张量全部一致），源文件指纹记录在
`provenance.json`（source_sha256 `b5e0ce3470abf5ef3831aa1bd553b486803e83251590ab7ff35a117cf6aad38`，
2271145830 字节）。**这是已知偏差，需在阶段评审时对 08 A.5 下勘误；不记为达成项。**

### 7.2 B 矩阵顺延项（task-6-brief 范围裁决，控制者已定）

- B-2/B-3 检索结果信封标注（`ENGINE_IDENTITY_CHANGED` / `PROJECT_IDENTITY_CHANGED`）→ P5；
- B-4 危险条目跳过计数的诊断上报 → P4（P1 断言到「有计数」层）；
- B-6 `uninstall --purge` 后 `.rag/` 仍在 → P7；
- B-6 「不读」侧证据 → P4（P1 断言只覆盖「不改、不删」；采集器落地后以文件打开计数复证）；
- B-7 真实采集计数 → P4（P1 用「遍历结果 ∖ effective_exclude」视图等价替身）。

### 7.3 Task 2–5 评审挂起 minors（不在本任务修复范围）

- identity 侧 `normalize_path`/case 键与 fsx 能力的重复实现 → 已收敛（P2 前置 F-B：`identity/discovery.py` 删除私有实现，按原名 re-export `fsx.paths.normalize_abs`/`case_key`，并补双链规范形一致性断言）；
- `walk_nofollow` 返回 2 元组、不给 dirnames 就地裁剪接口（P4 采集器或需扩展）；
- `uninitialized` 是 P1 越界新增的第 5 状态，已按设计收回：02 §2.3 状态枚举收敛为四态，记录缺席不再是状态——`detect_identity_state` 无记录时返回 `None`（P2 前置 F-F 测试钉死）；
- `path_changed` 多候选时取排序首项的策略 → 已裁定并实现（P2 前置 F-G：02 §2.1「不猜测」，记录的 `.uproject` 缺失且同层多候选 → `PROJECT_AMBIGUOUS`，候选只列文件名）；
- 设置 `center.origin` 仅允许 http（https/本地端口场景未裁决）；
- 三根 mounts 在构建期存在性校验缺失（运行期校验已覆盖）。

### 7.4 环境观察（记录，不判缺陷）

本机 Windows 路径层对无 `\\?\` 前缀的 API 会静默修剪尾点/尾空格：
`os.path.relpath` 把字面条目 `bad.txt.`/`trail.cpp ` 报成 `bad.txt`/`trail.cpp`。
B-4 e2e 因此用纯文本去前缀的字面遍历（`tests/e2e/identity/conftest.py::walk_literal_rel`）
验证「危险名按字面出现 → 名字层拒绝」。**风险提示（移交 P4）**：采集器若经
`os.path.relpath` 类规范化取相对路径，危险名会在进入名字校验前被洗成合法名；
P4 必须保证送校验的是字面名或显式处理该规范化。
