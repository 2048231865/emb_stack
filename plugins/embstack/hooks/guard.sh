#!/usr/bin/env bash
# emb_stack hook launcher (Windows Git Bash + Linux/bash).
#
# Install / activate
# ------------------
# This file is referenced by hooks/hooks.json using ${CLAUDE_PLUGIN_ROOT}, the
# standard Claude Code plugin hook variable (it expands to the absolute path of
# the installed plugin root, i.e. the directory that contains hooks/, scripts/,
# skills/).  Installing the plugin through Claude Code (`/plugin marketplace add`
# + `/plugin install embstack@<marketplace>`) is enough: Claude Code reads
# hooks/hooks.json from the plugin and registers the hooks automatically.  No
# entry in settings.json is needed.  Requirements: `bash` (Git Bash on Windows)
# and a working Python 3 (`python3`, `py -3` or `python`; the Microsoft Store
# `python3` stub that exits non-zero is skipped during probing).
#
# Modes
# -----
#   guard.sh                  -> PreToolUse hook (Bash and mcp__* tools).
#                                Reads the hook JSON from stdin and runs
#                                hooks/guard_debug_tools.py with it.
#   guard.sh compact-reminder -> SessionStart hook (matcher "compact").  Reads
#                                the hook JSON from stdin and runs
#                                hooks/compact_reminder.py with it.
#
# Exit codes (official Claude Code PreToolUse hook protocol)
# -----------------------------------------------------------
#   0  allow (stderr warnings are for the user/debug log only)
#   2  deny; the stderr text is fed back to Claude as the block reason
#
# Session marker
# --------------
# The design-* and embedded-mode skills (not a hook) create/update the per
# session marker <project_root>/.agents/local/sessions/<session_id>.json when
# they enter an emb_stack flow.  Minimal content:
#   {"session_id": "<sid>", "project_root": "<abs project root>",
#    "slug": "<current plan slug>", "child_sessions": ["<child sid>", ...]}
# The Bash guard, the MCP guard and the compact reminder all use this same
# marker plus the project marker (.agents/plans/, .agents/skills/verify-* or
# .agents/contracts/).  One file per session, so a second session entering the
# same project never overwrites the first session's marker.
#
# NOTE: this guard is an accident-prevention layer, not a security boundary.
# It resolves direct commands, common wrappers and shallow script scans; an
# arbitrary indirect invocation (a compiled helper, an obfuscated script, a
# remote shell, ...) is not guaranteed to be intercepted.
#
# Environment overrides used by tests:
#   EMBSTACK_GUARD_PYTHON  explicit interpreter to use (if it does not work, no
#                          interpreter is considered available).

set -u

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"

MODE="pre-tool-use"
if [ "${1:-}" = "compact-reminder" ]; then
  MODE="compact-reminder"
fi

# --- interpreter discovery -------------------------------------------------
PY=()
if [ -n "${EMBSTACK_GUARD_PYTHON:-}" ]; then
  if "$EMBSTACK_GUARD_PYTHON" -c "pass" >/dev/null 2>&1; then
    PY=("$EMBSTACK_GUARD_PYTHON")
  fi
else
  if command -v python3 >/dev/null 2>&1 && python3 -c "pass" >/dev/null 2>&1; then
    PY=(python3)
  elif command -v py >/dev/null 2>&1 && py -3 -c "pass" >/dev/null 2>&1; then
    PY=(py -3)
  elif command -v python >/dev/null 2>&1 && python -c "pass" >/dev/null 2>&1; then
    PY=(python)
  fi
fi

# Known flashing/debug tool families used by the raw fallback (missing
# interpreter or parser/runtime error).  Keep roughly in sync with
# guard_debug_tools.py.
RAW_PATTERN='openocd|pyocd|probe-rs|jlink|nrfjprog|stm32_programmer|st-link|stm32flash|st-flash|esptool|idf\.py|avrdude|bossac|dfu-util|dfu-programmer|flashrom|hpm[_-][a-z0-9_-]*(mfg|isp|program|flash)|hpm_isp|arm-none-eabi-gdb|[^a-z0-9]gdb([^a-z0-9]|$)|fastboot|[^a-z0-9]adb[[:space:]]|make[[:space:]]+(flash|burn|program|erase)|west[[:space:]]+(flash|debug|erase)|dd[^|;&]*of=|(^|[^a-z0-9])(flash|burn|erase)\.(sh|py|bat|cmd)([^a-z0-9]|$)'

raw_fallback() {
  # $1 = path of the raw stdin capture; $2 = why we fell back.
  local raw_file="$1"
  local why="$2"
  if grep -Eiq -- "$RAW_PATTERN" "$raw_file" 2>/dev/null; then
    echo "emb_stack guard: $why; raw command matches a known flashing/debug tool family, blocking (fail-closed)." >&2
    return 2
  fi
  echo "emb_stack guard: warning: $why; cannot verify the command, allowing it because it does not look like a flashing/debug tool." >&2
  return 0
}

TMPFILE=""
cleanup() {
  if [ -n "$TMPFILE" ] && [ -f "$TMPFILE" ]; then
    rm -f "$TMPFILE" 2>/dev/null || true
  fi
}
trap cleanup EXIT

TMPFILE="$(mktemp "${TMPDIR:-/tmp}/embstack-hook.XXXXXX" 2>/dev/null)" || TMPFILE=""
if [ -z "$TMPFILE" ]; then
  TMPFILE="${TMPDIR:-/tmp}/embstack-hook.$$.json"
  : > "$TMPFILE" || TMPFILE=""
fi
if [ -z "$TMPFILE" ]; then
  if [ "$MODE" = "compact-reminder" ]; then
    exit 0
  fi
  echo "emb_stack guard: warning: cannot create temp file to read hook stdin; allowing." >&2
  exit 0
fi
cat > "$TMPFILE"

if [ "$MODE" = "compact-reminder" ]; then
  if [ "${#PY[@]}" -eq 0 ]; then
    # No interpreter: nothing to inject.  Never break session startup.
    exit 0
  fi
  # Force UTF-8 for the child interpreter so hook JSON on stdin is never
  # decoded with the Windows locale code page (GBK) by compact_reminder.py.
  PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "${PY[@]}" "$SCRIPT_DIR/compact_reminder.py" < "$TMPFILE"
  exit 0
fi

if [ "${#PY[@]}" -eq 0 ]; then
  raw_fallback "$TMPFILE" "no usable Python interpreter found"
  exit $?
fi

PYTHONUTF8=1 PYTHONIOENCODING=utf-8 "${PY[@]}" "$SCRIPT_DIR/guard_debug_tools.py" < "$TMPFILE"
rc=$?
case "$rc" in
  0) exit 0 ;;
  2) exit 2 ;;
  *)
    raw_fallback "$TMPFILE" "guard parser/runtime error (exit $rc)"
    exit $?
    ;;
esac
