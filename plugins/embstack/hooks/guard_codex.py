#!/usr/bin/env python3
"""emb_stack hook entry for Codex.

Registered by <plugin root>/harness/codex/hooks.json, which the "hooks" field of
.codex-plugin/plugin.json points to; the working directory is the session's.
Translates the Codex hook protocol and leaves the decision to guard_debug_tools.py
and the reminder text to compact_reminder.py.

stdin (snake_case, same shape as Claude Code):
    {"hook_event_name": "PreToolUse", "session_id": "...", "cwd": "...",
     "tool_name": "Bash", "tool_input": {"command": "..."}}
    Shell calls always arrive as "Bash", also on Windows where the command is
    PowerShell.  MCP calls arrive as "mcp__<server>__<tool>".  In a subagent
    session_id is the parent's.

stdout: a JSON answer, or nothing to stay out of the way.  The exit code is always
0: the answer must not depend on how PowerShell passes on exit codes.  Output is
ASCII so that it does not depend on the Windows code page.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from guard_fallback import fallback_reason  # noqa: E402


def evaluate(payload, env=None, windows=None):
    """Return the reason for a denial, or None."""
    import guard_debug_tools as gdt

    env = os.environ if env is None else env
    windows = os.name == "nt" if windows is None else windows
    name = str(payload.get("tool_name") or "")
    if name == "Bash" and windows:
        name = "PowerShell"  # both parsers run, so a Bash command line is still caught
    elif name.startswith("mcp__"):
        name = re.sub(r"[^A-Za-z0-9_]", "_", name)
    decision = gdt.evaluate_payload({**payload, "tool_name": name}, env=env, match_short=True)
    return decision.message or "emb_stack 守卫拒绝" if decision.code == 2 else None


def answer(raw: str):
    try:
        payload = json.loads(raw)
        if payload.get("hook_event_name") == "SessionStart":
            import compact_reminder

            text = compact_reminder.build_reminder(payload, os.environ)
            return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}} if text else None
        reason = evaluate(payload)
    except Exception as exc:  # noqa: BLE001 - any failure must still produce an answer
        sys.stderr.write(f"emb_stack guard: internal error: {exc!r}\n")
        try:
            data = json.loads(raw)
            if data.get("hook_event_name") == "SessionStart":
                return None
            text = json.dumps([data.get("tool_name"), data.get("tool_input")], ensure_ascii=False)
        except Exception:  # noqa: BLE001
            text = raw
        reason = fallback_reason(text, exc)
    if not reason:
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
                                   "permissionDecisionReason": reason}}


def main() -> int:
    out = answer(sys.stdin.buffer.read().decode("utf-8-sig", errors="replace"))
    if out:
        print(json.dumps(out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
