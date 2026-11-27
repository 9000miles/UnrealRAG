# 本地 MCP、npm 分发与 DSH 集成

## 本地 stdio MCP 工具

### 项目与配置

```text
project_detect
config_template
config_read
config_preview
config_apply
```

### 索引生命周期

```text
index_preview
index_build
index_task_get
index_task_cancel
index_status
index_reconcile
```

build 必须携带有效 receipt。cancel 的完整逐阶段语义、`pointer_prepared` 截止点和 `TASK_CANCEL_TOO_LATE` 以 [接口与错误契约](接口与错误契约.md)中的“索引工具”与取消语义表为唯一规范；只有在截止点前成功进入 `cancel_requested`，并且 worker 停止、晚返回被 fencing 丢弃、staging 清理或被明确保留用于诊断后，任务才进入终态 `cancelled`。reconcile 只调度后台任务，不在一个 MCP 请求内无限执行。

### 检索

```text
search
symbol_find
project_search
engine_search
docs_search
```

- `search`：项目 + 对应公共引擎；
- `symbol_find`：强类型 symbol；
- `project_search`：仅项目；
- `engine_search`：仅公共引擎；
- `docs_search`：公共文档为主，可选择项目文档。

全部检索工具要求调用方显式提交关闭的 `EvidenceRequirements`，并返回统一 `RetrievalResponse`，包括强类型 results、可验证 `relationship_paths`、规范化 `applied_evidence_requirements`、其 digest 与始终存在的 `evidence_assessment`。MCP 不从 query 猜测证据需求；工具只返回检索证据与机器可判定的 `evidence_status/answerable/reason_codes`，不在 MCP 层生成自然语言答案、拒答文案或推理链。调用方如需生成答案，必须自行尊重 `answerable=false`、冲突、freshness 与 completeness。

### 诊断

```text
runtime_doctor
query_trace_get
runtime_status
```

### UE-MCP 资源状态

`runtime_doctor` 和 `index_status` 必须报告：Editor 连接状态、当前项目匹配结果、UE-MCP 版本与协议、已发现能力、必需能力缺口、最近成功资源采集时间、资源 freshness、partial/unsupported 统计和安全诊断。它们不得启动 Editor、安装插件或尝试离线解析资产。

UE-MCP 是唯一 UE 资源采集通道。Unreal RAG 只调用已发现且满足 `AssetExportContract` 的 UE-MCP 动作；不提供自研二进制读取工具，也不在 UE-MCP 不可用时切换到其他解析器。

诊断默认不泄漏查询正文、向量、源码、UE-MCP 原始导出、资产敏感字段和绝对路径。

## npm CLI 与 DSH 集成

### CLI

```bash
unreal-rag-mcp setup
unreal-rag-mcp doctor
unreal-rag-mcp start
unreal-rag-mcp upgrade
unreal-rag-mcp uninstall
unreal-rag-mcp host preview dsh
unreal-rag-mcp host apply dsh
unreal-rag-mcp host remove dsh
```

`start` 是 MCP 宿主调用的稳定入口，负责定位 current runtime 并启动 stdio。

### DSH 工作流

```text
host preview dsh
→ 展示唯一拟修改条目
→ 用户单独确认
→ host apply dsh
→ 重读验证
→ stdio smoke
```

约束：

- 只管理 Unreal RAG 自己的 MCP 条目；
- 不修改既有 `ue-mcp`；
- 不覆盖整个配置文件；
- 应用前后保留摘要和备份；
- DSH schema 不兼容时 fail-closed；
- npm 安装不等于授权修改宿主配置。

### 中心 origin 授权

`settings.yaml` 的中心 origin 只能由本机 CLI `unreal-rag-mcp center preview|apply|remove` 管理，不提供项目配置或普通 MCP 写工具。`preview` 显示规范化 origin、DNS 解析地址、TLS/redirect/proxy策略和 SSRF 判定；`apply` 需要独立用户确认、receipt 和 idempotency key，原子替换后由 `doctor` 重读验证。任何项目仓库内容、查询参数或中心响应都不能改写 origin。

管理员若要允许 RFC1918 LAN、企业 DNS 或自定义 CA，必须在本机设置中显式列出允许的 CIDR/主机名/CA 摘要；默认阻止 loopback、link-local、云 metadata 和未授权目标。此授权只影响客户端出站，不改变中心 8010 的入站策略。

## 发布、升级与卸载

发布拆为：

1. 小型 npm 主包 `unreal-rag-mcp`；
2. Windows x64 runtime artifact；
3. 独立模型 artifact；
4. 随 npm 版本固定的签名/版本化 manifest。

Manifest 至少包含 CLI 兼容范围、runtime version、架构、URLs、字节数、SHA-256、Python/runtime build、模型/tokenizer revision、契约 ID、最低磁盘、CPU/CUDA 后端和发布时间。

首版强制：HTTPS、SHA-256、manifest pinning、防降级、staging、原子激活、保留一个可回滚旧版本。release manifest 必须按 [发布信任与质量评测](发布信任与质量评测.md) 使用 Ed25519 签名、RFC 8785 canonical bytes、内置 trust root、sequence watermark、轮换与吊销；签名不能替代 artifact 摘要与契约。Windows 代码签名可作为附加校验，但不能代替上述发布信任链。

发布前必须再次查询并确认 npm 包名可用；此前的 404 只代表当时查询结果，不构成永久保留。
