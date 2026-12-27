# AnyLover Lifecycle Hooks & Projection Templates

Passive Skill instructions rely on the model remembering to invoke `anylover_get_context` or `anylover context`. These templates move core memory continuity into **deterministic lifecycle hooks** and **static file projections** (`anylover export`), so agents start with bounded, scope-appropriate context at zero tool-call cost while keeping user approval in the loop for inferred memories.

## Core Concepts

### 1. Deterministic Context Loading (Hooks + File Projection)

- **Lifecycle hooks** (Claude Code):
  - `SessionStart` injects bounded context via `anylover context --scope ... --max-chars 1800` before the first turn.
  - `PreCompact` reminds the agent to stage durable preferences or decisions with `anylover propose` instead of losing them during context compaction. It never dumps raw transcripts.
- **File projection** (Codex / Claude Code / OpenClaw):
  - `anylover export --target {agents-md,claude-memory,openclaw} --scope <scope> --output <path>` writes a compact, marker-wrapped block (`<!-- anylover:start -->` ... `<!-- anylover:end -->`).
  - Existing content outside those markers is preserved. Never edit inside the managed block; regenerate it from AnyLover instead.

### 2. Scope Isolation

Use `--scope` (or `ANYLOVER_SCOPE`) to prevent memories from leaking across surfaces:

| Scope | Intended Use | Recommended Default For |
|---|---|---|
| `personal` | Private 1:1 companion context, routines, personal preferences | Personal Claude Code sessions, OpenClaw DMs |
| `coding` | Technical conventions, editor/repo habits, architecture choices | Codex (`AGENTS.md`), project coding sessions |
| `work` | Professional projects, team workflows, non-personal context | Work workspaces |
| `group` | Shared/multi-user channel context (never mix in private memories) | OpenClaw group chats / shared workspaces |
| `global` | Cross-surface facts meant to appear across isolated scopes | Explicit user-approved core facts only |

### 3. Staging Queue (Confirm Before Persisting)

Rather than silently saving unconfirmed inferences into active memory, stage them in the confirmation queue:

```bash
# Stage a candidate memory (does not enter active recall yet)
anylover propose --scope coding --kind preference --surface claude-code -- 'Prefers concise pytest output (-q)'

# Review pending proposals
anylover pending

# Approve or reject by memory ID
anylover approve <memory_id>
anylover reject <memory_id>
```

Via MCP, agents can call `anylover_propose_memory` and `anylover_list_pending`. User approval (`anylover approve` / `anylover reject`) remains explicit.

## Included Templates

All shell scripts discover `anylover` on `PATH` or at `${ANYLOVER_INSTALL_ROOT:-${XDG_DATA_HOME:-$HOME/.local/share}/anylover-runtime}/venv/bin/anylover`. If the binary is not installed, every script exits `0` safely without breaking the host agent.

### Claude Code (`claude-code/`)

- `claude-code/session_start.sh` — Runs `anylover context --scope "${ANYLOVER_SCOPE:-personal}" --max-chars 1800`. Prints nothing and exits `0` if `anylover` is missing or fails.
- `claude-code/pre_compact.sh` — Emits a compact JSON `systemMessage` reminding the agent to propose durable preferences/decisions via `anylover propose`. Never reads or dumps raw transcripts.
- `claude-code/settings.hooks.json.example` — Sample `~/.claude/settings.json` (or `.claude/settings.local.json`) snippet registering `SessionStart` and `PreCompact`. Replace `/absolute/path/to/anylover/...` with your local path.

### Codex (`codex/`)

- `codex/sync_agents_md.sh [output_path]` — Projects the `coding` scope (override with `ANYLOVER_SCOPE`) into `~/.codex/AGENTS.md` (or the given path) using `anylover export --target agents-md`.

### OpenClaw (`openclaw/`)

- `openclaw/sync_soul.sh [output_path]` — Projects the `personal` scope (override with `ANYLOVER_SCOPE`) into `~/.openclaw/MEMORY.md` (or the given path) using `anylover export --target openclaw`.
- **DM vs. Group isolation**: keep the default `personal` scope strictly for 1:1 DM workspaces. For any shared or group workspace, run with `ANYLOVER_SCOPE=group`:

```bash
ANYLOVER_SCOPE=group bash integrations/hooks/openclaw/sync_soul.sh /path/to/group-workspace/MEMORY.md
```
