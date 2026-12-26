#!/usr/bin/env python3
"""embstack preflight.py — setup 的环境检查和流程启动检查，一次做完。

用法：
  python preflight.py setup --harness <名> [--config-dir DIR] [--project-root DIR]
      只读。查 Python、Git、bash（只有 Claude Code 需要）、插件版本、规则文件状态和冲突候选。
  python preflight.py start --harness <名> [--slug SLUG] [--session-id ID] [--project-root DIR]
      建 .agents/plans/，补齐 .agents/.gitignore，写本会话的会话标记并按守卫的规则读回核对；
      列出方案、方案哈希、验证技能与合同是否齐全。可重复运行。

--harness 取 claude-code、antigravity、codex，由调用者按自己手里的工具判断：从一个
harness 里启动另一个时两边的环境变量会同时存在，脚本判断不准。

输出 JSON，前三个键是 ok、problems（要先处理的问题）、next（下一步）。脚本不改
state.json，不替用户选方案。守卫自测不在这里做：守卫只检查 AI 直接发出的命令，看不到
本脚本启动的子进程。

退出码：0 没有问题；1 有问题（见 problems）；2 用法错误。
"""
from __future__ import annotations

import argparse
import datetime
import json
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
PLUGIN_ROOT = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(PLUGIN_ROOT / "hooks"))

import guard_debug_tools as guard  # noqa: E402
import run_tool  # noqa: E402
import setup_rules  # noqa: E402

SESSION_VARS = {
    "claude-code": "CLAUDE_CODE_SESSION_ID",
    "antigravity": "ANTIGRAVITY_ROOT_CONVERSATION_ID",
    "codex": "CODEX_SESSION_ID",
}
MANIFESTS = {
    "claude-code": ".claude-plugin/plugin.json",
    "antigravity": ".antigravity-plugin/plugin.json",
    "codex": ".codex-plugin/plugin.json",
}
GITIGNORE_LINES = [
    "/contracts/", "/evidence/", "/local/",
    "/plans/*/drafts/", "/plans/*/research/", "/plans/*/preview/", "/plans/*/changes.md",
]
ACTIVE = ("approved", "executing", "acceptance-pending")
DRAFT = ("drafting", "awaiting-user")
SESSION_ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")
SELFTEST_STEP = f"单独运行命令 {guard.SELFTEST_COMMAND}，确认守卫生效（被拒绝才是正常）"


def tool_version(name: str) -> dict:
    path = shutil.which(name)
    if not path:
        return {"found": False}
    try:
        out = subprocess.run([path, "--version"], capture_output=True, timeout=15)
    except (OSError, subprocess.SubprocessError) as exc:
        return {"found": False, "path": path, "error": str(exc)}
    if out.returncode != 0:
        return {"found": False, "path": path, "error": f"退出码 {out.returncode}"}
    lines = out.stdout.decode("utf-8", "replace").strip().splitlines()
    return {"found": True, "path": path, "version": lines[0] if lines else ""}


# ---------------------------------------------------------------- setup

def check_setup(args) -> dict:
    problems = []
    git = tool_version("git")
    if not git["found"]:
        problems.append("找不到可用的 Git：提示用户安装，由用户决定是否继续")
    out = {
        "python": {"path": sys.executable, "version": platform.python_version()},
        "git": git,
    }
    if args.harness == "claude-code":
        out["bash"] = tool_version("bash")
        if not out["bash"]["found"]:
            problems.append("找不到可用的 bash，守卫无法启动：Windows 上提示用户安装 Git for Windows，由用户决定是否继续")
    manifest = run_tool.load_json(PLUGIN_ROOT / MANIFESTS[args.harness]) or {}
    out["plugin"] = {"root": str(PLUGIN_ROOT), "version": manifest.get("version")}
    out["rules"] = setup_rules.rules_status(args.harness, args.config_dir, args.project_root)
    return {"ok": not problems, "problems": problems, "next": [SELFTEST_STEP], **out}


# ---------------------------------------------------------------- start

def ensure_gitignore(agents: Path) -> list[str]:
    """补齐缺的行，返回新增的行。原有内容和换行风格不动。"""
    path = agents / ".gitignore"
    old = path.read_bytes().decode("utf-8", "surrogateescape") if path.is_file() else ""
    have = {line.strip() for line in old.splitlines()}
    missing = [line for line in GITIGNORE_LINES if line not in have]
    if missing:
        nl = "\r\n" if "\r\n" in old else "\n"
        head = old + nl if old and not old.endswith("\n") else old
        run_tool.atomic_write_bytes(path, (head + nl.join(missing) + nl).encode("utf-8", "surrogateescape"))
    return missing


