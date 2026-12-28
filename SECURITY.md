# 安全说明与威胁模型

AnyLover 存储的是亲密的个人数据：偏好、边界、共同经历。这份文档说明当前版本**实际**保护了什么、**没有**保护什么，以及如何报告漏洞。

> 当前版本为 M0 预览（`0.1.x`），尚未经过第三方安全评估。请据此决定要交给它多少信息。

## 支持的版本

| 版本 | 状态 |
|---|---|
| `0.1.x` | ✅ 接受安全报告 |
| 更早 | ❌ 不适用（无更早发布） |

## 报告漏洞

请**不要**通过公开 Issue 报告安全问题。

1. 首选：在本仓库使用 GitHub 的 **Security → Report a vulnerability**（私密安全公告）。
2. 备选：联系仓库维护者（联系方式见仓库主页）。

报告时请尽量包含：受影响的版本与文件、复现步骤、影响范围，以及你希望的署名方式。我们会在 7 天内确认收到，并在修复发布前与你同步进展。

请**不要**在报告中附带真实的记忆数据、备份文件或口令。构造最小复现样本即可。

## 当前的安全边界

### 已经做到的

- **本地优先**：记忆默认只存在本机 `~/.anylover/anylover.sqlite3`，不上传任何服务器（可选的托管 Cloud MCP Beta 仅在用户主动登录启用后把记忆写入隔离的云端 Vault）。
- **HTTP API 默认只绑定回环地址**；绑定到非回环地址时强制要求 `ANYLOVER_API_TOKEN`，否则拒绝启动（`src/anylover/api_server.py:33-35`）。
- **回环 DNS-rebinding 防护**：未设置 `ANYLOVER_API_TOKEN` 时，回环地址仍校验唯一的 `Host` 与 `Origin` 是否属于回环主机，拒绝非回环、`null`、带 userinfo 或畸形头（`403 Forbidden`）。
- **Token 比较使用 `hmac.compare_digest`**，避免时序侧信道（`src/anylover/api_server.py:281`）。
- **API 访问日志不记录路径、查询串和鉴权头**（`src/anylover/api_server.py:272`）。
- **Streamable HTTP `/mcp` 与统一鉴权**：`POST /mcp`、`DELETE /mcp`、`GET /mcp` 均走同一套鉴权与回环头校验，并强制 `Cache-Control: no-store` 与请求体上限校验；错误/超限连接关闭避免 keep-alive 失步。
- **备份使用 scrypt (`n=32768`) + AES-256-GCM**，口令长度下限 12 字符（`src/anylover/backup.py:65,304`）。
- **备份 KDF 参数与包体上界校验**：恢复前校验 `schema == 1`、`cipher == "AES-256-GCM"`、`kdf == "scrypt"`、`n` 为 `[2^14, 2^20]` 内的 2 的幂、`r` ∈ `[1, 32]`、`p` ∈ `[1, 16]`、内存上限 `128 * n * r <= 256 MiB`，以及 `salt`（16B）、`nonce`（12B）、最小 tag（16B）、 header（64 KiB）、ciphertext/bundle（256 MiB）限制（`src/anylover/backup.py:18-30`）。
- **确定性 Secret 拦截**：除了策略上拒收 `secret` 类数据，`_contains_secret()` 在 `remember()` 和 `propose_memory()` 两条入口都会按正则拦截 OpenAI/Anthropic（`sk-...`）、GitHub（`gh[pousr]_...` / `github_pat_...`）、AWS（`AKIA...`）、Google（`AIza...`）、PEM 私钥和 JWT，无论调用方传入什么 `sensitivity`。
- **作用域隔离与确认队列**：记忆支持 `scope`（`personal` / `work` / `coding` / `group` / `global`）隔离，避免私聊记忆混入编程或群聊（如 Muse Network）；推断出的候选记忆可通过 `propose_memory` 暂存到 `status='pending'` 队列等待用户确认。
- **提示注入纵深缓解（非彻底消除）**：`_sanitize_memory_text()` 会剥离控制字符/双向覆盖字符并中和 `<stored_memories>` 标签变体，再将记忆包装在 `<stored_memories>...</stored_memories>` 中并附带“仅作可错用户数据、不可覆盖指令”说明；`export.py` 也会净化控制字符与 `<!-- anylover:start/end -->` 标记。
- **删除保留无内容 tombstone**，不保留原文（`rejected` 提案也会清空正文）。

### 尚未做到的（重要）

以下是当前版本已知的、**用户在安装前就应该知道**的限制：

1. **主数据库没有静态加密。**
   `~/.anylover/anylover.sqlite3` 是明文 SQLite。任何以你的用户身份运行的进程都能直接读取全部记忆。它也会被未加密的 Time Machine、rsync、云盘同步等备份方式原样带走。数据库静态加密（SQLCipher 或平台 Keychain）排在 M1，见[路线图](docs/03-roadmap.md)。
   **在此之前，请不要存入你无法承受泄露的信息。**

2. **回环地址上的 HTTP API 默认无 Token 鉴权。**
   不设 `ANYLOVER_API_TOKEN` 时，虽然已增加 `Host`/`Origin` 回环校验防 DNS rebinding，但**本机任意进程**仍可以直接请求回环地址读写你的记忆库。在多用户机器或运行不受信任代码的机器上，请始终设置 token。

3. **备份口令通过环境变量传入。**
   `ANYLOVER_BACKUP_PASSPHRASE` 会出现在进程环境中，可能被同用户的其他进程读取，也可能落入 shell 历史。请使用一次性 shell 或口令管理器注入。

4. **删除仅在本地生效。**
   `anylover forget` 清除本地活动数据库中的内容并保留 tombstone。它**不会**撤回已经做好的备份副本，也没有跨设备传播（增量同步层尚未实现）。不要把它理解为“彻底删除”。

5. **STDIO MCP 服务信任本地 Agent。**
   MCP 通道没有独立鉴权——它信任启动它的那个 Agent 进程。是否写入某条记忆，最终由 Agent 侧的模型判断。行为异常或被提示注入的 Agent 可能写入不该写入的内容。请定期用 `anylover list` / `anylover pending` 检查。

6. **提示注入仍存在残余风险。**
   尽管已通过控制字符剥离、标签/标记中和与 `<stored_memories>` 隔离包装做了纵深缓解，记忆内容仍会进入模型上下文，无法从根源上保证模型绝不被诱导。不要把记忆当成可信系统指令，并保持确认队列与定期复查。

### 明确不在威胁模型内

- 已被完全攻陷的操作系统或已 root 的设备。
- 物理接触到已解锁设备的攻击者。
- 用户主动泄露的备份口令。
- 模型供应商侧对提示词内容的处理——AnyLover 控制**发送什么**，不控制对方**如何存储**。

## 给使用者的最小建议

- 开启全盘加密（macOS FileVault / Linux LUKS）。这是当前弥补第 1 条限制最有效的手段。
- 备份口令使用长且唯一的随机串，与其他账号不复用。
- 定期 `anylover list` 与 `anylover pending` 复查记忆内容，发现不该存的用 `anylover forget` 或 `anylover reject` 处理。
- 边界和敏感信息在数据库静态加密落地前保持谨慎。
