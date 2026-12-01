# scripts

工程用一次性脚本（非产品代码，允许 `print`）。目录按阶段划分，当前只有 `p1/`。

## p1 —— GPU 验收环境重建

`pyproject.toml` 的 `dependencies` 为空（08 附录 A.5：运行时版本真相由 P7 交付的
`artifacts.json` 锁定，此处加 pin 会造出第二套版本真相），所以新克隆后必须按下面顺序
手工重建模型工件与推理环境。

```text
python/.venv/Scripts/python.exe scripts/p1/p1_fetch_models.py
python/.venv/Scripts/python.exe scripts/p1/p1_convert_weights.py
```

两个脚本把模型落到 `%LOCALAPPDATA%\UnrealRAG\` 下的冻结工件目录（由
`contracts.frozen` 的 `<role>_artifact.dir` 给出，脚本不硬编码路径）。

### p1_fetch_models.py

- **为什么走 hf-mirror**：参考机直连 `huggingface.co` 不可达（TLS 握手即失败）。脚本用
  `os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")` 兜底，且**不覆盖**调用方
  显式设置的 `HF_ENDPOINT`。
- **坑：`snapshot_download` 会假成功**——仓库不可达时它可能静默返回已存在的本地目录并返回 0，
  看起来下载成功、实际一个字节都没取。因此脚本按 `FILES` 里的**显式文件名**逐个
  `hf_hub_download(repo_id, revision, filename, local_dir)`，下载后校验文件存在且
  `size > 0`，否则 `SystemExit("EMPTY_FILE ...")`。
- 清单口径为 08 A.5 的 manifest 集：权重 + tokenizer/config 顶层文件。bge-m3 的冻结修订没有
  safetensors 权重，只有 `pytorch_model.bin`，转换交给下一个脚本。

### p1_convert_weights.py

- 用 `torch.load(..., weights_only=True)` 读 `.bin`，逐张量 `contiguous().clone()` 后
  `save_file`，再 `load_file` 回读做**逐张量比特一致**校验（键集与 `torch.equal` 全过），
  通过后删除 `.bin` 并把源文件 `sha256`/字节数写进 `provenance.json`。
- 重建两份 `manifest.json`（临时文件 + `os.replace` 落定），缺 `model.safetensors` 直接
  `SystemExit("MANIFEST_BLOCKED ...")`，不允许写出无权重的清单。
- `--skip-convert` 只重建清单，不动权重。

### torch / numpy / transformers 的安装事实

- CUDA 版 torch 的 wheel 约 3 GB，`pip install torch --index-url ...` 在参考机上会中断，
  且中断后的半截缓存不可复用。做法：`curl -C -` 断点续传下载 wheel，然后
  `pip install <本地 wheel 文件>`。**必须保留完整 wheel 文件名**（形如
  `torch-2.11.0+cu128-cp312-cp312-win_amd64.whl`）：`pip install` 依据文件名解析
  `+cu128` 本地版本号与 tag，改名会装成 `2.11.0` 或拒绝安装。
- 参考机实测（P1 验收环境，`python/.venv/Scripts/python.exe`）：
  - torch `2.11.0+cu128`，wheel sha256
    `7c78215c3af4f62e63f2b2e360f1722fc719b0853c7ac22666483d9810613a4c`
  - numpy `2.5.5`
  - transformers `4.57.6`
- GPU：NVIDIA GeForce RTX 5060 Ti（CUDA 12.8）。装完后用
  `python/.venv/Scripts/python.exe -m pytest tests/unit/embed tests/unit/rerank -m gpu -q`
  与 `python -m pytest -q` 复验（`tests/golden/embedding_reference.json` 缺失即失败，
  canary 不会首跑自举，见 `tests/unit/embed/test_model.py`）。
