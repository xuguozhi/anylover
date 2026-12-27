#!/usr/bin/env bash
# Claude Code PreCompact hook for AnyLover.
# Emits a concise reminder to stage durable preferences/decisions via `anylover propose`.
# Never reads, stores, or dumps raw transcripts.

set -u

SCOPE="${ANYLOVER_SCOPE:-personal}"
case "$SCOPE" in
  ''|*[!a-zA-Z0-9_-]*) SCOPE="personal" ;;
esac

printf '{"systemMessage":"Before context compaction: if any durable preference, fact, or decision came up in this session, stage a concise summary with `anylover propose --scope %s --kind <kind> --surface claude-code -- '\''<summary>'\''` (or `anylover_propose_memory`) for user review via `anylover pending` / `anylover approve`. Never dump raw transcripts, secrets, or unconfirmed sensitive data."}\n' "$SCOPE"

exit 0
