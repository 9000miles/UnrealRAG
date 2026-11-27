# 本地 MCP、npm 分发与 DSH 集成

## 17. 本地 stdio MCP 工具

### 17.1 项目与配置

```text
unreal_detect_project
unreal_get_project_config_template
unreal_read_project_config
unreal_preview_project_config_update
unreal_apply_project_config_update
```

### 17.2 索引生命周期

```text
unreal_preview_project_index
unreal_build_project_index
unreal_get_index_task
unreal_cancel_index_task
unreal_get_project_index_status
unreal_reconcile_project_index
```

build 必须携带有效 receipt。cancel 的完整逐阶段语义、`pointer_prepared` 截止点和 `TASK_CANCEL_TOO_LATE` 以 [接口与错误契约](接口与错误契约.md) 第25.2节为唯一规范；只有在截止点前成功进入 `cancel_requested`，并且 worker 停止、晚返回被 fencing 丢弃、staging 清理或被明确保留用于诊断后，任务才进入终态 `cancelled`。reconcile 只调度后台任务，不在一个 MCP 请求内无限执行。

### 17.3 检索

```text
unreal_search
unreal_find_symbol
unreal_search_project
unreal_search_engine
unreal_search_docs
```

- `unreal_search`：项目 + 对应公共引擎；
- `unreal_find_symbol`：强类型 symbol；
- `unreal_search_project`：仅项目；
- `unreal_search_engine`：仅公共引擎；
- `unreal_search_docs`：公共文档为主，可选择项目文档。

### 17.4 诊断

```text
unreal_doctor
unreal_get_query_trace
unreal_get_runtime_status
```

诊断默认不泄漏查询正文、向量、源码和绝对路径。

## 18. npm CLI 与 DSH 集成

### 18.1 CLI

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

### 18.2 DSH 工作流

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

### 18.3 中心 origin 授权

`settings.yaml` 的中心 origin 只能由本机 CLI `unreal-rag-mcp center preview|apply|remove` 管理，不提供项目配置或普通 MCP 写工具。`preview` 显示规范化 origin、DNS 解析地址、TLS/redirect/proxy策略和 SSRF 判定；`apply` 需要独立用户确认、receipt 和 idempotency key，原子替换后由 `doctor` 重读验证。任何项目仓库内容、查询参数或中心响应都不能改写 origin。

管理员若要允许 RFC1918 LAN、企业 DNS 或自定义 CA，必须在本机设置中显式列出允许的 CIDR/主机名/CA 摘要；默认阻止 loopback、link-local、云 metadata 和未授权目标。此授权只影响客户端出站，不改变中心 8010 的入站策略。

## 19. 发布、升级与卸载

发布拆为：

1. 小型 npm 主包 `unreal-rag-mcp`；
2. Windows x64 runtime artifact；
3. 独立模型 artifact；
4. 随 npm 版本固定的签名/版本化 manifest。

Manifest 至少包含 CLI 兼容范围、runtime version、架构、URLs、字节数、SHA-256、Python/runtime build、模型/tokenizer revision、契约 ID、最低磁盘、CPU/CUDA 后端和发布时间。

首版强制：HTTPS、SHA-256、manifest pinning、防降级、staging、原子激活、保留一个可回滚旧版本。release manifest 必须按 [发布信任与质量评测](发布信任与质量评测.md) 使用 Ed25519 签名、RFC 8785 canonical bytes、内置 trust root、sequence watermark、轮换与吊销；签名不能替代 artifact 摘要与契约。Windows 代码签名可作为附加校验，但不能代替上述发布信任链。

发布前必须再次查询并确认 npm 包名可用；此前的 404 只代表当时查询结果，不构成永久保留。
