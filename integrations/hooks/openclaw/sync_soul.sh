#!/usr/bin/env bash
# Sync AnyLover memory projection into OpenClaw MEMORY.md (soul/memory block).
#
# DM vs. Group Scope Isolation:
# - Default ANYLOVER_SCOPE=personal is intended ONLY for private 1:1 DM workspaces.
# - For shared or group workspaces, explicitly pass ANYLOVER_SCOPE=group so private
#   personal memories are never exported into group contexts, e.g.:
#     ANYLOVER_SCOPE=group bash sync_soul.sh /path/to/group/MEMORY.md
#
# Gracefully skips (exit 0) if the `anylover` binary is not installed.

set -u

find_anylover() {
  if command -v anylover >/dev/null 2>&1; then
    command -v anylover
    return 0
  fi
  local candidate="${ANYLOVER_INSTALL_ROOT:-${XDG_DATA_HOME:-$HOME/.local/share}/anylover-runtime}/venv/bin/anylover"
  if [[ -x "$candidate" ]]; then
    printf '%s\n' "$candidate"
    return 0
  fi
  return 1
}

ANYLOVER_BIN="$(find_anylover || true)"
if [[ -z "$ANYLOVER_BIN" ]]; then
  exit 0
fi

SCOPE="${ANYLOVER_SCOPE:-personal}"
OUTPUT="${1:-$HOME/.openclaw/MEMORY.md}"

exec "$ANYLOVER_BIN" export --target openclaw --scope "$SCOPE" --output "$OUTPUT"