def write_marker(root: Path, session_id: str, slug: str | None) -> dict:
    """写会话标记。同一会话已有的 slug、child_sessions 等字段保留。"""
    path = root / ".agents" / "local" / "sessions" / f"{session_id}.json"
    old = run_tool.load_json(path)
    marker = dict(old) if isinstance(old, dict) else {}
    marker.update({
        "session_id": session_id,
        "project_root": str(root),
        "slug": slug or marker.get("slug"),
        "updated_at": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    })
    run_tool.atomic_write_text(path, json.dumps(marker, ensure_ascii=False, indent=2) + "\n")
    return {"id": session_id, "marker": str(path), "slug": marker["slug"]}


def goal_line(plan_text: str) -> str:
    """方案里“目标”标题下的第一行，只用来向用户列方案。"""
    m = re.search(r"^#+[^\n]*目标[^\n]*\n+([^\n#][^\n]*)", plan_text, re.MULTILINE)
    return m.group(1).strip(" -*")[:120] if m else ""


def inspect_plan(ctx, plan_dir: Path, verify: dict, problems: list[str]) -> dict | None:
    slug = plan_dir.name
    state = run_tool.load_json(plan_dir / "state.json")
    if not isinstance(state, dict):
        if (plan_dir / "state.json").is_file() or (plan_dir / "plan.md").is_file():
            problems.append(f"方案 {slug} 的 state.json 缺失或无法解析，先修好再继续")
        return None
    status = state.get("status")
    plan_path = plan_dir / "plan.md"
    text = run_tool.read_text_normalized(plan_path) if plan_path.is_file() else ""
    info = {"slug": slug, "status": status, "goal": goal_line(text)}
    for key in ("mode", "target", "target_kind", "approved_at", "next_step"):
        info[key] = state.get(key)
    if status not in ACTIVE:
        return info
    recorded = str(state.get("plan_sha256") or "").lower()
    if not text:
        info["plan_hash"] = "plan.md 缺失"
    elif not recorded:
        info["plan_hash"] = "state.json 没有记录"
    else:
        info["plan_hash"] = "ok" if run_tool.sha256_text_normalized(text) == recorded else "不匹配"
    have = verify.get(state.get("target"))
    if have is None:
        info["verify_skill"] = "缺失"
    elif have["target_kind"] != state.get("target_kind"):
        info["verify_skill"] = f"target_kind 不一致（验证技能是 {have['target_kind']}）"
    else:
        info["verify_skill"] = "ok"
    if state.get("target_kind") == "software":
        info["contract"] = "不需要"
    else:
        contract, reason = run_tool.load_active_contract(ctx, slug)
        info["contract"] = reason or ("ok" if contract else "缺失")
    return info


def list_verify(agents: Path) -> dict:
    found = {}
    for d in sorted((agents / "skills").glob("verify-*")):
        data = run_tool.load_json(d / "verify.json")
        if isinstance(data, dict) and (d / "SKILL.md").is_file():
            found[data.get("target") or d.name[len("verify-"):]] = {
                "skill": d.name, "target_kind": data.get("target_kind")}
    return found


def route(plan: dict) -> list[str]:
    """一个已选定方案的下一步。"""
    slug, status = plan["slug"], plan["status"]
    if status in DRAFT:
        return [f"方案 {slug} 还在设计（{status}，模式 {plan['mode']}）：读对应设计技能续做，不要新建"]
    if status not in ACTIVE:
        return [f"方案 {slug} 已是 {status}，不再执行"]
    if plan["plan_hash"] != "ok":
        return [f"停下：方案 {slug} 的 plan.md 哈希{plan['plan_hash']}，请用户重新批准或回滚"]
    if status == "acceptance-pending":
        return [f"方案 {slug} 等待验收：呈现 acceptance.md，口头列出目标和批准时间，让用户选通过、返工或放弃"]
    steps = []
    if status == "approved":
        steps.append(f"把方案 {slug} 的 state.json 写成 executing 并提交，再开始执行")
    else:
        steps.append(f"继续执行方案 {slug}")
    if plan["contract"] not in ("ok", "不需要"):
        steps.append(f"方案 {slug} 的授权合同不可用（{plan['contract']}）：硬件动作暂停、软件工作继续；口头重新授权后用 "
                     f"run_tool.py --create --slug {slug} --approval-words \"<用户授权原话摘要>\" 生成")
    if plan["verify_skill"] == "缺失":
        steps.append(f"目标 {plan['target']} 没有验证技能：在首个需要登记的动作前读 create-verification-skill 创建")
    elif plan["verify_skill"] != "ok":
        steps.append(f"停下走 re-plan：目标 {plan['target']} 的 {plan['verify_skill']}")
    return steps


