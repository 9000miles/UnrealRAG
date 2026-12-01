# P1 证据目录

P1（身份与数据布局 + 基础契约 + 配置解析与项目设置 + GPU 推理后端 + 身份/配置两条链的 08 §4 B 矩阵 e2e）的验收证据。

## 文件

- `p1-evidence.md`：三条验收命令的真实输出、全量回归、GPU/模型工件事实、canary 汇总、提交序列与已知缺口。

## 纪律（01 不变量「不出本机」、05 §7）

- 本目录所有输出均在参考机真实执行产生，未粘贴任何未经运行产出的结论。
- 不含用户绝对路径（统一以 `<项目根>`、`%LOCALAPPDATA%` 形式书写）、查询原文、向量数值。
- 验收命令使用 `pytest -q`：quiet 模式不输出 `rootdir:` 头行，故粘贴的原始输出本身不含绝对路径。
- canary 只记录汇总量（维度/dtype/范数/余弦/排序/耗时），输入原文仅以 `tests/golden/embedding_reference.json`、`tests/unit/**/test_model.py` 的固定常量路径引用，不在本目录复述。

## 复现（自仓库根，解释器 `python/.venv/Scripts/python.exe`）

```text
python -m pytest tests/unit/contracts tests/unit/identity tests/unit/fsx tests/unit/config -q
python -m pytest tests/unit/embed tests/unit/rerank -m gpu -q
python -m pytest tests/e2e/identity -q
python -m pytest -q
```
