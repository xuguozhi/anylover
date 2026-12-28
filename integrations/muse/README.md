# Meta Muse & Muse Code Integration

AnyLover supports both **Muse Code CLI** (`muse`) on your local machine and **Consumer Meta Muse** across mobile, web, desktop, WhatsApp, AI Glasses, and Muse Charm.

## 1. Muse Code CLI (`muse`)

### Skill discovery (zero extra config)

Install the universal companion Skill:

```bash
npx skills add zifacorp/anylover --skill anylover-companion -g
```

Muse Code auto-discovers `~/.agents/skills/anylover-companion` alongside other universal agents. Use `source_surface="muse-code"` when writing memories from Muse Code.

### MCP configuration (`~/.config/muse/settings.json`)

Copy the block you need from [`settings.json.example`](settings.json.example) into `~/.config/muse/settings.json`:

- **Local STDIO (`anylover`)** — recommended when `anylover-mcp` runs on the same machine. Replace `/absolute/path/to/anylover-mcp` with your installed path.
- **Remote Streamable HTTP (`anylover-remote`)** — recommended when connecting to an AnyLover server on another machine over HTTPS. Set `ANYLOVER_API_TOKEN` in your environment rather than committing a token to disk.

Keep only the block you use (avoid registering both against the same database under duplicate names unless intended).

### Lifecycle hooks (`<project>/.muse/hooks.json`)

Copy [`hooks.json.example`](hooks.json.example) into `<project>/.muse/hooks.json` and update the absolute script paths. It reuses the safe, fail-open scripts under `integrations/hooks/claude-code/`:

- `SessionStart` injects bounded, scope-filtered context (`anylover context --scope "${ANYLOVER_SCOPE:-coding}" --max-chars 1800` or default `personal`). Exits `0` silently if `anylover` is missing.
- `PreCompact` emits a brief reminder to stage durable preferences or decisions via `anylover propose`. Never reads or dumps raw transcripts.

## 2. Consumer Meta Muse (iOS / Android / Desktop / Web / WhatsApp / AI Glasses / Muse Charm)

Consumer Meta Muse runs inside Meta's cloud **Secure VM**, so it cannot launch a local STDIO process on your computer. Connect it to AnyLover's **Streamable HTTP MCP** endpoint (`POST /mcp`) using either option below.

### Option 1 — Zero local setup: AnyLover Cloud MCP (Beta)

1. Open `https://anylover-hub.cloud.run`, switch the Workbench to **Cloud MCP (Beta)**, and sign in with Google (no login wall on the homepage/Sandbox).
2. Generate your Bearer token (`al_live_...`; only its SHA-256 hash is stored server-side) and save it in **Muse's Secure Credentials Store** — never paste raw tokens into chat.
3. Paste [`consumer-muse-prompt.md`](consumer-muse-prompt.md) into Meta Muse with endpoint `https://anylover-hub.cloud.run/mcp` (it references the public guide at `https://anylover-hub.cloud.run/SKILL.md`).

### Option 2 — Self-hosted on your own machine (`anylover serve`)

Run the AnyLover HTTP API with a strong bearer token (never expose an unauthenticated API):

```bash
export ANYLOVER_API_TOKEN="$(openssl rand -hex 32)"
anylover serve --host 127.0.0.1 --port 8765
```

Expose `http://127.0.0.1:8765` over HTTPS using **Tailscale Funnel** or **Cloudflare Tunnel**. Only share the HTTPS origin (`https://<your-anylover-host>/mcp`). Official **OAuth 2.1 / Muse Connector Platform directory listing** remains future roadmap work.

Endpoint behavior (both options):
- `POST /mcp` — JSON-RPC 2.0 MCP requests (`initialize`, `tools/list`, `tools/call`, `resources/list`, `resources/read`); notifications return `202 Accepted`.
- `DELETE /mcp` — stateless session close (`204 No Content`).
- `GET /mcp` — returns `405 Method Not Allowed` (`Allow: POST, DELETE`).
- Auth — requires `Authorization: Bearer <token>`.

### Configure the Custom Connector in Meta Muse

1. Store your token inside **Muse's Secure Credentials Store** — never paste raw API tokens into chat messages or memory content (AnyLover's Secret Guard also rejects tokens).
2. Paste the prompt from [`consumer-muse-prompt.md`](consumer-muse-prompt.md) into Meta Muse (using `https://anylover-hub.cloud.run/mcp` for Option 1, or `https://<your-anylover-host>/mcp` for Option 2). It references the public machine-readable guide at `https://anylover-hub.cloud.run/SKILL.md`.

### Step 3: Scope isolation (especially Muse Network)

- **1:1 private chats (phone / WhatsApp / glasses / Charm)**: use `source_surface="meta-muse"` and `scope="personal"`.
- **Muse Network multi-agent coordination** (talking to other people's agents or shared channels): **always use `scope="group"`** so private `personal` memories never leak to external agents. Explicit `boundary` memories remain enforced across scopes.
- **Inferred memories**: prefer `anylover_propose_memory` so new candidate memories land in the pending review queue (`anylover pending` / `anylover approve`) rather than silently persisting.

## Security & M0/M1 Notes

- Main local database (`~/.anylover/anylover.sqlite3`) is still **plaintext SQLite** until SQLCipher / platform Keychain encryption lands; keep full-disk encryption (FileVault / LUKS) enabled and use encrypted `.albackup` exports (`scrypt + AES-256-GCM`) for backups.
- Rotate `ANYLOVER_API_TOKEN` immediately if a tunnel URL or client credential is compromised.
- Deletion (`anylover forget`) removes active local content and keeps a content-free tombstone; it does not rewrite earlier backups.
