#!/usr/bin/env python3
"""emb_stack PreToolUse guard entry for Antigravity.

Registered by <plugin root>/hooks.json; the working directory is the plugin root.
Translates the Antigravity hook protocol and leaves the decision to
guard_debug_tools.py.

stdin (camelCase):
    {"toolCall": {"name": "run_command", "args": {"CommandLine": "..."}},
     "conversationId": "...", "rootConversationId": "...", "cwd": "...",
     "workspacePaths": ["..."]}
    MCP calls arrive as name "call_mcp_tool" with args ServerName / ToolName.

stdout: {"decision": "deny", "reason": "..."} to block, {} to stay out of the way.
The exit code is always 0.  Antigravity treats every other exit code, including 2,
as "hook broken" and RUNS the tool call, so an internal error must also answer on
stdout.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# Used only when the guard itself fails.  Same policy as raw_fallback in guard.sh.
FALLBACK_RE = re.compile(
    r"openocd|pyocd|probe-rs|jlink|nrfjprog|stm32_programmer|st-link|stm32flash|st-flash|esptool|idf\.py|avrdude"
    r"|bossac|dfu-util|dfu-programmer|flashrom|hpm[_-][a-z0-9_-]*(mfg|isp|program|flash)|\bgdb\b|fastboot|\badb\s"
    r"|\b(make|west)\s+(flash|burn|program|erase|debug)|\bdd\b[^|;&]*of=|rom_(erase|write|load)|openocd[._]flash",
    re.I,
)


def evaluate(payload, env=None, shell=None):
    """Return the reason for a denial, or None."""
    import guard_debug_tools as gdt

    env = os.environ if env is None else env
    shell = shell or ("powershell" if os.name == "nt" else "bash")
    call = payload.get("toolCall") or {}
    name = str(call.get("name") or "")
    args = call.get("args") or {}
    if name != "run_command" and name != "call_mcp_tool" and not name.startswith("mcp_"):
        return None

    session_ids = [i for i in (payload.get("rootConversationId"), payload.get("conversationId")) if i] or [None]
    cwds = [args.get("Cwd"), payload.get("cwd"), *(payload.get("workspacePaths") or [])]
    root = cwd = None
    for candidate in filter(None, cwds):
        for session_id in session_ids:
            found, in_scope = gdt.resolve_scope(candidate, session_id, env)
            if in_scope and found is not None:
                root, cwd = found, candidate
                break
        if root is not None:
            break
    if root is None:
        return None

    if name == "run_command":
        decision = gdt.evaluate_command(args.get("CommandLine"), root, cwd, shell=shell)
    else:
        raw = args.get("ToolName") if name == "call_mcp_tool" else name
        tool = re.sub(r"[^A-Za-z0-9]+", "_", str(raw or ""))
        if name != "call_mcp_tool":  # mcp_<server>_<tool>: recover a known read-only name
            tool = next((k for k in gdt.KNOWN_MCP_READONLY if tool.lower().endswith("_" + k)), tool)
        decision = gdt.evaluate_mcp(tool, root, match_short=True)
    return decision.message or "emb_stack 守卫拒绝" if decision.code == 2 else None


def main() -> int:
    raw = ""
    try:
        raw = sys.stdin.buffer.read().decode("utf-8-sig", errors="replace")
        reason = evaluate(json.loads(raw))
    except Exception as exc:  # noqa: BLE001 - any failure must still produce an answer
        sys.stderr.write(f"emb_stack guard: internal error: {exc!r}\n")
        try:
            text = json.dumps((json.loads(raw).get("toolCall") or {}), ensure_ascii=False)
        except Exception:  # noqa: BLE001
            text = raw
        reason = (f"emb_stack 守卫内部出错（{type(exc).__name__}），命令像烧录或调试工具，按保守策略拦截。"
                  if FALLBACK_RE.search(text) else None)
    # ASCII output: the reader must not depend on the Windows code page.
    print(json.dumps({"decision": "deny", "reason": reason} if reason else {}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
