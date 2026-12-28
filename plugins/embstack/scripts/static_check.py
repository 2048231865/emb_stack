#!/usr/bin/env python3
"""emb_stack 静态校验器。

用法：
    python static_check.py                      # 校验插件仓库本身
    python static_check.py --project <项目根>    # 校验项目的 .agents/ 结构
    python static_check.py --verify <verify-* 目录>
    python static_check.py --json               # 机器可读输出

检查项：
- monorepo 与插件结构；技能清单（59 个）
- 每个 SKILL.md 的 frontmatter（name/description/disable-model-invocation）
- 残留字符串（pstack-models、agent-transcripts、.cursor、PR/gh/worktree 等词边界正则、已删/改名技能名、裸技能名）
- 被 Read 加载的技能正文禁用 skill 变量与 allowed-tools
- design-common 共享引用
- 各 harness 的清单、hook、子代理定义、对照表齐全且一致
- .agents/plans/<slug>/ 目录结构、state.json、plan.md 安全包络围栏
- verify.json（schema_version、target_kind、tool_sha256、safety、actions、hazard 分类、标准动作、白名单差集）
- docs/schemas/*.schema.json 的基本结构

退出码：0 全部通过（可有 WARN）；1 有 FAIL。
只用 Python 标准库，Windows/Linux 兼容。
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

PLUGIN_DIR_NAME = "embstack"

SKILLS = [
    "architect", "arena", "automate-me", "benchmark-checklist", "blast-radius", "bro",
    "correct", "create-formal-verification-skill", "create-verification-skill",
    "design-assisted", "design-wish", "embedded-help", "embedded-mode", "figure-it-out",
    "how", "in-your-own-words", "interrogate", "ketchup", "maintain-formal-verification-skill",
    "maintain-verification-skill", "no-prose", "recall", "reflect", "reframe", "setup-embstack",
    "sharpen", "show-me-your-work", "statechart", "swarm", "tdd", "teach",
    "technical-writing", "typescript-best-practices", "unslop", "why",
    "principle-attack-the-premise", "principle-boundary-discipline", "principle-build-the-lever",
    "principle-encode-lessons-in-structure", "principle-exhaust-the-design-space",
    "principle-experience-first", "principle-explain-the-number", "principle-fix-root-causes",
    "principle-foundational-thinking", "principle-guard-the-context-window",
    "principle-laziness-protocol", "principle-make-operations-idempotent",
    "principle-migrate-callers-then-delete-legacy-apis", "principle-minimize-reader-load",
    "principle-model-the-domain", "principle-never-block-on-the-human",
    "principle-outcome-oriented-execution", "principle-prove-it-works",
    "principle-redesign-from-first-principles", "principle-separate-before-serializing-shared-state",
    "principle-sequence-verifiable-units", "principle-subtract-before-you-add",
    "principle-test-behavior-not-implementation", "principle-type-system-discipline",
]
assert len(SKILLS) == 59 and len(set(SKILLS)) == 59

# 只有这个技能靠 slash 调用，允许 skill 变量（$ARGUMENTS）。
VARIABLE_EXCEPTIONS = {"setup-embstack"}
# 这些技能正文里允许出现旧 .cursor/skills/verify- 迁移说明。
CURSOR_PATH_ALLOW = {("maintain-verification-skill", ".cursor/skills/verify-")}

REQUIRED_PLUGIN_FILES = [
    ".claude-plugin/plugin.json",
    "scripts/run_tool.py", "scripts/log.py", "scripts/check_diff_guard.py",
    "scripts/check_contract.py", "scripts/setup_rules.py", "scripts/resolve_plugin_root.py",
    "scripts/preflight.py",
    "hooks/hooks.json", "hooks/guard.sh", "hooks/guard_debug_tools.py",
    "hooks/compact_reminder.py",
    "references/design-common.md",
    "docs/harness/index.md",
    "harness/antigravity/cli-dispatch/SKILL.md",
    "harness/antigravity/cli-dispatch/scripts/run_cli.py",
]
REQUIRED_REPO_FILES = [".claude-plugin/marketplace.json", "LICENSE"]
REQUIRED_DIRS = ["docs/schemas"]

# 每个 harness 一层薄壳。新增 harness 时在这里登记一行，检查会要求对应文件齐全。
# doc_terms：技能正文里出现、但不是该 harness 原生叫法的写法，对照表里必须有。
SKILL_BASE_TERMS = ["Task", "AskQuestion", "generalPurpose", "readonly: true"]
CLAUDE_TERMS = [
    "Bash", "Read", "Glob", "Grep", "Agent", "subagent_type", "general-purpose", "Explore",
    "AskUserQuestion", "WebSearch", "WebFetch", "mcp__", "CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR",
    "~/.claude/rules/embstack.md", "~/.claude/CLAUDE.md", "~/.claude/skills/", ".claude/skills/",
    "~/.claude/projects/", "settings.json", "installed_plugins.json",
]
HARNESSES = {
    "claude-code": {
        "manifest": ".claude-plugin/plugin.json",
        "hooks": "hooks/hooks.json",
        "agent": "harness/claude-code/agents/embedded-agent.md",
        "doc": "docs/harness/claude-code.md",
        "doc_terms": SKILL_BASE_TERMS,
        "agent_needs_tools": False,
    },
    "antigravity": {
        "manifest": ".antigravity-plugin/plugin.json",
        "hooks": "hooks.json",
        "agent": "agents/embedded-agent.md",
        "doc": "docs/harness/antigravity.md",
        "doc_terms": SKILL_BASE_TERMS + CLAUDE_TERMS,
        "agent_needs_tools": True,  # 不写 tools 的子代理没有执行命令和写文件的工具
    },
    "codex": {
        "manifest": ".codex-plugin/plugin.json",
        "hooks": "harness/codex/hooks.json",
        "agent": "harness/claude-code/agents/embedded-agent.md",  # setup 从这份生成角色文件
        "doc": "docs/harness/codex.md",
        "doc_terms": SKILL_BASE_TERMS + CLAUDE_TERMS + ["$ARGUMENTS"],
        "agent_needs_tools": False,
    },
}
HOOK_SCRIPT_RE = re.compile(r"hooks/[A-Za-z0-9_]+\.(?:py|sh)")
# cli-dispatch 精简说明里不该出现个人网关的默认模型、个人目录和 pstack 编队说明。
CLI_DISPATCH_DOC = "harness/antigravity/cli-dispatch/SKILL.md"
CLI_DISPATCH_DOC_FORBIDDEN = [
    "pstack", "poteto", "~/.gemini/config/skills/", "gpt-6.3", "gemini-4-neon", "claude-opus-5-6",
]
# cli-dispatch 不设默认模型：说明和脚本里都不该写具体模型名，模型只来自全局规则文件的角色行。
CLI_DISPATCH_NO_DEFAULT_MODEL = ["gpt-", "gemini-", "opus", "sonnet", "haiku"]

TEXT_SUFFIXES = {".md", ".py", ".sh", ".json", ".jsonc", ".ts", ".mjs", ".js", ".cmd", ".bat", ".yml", ".yaml", ".txt"}
SKIP_DIR_NAMES = {".git", "node_modules", "__pycache__", ".venv", "venv"}

# 词边界残留正则（plan 2.3）。
RESIDUAL_PATTERNS = [
    ("pstack-models", re.compile(r"pstack-models")),
    ("agent-transcripts", re.compile(r"agent-transcripts")),
    ("~/.cursor/projects", re.compile(r"~/\.cursor/projects")),
    (".cursor", re.compile(r"\.cursor")),
    ("PR/pull request/gh/worktree/bugbot/automations",
     re.compile(r"\bPR\b|\bpull request\b|\bgh\b|\bworktree\b|\bbugbot\b|\bautomations\b", re.IGNORECASE)),
    ("poteto", re.compile(r"poteto")),
    ("已删方案评审角色", re.compile(r"design-reviewer|评审子代理|评审结论摘要")),
    ("已删/改名技能名",
     re.compile(r"\b(no-comments|make-bot-ui|ketchup-video|poteto-mode|poteto-help|setup-pstack|"
                r"poteto-agent|comment-sicko|opening-a-pr|babysit|autopilot-full|autopilot-stack|"
                r"bugbot-triage|multi-phase-plan|worktree-cleanup)\b")),
]
# 裸技能名：`/skill-name` 没带 embstack: 前缀（embedded-help 是命令目录，豁免）。
BARE_SKILL_RE = re.compile(r"(?<![:/.\w-])/(?:" + "|".join(re.escape(s) for s in SKILLS) + r")\b")
BARE_SKILL_EXEMPT = {"embedded-help", "statechart"}

VARIABLE_PATTERNS = [
    ("${CLAUDE_SKILL_DIR}", re.compile(r"\$\{?CLAUDE_SKILL_DIR")),
    ("${CLAUDE_SESSION_ID}", re.compile(r"\$\{?CLAUDE_SESSION_ID")),
    ("$ARGUMENTS", re.compile(r"\$ARGUMENTS")),
]
ALLOWED_TOOLS_RE = re.compile(r"^\s*allowed-tools\s*:", re.MULTILINE)

PLAN_REQUIRED_SECTIONS = [
    "目标与范围", "安全包络", "验收标准", "验证计划", "未决问题", "已否决",
]
STATE_REQUIRED_KEYS = [
    "slug", "target", "target_kind", "mode", "size", "status", "current_topic",
    "next_step", "approved_at", "approval_words", "plan_sha256", "auth_ref", "updated_at",
]
STATE_STATUSES = {"drafting", "awaiting-user", "approved", "executing", "acceptance-pending", "accepted", "abandoned"}
TARGET_KINDS = {"hardware", "software"}
SAFETY_REQUIRED_KEYS = ["high_risk_whitelist", "limits", "forbidden", "authorization_scope", "safe_stop", "target"]
HAZARDS = {"none", "high"}
TOUCHES = {"none", "probe", "target"}
EFFECTS = {"read", "attach", "write", "erase", "reset", "halt", "flash", "program", "actuate"}
CHANGING_EFFECTS = {"attach", "write", "erase", "reset", "halt", "flash", "program", "actuate"}
IRREVERSIBLE_KINDS = {"otp", "fuse", "read_protection", "bootloader_no_recovery"}
UID_QUALITIES = {"unique", "weak", "none"}
LINK_KINDS = {"debug_probe", "adapter", "endpoint", "none"}
LINK_MODES = {"probe", "direct"}
STANDARD_HARDWARE_ACTIONS = {"read_uid"}

VERIFY_SKILL_SECTIONS = ["Launch", "Doctor", "Drive", "Evidence", "Cleanup", "Helpers", "Isolate", "Golden smoke"]
FEATURE_H2 = ["Sub-features", "How to get to it (user POV)", "Driving it with", "Gotchas"]


@dataclass
class Result:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    info: list[str] = field(default_factory=list)

    def err(self, msg: str) -> None:
        self.errors.append(msg)

    def warn(self, msg: str) -> None:
        self.warnings.append(msg)

    def note(self, msg: str) -> None:
        self.info.append(msg)

    @property
    def ok(self) -> bool:
        return not self.errors

    def extend(self, other: "Result", prefix: str = "") -> None:
        for m in other.errors:
            self.errors.append(prefix + m)
        for m in other.warnings:
            self.warnings.append(prefix + m)
        for m in other.info:
            self.info.append(prefix + m)


# ---------------------------------------------------------------- helpers

def normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def sha256_normalized_plan(text: str) -> str:
    data = normalize_newlines(text).lstrip("\ufeff").encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def is_t_value(v: Any) -> bool:
    if isinstance(v, dict):
        if v.get("status") == "T":
            return True
        if v.get("value") is None and "status" in v and "source" in v:
            return True
    return False


def find_t_values(obj: Any, path: str = "$") -> list[str]:
    found: list[str] = []
    if is_t_value(obj):
        found.append(path)
    elif isinstance(obj, dict):
        for k, v in obj.items():
            if k == "depends_on" and isinstance(v, list):
                continue
            found.extend(find_t_values(v, f"{path}.{k}"))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            found.extend(find_t_values(v, f"{path}[{i}]"))
    return found


def parse_frontmatter(text: str) -> tuple[dict[str, str] | None, str]:
    """极简 YAML frontmatter 解析：只取顶层 key: value（到行尾）。失败返回 (None, text)。"""
    t = normalize_newlines(text)
    if not t.startswith("---\n"):
        return None, t
    m = re.match(r"^---\n(.*?)\n---\n?", t, re.DOTALL)
    if not m:
        return None, t
    fm: dict[str, str] = {}
    for line in m.group(1).split("\n"):
        if not line.strip() or line.lstrip().startswith("#") or line.startswith(" "):
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        fm[k.strip()] = v
    return fm, t[m.end():]


def iter_text_files(root: Path) -> Iterable[Path]:
    for p in sorted(root.rglob("*")):
        if not p.is_file():
            continue
        if any(part in SKIP_DIR_NAMES for part in p.parts):
            continue
        if p.suffix.lower() in TEXT_SUFFIXES:
            yield p


def read_text(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return None
    except OSError:
        return None


# ---------------------------------------------------------------- plugin checks

def check_structure(repo_root: Path) -> Result:
    r = Result()
    plugin = repo_root / "plugins" / PLUGIN_DIR_NAME
    for rel in REQUIRED_REPO_FILES:
        if not (repo_root / rel).is_file():
            r.err(f"缺少文件：{rel}")
    mp = repo_root / ".claude-plugin" / "marketplace.json"
    if mp.is_file():
        try:
            data = json.loads(mp.read_text(encoding="utf-8"))
            plugins = data.get("plugins") or []
            if not any(p.get("name") == PLUGIN_DIR_NAME and str(p.get("source", "")).rstrip("/") in
                       ("./plugins/embstack", "plugins/embstack") for p in plugins if isinstance(p, dict)):
                r.err(".claude-plugin/marketplace.json 未声明源 ./plugins/embstack")
        except Exception as e:  # noqa: BLE001
            r.err(f".claude-plugin/marketplace.json 不是合法 JSON：{e}")
    if not plugin.is_dir():
        r.err("缺少 plugins/embstack 目录")
        return r
    for rel in REQUIRED_PLUGIN_FILES:
        if not (plugin / rel).is_file():
            r.err(f"缺少插件文件：plugins/embstack/{rel}")
    for rel in REQUIRED_DIRS:
        if not (plugin / rel).is_dir():
            r.err(f"缺少插件目录：plugins/embstack/{rel}")
    pj = plugin / ".claude-plugin" / "plugin.json"
    if pj.is_file():
        try:
            d = json.loads(pj.read_text(encoding="utf-8"))
            if d.get("name") != PLUGIN_DIR_NAME:
                r.err(f"plugin.json name 应为 embstack，实际 {d.get('name')!r}")
        except Exception as e:  # noqa: BLE001
            r.err(f"plugin.json 不是合法 JSON：{e}")
    return r


def check_skill_list(plugin_root: Path) -> Result:
    r = Result()
    skills_dir = plugin_root / "skills"
    actual = sorted(p.name for p in skills_dir.iterdir() if p.is_dir()) if skills_dir.is_dir() else []
    expected = sorted(SKILLS)
    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if len(actual) != 59:
        r.err(f"技能数应为 59，实际 {len(actual)}")
    if missing:
        r.err("缺少技能目录：" + ", ".join(missing))
    if extra:
        r.err("多出技能目录：" + ", ".join(extra))
    for name in actual:
        if not (skills_dir / name / "SKILL.md").is_file():
            r.err(f"技能缺少 SKILL.md：{name}")
    return r


def check_frontmatter(plugin_root: Path) -> Result:
    r = Result()
    for name in SKILLS:
        p = plugin_root / "skills" / name / "SKILL.md"
        if not p.is_file():
            continue
        text = p.read_text(encoding="utf-8")
        fm, _ = parse_frontmatter(text)
        rel = p.relative_to(plugin_root)
        if fm is None:
            r.err(f"{rel}: 缺少 YAML frontmatter")
            continue
        if fm.get("name") != name:
            r.err(f"{rel}: frontmatter name 应为 {name}，实际 {fm.get('name')!r}")
        if not fm.get("description"):
            r.err(f"{rel}: frontmatter 缺少 description")
        if fm.get("disable-model-invocation") != "true":
            r.err(f"{rel}: 缺少 disable-model-invocation: true")
        if "allowed-tools" in fm:
            r.err(f"{rel}: 不应依赖 allowed-tools")
    return r


def check_skill_variables(plugin_root: Path) -> Result:
    r = Result()
    for p in iter_text_files(plugin_root / "skills"):
        if p.name != "SKILL.md" and p.suffix.lower() != ".md":
            continue
        skill_name = p.relative_to(plugin_root / "skills").parts[0]
        if skill_name in VARIABLE_EXCEPTIONS:
            if ALLOWED_TOOLS_RE.search(p.read_text(encoding="utf-8")):
                r.err(f"{p.relative_to(plugin_root)}: 不应依赖 allowed-tools")
            continue
        text = p.read_text(encoding="utf-8")
        for label, pat in VARIABLE_PATTERNS:
            if pat.search(text):
                r.err(f"{p.relative_to(plugin_root)}: 被 Read 加载的技能禁用 {label}")
        fm_text = text.split("---", 2)[1] if text.count("---") >= 2 and text.startswith("---") else ""
        if ALLOWED_TOOLS_RE.search(fm_text):
            r.err(f"{p.relative_to(plugin_root)}: 不应依赖 allowed-tools")
    return r


def scan_residuals(root: Path, label_root: Path) -> Result:
    r = Result()
    for p in iter_text_files(root):
        rel = p.relative_to(label_root).as_posix()
        if rel == "scripts/static_check.py":
            continue  # 本文件本身含待查正则字面量
        if "/scripts/test/" in f"/{rel}" or "/corpus/" in f"/{rel}":
            continue  # statechart 的冻结测试语料不参与正文残留检查
        if "/test/" in f"/{rel}" and rel.endswith((".md", ".txt", ".out", ".json")):
            # statechart 测试语料是冻结夹具，不参与正文残留检查。
            if "corpus" in rel:
                continue
        text = read_text(p)
        if text is None:
            continue
        for lineno, line in enumerate(text.splitlines(), 1):
            for label, pat in RESIDUAL_PATTERNS:
                for m in pat.finditer(line):
                    if label == ".cursor" and _cursor_allowed(p, m.group(0), line):
                        continue
                    r.err(f"{rel}:{lineno}: 残留 {label}：…{_snippet(line, m.start(), m.end())}…")
            skill_name = rel.split("/")[1] if rel.startswith("skills/") and rel.count("/") >= 2 else ""
            if skill_name and skill_name not in BARE_SKILL_EXEMPT and p.name == "SKILL.md":
                m = BARE_SKILL_RE.search(line)
                if m and f"/embstack:{m.group(0)[1:]}" not in line:
                    r.err(f"{rel}:{lineno}: 裸技能名 {m.group(0)}，给用户用的命令应写 /embstack:<名>")
    return r


def _cursor_allowed(path: Path, matched: str, line: str) -> bool:
    skill = path.parent.name
    if path.name == "SKILL.md" and (skill, matched) in CURSOR_PATH_ALLOW:
        return True
    # allow entries keyed by (.cursor/skills/verify-) text
    for (allow_skill, allow_text) in CURSOR_PATH_ALLOW:
        if skill == allow_skill and allow_text in line and ".cursor/skills/verify-" in line:
            return True
    return False


def _snippet(line: str, start: int, end: int, width: int = 24) -> str:
    a = max(0, start - width)
    b = min(len(line), end + width)
    return line[a:b].replace("\n", " ")


def check_design_common(plugin_root: Path) -> Result:
    r = Result()
    common = plugin_root / "references" / "design-common.md"
    if not common.is_file():
        r.err("缺少 references/design-common.md")
    if (plugin_root / "skills" / "design-common").exists():
        r.err("references/design-common.md 不应放在 skills/ 下")
    for s in ("design-assisted", "design-wish"):
        p = plugin_root / "skills" / s / "SKILL.md"
        if not p.is_file():
            r.err(f"缺少 {s}/SKILL.md")
            continue
        text = p.read_text(encoding="utf-8")
        if "references/design-common.md" not in text and "design-common.md" not in text:
            r.err(f"{s}/SKILL.md 未引用 references/design-common.md")
    return r


def _term_re(term: str) -> re.Pattern[str]:
    head = r"(?<![A-Za-z0-9_])" if term[0].isalnum() else ""
    tail = r"(?![A-Za-z0-9_])" if term[-1].isalnum() else ""
    return re.compile(head + re.escape(term) + tail)


def check_harnesses(repo_root: Path) -> Result:
    """每个 harness 的薄壳齐全，并且彼此没有漂移。"""
    r = Result()
    plugin = repo_root / "plugins" / PLUGIN_DIR_NAME if is_repo_layout(repo_root) else repo_root
    versions: dict[str, Any] = {}
    bodies: dict[str, str] = {}
    corpus = "\n".join(read_text(p) or "" for d in ("skills", "references")
                       for p in iter_text_files(plugin / d) if p.suffix.lower() == ".md")
    index = read_text(plugin / "docs" / "harness" / "index.md") or ""
    for name, h in HARNESSES.items():
        missing = [h[k] for k in ("manifest", "hooks", "agent", "doc") if not (plugin / h[k]).is_file()]
        for rel in missing:
            r.err(f"harness {name} 缺少文件：plugins/embstack/{rel}")
        if missing:
            continue
        try:
            manifest = json.loads((plugin / h["manifest"]).read_text(encoding="utf-8"))
            hooks_text = json.dumps(json.loads((plugin / h["hooks"]).read_text(encoding="utf-8")))
        except ValueError as e:
            r.err(f"harness {name} 的清单或 hook 不是合法 JSON：{e}")
            continue
        if manifest.get("name") != PLUGIN_DIR_NAME:
            r.err(f"{h['manifest']}: name 应为 embstack，实际 {manifest.get('name')!r}")
        versions[h["manifest"]] = manifest.get("version")
        scripts = set(HOOK_SCRIPT_RE.findall(hooks_text))
        if not scripts:
            r.err(f"{h['hooks']}: 没有指向 hooks/ 下的脚本")
        for rel in sorted(scripts):
            if not (plugin / rel).is_file():
                r.err(f"{h['hooks']}: 指向的脚本不存在：{rel}")
        text = normalize_newlines((plugin / h["agent"]).read_text(encoding="utf-8"))
        fm, body = parse_frontmatter(text)
        bodies[h["agent"]] = body.strip()
        if h["agent_needs_tools"]:
            head = text[:len(text) - len(body)]
            if not re.search(r"^tools:\s*(?:\n\s+-\s*\S+|\[\s*\S)", head, re.MULTILINE):
                r.err(f"{h['agent']}: 必须列出 tools，否则子代理不能执行命令和写文件")
            if "call_mcp_tool" in head:
                r.err(f"{h['agent']}: tools 不能写 call_mcp_tool，写了子代理无法启动（MCP 工具会自动提供）")
        elif fm is None:
            r.err(f"{h['agent']}: 缺少 YAML frontmatter")
        doc = read_text(plugin / h["doc"]) or ""
        for term in h["doc_terms"]:
            if _term_re(term).search(corpus) and term not in doc:
                r.err(f"{h['doc']}: 技能正文用到 `{term}`，对照表里没有对应行")
        if name != "claude-code" and "\n## setup 差异\n" not in normalize_newlines(doc):
            r.err(f"{h['doc']}: 缺少“setup 差异”一节，setup-embstack 靠它取落点和参数")
        if name == "codex":
            if manifest.get("hooks") != "./" + h["hooks"]:
                r.err(f"{h['manifest']}: hooks 必须指向 ./{h['hooks']}，否则 Codex 会加载给 Claude Code 用的 hooks/hooks.json")
            for skill in SKILLS:
                policy = read_text(plugin / "skills" / skill / "agents" / "openai.yaml") or ""
                if not re.search(r"^\s+allow_implicit_invocation:\s*false\s*$", policy, re.MULTILINE):
                    r.err(f"skills/{skill}/agents/openai.yaml: 必须写 allow_implicit_invocation: false，"
                          "Codex 不认 disable-model-invocation")
        if Path(h["doc"]).name not in index:
            r.err(f"docs/harness/index.md 没有指向 {Path(h['doc']).name}")
    market = repo_root / ".claude-plugin" / "marketplace.json"
    if is_repo_layout(repo_root):
        try:
            data = json.loads(market.read_text(encoding="utf-8"))
            versions["marketplace.json metadata"] = (data.get("metadata") or {}).get("version")
            for p in data.get("plugins") or []:
                if isinstance(p, dict) and p.get("name") == PLUGIN_DIR_NAME:
                    versions["marketplace.json plugins"] = p.get("version")
        except (OSError, ValueError):
            pass  # check_structure 已经报过
    if len(set(versions.values())) > 1:
        r.err("版本号不一致：" + "，".join(f"{k}={v}" for k, v in versions.items()))
    if len(set(bodies.values())) > 1:
        r.err("各 harness 的子代理定义正文不一致：" + "、".join(bodies))
    doc = read_text(plugin / CLI_DISPATCH_DOC)
    if doc is not None:
        for word in CLI_DISPATCH_DOC_FORBIDDEN:
            if word in doc:
                r.err(f"{CLI_DISPATCH_DOC}: 不应出现 `{word}`（个人环境或别的插件的内容）")
        if "harness/antigravity/cli-dispatch/SKILL.md" not in read_text(plugin / HARNESSES["antigravity"]["doc"]):
            r.err("docs/harness/antigravity.md 没有指向随插件自带的 cli-dispatch 说明")
    for rel in (CLI_DISPATCH_DOC, "harness/antigravity/cli-dispatch/scripts/run_cli.py"):
        text = read_text(plugin / rel) or ""
        for word in CLI_DISPATCH_NO_DEFAULT_MODEL:
            if word in text:
                r.err(f"{rel}: 不应写死模型名 `{word}`（模型只来自全局规则文件的角色行）")
    for name, h in HARNESSES.items():
        doc = read_text(plugin / h["doc"]) or ""
        if "embstack-guard-selftest" not in doc:
            r.err(f"{h['doc']} 没有写守卫自测命令 embstack-guard-selftest")
    preflight = read_text(plugin / "scripts" / "preflight.py") or ""
    m = re.search(r"SESSION_VARS\s*=\s*\{(.*?)\}", preflight, re.S)
    if m:
        names = set(re.findall(r'"([\w-]+)"\s*:', m.group(1)))
        if names != set(HARNESSES):
            r.err(f"preflight.py 的 harness 名 {sorted(names)} 与 static_check 的 {sorted(HARNESSES)} 不一致")
    return r


def check_schemas(repo_root: Path) -> Result:
    r = Result()
    d = repo_root / "plugins" / PLUGIN_DIR_NAME / "docs" / "schemas"
    if not d.is_dir():
        return r
    files = sorted(d.glob("*.schema.json"))
    if not files:
        r.warn("docs/schemas 下没有 *.schema.json")
    for f in files:
        try:
            data = json.loads(f.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            r.err(f"schema 不是合法 JSON：{f.name}：{e}")
            continue
        if not isinstance(data, dict) or not ({"type", "$schema", "properties", "allOf", "$defs", "definitions"} & set(data)):
            r.err(f"schema 缺少基本结构：{f.name}")
    return r


def is_repo_layout(root: Path) -> bool:
    return (root / "plugins" / PLUGIN_DIR_NAME).is_dir()


def check_plugin(root: Path) -> Result:
    """root 可以是仓库根，也可以是单独装好的插件目录（比如 ~/.gemini/config/plugins/embstack）。"""
    r = Result()
    repo_layout = is_repo_layout(root)
    plugin_root = root / "plugins" / PLUGIN_DIR_NAME if repo_layout else root
    if repo_layout:
        r.extend(check_structure(root))
    else:
        for rel in REQUIRED_PLUGIN_FILES:
            if not (plugin_root / rel).is_file():
                r.err(f"缺少插件文件：{rel}")
        for rel in REQUIRED_DIRS:
            if not (plugin_root / rel).is_dir():
                r.err(f"缺少插件目录：{rel}")
        if not any((plugin_root / h["manifest"]).is_file() for h in HARNESSES.values()):
            r.err("插件目录里没有任何 harness 的清单")
    for fn in (check_skill_list, check_frontmatter, check_skill_variables, check_design_common):
        r.extend(fn(plugin_root))
    r.extend(scan_residuals(plugin_root, plugin_root))
    r.extend(check_schemas(root))
    r.extend(check_harnesses(root))
    if r.ok:
        r.note(f"插件结构、{len(SKILLS)} 个技能、frontmatter、残留字符串、变量禁令、设计技能共享引用、{len(HARNESSES)} 个 harness 的适配层均通过")
    return r


# ---------------------------------------------------------------- verify.json

def whitelist_of(safety: dict) -> list[str]:
    wl = safety.get("high_risk_whitelist")
    if isinstance(wl, list):
        return [str(x) for x in wl]
    return []


def preauthorized_of(safety: dict) -> list[dict]:
    out: list[dict] = []
    scope = safety.get("authorization_scope")
    if isinstance(scope, dict):
        v = scope.get("irreversible")
        if isinstance(v, list):
            out.extend(x for x in v if isinstance(x, dict))
    return out


def safe_stop_ids_of(safety: dict) -> list[str]:
    ss = safety.get("safe_stop")
    ids = [ss] if isinstance(ss, str) else (ss if isinstance(ss, list) else [])
    return [s for s in ids if isinstance(s, str) and s]


def is_nonempty_evidence(v: Any) -> bool:
    """read_uid_evidence 必须声明非空的证据字段名（列表/对象/字符串均可）。"""
    if isinstance(v, str):
        return bool(v.strip())
    if isinstance(v, list):
        return bool(v) and all(isinstance(x, str) and x.strip() for x in v)
    if isinstance(v, dict):
        return bool(v)
    return False


def check_safety_block(safety: Any, target_kind: str, where: str, r: Result) -> None:
    if not isinstance(safety, dict):
        r.err(f"{where}: safety 必须是对象")
        return
    if "protocol_sha256" in safety:
        r.err(f"{where}: protocol_sha256 不得放进 safety（放顶层独立字段）")
    if target_kind == "software":
        # software 允许空对象；有内容时仍检查类型
        return
    for k in SAFETY_REQUIRED_KEYS:
        if k not in safety:
            r.err(f"{where}: safety 缺少必填字段 {k}")
    wl = safety.get("high_risk_whitelist")
    if not isinstance(wl, list) or not all(isinstance(x, str) for x in wl):
        r.err(f"{where}: safety.high_risk_whitelist 必须是 action_id 字符串列表")
    if "limits" in safety and not isinstance(safety.get("limits"), dict):
        r.err(f"{where}: safety.limits 必须是对象")
    if "forbidden" in safety and not isinstance(safety.get("forbidden"), list):
        r.err(f"{where}: safety.forbidden 必须是列表")
    if "authorization_scope" in safety and not isinstance(safety.get("authorization_scope"), dict):
        r.err(f"{where}: safety.authorization_scope 必须是对象")
    if "authorization_scope" in safety and isinstance(safety.get("authorization_scope"), dict):
        irrev = safety["authorization_scope"].get("irreversible")
        if irrev is not None and not isinstance(irrev, list):
            r.err(f"{where}: safety.authorization_scope.irreversible 必须是列表")
    ss = safety.get("safe_stop")
    if "safe_stop" in safety:
        ss_ok = (isinstance(ss, str) and ss.strip()) or (
            isinstance(ss, list) and bool(ss) and all(isinstance(x, str) and x.strip() for x in ss))
        if not ss_ok:
            r.err(f"{where}: safety.safe_stop 必须是 action_id 字符串或非空字符串列表")
    tgt = safety.get("target")
    if not isinstance(tgt, dict):
        r.err(f"{where}: safety.target 必须是对象（含 block_device、uid_quality）")
    else:
        if "uid_quality" not in tgt:
            r.err(f"{where}: safety.target 缺少 uid_quality（hardware 必填）")
        elif is_t_value(tgt.get("uid_quality")):
            r.err(f"{where}: target.uid_quality 不允许留 T")
        elif tgt.get("uid_quality") not in UID_QUALITIES:
            r.err(f"{where}: safety.target.uid_quality 只能是 unique、weak 或 none，实际 {tgt.get('uid_quality')!r}")
        if "link_kind" in tgt:
            lk = tgt.get("link_kind")
            if is_t_value(lk):
                r.err(f"{where}: target.link_kind 不允许留 T")
            elif lk not in LINK_KINDS:
                r.err(f"{where}: safety.target.link_kind 只能是 debug_probe、adapter、endpoint 或 none，实际 {lk!r}")
        if "block_device" not in tgt:
            r.err(f"{where}: safety.target 缺少 block_device")
        if tgt.get("has_actuator") and not safety.get("safe_stop"):
            r.err(f"{where}: 带执行器的 target 必须声明 safe_stop")
    # 关键字段不允许留 T
    for path in ("limits", "high_risk_whitelist", "safe_stop"):
        if path in safety:
            ts = find_t_values(safety[path], f"safety.{path}")
            if ts:
                r.err(f"{where}: 安全关键字段出现未确认 T：{', '.join(ts)}")
    for i, entry in enumerate(preauthorized_of(safety)):
        for k in ("action_id", "params", "reason"):
            if k not in entry:
                r.err(f"{where}: 预授权不可逆条目第 {i + 1} 项缺少 {k}")
        if "params" in entry:
            ts = find_t_values(entry["params"], f"preauthorized[{i}].params")
            if ts:
                r.err(f"{where}: 预授权不可逆动作参数值不允许留 T：{', '.join(ts)}")
    # 预授权条目里的 action_id 必须出现在 whitelist？（不可逆动作可不进白名单，属合法差集）


def check_actions(verify: dict, verify_dir: Path, target_kind: str, r: Result) -> list[dict]:
    actions = verify.get("actions")
    if not isinstance(actions, dict):
        r.err("verify.json: actions 必须是以 action_id 为键的对象映射")
        return []
    valid: list[dict] = []
    scripts_dir = (verify_dir / "scripts").resolve()
    safety = verify.get("safety") if isinstance(verify.get("safety"), dict) else {}
    ss_ids = set(safe_stop_ids_of(safety))
    probe_enum = bool(verify.get("probe_enum"))
    top_supports = verify.get("supports_probe_sn")
    for aid, a in actions.items():
        if not isinstance(a, dict):
            r.err(f"actions[{aid}]: 必须是对象")
            continue
        label = f"actions[{aid}]"
        if not isinstance(aid, str) or not aid:
            r.err(f"{label}: action_id 键必须是非空字符串")
            continue
        for k in ("script", "sha256", "hazard", "touches", "effects"):
            if k not in a:
                r.err(f"{label}: 缺少 {k}")
        if a.get("hazard") not in HAZARDS:
            r.err(f"{label}: hazard 只能是 none 或 high")
        if a.get("touches") not in TOUCHES:
            r.err(f"{label}: touches 只能是 none/probe/target")
        effects = a.get("effects")
        if not isinstance(effects, list):
            r.err(f"{label}: effects 必须是列表")
            effects = []
        bad = [e for e in effects if e not in EFFECTS]
        if bad:
            r.err(f"{label}: effects 含未知取值 {bad}")
        # 按 touches + effects 强制分类
        if target_kind == "hardware":
            touches = a.get("touches")
            has_change = any(e in CHANGING_EFFECTS for e in effects)
            if touches in ("probe", "target") and a.get("hazard") == "none" and not has_change:
                # 仅 read 但 touches probe/target：按 plan 只有不改状态且仅 read 才算低危，
                # 允许只读访问 target/probe（如 read_uid 是 read+attach 仍须 high）。
                pass
            if has_change and a.get("hazard") != "high":
                r.err(f"{label}: 含 {[e for e in effects if e in CHANGING_EFFECTS]} 必须 hazard: high")
        script = a.get("script")
        if isinstance(script, str):
            sp = (verify_dir / script).resolve()
            try:
                sp.relative_to(scripts_dir)
                in_scripts = True
            except ValueError:
                in_scripts = False
            if not in_scripts:
                r.err(f"{label}: 脚本必须放在 verify-<target>/scripts/ 内：{script}")
            elif not sp.is_file():
                r.err(f"{label}: 脚本不存在：{script}")
            else:
                actual = sha256_file(sp)
                if a.get("sha256") != actual:
                    r.err(f"{label}: 脚本 sha256 不匹配（登记 {a.get('sha256')!r}，实际 {actual}）")
        irr = a.get("irreversible", False)
        if not isinstance(irr, bool):
            r.err(f"{label}: irreversible 必须是布尔值")
        kind = a.get("irreversible_kind")
        if irr:
            if kind not in IRREVERSIBLE_KINDS:
                r.err(f"{label}: irreversible: true 必须带合法的 irreversible_kind（{sorted(IRREVERSIBLE_KINDS)}），实际 {kind!r}")
            if a.get("hazard") != "high":
                r.err(f"{label}: irreversible 动作必须 hazard: high")
        elif kind not in (None, ""):
            r.err(f"{label}: irreversible_kind 只能用于 irreversible: true 的动作")
        # link_mode：probe|direct；省略时按顶层是否声明 probe_enum 推断
        lm = a.get("link_mode")
        if lm is not None and lm not in LINK_MODES:
            r.err(f"{label}: link_mode 只能是 probe 或 direct，实际 {lm!r}")
        if aid in ss_ids and lm is None:
            r.err(f"{label}: safe_stop 动作必须显式写 link_mode（probe 或 direct）")
        eff = lm if lm in LINK_MODES else ("probe" if probe_enum else "direct")
        if eff == "probe" and not probe_enum:
            supports = a.get("supports_probe_sn", top_supports)
            if supports is not True:
                r.err(f"{label}: link_mode=probe 但 verify.json 顶层没有 probe_enum 且 supports_probe_sn 不为 true（无法枚举探针）")
        entry = dict(a)
        entry["action_id"] = aid
        valid.append(entry)
    return valid


def whitelist_diff(safety: dict, actions: list[dict], target_kind: str) -> dict:
    wl = set(whitelist_of(safety)) if target_kind == "hardware" else set()
    by_id = {a.get("action_id"): a for a in actions if isinstance(a, dict)}
    high = {a.get("action_id") for a in actions if isinstance(a, dict) and a.get("hazard") == "high"}
    irr = {a.get("action_id") for a in actions if isinstance(a, dict) and a.get("irreversible") is True}
    preauth = {e.get("action_id") for e in preauthorized_of(safety)}
    return {
        "whitelist_missing_actions": sorted(wl - set(by_id)),
        "high_not_whitelisted": sorted(high - wl - irr),
        "irreversible_legal_diff": sorted(irr - wl),
        "preauthorized_not_in_actions": sorted(preauth - set(by_id)),
    }


def check_standard_actions(safety: dict, actions: list[dict], target_kind: str, r: Result) -> None:
    if target_kind != "hardware":
        return
    by_id = {a.get("action_id"): a for a in actions}
    tgt = safety.get("target") if isinstance(safety.get("target"), dict) else {}
    uid_quality = tgt.get("uid_quality")
    if uid_quality == "none":
        # 不提供 UID 的目标：不生成、不要求 read_uid；登记了直接报错
        if "read_uid" in by_id:
            r.err("verify.json: target.uid_quality=none 时不得登记标准动作 read_uid")
    else:
        for std in sorted(STANDARD_HARDWARE_ACTIONS):
            a = by_id.get(std)
            if a is None:
                r.err(f"hardware target 必须登记标准动作 {std}")
            else:
                if not a.get("script"):
                    r.err(f"标准动作 {std} 缺少执行脚本")
                if std not in whitelist_of(safety):
                    r.err(f"标准动作 {std} 应预先登记进 safety.high_risk_whitelist")
    ss_ids = safe_stop_ids_of(safety)
    if ss_ids:
        for sid in ss_ids:
            a = by_id.get(sid)
            if a is None:
                r.err(f"safety.safe_stop 指向的动作 {sid!r} 未在 actions 登记")
            elif not a.get("script"):
                r.err(f"safe_stop 动作 {sid!r} 必须带执行脚本")
            elif a.get("hazard") != "high":
                r.err(f"safe_stop 动作 {sid!r} 必须 hazard: high")
    else:
        tgt = safety.get("target") if isinstance(safety.get("target"), dict) else {}
        if tgt.get("has_actuator"):
            r.err("带执行器的 target 必须登记 safe_stop 并写进 safety.safe_stop")


def validate_verify_data(data: Any, verify_dir: Path | None = None) -> Result:
    r = Result()
    if not isinstance(data, dict):
        r.err("verify.json 顶层必须是对象")
        return r
    if "schema_version" not in data or data.get("schema_version") in (None, ""):
        r.err("verify.json 缺少 schema_version")
    if not data.get("target") or not isinstance(data.get("target"), str):
        r.err("verify.json 缺少 target")
    kind = data.get("target_kind")
    if kind not in TARGET_KINDS:
        r.err(f"verify.json target_kind 只能是 hardware 或 software，实际 {kind!r}")
        kind = "hardware"
    if "safety" not in data:
        r.err("verify.json 缺少 safety")
    else:
        check_safety_block(data.get("safety"), kind, "verify.json", r)
        if isinstance(data.get("safety"), dict) and data["safety"].get("protocol_sha256") is not None:
            r.err("verify.json: protocol_sha256 不得放进 safety")
    if "protocol_sha256" in data and data["protocol_sha256"] is not None:
        p = data["protocol_sha256"]
        entries: list[dict] = []
        if isinstance(p, list):
            for i, item in enumerate(p):
                if not isinstance(item, dict) or "path" not in item or "sha256" not in item:
                    r.err(f"verify.json: protocol_sha256[{i}] 需要 path 与 sha256")
                else:
                    entries.append(item)
        elif isinstance(p, dict) and "path" in p and "sha256" in p:
            entries.append(p)
        elif isinstance(p, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in p.items()):
            entries.extend({"path": k, "sha256": v} for k, v in p.items())
        else:
            r.err("verify.json: protocol_sha256 必须是 [{path, sha256}] 或 {path: sha256} 对象")
        for entry in entries:
            if verify_dir is None:
                continue
            pp = verify_dir / str(entry["path"])
            if not pp.is_file():
                # 协议文件相对项目根，不在 verify 目录是常态，仅警告
                r.warn(f"verify.json: protocol_sha256 指向的文件不在验证目录内：{entry['path']}")
            elif sha256_file(pp) != entry["sha256"]:
                r.warn("verify.json: protocol_sha256 与当前文件不一致（只警告）")
    # tool_sha256 与 scripts/run_tool.py
    tool_rel = verify_dir / "scripts" / "run_tool.py" if verify_dir is not None else None
    expected_tool = data.get("tool_sha256")
    if not expected_tool:
        r.err("verify.json 缺少 tool_sha256")
    elif tool_rel is not None:
        if not tool_rel.is_file():
            r.err("缺少 scripts/run_tool.py")
        else:
            actual = sha256_file(tool_rel)
            if actual != expected_tool:
                r.err(f"verify.json.tool_sha256 与 scripts/run_tool.py 不一致（登记 {expected_tool[:12]}…，实际 {actual[:12]}…）；用 maintain-verification-skill 重绑")
    actions = check_actions(data, verify_dir or Path("."), kind, r)
    if kind == "hardware" and isinstance(data.get("safety"), dict):
        tgt = data["safety"].get("target") if isinstance(data["safety"].get("target"), dict) else {}
        uq = tgt.get("uid_quality")
        if uq in ("unique", "weak") and not is_nonempty_evidence(data.get("read_uid_evidence")):
            r.err("verify.json: safety.target.uid_quality 为 unique/weak 时 read_uid_evidence 必须非空"
                  "（列出所选读取渠道的连接证据字段名）")
    if isinstance(data.get("safety"), dict):
        check_standard_actions(data["safety"], actions, kind, r)
        diff = whitelist_diff(data["safety"], actions, kind)
        for aid in diff["whitelist_missing_actions"]:
            r.err(f"白名单有但 actions 没有该动作：{aid}")
        for aid in diff["high_not_whitelisted"]:
            r.err(f"高危动作不在白名单且不是不可逆动作（漂移）：{aid}")
        for aid in diff["irreversible_legal_diff"]:
            r.warn(f"合法差集：不可逆动作 {aid} 未进白名单/未预授权（保留，不删除）")
        for aid in diff["preauthorized_not_in_actions"]:
            r.err(f"预授权不可逆条目引用了未登记的动作：{aid}")
    mcp = data.get("mcp_readonly", [])
    if isinstance(mcp, dict):
        mcp = mcp.get("tools") or mcp.get("allow") or []
    if not isinstance(mcp, list):
        r.err("verify.json: mcp_readonly 必须是列表")
    else:
        for i, item in enumerate(mcp):
            name = item if isinstance(item, str) else (item.get("tool") or item.get("name") if isinstance(item, dict) else None)
            if not name:
                r.err(f"mcp_readonly[{i}]: 缺少工具名")
    return r


def check_verify_dir(verify_dir: Path) -> Result:
    r = Result()
    verify_dir = verify_dir.resolve()
    if not verify_dir.is_dir():
        r.err(f"验证技能目录不存在：{verify_dir}")
        return r
    name = verify_dir.name
    if not name.startswith("verify-") or len(name) <= len("verify-"):
        r.err(f"目录名必须是 verify-<target>，实际 {name}")
    vj = verify_dir / "verify.json"
    data: dict | None = None
    if not vj.is_file():
        r.err("缺少 verify.json")
    else:
        try:
            data = json.loads(vj.read_text(encoding="utf-8"))
        except Exception as e:  # noqa: BLE001
            r.err(f"verify.json 不是合法 JSON：{e}")
    if data is not None:
        r.extend(validate_verify_data(data, verify_dir))
        if isinstance(data.get("target"), str) and name != f"verify-{data['target']}":
            r.err(f"目录名 {name} 与 verify.json.target {data['target']!r} 不一致")
    # SKILL.md
    sk = verify_dir / "SKILL.md"
    if not sk.is_file():
        r.err("缺少 SKILL.md")
    else:
        text = sk.read_text(encoding="utf-8")
        fm, _ = parse_frontmatter(text)
        if fm is None:
            r.err("SKILL.md 缺少 frontmatter")
        else:
            if fm.get("name") != name:
                r.err(f"SKILL.md frontmatter name 应为 {name}，实际 {fm.get('name')!r}")
            if not fm.get("description"):
                r.err("SKILL.md frontmatter 缺少 description")
            if fm.get("disable-model-invocation") != "true":
                r.err("SKILL.md 缺少 disable-model-invocation: true")
        h2 = set(re.findall(r"^##\s+(.+?)\s*$", text, re.MULTILINE))
        for sec in VERIFY_SKILL_SECTIONS:
            if not any(h.startswith(sec) for h in h2):
                r.err(f"SKILL.md 缺少 {sec} 段")
    # features
    feat_dir = verify_dir / "features"
    if not feat_dir.is_dir():
        r.err("缺少 features/ 目录")
    else:
        if not (feat_dir / "README.md").is_file():
            r.err("缺少 features/README.md")
        cards = [p for p in sorted(feat_dir.glob("*.md")) if p.name != "README.md"]
        if not cards:
            r.err("features/ 下没有功能卡片")
        for c in cards:
            t = c.read_text(encoding="utf-8")
            h2 = re.findall(r"^##\s+(.+?)\s*$", t, re.MULTILINE)
            for want in FEATURE_H2:
                if not any(h.startswith(want) for h in h2):
                    r.err(f"features/{c.name} 缺少 H2：{want}")
    # scripts
    if not (verify_dir / "scripts").is_dir():
        r.err("缺少 scripts/ 目录")
    if not (verify_dir / "scripts" / "run_tool.py").is_file():
        r.err("缺少 scripts/run_tool.py（应从插件原样复制）")
    # pointer
    pointer = verify_dir.parent.parent.parent / ".claude" / "skills" / name / "SKILL.md" if verify_dir.parts[-2:] and verify_dir.parent.name == "skills" else None
    if pointer is not None and pointer.is_file():
        pt = pointer.read_text(encoding="utf-8")
        if ".agents/skills/" not in pt:
            r.err(f"指针 {pointer} 未指向 .agents/skills/{name}/SKILL.md")
    if r.ok:
        r.note(f"{name}: verify.json / SKILL.md / features / scripts 通过")
    return r


# ---------------------------------------------------------------- project .agents

def parse_plan_safety(text: str) -> tuple[dict | None, str | None]:
    m = re.search(r"```embstack-safety[ \t]*\r?\n(.*?)\r?\n```", normalize_newlines(text), re.DOTALL)
    if not m:
        return None, "plan.md 缺少 ```embstack-safety 围栏块"
    try:
        data = json.loads(m.group(1))
    except Exception as e:  # noqa: BLE001
        return None, f"embstack-safety 不是合法 JSON：{e}"
    if not isinstance(data, dict):
        return None, "embstack-safety 顶层必须是对象"
    return data, None


def validate_state_data(data: Any, where: str = "state.json") -> Result:
    r = Result()
    if not isinstance(data, dict):
        r.err(f"{where}: 顶层必须是对象")
        return r
    for k in STATE_REQUIRED_KEYS:
        if k not in data:
            r.err(f"{where}: 缺少字段 {k}")
    if data.get("status") not in STATE_STATUSES:
        r.err(f"{where}: status 非法：{data.get('status')!r}")
    if data.get("target_kind") not in TARGET_KINDS:
        r.err(f"{where}: target_kind 非法：{data.get('target_kind')!r}")
    ps = data.get("plan_sha256")
    if ps not in (None, "") and not (isinstance(ps, str) and re.fullmatch(r"[0-9a-f]{64}", ps)):
        r.err(f"{where}: plan_sha256 应为 64 位小写十六进制或空")
    ar = data.get("auth_ref")
    if isinstance(ar, str) and (re.match(r"^[A-Za-z]:[\\/]", ar) or ar.startswith("/") or ar.startswith("\\")):
        r.err(f"{where}: auth_ref 应是相对路径，不含本机绝对路径")
    return r


def check_plan_md(plan_path: Path, state: dict | None, r: Result, prefix: str) -> dict | None:
    text = plan_path.read_text(encoding="utf-8")
    for sec in PLAN_REQUIRED_SECTIONS:
        if sec not in text:
            r.err(f"{prefix}: plan.md 缺少栏目或关键词“{sec}”")
    safety, err = parse_plan_safety(text)
    if err:
        r.err(f"{prefix}: {err}")
    elif safety is not None:
        kind = (state or {}).get("target_kind", "hardware")
        check_safety_block(safety, kind if kind in TARGET_KINDS else "hardware", f"{prefix} plan.md", r)
    if state:
        status = state.get("status")
        if status in {"approved", "executing", "acceptance-pending", "accepted"}:
            m = re.search(r"^#+\s*[^\n]*未决问题[^\n]*\n(.*?)(?=^#+\s|\Z)", text, re.MULTILINE | re.DOTALL)
            if m:
                body = m.group(1).strip()
                if body and body not in {"无", "- 无", "（无）", "(无)", "空"}:
                    r.err(f"{prefix}: 状态为 {status} 时“未决问题”必须为空")
            ps = state.get("plan_sha256")
            if isinstance(ps, str) and ps:
                actual = sha256_normalized_plan(text)
                if actual != ps:
                    r.err(f"{prefix}: plan.md 哈希与 state.json.plan_sha256 不一致")
    return safety


def check_project(project_root: Path) -> Result:
    r = Result()
    project_root = project_root.resolve()
    agents = project_root / ".agents"
    if not agents.is_dir():
        r.err("项目缺少 .agents/ 目录")
        return r
    plans_dir = agents / "plans"
    plan_safeties: dict[str, dict] = {}
    if plans_dir.is_dir():
        for d in sorted(p for p in plans_dir.iterdir() if p.is_dir()):
            prefix = f".agents/plans/{d.name}"
            sp = d / "state.json"
            pp = d / "plan.md"
            state = None
            if not sp.is_file():
                r.err(f"{prefix}: 缺少 state.json")
            else:
                try:
                    state = json.loads(sp.read_text(encoding="utf-8"))
                except Exception as e:  # noqa: BLE001
                    r.err(f"{prefix}: state.json 不是合法 JSON：{e}")
                if state is not None:
                    sr = validate_state_data(state, f"{prefix}/state.json")
                    r.extend(sr)
                    if isinstance(state, dict) and state.get("slug") not in (None, d.name):
                        r.err(f"{prefix}: state.json.slug 与目录名不一致")
            if not pp.is_file():
                r.err(f"{prefix}: 缺少 plan.md")
            else:
                safety = check_plan_md(pp, state if isinstance(state, dict) else None, r, prefix)
                if safety is not None and isinstance(state, dict):
                    plan_safeties[state.get("target", d.name)] = safety
    else:
        r.warn("项目没有 .agents/plans/ 目录")
    skills_dir = agents / "skills"
    if skills_dir.is_dir():
        for vd in sorted(p for p in skills_dir.glob("verify-*") if p.is_dir()):
            vr = check_verify_dir(vd)
            r.extend(vr, prefix="")
            vj = vd / "verify.json"
            if vj.is_file():
                try:
                    data = json.loads(vj.read_text(encoding="utf-8"))
                except Exception:  # noqa: BLE001
                    continue
                target = data.get("target")
                if target in plan_safeties and isinstance(data.get("safety"), dict):
                    if canonical_json(data["safety"]) != canonical_json(plan_safeties[target]):
                        r.err(f"{vd.name}: verify.json.safety 与 plan.md 安全包络不一致（safety 漂移，不静默改写）")
                # target_kind 与方案一致
                for p in (plans_dir.glob("*/state.json") if plans_dir.is_dir() else []):
                    try:
                        st = json.loads(p.read_text(encoding="utf-8"))
                    except Exception:  # noqa: BLE001
                        continue
                    if isinstance(st, dict) and st.get("target") == target and st.get("target_kind") != data.get("target_kind"):
                        r.err(f"{vd.name}: target_kind {data.get('target_kind')!r} 与方案 {p.parent.name} 的 {st.get('target_kind')!r} 不一致")
    else:
        r.warn("项目没有 .agents/skills/verify-* 目录")
    if not (agents / ".gitignore").is_file():
        r.warn("项目缺少 .agents/.gitignore")
    if r.ok:
        r.note(f"项目 {project_root}: .agents 结构、state.json、plan.md 安全包络、verify 技能通过")
    return r


# ---------------------------------------------------------------- CLI

def render(result: Result, as_json: bool) -> str:
    if as_json:
        return json.dumps({"ok": result.ok, "errors": result.errors, "warnings": result.warnings, "info": result.info},
                          ensure_ascii=False, indent=2)
    lines = []
    for e in result.errors:
        lines.append(f"FAIL {e}")
    for w in result.warnings:
        lines.append(f"WARN {w}")
    for n in result.info:
        lines.append(f"PASS {n}")
    lines.append(f"结果：{'通过' if result.ok else '未通过'}（FAIL {len(result.errors)}，WARN {len(result.warnings)}）")
    return "\n".join(lines)


def default_repo_root() -> Path:
    """仓库里返回仓库根，装好的插件返回插件目录。

    安装目录的名字不固定：Antigravity 是 config/plugins/embstack，和仓库布局同名；
    Claude Code 与 Codex 的缓存用版本号命名。所以看有没有仓库级文件，不看目录名。
    """
    plugin = Path(__file__).resolve().parent.parent
    if not (plugin / "skills").is_dir():
        return Path.cwd()
    repo = plugin.parent.parent
    if is_repo_layout(repo) and any((repo / rel).is_file() for rel in REQUIRED_REPO_FILES):
        return repo
    return plugin


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="emb_stack 静态校验器")
    ap.add_argument("--root", help="仓库根（默认从脚本位置推断）")
    ap.add_argument("--project", help="校验项目的 .agents/ 目录")
    ap.add_argument("--verify", help="校验一份 verify-<target> 目录")
    ap.add_argument("--json", action="store_true", help="输出 JSON")
    args = ap.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # 管道里统一输出 UTF-8，不受 Windows 代码页影响
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    if args.verify:
        result = check_verify_dir(Path(args.verify))
    elif args.project:
        result = check_project(Path(args.project))
    else:
        repo_root = Path(args.root).resolve() if args.root else default_repo_root()
        result = check_plugin(repo_root)
    print(render(result, args.json))
    return 0 if result.ok else 1


if __name__ == "__main__":
    sys.exit(main())