def next_steps(plans: list[dict], slug: str | None) -> list[str]:
    if slug:
        chosen = [p for p in plans if p["slug"] == slug]
        return route(chosen[0]) if chosen else [f"方案 {slug} 还没有落盘，按设计流程继续"]
    active = [p for p in plans if p["status"] in ACTIVE]
    drafts = [p for p in plans if p["status"] in DRAFT]
    pick = active or drafts
    if not pick:
        return ["没有可用方案：按用户点名的模式进入方案设计"]
    if len(pick) > 1:
        return ["有多个方案（" + "、".join(p["slug"] for p in pick) + "）：口头列出名称、目标、状态和批准时间，"
                "让用户选一个或新建任务，选定后带 --slug 重跑本脚本"]
    steps = route(pick[0])
    if active and drafts:
        steps.append("另有设计中的方案：" + "、".join(p["slug"] for p in drafts) + "，向用户提一句")
    return steps


def check_start(args, env) -> dict:
    problems: list[str] = []
    cwd = Path(args.project_root or os.getcwd()).resolve()
    root = cwd if args.project_root else (guard.find_project_root(cwd) or cwd)
    agents = root / ".agents"
    var = SESSION_VARS[args.harness]
    session_id = (args.session_id or env.get(var) or "").strip()
    session: dict = {}
    added: list[str] = []
    try:
        (agents / "plans").mkdir(parents=True, exist_ok=True)  # 守卫靠它认出这是 embstack 项目
        added = ensure_gitignore(agents)
        if SESSION_ID_RE.fullmatch(session_id):
            session = write_marker(root, session_id, args.slug)
            if guard.find_project_root(root) != root or not guard.session_marker_matches(root, session_id, {}):
                problems.append("会话标记写了但守卫认不出来，守卫不会生效：不要做板级动作，告诉用户")
        else:
            session = write_marker(root, "unknown", args.slug)
            problems.append(f"拿不到会话 ID（环境变量 {var} 为空或不合法），守卫不会生效：不要做板级动作，告诉用户")
    except OSError as exc:
        problems.append(f"写不进 {agents}（{exc.__class__.__name__}: {exc}）。如果是沙箱限制，请求批准后在沙箱外重跑；"
                        "写成功之前不要往下做")
    verify = list_verify(agents)
    ctx = run_tool.Ctx(root, HERE / "run_tool.py", PLUGIN_ROOT, env, args)
    plans = []
    for d in sorted(p for p in (agents / "plans").glob("*") if p.is_dir()):
        info = inspect_plan(ctx, d, verify, problems)
        if info:
            plans.append(info)
    open_slugs = [p["slug"] for p in plans if p["status"] in ACTIVE + DRAFT]
    slug = args.slug or (session.get("slug") if session.get("slug") in open_slugs else None)
    return {
        "ok": not problems, "problems": problems, "next": next_steps(plans, slug) + [SELFTEST_STEP],
        "project_root": str(root), "session": session, "gitignore_added": added,
        "plans": [p for p in plans if p["status"] in ACTIVE + DRAFT],
        "verify_skills": verify,
    }


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):  # 管道里统一 UTF-8，不受 Windows 代码页影响
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except (AttributeError, ValueError):
            pass
    ap = argparse.ArgumentParser(prog="preflight.py", description="embstack 环境检查与启动检查")
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("setup", "start"):
        p = sub.add_parser(name)
        p.add_argument("--harness", required=True, choices=sorted(SESSION_VARS))
        p.add_argument("--project-root")
        if name == "setup":
            p.add_argument("--config-dir")
        else:
            p.add_argument("--slug")
            p.add_argument("--session-id")
    args = ap.parse_args(argv)
    out = check_setup(args) if args.cmd == "setup" else check_start(args, dict(os.environ))
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
