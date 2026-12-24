#!/usr/bin/env python3
"""embstack check_diff_guard.py — 只对代码改动发出警告。

说明（plan.md 4.5）：不再监控授权文件（合同摘要与 safety 哈希已覆盖）。
本脚本检查工作区（git）里的代码文件改动（修改/新增/未跟踪），发现就向 stderr
打印警告；文档、方案文件、.agents/ 下的合同/本地数据等不算代码改动。

退出码：默认恒为 0（只警告）；--strict 时有警告返回 1。
用法：
  check_diff_guard.py [--project-root DIR] [--json] [--quiet] [--strict]
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

CODE_EXTENSIONS = {
    ".c", ".h", ".cc", ".cpp", ".cxx", ".hpp", ".hh", ".hxx", ".ipp", ".inl",
    ".s", ".asm", ".inc",
    ".py", ".pyw", ".rs", ".go", ".java", ".kt", ".kts", ".scala",
    ".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx", ".vue", ".svelte",
    ".swift", ".m", ".mm", ".cs", ".rb", ".php", ".lua", ".pl", ".sh",
    ".bash", ".zsh", ".ps1", ".bat", ".cmd",
    ".ld", ".lds", ".icf", ".mk", ".cmake", ".dts", ".dtsi", ".overlay",
    ".sql",
}
CODE_FILENAMES = {
    "Makefile", "CMakeLists.txt", "Makefile.am", "Makefile.in", "Kbuild",
    "Kconfig", "meson.build", "build.ninja", "Cargo.toml", "package.json",
    "pyproject.toml", "setup.py", ".gitlab-ci.yml",
}
IGNORED_PREFIXES = (
    ".agents/contracts/", ".agents/local/", ".agents/evidence/",
    ".agents/plans/", ".claude/", ".git/",
)
IGNORED_EXACT = {".agents/.gitignore"}


def is_code_path(rel: str) -> bool:
    p = rel.replace("\\", "/")
    if p in IGNORED_EXACT:
        return False
    for pref in IGNORED_PREFIXES:
        if p.startswith(pref):
            return False
    # verify 技能下的脚本本身也是代码（但 .agents/skills 之外不忽略任何东西）
    name = os.path.basename(p)
    if name in CODE_FILENAMES:
        return True
    ext = os.path.splitext(name)[1].lower()
    if ext in CODE_EXTENSIONS:
        return True
    # 无扩展名的可执行脚本 shebang 检查略；文件名里含 makefile 的也算
    low = name.lower()
    if low.startswith("makefile") or low.endswith(".mk"):
        return True
    return False


def collect_git_changes(root: Path):
    """返回 [(status, path)]；非 git 或 git 不可用时返回 None。"""
    def run(args):
        return subprocess.run(["git", "-C", str(root)] + args, capture_output=True,
                              text=True, encoding="utf-8", errors="replace", timeout=30)
    try:
        top = run(["rev-parse", "--show-toplevel"])
    except (OSError, subprocess.SubprocessError):
        return None
    if top.returncode != 0:
        return None
    try:
        st = run(["status", "--porcelain", "--untracked-files=all"])
    except (OSError, subprocess.SubprocessError):
        return None
    if st.returncode != 0:
        return None
    changes = []
    for line in (st.stdout or "").splitlines():
        if len(line) < 4:
            continue
        status = line[:2].strip() or "??"
        path = line[3:].strip()
        if " -> " in path:
            path = path.split(" -> ", 1)[1].strip()
        path = path.strip('"')
        changes.append((status, path))
    return changes


def check(project_root) -> dict:
    root = Path(project_root or os.getcwd()).absolute()
    changes = collect_git_changes(root)
    result = {"project_root": str(root), "git": changes is not None,
              "warnings": [], "changed_code": []}
    if changes is None:
        return result
    for status, path in changes:
        rel = path.replace("\\", "/")
        if not is_code_path(rel):
            continue
        result["changed_code"].append({"status": status, "path": rel})
        result["warnings"].append(
            f"代码改动未在方案中说明或需确认：{rel}（status={status}）；"
            "请确认这是任务内改动，编译与静态检查后再继续"
        )
    return result


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8_stdio()
    p = argparse.ArgumentParser(prog="check_diff_guard.py",
                                description="只对代码改动发出警告")
    p.add_argument("--project-root", default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--quiet", action="store_true")
    p.add_argument("--strict", action="store_true")
    args = p.parse_args(argv)
    res = check(args.project_root)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2, sort_keys=True))
    elif not args.quiet:
        for w in res["warnings"]:
            print(f"[check_diff_guard] 警告：{w}", file=sys.stderr)
        if res["git"] and not res["warnings"]:
            print("[check_diff_guard] 没有未确认的代码改动")
    if args.strict and res["warnings"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
