#!/usr/bin/env bash
# Claude Code SessionStart hook for AnyLover.
# Injects bounded, scope-filtered context when `anylover` is installed.
# Always exits 0 with empty output if unavailable so Claude Code never breaks.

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
if output="$("$ANYLOVER_BIN" context --scope "$SCOPE" --max-chars 1800 2>/dev/null)"; then
  if [[ -n "$output" ]]; then
    printf '%s\n' "$output"
  fi
fi

exit 0
