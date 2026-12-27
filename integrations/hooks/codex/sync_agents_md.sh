#!/usr/bin/env bash
# Sync AnyLover coding-scope memory projection into Codex AGENTS.md.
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

SCOPE="${ANYLOVER_SCOPE:-coding}"
OUTPUT="${1:-$HOME/.codex/AGENTS.md}"

exec "$ANYLOVER_BIN" export --target agents-md --scope "$SCOPE" --output "$OUTPUT"
