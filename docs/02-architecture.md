# AnyLover 架构

## 核心判断

“同一个伴侣”必须由独立运行时持有，而不是依赖某个模型的聊天历史。一个接入面包含两条通道：

- 行为通道：Skill / Plugin / Lifecycle Hooks / 文件投影（`anylover export`），规定身份、语气、边界和何时使用记忆。
- 状态通道：STDIO MCP / Streamable HTTP `/mcp` / REST HTTP / CLI，负责读取、写入、待审确认、更正、删除和备份用户拥有的数据。

```mermaid
flowchart TB
    subgraph surfaces["Agent 与终端"]
        C["Codex / ChatGPT Desktop"]
        A["Claude Code / Muse Code"]
        MU["Meta Muse (Phone/WhatsApp/Glasses/Charm)"]
        W["WorkBuddy / OpenClaw"]
        G["其他 CLI Agent"]
        M["Future Mobile App"]
    end

    subgraph adapters["适配层"]
        S["Agent Skill / Hooks / Export"]
        MCP["STDIO & Streamable HTTP /mcp"]
        HTTP["Authenticated HTTP API"]
        CLI["anylover CLI"]
    end

    subgraph runtime["AnyLover Runtime"]
        P["Companion Profile"]
        R["Retrieval + Framing + Budget Packing"]
        POL["Scope / Consent / Secret Guard"]
        AUD["Pending Queue + Provenance + Audit"]
    end

    subgraph data["用户拥有的数据"]
        DB["Local SQLite (default)"]
        VAULT["Optional Cloud MCP Beta Vault"]
        B["AES-GCM Backup Bundle"]
        CLOUD["HTTPS / WebDAV / Object Storage"]
    end

    C --> S
    A --> S
    W --> S
    C --> MCP
    A --> MCP
    W --> MCP
    MU --> MCP
    G --> CLI
    M --> HTTP
    S --> MCP
    MCP --> runtime
    HTTP --> runtime
    CLI --> runtime
    runtime --> DB
    runtime -. "opt-in only" .-> VAULT
    DB --> B
    B --> CLOUD
```

## 数据层次

| 层 | 当前实现 | 规则 |
|---|---|---|
| Companion identity | 名称、persona、表达风格、安全契约 | 跨模型稳定；不能伪装成人类 |
| Boundary | 用户明确边界 | 跨作用域置顶；必须 explicit consent |
| Preference | 稳定偏好 | 带 `scope`，可纠正、可替代、可删除 |
| Fact | 用户身份与生活事实 | 带 `scope`、来源、时间和敏感级别 |
| Event | 共同经历 | 不默认保存完整原文 |
| Reflection | 对关系/模式的暂定归纳 | 明示 tentative，使用前应验证 |

运行时不持久化“伴侣当前情绪分数”或“好感度”。这类数值既容易制造虚假确定性，也容易被商业留存机制滥用。短时对话状态应留在会话上下文；只有用户认可的长期变化才进入记忆。

## 记忆生命周期

1. Agent 或终端先按 `scope`（`personal` / `work` / `coding` / `group` / `global`）读取相关上下文；`build_context()` 返回经控制字符剥离与 `<stored_memories>` 隔离包装、按字符预算整条装包的内容。
2. 写入时提交 `kind`、`scope`、`sensitivity`、`consent_basis` 和 `source_surface`；推断出的记忆可先通过 `propose_memory` 进入 `status='pending'` 确认队列。
3. 服务端用正则拦截 secret 类数据（OpenAI/Anthropic、GitHub、AWS、Google、PEM、JWT）；默认拒绝 sensitive；`boundary` 必须 `explicit`。
4. 完全相同的活跃记忆去重，更新信息可通过 `supersedes_id` 替代旧记录（校验目标处于 active）。
5. 删除（或拒绝提案）会清除正文与 metadata，仅保留 tombstone，方便未来向其他设备传播删除。
6. 检索单独全量读取活跃 `boundary`（不受 500 条限制），再结合多脚本 Unicode + CJK bigram + 停用词过滤 + IDF 加权、重要性、时间和访问次数排序。

## 安全与备份

- 数据目录权限尝试设置为 `0700`，数据库、导出投影和备份设置为 `0600`。
- 本地 SQLite 目前不是 SQLCipher，敏感信息默认关闭；这是当前明确限制（M1 规划）。
- 备份使用 scrypt（`n` ∈ `[2^14, 2^20]`、`r` ∈ `[1, 32]`、`p` ∈ `[1, 16]`、`128*n*r <= 256 MiB`）派生 256-bit 密钥，再用 AES-256-GCM 加密完整、一致的 SQLite snapshot。
- 密码只从环境变量读取，不进入命令参数、日志或备份头。
- 上传发生在加密之后；云提供商只看到 ciphertext。
- 非 loopback HTTP 监听必须配置 Bearer token；loopback 无 token 模式仍校验唯一 `Host`/`Origin`（防 DNS rebinding）。Streamable HTTP `/mcp` 与 REST 共用鉴权。
- 可选托管 **Cloud MCP (Beta)**（`https://anylover-hub.cloud.run/mcp`）按用户隔离存储，Bearer token 仅以 SHA-256 哈希落库。

## 兼容级别

| 端 | 当前状态 | 说明与限制 |
|---|---|---|
| Codex CLI/IDE/桌面 | STDIO MCP + Skill + `AGENTS.md` 投影 + Hooks | 支持 `anylover export --target agents-md` |
| Claude Code | STDIO MCP + Skill + `SessionStart`/`PreCompact` Hooks | 项目配置首次使用可能需要信任确认 |
| Muse Code CLI | Skill (`~/.agents/skills/`) + STDIO/HTTP `/mcp` + `.muse/hooks.json` | 见 `integrations/muse/` |
| Meta Muse（手机/WhatsApp/眼镜/Charm） | Streamable HTTP `/mcp` 自定义连接器 | 可选 Cloud MCP Beta 或自托管 `anylover serve` + 隧道；Muse Network 强制 `scope=group` |
| OpenClaw | Skill + CLI + `MEMORY.md` 投影 | 私聊 `personal` / 群聊 `group` 隔离 |
| ChatGPT Web | Streamable HTTP `/mcp` 契约已实现 | 仍需官方 OAuth 2.1 / 插件目录上架 |
| WorkBuddy 5.3.5 | MCP JSON 样例 + Skill 内容 | 实验可用，需做更多真实会话兼容验证 |
| 其他 CLI Agent | `anylover context --json` 或 MCP | 取决于该工具能否注入上下文/调用工具 |
| Native Mobile | REST HTTP API + `/mcp` | 尚无原生 iOS/Android UI 与设备密钥管理 |

## 与 ZifaMem 的关系

当前本机 ZifaMem alpha SDK 已提供 L1–L4、情绪信号、证据约束提取、JSON 本地存储和 prompt context。AnyLover 不复制其研究算法：AnyLover 负责跨端身份、同意、作用域、SQLite、删除、审计、MCP/API、投影/Hooks 和备份；M1 规划把 ZifaMem 作为可选 `MemoryEngine`，替换确定性检索/提取，同时保持传输和数据所有权不变。

