#!/usr/bin/env python3
"""emb_stack SessionStart (matcher: compact) reminder.

Reads the Claude Code SessionStart hook JSON from stdin:
    {"session_id": "...", "source": "compact", "cwd": "...", ...}

Injects a reminder only when the current session has an emb_stack session
marker (<project_root>/.agents/local/sessions/<session_id>.json).  Plain chat
sessions get no output.  The reminder tells the model to re-read, by absolute
path, the current plan's plan.md / state.json and the skill files loaded via
Read (which do not survive context compaction):
  - status drafting / awaiting-user           -> design-* skill + design-common.md
  - status approved / executing / acceptance-pending -> embedded-mode/SKILL.md

Output is plain text on stdout; Claude Code adds SessionStart stdout to the
model context.  Always exits 0.
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard_debug_tools as gdt  # noqa: E402

PLUGIN_ROOT = Path(__file__).resolve().parent.parent


def _plugin_root(env: dict) -> Path:
    val = env.get("CLAUDE_PLUGIN_ROOT")
    if val:
        p = Path(val)
        if (p / "skills").is_dir() or (p / "references").is_dir():
            return p
    return PLUGIN_ROOT


def _design_skills(mode: str, plugin_root: Path) -> list[Path]:
    m = (mode or "").lower()
    if "wish" in m:
        names = ["design-wish"]
    elif "assist" in m:
        names = ["design-assisted"]
    else:
        names = ["design-assisted", "design-wish"]
    return [plugin_root / "skills" / n / "SKILL.md" for n in names]


def build_reminder(payload: dict, env: dict) -> str:
    if not isinstance(payload, dict):
        return ""
    session_id = payload.get("session_id")
    if not session_id:
        return ""  # no session id -> cannot match a session marker; never inject
    cwd = payload.get("cwd") or os.getcwd()
    root = gdt.find_project_root(cwd)
    if root is None:
        return ""

    # Only the current session's own marker (or an explicit child relation).
    sessions_dir = root / ".agents" / "local" / "sessions"
    marker_path = sessions_dir / f"{session_id}.json"
    if not marker_path.is_file():
        # allow a child session to inherit its parent's marker
        parent = env.get("CLAUDE_CODE_CHILD_SESSION")
        if parent and (sessions_dir / f"{parent}.json").is_file():
            marker_path = sessions_dir / f"{parent}.json"
        else:
            return ""

    marker = gdt._load_json(marker_path)
    if not isinstance(marker, dict):
        return ""

    project_root = Path(marker.get("project_root") or root)
    slug = marker.get("slug")
    if not slug:
        return ""
    plan_dir = project_root / ".agents" / "plans" / str(slug)
    plan_md = plan_dir / "plan.md"
    state_json = plan_dir / "state.json"

    state = gdt._load_json(state_json) if state_json.is_file() else None
    if not isinstance(state, dict):
        state = {}
    status = str(state.get("status") or marker.get("status") or "drafting").lower()
    mode = str(state.get("mode") or marker.get("mode") or "")

    plugin_root = _plugin_root(env)
    reread: list[Path] = []
    if status in ("drafting", "awaiting-user"):
        reread.extend(_design_skills(mode, plugin_root))
        reread.append(plugin_root / "references" / "design-common.md")
    elif status in ("approved", "executing", "acceptance-pending"):
        reread.append(plugin_root / "skills" / "embedded-mode" / "SKILL.md")
    else:
        # accepted / abandoned: nothing to resume
        return ""

    lines = [
        "[emb_stack] 上下文已压缩。继续之前，请先用 Read 按下面的绝对路径重新读取当前方案与正在使用的技能文件，再继续工作：",
        f"1. 方案文件：{plan_md}",
        f"2. 方案状态：{state_json}（当前 status={status}）",
    ]
    for i, path in enumerate(reread, start=3):
        lines.append(f"{i}. 技能文件：{path}")
    lines.append(
        "这些技能正文是通过 Read 加载的，压缩后不会自动回到上下文；不要凭记忆继续，先重读再按流程执行。"
    )
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    try:
        raw = sys.stdin.read()
        payload = json.loads(raw) if raw.strip() else {}
    except Exception:
        return 0
    try:
        text = build_reminder(payload, os.environ)
    except Exception:
        return 0
    if text:
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
