#!/usr/bin/env python3
"""emb_stack PreToolUse guard: decision core plus the Claude Code entry.

The decision core (resolve_scope, evaluate_command, evaluate_mcp) knows nothing
about a harness.  Each harness has a thin entry that translates its hook
protocol: evaluate_payload/main here for Claude Code, guard_antigravity.py for
Antigravity.

Claude Code: invoked by hooks/guard.sh with the hook JSON on stdin:
    {"session_id": "...", "tool_name": "Bash" | "PowerShell" | "mcp__server__tool",
     "tool_input": {...}, "cwd": "..."}

Exit codes follow the Claude Code PreToolUse hook protocol:
    0  allow (any warning goes to stderr)
    2  deny (stderr text is the reason shown to Claude)
    3  internal error (guard.sh falls back to a raw tool-family match)

Scope (shared with MCP guard and compact_reminder.py):
    project marker   : <root>/.agents/plans/ OR .agents/skills/verify-* OR .agents/contracts/
    session marker   : <root>/.agents/local/sessions/<session_id>.json  (one file per session)
    enforce iff project marker exists AND (session marker matches this session or a
    child session, OR there is no session id at all -> project marker decides).
    Projects/sessions outside emb_stack are never intercepted.

This guard prevents accidents; it is not a security boundary.  It resolves direct
commands, common wrappers, known flashing/debug tool families and a shallow scan of
script files, and cannot guarantee interception of arbitrary indirect invocations.
"""
from __future__ import annotations

import base64
import glob
import hashlib
import json
import os
import re
import sys
from pathlib import Path

PLUGIN_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_RUN_TOOL = (PLUGIN_ROOT / "scripts" / "run_tool.py").resolve()

# Subcommands of the plugin-side run_tool.py that do not touch a board.
# --confirm-link is the canonical name; --confirm-probe (with --probe-sn) is
# kept as a compatibility alias.
PLUGIN_CONTRACT_FLAGS = {
    "--create", "--confirm-link", "--confirm-probe", "--set-bench", "--revoke", "--archive",
}
# Value-taking flags of run_tool.py (used to tell values apart from positionals).
RUN_TOOL_VALUE_FLAGS = {
    "--project-root", "--slug", "--session-id", "--target", "--target-kind",
    "--approval-words", "--probe-sn", "--link-id", "--power", "--actuators",
    "--note", "--action-id", "--params", "--user-words", "--reason", "--wait", "--timeout",
}
PLUGIN_HELP_FLAGS = {"--help", "-h", "--version"}
# Flags that drive board-level / non-contract behavior; never allowed with the plugin copy.
PLUGIN_BOARD_FLAGS = {
    "--run", "--bind-identity", "--rebind", "--log-low-hazard",
    "--authorize-irreversible", "--action", "--execute", "--irreversible",
}

MAX_DEPTH = 8

SESSION_ENV_VARS = (
    "CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID",
    "ANTIGRAVITY_ROOT_CONVERSATION_ID", "ANTIGRAVITY_CONVERSATION_ID",
    "CODEX_SESSION_ID",
)

# ---------------------------------------------------------------------------
# Scope
# ---------------------------------------------------------------------------


def _has_project_marker(root: Path) -> bool:
    agents = root / ".agents"
    if not agents.is_dir():
        return False
    if (agents / "plans").is_dir():
        return True
    if (agents / "contracts").is_dir():
        return True
    skills = agents / "skills"
    if skills.is_dir():
        for child in skills.iterdir():
            if child.is_dir() and child.name.startswith("verify-"):
                return True
    return False


def find_project_root(cwd: str | os.PathLike | None) -> Path | None:
    if not cwd:
        return None
    try:
        p = Path(cwd).resolve()
    except OSError:
        p = Path(cwd)
    for cand in [p, *p.parents]:
        try:
            if _has_project_marker(cand):
                return cand
        except OSError:
            continue
    return None


def _load_json(path: Path):
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            return json.load(fh)
    except Exception:
        return None


def session_marker_matches(root: Path, session_id: str | None, env: dict) -> bool:
    """True if the session (or one of its parent/child relations) has a marker."""
    if not session_id:
        return True  # no session id at all -> project marker decides
    sessions_dir = root / ".agents" / "local" / "sessions"
    candidates = [session_id]
    # One harness can start another one's CLI as an external subagent; the child
    # inherits the parent's variables and stays under the parent's marker.
    for var in SESSION_ENV_VARS:
        val = env.get(var)
        if val:
            candidates.append(val)
    for c in candidates:
        if (sessions_dir / f"{c}.json").is_file():
            return True
    if not sessions_dir.is_dir():
        return False
    try:
        files = list(sessions_dir.glob("*.json"))
    except OSError:
        return False
    for f in files:
        data = _load_json(f)
        if not isinstance(data, dict):
            continue
        children = data.get("child_sessions") or []
        if isinstance(children, str):
            children = [children]
        try:
            if session_id in children:
                return True
        except TypeError:
            pass
        if data.get("session_id") == session_id:
            return True
    return False


def resolve_scope(cwd: str | os.PathLike | None, session_id: str | None, env: dict):
    """Return (project_root, in_scope)."""
    root = find_project_root(cwd)
    if root is None:
        return None, False
    return root, session_marker_matches(root, session_id, env)


# The skills run this name as a plain command to find out whether the guard is alive:
# denied means it is, "command not found" means the hook never ran (not trusted, no
# Python, plugin disabled).  It is denied everywhere, also outside embstack projects.
SELFTEST_COMMAND = "embstack-guard-selftest"
_SELFTEST_RE = re.compile(r"\s*" + re.escape(SELFTEST_COMMAND) + r"(?![\w.-])")


def selftest_decision(command, in_scope: bool):
    """Decision for the self-test command, or None for any other command."""
    if not isinstance(command, str) or not _SELFTEST_RE.match(command):
        return None
    if in_scope:
        return deny("emb_stack 守卫自测通过：守卫已生效，本会话在保护范围内。")
    return deny("emb_stack 守卫自测：守卫已生效，但本会话不在保护范围内（项目里没有本会话的会话标记），"
                "烧录命令现在不会被拦。用 preflight.py start 写好会话标记后再测。")


# ---------------------------------------------------------------------------
# verify.json helpers
# ---------------------------------------------------------------------------


def iter_verify_json(root: Path):
    for path in sorted(glob.glob(str(root / ".agents" / "skills" / "verify-*" / "verify.json"))):
        data = _load_json(Path(path))
        if isinstance(data, dict):
            yield Path(path), data


def _extract_mcp_readonly(data: dict):
    val = data.get("mcp_readonly")
    if isinstance(val, dict):
        val = val.get("tools") or val.get("allow") or []
    out = []
    if isinstance(val, list):
        for item in val:
            if isinstance(item, str):
                out.append(item)
            elif isinstance(item, dict):
                for key in ("tool", "tool_name", "name", "id"):
                    if isinstance(item.get(key), str):
                        out.append(item[key])
                        break
    return out


def collect_mcp_whitelist(root: Path):
    """Return (has_verify, set_of_allowed_names)."""
    names = set()
    has_verify = False
    for _path, data in iter_verify_json(root):
        has_verify = True
        for n in _extract_mcp_readonly(data):
            names.add(n)
            names.add(n.lower())
    return has_verify, names


def collect_block_devices(root: Path):
    devices = []
    for _path, data in iter_verify_json(root):
        cands = []
        safety = data.get("safety")
        if isinstance(safety, dict):
            tgt = safety.get("target")
            if isinstance(tgt, dict):
                cands.append(tgt.get("block_device"))
        tgt = data.get("target")
        if isinstance(tgt, dict):
            cands.append(tgt.get("block_device"))
        for c in cands:
            if isinstance(c, str) and c.strip():
                devices.append(c.strip())
            elif isinstance(c, list):
                devices.extend(str(x).strip() for x in c if str(x).strip())
    return devices


def _norm_dev(p: str) -> str:
    return p.strip().strip('"').strip("'").replace("\\", "/").lower()


def _is_device_path(p: str) -> bool:
    raw = p.strip().strip('"').strip("'")
    if raw.startswith("/dev/"):
        return True
    if re.match(r"^\\\\\.\\", raw):  # \\.\PhysicalDriveN, \\.\COMx, ...
        return True
    if re.match(r"^\\\\\?\\", raw):  # \\?\...
        return True
    if raw.startswith("//./"):
        return True
    return False


# ---------------------------------------------------------------------------
# Command tokenization
# ---------------------------------------------------------------------------

_SEP_CHARS = {";", "\n"}
_QUOTES = {"'", '"'}


def split_segments(command: str) -> list[str]:
    """Split a shell-ish command string on ; && || | & newline outside quotes."""
    segs = []
    buf = []
    i = 0
    n = len(command)
    quote = None
    while i < n:
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n:
                buf.append(command[i + 1])
                i += 1
            i += 1
            continue
        if ch in _QUOTES:
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "\\" and i + 1 < n and command[i + 1] in " \t\"'":
            # escaped whitespace/quote: keep both
            buf.append(ch)
            buf.append(command[i + 1])
            i += 2
            continue
        if ch in _SEP_CHARS:
            segs.append("".join(buf))
            buf = []
            i += 1
            continue
        if ch in "|&":
            prev = command[i - 1] if i > 0 else ""
            if ch == "&" and prev in "<>":
                # redirection like 2>&1 or <&0
                buf.append(ch)
                i += 1
                continue
            if ch == "|" and i + 1 < n and command[i + 1] == "|":
                segs.append("".join(buf))
                buf = []
                i += 2
                continue
            if ch == "&" and i + 1 < n and command[i + 1] == "&":
                segs.append("".join(buf))
                buf = []
                i += 2
                continue
            segs.append("".join(buf))
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        segs.append("".join(buf))
    return [s.strip() for s in segs if s.strip()]


def tokenize(segment: str) -> list[str]:
    tokens = []
    buf = []
    quote = None
    have = False
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if quote:
            if ch == quote:
                quote = None
            elif ch == "\\" and quote == '"' and i + 1 < n and segment[i + 1] in '"\\$`':
                buf.append(segment[i + 1])
                i += 1
            else:
                buf.append(ch)
            i += 1
            continue
        if ch in _QUOTES:
            quote = ch
            have = True
            i += 1
            continue
        if ch.isspace():
            if have:
                tokens.append("".join(buf))
                buf = []
                have = False
            i += 1
            continue
        if ch == "\\" and i + 1 < n and segment[i + 1] in " \t\"'":
            buf.append(segment[i + 1])
            have = True
            i += 2
            continue
        buf.append(ch)
        have = True
        i += 1
    if have:
        tokens.append("".join(buf))
    return tokens


# ---------------------------------------------------------------------------
# Decision type
# ---------------------------------------------------------------------------


class Decision:
    __slots__ = ("code", "message")

    def __init__(self, code: int, message: str = ""):
        self.code = code
        self.message = message

    def __repr__(self):
        return f"Decision({self.code!r}, {self.message!r})"


ALLOW = Decision(0, "")


def deny(msg: str) -> Decision:
    return Decision(2, msg)


# ---------------------------------------------------------------------------
# Tool families
# ---------------------------------------------------------------------------

RUN_TOOL_MENTION = "run_tool.py"


def _base(tok: str) -> str:
    t = tok.strip().strip('"').strip("'")
    t = t.replace("\\", "/")
    base = t.rsplit("/", 1)[-1]
    low = base.lower()
    if low.endswith(".exe"):
        low = low[:-4]
    return low


def _strip_opts(args: list[str]):
    """Split args into (flags, positionals), skipping values of known value flags? Simple."""
    flags = [a for a in args if a.startswith("-") or (os.name == "nt" and a.startswith("/"))]
    pos = [a for a in args if not (a.startswith("-") or (os.name == "nt" and a.startswith("/")))]
    return flags, pos


_VERSION_HELP = {"--version", "-version", "-v", "--help", "-h", "-?"}


def _only_version_help(args: list[str]) -> bool:
    if not args:
        return False
    return all(a in _VERSION_HELP for a in args)


# Tool spec: base -> function(args) returning Decision.
def _ro_check(args, allowed_flags_ok=True):
    if _only_version_help(args):
        return ALLOW
    return None


def _decide_openocd(args):
    if _only_version_help(args):
        return ALLOW
    return deny("openocd 属于烧录/调试工具族，必须通过 run_tool.py 登记的 verify 动作执行（仅 --version/--help 可直用）。")


def _decide_pyocd(args):
    flags, pos = _strip_opts(args)
    if _only_version_help(args):
        return ALLOW
    if pos and pos[0].lower() in ("list", "version", "help", "info"):
        return ALLOW
    return deny("pyocd 属于烧录/调试工具族，必须通过 run_tool.py 执行（仅 list/--version/--help 可直用）。")


def _decide_probe_rs(args):
    flags, pos = _strip_opts(args)
    if _only_version_help(args):
        return ALLOW
    if pos and pos[0].lower() in ("list", "info", "chip"):
        return ALLOW
    return deny("probe-rs 属于烧录/调试工具族，必须通过 run_tool.py 执行（仅 list/--version/--help 可直用）。")


def _decide_jlink(args):
    if _only_version_help(args):
        return ALLOW
    return deny("JLink 系列属于烧录/调试工具族，必须通过 run_tool.py 执行（仅帮助参数可直用）。")


def _decide_nrfjprog(args):
    flags, pos = _strip_opts(args)
    if all(a in ("--ids", "--version", "--help", "-h", "-?") for a in args) and args:
        return ALLOW
    return deny("nrfjprog 属于烧录/调试工具族，必须通过 run_tool.py 执行。")


def _decide_stm32_cli(args):
    flags, pos = _strip_opts(args)
    allow = {"--version", "--help", "-h", "-l", "--list"}
    if args and all(a.lower() in allow for a in args):
        return ALLOW
    return deny("STM32_Programmer_CLI 属于烧录/调试工具族，必须通过 run_tool.py 执行。")


def _decide_version_only(name):
    def _f(args):
        if _only_version_help(args):
            return ALLOW
        return deny(f"{name} 属于烧录/调试工具族，必须通过 run_tool.py 执行（仅 --version/--help 可直用）。")

    return _f


def _decide_st_info(args):
    if args and all(a in ("--probe", "--version", "--help", "-h") for a in args):
        return ALLOW
    return deny("st-info 仅 --probe 查询可直用。")


def _decide_idf(args):
    flags, pos = _strip_opts(args)
    blocked = {"flash", "erase-flash", "app-flash", "erase", "erase-otp", "efuse", "bootloader-flash", "partition-table-flash"}
    if _only_version_help(args):
        return ALLOW
    if pos and pos[0].lower() in blocked:
        return deny("idf.py flash/erase 属于烧录工具族，必须通过 run_tool.py 执行。")
    return ALLOW


def _decide_dfu_util(args):
    if args and all(a in ("-l", "--list", "-V", "--version", "--help", "-h", "-?") for a in args):
        return ALLOW
    return deny("dfu-util 属于烧录工具族，必须通过 run_tool.py 执行（仅 -l/--version/--help 可直用）。")


def _decide_west(args):
    flags, pos = _strip_opts(args)
    blocked = {"flash", "debug", "debugserver", "erase"}
    if pos and pos[0].lower() in blocked:
        return deny("west flash/debug/erase 属于烧录/调试工具族，必须通过 run_tool.py 执行。")
    return ALLOW


def _decide_fwupd(args):
    return deny("fwupd 属于烧录工具族，必须通过 run_tool.py 执行。")


def _decide_hpm(args):
    low = [a.lower() for a in args]
    if _only_version_help(args):
        return ALLOW
    readonly_words = ("list", "doctor", "get", "query", "check", "discover", "info", "version")
    if low:
        for a in low:
            if a.startswith("-"):
                continue
            if a in readonly_words:
                return ALLOW
            break
    return deny("HPM 烧录/调试工具族必须通过 run_tool.py 执行（仅只读查询/--version/--help 可直用）。")


TOOL_SPECS = {
    "openocd": _decide_openocd,
    "pyocd": _decide_pyocd,
    "probe-rs": _decide_probe_rs,
    "jlinkexe": _decide_jlink,
    "jlink": _decide_jlink,
    "jlinkgdbserver": _decide_jlink,
    "jlinkgdbservercl": _decide_jlink,
    "jlinkgdbservercl.exe": _decide_jlink,
    "jlinkrttclient": _decide_jlink,
    "jlinkswoviewer": _decide_jlink,
    "jlinkremoteupdate": _decide_jlink,
    "jflash": _decide_jlink,
    "jflashlite": _decide_jlink,
    "nrfjprog": _decide_nrfjprog,
    "stm32_programmer_cli": _decide_stm32_cli,
    "stm32_programmer": _decide_stm32_cli,
    "st-flash": _decide_version_only("st-flash"),
    "st-info": _decide_st_info,
    "stm32flash": _decide_version_only("stm32flash"),
    "esptool": _decide_version_only("esptool"),
    "esptool.py": _decide_version_only("esptool.py"),
    "idf.py": _decide_idf,
    "avrdude": _decide_version_only("avrdude"),
    "bossac": _decide_version_only("bossac"),
    "dfu-util": _decide_dfu_util,
    "dfu-programmer": _decide_version_only("dfu-programmer"),
    "flashrom": _decide_version_only("flashrom"),
    "gdb": _decide_version_only("gdb"),
    "gdb-multiarch": _decide_version_only("gdb"),
    "arm-none-eabi-gdb": _decide_version_only("gdb"),
    "riscv32-unknown-elf-gdb": _decide_version_only("gdb"),
    "west": _decide_west,
    "nrfutil": _decide_version_only("nrfutil"),
    "lpc21isp": _decide_version_only("lpc21isp"),
    "edbg": _decide_version_only("edbg"),
}

HPM_TOOL_RE = re.compile(r"^hpm[-_].*(mfg|isp|program|flash|prog|download)", re.I)


def classify_tool(base: str):
    if base in TOOL_SPECS:
        return TOOL_SPECS[base]
    if HPM_TOOL_RE.match(base):
        return _decide_hpm
    return None


# ---------------------------------------------------------------------------
# Raw / shallow script scan patterns
# ---------------------------------------------------------------------------

SHALLOW_RE = re.compile(
    r"\b(?:openocd|pyocd|probe-rs|jlink\w*|nrfjprog|stm32_programmer_cli|st-flash|stm32flash|st-info|esptool|idf\.py|avrdude|bossac|dfu-util|dfu-programmer|flashrom|gdb|gdb-multiarch|fastboot)\b"
    r"|\bhpm[-_][a-z0-9_-]*(?:mfg|isp|program|flash)[a-z0-9_-]*\b"
    r"|\bmake\s+(?:flash|burn|program|erase)\b"
    r"|\bwest\s+(?:flash|debug|debugserver|erase)\b"
    r"|\bdd\b[^\n]*\bof=\s*[\"']?(?:/dev/|\\\\\.\\)"
    r"|\badb[^\n]*\b(?:shell|sideload|push|reboot|install)\b",
    re.I,
)

SCRIPT_NAME_RE = re.compile(r"(flash|burn|program|erase|jlink|openocd|esptool|stlink|st-flash|nrfjprog|dfu)", re.I)

WRAPPER_PREFIXES = {"sudo", "doas", "env", "time", "nohup", "exec", "command", "builtin", "stdbuf", "timeout", "nice", "ionice", "setsid", "call", "eval", "xargs"}


# ---------------------------------------------------------------------------
# Context
# ---------------------------------------------------------------------------


class Ctx:
    def __init__(self, root: Path, cwd: Path):
        self.root = root
        self.cwd = cwd


def _resolve_path(raw: str, ctx: Ctx) -> Path | None:
    p = raw.strip().strip('"').strip("'")
    if not p or "://" in p:
        return None
    if p.lower().startswith(("cmd", "powershell", "pwsh", "/c", "-c")):
        return None
    cand = Path(p)
    if cand.is_absolute():
        return cand
    return (ctx.cwd / cand)


def shallow_scan_file(path: Path, depth: int, ctx: Ctx):
    """Return Decision deny if the script contents mention a flashing/debug tool, else None."""
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        if size > 4 * 1024 * 1024:
            return None
        with open(path, "rb") as fh:
            data = fh.read(262144)
        text = data.decode("utf-8", errors="ignore")
    except OSError:
        return None
    m = SHALLOW_RE.search(text)
    if m:
        return deny(f"脚本浅层扫描：{path} 中出现 '{m.group(0).strip()}'（烧录/调试工具族），必须通过 run_tool.py 执行。")
    return None


def raw_scan_text(text: str, origin: str):
    m = SHALLOW_RE.search(text)
    if m:
        return deny(f"{origin} 中出现 '{m.group(0).strip()}'（烧录/调试工具族），必须通过 run_tool.py 执行。")
    return ALLOW


# ---------------------------------------------------------------------------
# run_tool.py handling
# ---------------------------------------------------------------------------


def _sha256_file(path: Path) -> str | None:
    try:
        h = hashlib.sha256()
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(65536), b""):
                h.update(chunk)
        return h.hexdigest()
    except OSError:
        return None


def _same_path(a: Path, b: Path) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def handle_run_tool(raw_path: str, args: list[str], ctx: Ctx):
    path = _resolve_path(raw_path, ctx)
    if path is None:
        return deny("无法解析 run_tool.py 路径，拒绝执行。")

    # Plugin copy: contract subcommands only.
    if _same_path(path, PLUGIN_RUN_TOOL):
        raw_flags = [a.split("=", 1)[0] for a in args if a.startswith("-")]
        bad = [f for f in raw_flags if f in PLUGIN_BOARD_FLAGS]
        if bad:
            return deny(
                "插件目录的 run_tool.py 只允许不碰板的合同子命令"
                "（--create/--confirm-link（兼容 --confirm-probe）/--set-bench/--revoke/--archive），"
                f"拒绝板级/合同外参数：{' '.join(bad)}。板级动作必须使用项目 verify-<target> 里哈希匹配的 run_tool.py。"
            )
        # Positionals (e.g. `run <action_id>`) always mean a board action.
        pos = []
        idx = 0
        while idx < len(args):
            a = args[idx]
            if a.split("=", 1)[0] in RUN_TOOL_VALUE_FLAGS and "=" not in a:
                idx += 2
                continue
            if a.startswith("-"):
                idx += 1
                continue
            pos.append(a)
            idx += 1
        if pos:
            return deny(
                "插件目录的 run_tool.py 只允许不碰板的合同子命令，"
                f"拒绝位置参数/板级动作：{' '.join(pos)}。板级动作必须使用项目 verify-<target> 里哈希匹配的 run_tool.py。"
            )
        if not any(f in PLUGIN_CONTRACT_FLAGS for f in raw_flags):
            return deny(
                "插件目录的 run_tool.py 需带合同子命令"
                "（--create/--confirm-link（兼容 --confirm-probe）/--set-bench/--revoke/--archive）之一。"
            )
        return ALLOW

    # Project copy: <root>/.agents/skills/verify-*/scripts/run_tool.py with hash match.
    try:
        rp = os.path.normcase(os.path.realpath(str(path)))
    except OSError:
        rp = os.path.normcase(str(path))
    skills_dir = os.path.normcase(os.path.realpath(str(ctx.root / ".agents" / "skills")))
    parts = rp.split(os.sep)
    ok_location = False
    verify_dir = None
    if rp.startswith(skills_dir + os.sep):
        rel = rp[len(skills_dir) + 1 :].split(os.sep)
        # verify-<target>/scripts/run_tool.py
        if len(rel) == 3 and rel[0].startswith("verify-") and rel[1] == "scripts" and rel[2] == "run_tool.py":
            ok_location = True
            verify_dir = ctx.root / ".agents" / "skills" / rel[0]
    if not ok_location:
        return deny("run_tool.py 只允许运行 <项目根>/.agents/skills/verify-*/scripts/run_tool.py 或插件目录的合同子命令，拒绝执行。")

    vjson = verify_dir / "verify.json"
    data = _load_json(vjson)
    if not isinstance(data, dict):
        return deny(f"run_tool.py 所在 verify 技能缺少可读的 verify.json（{vjson}），拒绝执行。")
    expected = data.get("tool_sha256")
    if not isinstance(expected, str) or not expected.strip():
        return deny("verify.json 缺少 tool_sha256，无法验证 run_tool.py 哈希，拒绝执行。")
    actual = _sha256_file(path)
    if actual is None or actual.lower() != expected.strip().lower():
        return deny(
            "run_tool.py 哈希与 verify.json.tool_sha256 不匹配（硬阻断），请先运行 maintain-verification-skill 重绑哈希。"
        )
    return ALLOW


# ---------------------------------------------------------------------------
# dd / adb / fastboot
# ---------------------------------------------------------------------------


def decide_dd(args: list[str], ctx: Ctx):
    of_val = None
    for a in args:
        if a.startswith("of="):
            of_val = a[3:]
    if of_val is None:
        return ALLOW  # writes stdout
    if not _is_device_path(of_val):
        return ALLOW  # regular file target (even if not existing yet)
    devices = collect_block_devices(ctx.root)
    norm_of = _norm_dev(of_val)
    for d in devices:
        nd = _norm_dev(d)
        if nd and (norm_of == nd or norm_of.startswith(nd + "/") or norm_of.startswith(nd) and len(norm_of) > len(nd) and norm_of[len(nd)].isdigit()):
            return deny(
                f"dd 写入目标块设备 {of_val}（本项目的目标块设备）；对目标块设备的写入必须走 run_tool.py 登记的动作。"
            )
    return deny(
        f"警告：dd 写入设备/块设备路径 {of_val}，而且它不是本项目 verify 登记的 target block_device；"
        "对任何块设备的直接写入都被拦截，请改用已登记的动作或人工操作。"
    )


def decide_adb(args: list[str]):
    # skip global options: -s serial, -d, -e, -t id, -H host, -P port
    i = 0
    value_opts = {"-s", "-t", "-H", "-P", "-L"}
    while i < len(args):
        a = args[i]
        if a in value_opts:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        break
    if i >= len(args):
        return ALLOW
    sub = args[i].lower()
    readonly = {"devices", "logcat", "get-state", "version", "help"}
    if sub in readonly:
        return ALLOW
    return deny(
        f"adb {sub} 会改变设备/板子状态，必须通过 run_tool.py 登记的 verify 动作执行（只放行 adb devices/logcat/get-state/version/help）。"
    )


def decide_fastboot(args: list[str]):
    i = 0
    value_opts = {"-s", "-S", "-b", "-c", "-i", "-n", "-v", "--set-active"}
    while i < len(args):
        a = args[i]
        if a in value_opts and a != "--set-active":
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        break
    if i >= len(args):
        return ALLOW
    sub = args[i].lower()
    readonly = {"devices", "getvar", "version", "help", "--version", "--help"}
    if sub in readonly:
        return ALLOW
    return deny(
        f"fastboot {sub} 会改变板子/存储状态，必须通过 run_tool.py 登记的 verify 动作执行（只放行 fastboot devices/getvar/--version/--help）。"
    )


# ---------------------------------------------------------------------------
# Command analysis
# ---------------------------------------------------------------------------


def _is_env_assign(tok: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tok))


def _extract_substitutions(raw: str) -> list[str]:
    out = []
    for m in re.finditer(r"\$\(([^()]*)\)", raw):
        out.append(m.group(1))
    for m in re.finditer(r"`([^`]*)`", raw):
        out.append(m.group(1))
    return out


def scan_string(raw: str, ctx: Ctx, depth: int) -> Decision:
    """Analyze a shell-ish command string."""
    if depth > MAX_DEPTH:
        return deny("命令嵌套层数过深，无法可靠判定，按保守策略拦截。")
    for sub in _extract_substitutions(raw):
        d = scan_string(sub, ctx, depth + 1)
        if d.code == 2:
            return d
    for seg in split_segments(raw):
        d = analyze_segment(seg, ctx, depth)
        if d.code == 2:
            return d
    return ALLOW


def analyze_segment(seg: str, ctx: Ctx, depth: int) -> Decision:
    tokens = tokenize(seg)
    if not tokens:
        return ALLOW
    return analyze_tokens(tokens, ctx, depth, raw=seg)


def analyze_tokens(tokens: list[str], ctx: Ctx, depth: int, raw: str | None = None) -> Decision:
    if depth > MAX_DEPTH:
        return deny("命令嵌套层数过深，无法可靠判定，按保守策略拦截。")
    toks = list(tokens)

    # Strip leading env assignments and wrapper prefixes.
    while toks:
        t = toks[0]
        low = t.lower()
        if _is_env_assign(t):
            toks = toks[1:]
            continue
        base0 = _base(t)
        if base0 in ("sudo", "doas", "env", "time", "nohup", "exec", "command", "builtin", "stdbuf", "setsid", "nice", "ionice"):
            toks = toks[1:]
            while toks and toks[0].startswith("-"):
                opt = toks[0]
                toks = toks[1:]
                if base0 == "env" and toks and _is_env_assign(toks[0]):
                    toks = toks[1:]
                if opt in ("-u", "-g", "-n", "-o", "-C", "-i") and toks and not toks[0].startswith("-"):
                    toks = toks[1:]
            continue
        if base0 == "timeout":
            toks = toks[1:]
            while toks and toks[0].startswith("-"):
                opt = toks[0]
                toks = toks[1:]
                if opt in ("-k", "-s") and toks:
                    toks = toks[1:]
            if toks:
                toks = toks[1:]  # duration
            continue
        break

    if not toks:
        return ALLOW

    cmd = toks[0]
    base = _base(cmd)
    args = toks[1:]

    # Wrappers / shells -----------------------------------------------------
    if base in ("sh", "bash", "zsh", "dash", "ksh", "ash", "busybox"):
        if base == "busybox" and args:
            # busybox <applet> ...
            return analyze_tokens(args, ctx, depth + 1)
        # look for -c / -lc / -ec / ...
        for idx, a in enumerate(args):
            if a.startswith("-") and not a.startswith("--") and "c" in a[1:]:
                script = " ".join(args[idx + 1 :])
                return scan_string(script, ctx, depth + 1)
            if not a.startswith("-"):
                # bash script.sh [args]
                return _run_script_file(a, args[idx + 1 :], ctx, depth)
        if depth > 0:
            return ALLOW
        return ALLOW

    if base in ("powershell", "pwsh", "powershell_ise"):
        return _analyze_powershell(args, ctx, depth)

    if base == "cmd":
        low_args = [a.lower() for a in args]
        for idx, a in enumerate(low_args):
            if a in ("/c", "/k"):
                script = " ".join(args[idx + 1 :])
                # may be a .bat/.cmd file path
                d = scan_string(script, ctx, depth + 1)
                if d.code == 2:
                    return d
                return ALLOW
        # cmd /c not found: check for script file
        for a in args:
            if a.lower().endswith((".bat", ".cmd")):
                return _run_script_file(a, [], ctx, depth)
        return ALLOW

    if base in ("xargs",):
        rest = list(args)
        value_opts = {"-I", "-n", "-P", "-L", "-d", "-E", "-s", "-a", "-i"}
        while rest and rest[0].startswith("-"):
            opt = rest[0]
            rest = rest[1:]
            if opt in value_opts and rest:
                rest = rest[1:]
        # xargs with no command defaults to echo (allow); with command -> analyze.
        if rest:
            return analyze_tokens(rest, ctx, depth + 1)
        return ALLOW

    if base == "eval":
        return scan_string(" ".join(args), ctx, depth + 1)

    if base in ("call",):
        if args:
            return analyze_tokens(args, ctx, depth + 1)
        return ALLOW

    # Build tools -----------------------------------------------------------
    if base in ("make", "gmake", "mingw32-make", "nmake"):
        return _analyze_make(args, ctx, depth)

    if base == "ninja":
        flags, pos = _strip_opts(args)
        for p in pos:
            if p.lower() in ("flash", "burn", "program", "erase", "download", "dfu"):
                return deny(f"ninja {p} 属于烧录目标，必须通过 run_tool.py 执行。")
        return ALLOW

    if base == "cmake":
        low = [a.lower() for a in args]
        if "--target" in low:
            idx = low.index("--target")
            if idx + 1 < len(low) and low[idx + 1] in ("flash", "burn", "program", "erase", "download"):
                return deny("cmake --target flash 属于烧录目标，必须通过 run_tool.py 执行。")
        return ALLOW

    if base == "cargo":
        pos = [a.lower() for a in args if not a.startswith("-")]
        if pos and pos[0] in ("flash", "embed"):
            return deny("cargo flash/embed 属于烧录工具族，必须通过 run_tool.py 执行。")
        return ALLOW

    # Python launcher ---------------------------------------------------------
    if base in ("python", "python3", "python2", "py", "pyw", "python.exe"):
        return _analyze_python(args, ctx, depth)

    # Direct script / run_tool -------------------------------------------------
    if base == "run_tool.py" or base == "run_tool":
        return handle_run_tool(cmd, args, ctx)

    if base.endswith((".bat", ".cmd")):
        return _run_script_file(cmd, args, ctx, depth)

    # Known tool families (checked before generic .py/.sh handling, e.g. idf.py, esptool.py)
    if not base.endswith((".sh", ".ps1")) or classify_tool(base) is not None:
        spec_early = classify_tool(base)
        if spec_early is not None:
            return spec_early(args)

    if "/" in cmd.replace("\\", "/") or base.endswith((".sh", ".py", ".ps1")):
        d = _run_script_file(cmd, args, ctx, depth)
        if d.code == 2:
            return d
        # fall through: still inspect the base name as a tool
        if base.endswith((".sh", ".py", ".ps1")):
            if SCRIPT_NAME_RE.search(base) and not _only_version_help(args):
                # e.g. ./flash.sh with no recognizable content
                return deny(f"直接运行疑似烧录/调试脚本 {cmd}，必须通过 run_tool.py 执行。")
            return ALLOW

    # dd / adb / fastboot ------------------------------------------------------
    if base == "dd":
        return decide_dd(args, ctx)
    if base in ("adb", "adb.exe"):
        return decide_adb(args)
    if base == "fastboot":
        return decide_fastboot(args)

    # Known tool families -------------------------------------------------------
    spec = classify_tool(base)
    if spec is not None:
        return spec(args)

    return ALLOW


def _run_script_file(raw_path: str, args: list[str], ctx: Ctx, depth: int) -> Decision:
    path = _resolve_path(raw_path, ctx)
    if path is not None:
        base = _base(str(path))
        if base == "run_tool.py":
            return handle_run_tool(raw_path, args, ctx)
        d = shallow_scan_file(path, depth, ctx)
        if d is not None and d.code == 2:
            return d
    if SCRIPT_NAME_RE.search(_base(raw_path)) and not _only_version_help(args):
        return deny(f"运行疑似烧录/调试脚本 {raw_path}，必须通过 run_tool.py 执行。")
    return ALLOW


def _analyze_powershell(args: list[str], ctx: Ctx, depth: int) -> Decision:
    low = [a.lower() for a in args]
    for idx, a in enumerate(low):
        if a in ("-command", "-c", "/command"):
            script = " ".join(args[idx + 1 :])
            d = scan_string(script, ctx, depth + 1)
            if d.code == 2:
                return d
            d2 = raw_scan_text(script, "powershell -Command")
            if d2.code == 2:
                return d2
            return ALLOW
        if a in ("-encodedcommand", "-enc", "-e", "-ec"):
            if idx + 1 < len(low):
                try:
                    decoded = base64.b64decode(args[idx + 1]).decode("utf-16-le", errors="ignore")
                except Exception:
                    return deny("powershell -EncodedCommand 无法解码，按保守策略拦截。")
                d = scan_string(decoded, ctx, depth + 1)
                if d.code == 2:
                    return d
                d2 = raw_scan_text(decoded, "powershell -EncodedCommand")
                if d2.code == 2:
                    return d2
                return ALLOW
            return deny("powershell -EncodedCommand 缺少参数，拦截。")
        if a in ("-file", "-f"):
            if idx + 1 < len(args):
                return _run_script_file(args[idx + 1], args[idx + 2 :], ctx, depth)
    # No -Command: inspect whole arg string shallowly
    joined = " ".join(args)
    d2 = raw_scan_text(joined, "powershell")
    if d2.code == 2:
        return d2
    return ALLOW


# ---------------------------------------------------------------------------
# PowerShell command strings
# ---------------------------------------------------------------------------

_PS_ASSIGN = {"=", "+=", "-=", "*=", "/=", "??="}
_PS_START_PROCESS = {"start-process", "saps", "start"}
_PS_INVOKE_EXPRESSION = {"invoke-expression", "iex"}


class _PsCommand:
    """One command position: tokens are (text, was_quoted)."""

    __slots__ = ("called", "tokens")

    def __init__(self, called: bool, tokens: list):
        self.called = called  # preceded by the call operator `&`
        self.tokens = tokens


def _ps_parse(command: str):
    """Return (commands, subexpressions inside double quotes, has_dynamic_call)."""
    text = command.replace("\r\n", "\n")
    commands, subs = [], []
    tokens, buf = [], []
    have = quoted = called = dynamic = False
    i, n = 0, len(text)

    def end_token():
        nonlocal buf, have, quoted
        if have:
            tokens.append(("".join(buf), quoted))
        buf, have, quoted = [], False, False

    def end_command():
        nonlocal tokens, called
        end_token()
        if tokens:
            commands.append(_PsCommand(called, tokens))
        tokens, called = [], False

    while i < n:
        ch = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if ch == "`":  # escape character; before a newline it continues the line
            if nxt and nxt != "\n":
                buf.append(nxt)
                have = True
            i += 2
            continue
        if ch == "@" and nxt in _QUOTES and text[i + 2 : i + 3] == "\n":  # here-string
            end = text.find("\n" + nxt + "@", i + 2)
            body = text[i + 3 : end] if end != -1 else text[i + 3 :]
            if nxt == '"':
                subs.extend(re.findall(r"\$\(([^()]*)\)", body))
            quoted = quoted or not have
            have = True
            buf.append(body)
            i = end + 3 if end != -1 else n
            continue
        if ch in _QUOTES:
            quoted = quoted or not have
            have = True
            i += 1
            start = len(buf)
            while i < n:
                c = text[i]
                if c == ch:
                    if text[i + 1 : i + 2] == ch:  # doubled quote is a literal quote
                        buf.append(ch)
                        i += 2
                        continue
                    break
                if c == "`" and ch == '"' and i + 1 < n:
                    buf.append(text[i + 1])
                    i += 2
                    continue
                buf.append(c)
                i += 1
            if ch == '"':
                subs.extend(re.findall(r"\$\(([^()]*)\)", "".join(buf[start:])))
            i += 1
            continue
        if ch == "<" and nxt == "#":
            end = text.find("#>", i + 2)
            i = end + 2 if end != -1 else n
            continue
        if ch == "#" and not have:
            end = text.find("\n", i)
            i = end if end != -1 else n
            continue
        if ch == "$" and nxt == "{":
            end = text.find("}", i)
            end = end if end != -1 else n - 1
            buf.append(text[i : end + 1])
            have = True
            i = end + 1
            continue
        if ch == "&":
            if i > 0 and text[i - 1] == ">":  # 2>&1
                buf.append(ch)
                i += 1
                continue
            end_command()
            if nxt == "&":
                i += 2
                continue
            called = True
            if text[i + 1 :].lstrip()[:1] in ("$", "("):
                dynamic = True
            i += 1
            continue
        if ch in ";\n|(){}":
            end_command()
            i += 1
            continue
        if ch == "=" and not tokens and have and not quoted and buf[0][:1] in ("$", "["):
            op = "="
            if buf[-1] in ("+", "-", "*", "/"):
                op = buf.pop() + "="
            end_token()
            tokens.append((op, False))
            i += 1
            continue
        if ch == "," or ch.isspace():
            end_token()
            i += 1
            continue
        buf.append(ch)
        have = True
        i += 1
    end_command()
    return commands, subs, dynamic


def _ps_start_process(args: list[str]) -> list[str]:
    """Return [program, *arguments] of a Start-Process call."""
    target, arguments, mode = None, [], None
    for arg in args:
        low = arg.lower()
        if re.match(r"^-[a-z]+$", low) and mode != "args":
            mode = ("target" if low.startswith("-f") else "args" if low.startswith("-a")
                    else None if low in ("-wait", "-nonewwindow", "-passthru") else "skip")
            continue
        if low in ("-wait", "-nonewwindow", "-passthru", "-workingdirectory", "-verb", "-windowstyle",
                   "-redirectstandardoutput", "-redirectstandarderror", "-redirectstandardinput"):
            mode = "skip" if low not in ("-wait", "-nonewwindow", "-passthru") else None
            continue
        if mode == "skip":
            mode = None
        elif mode == "args" or (mode is None and target is not None):
            arguments.extend(tokenize(arg))
            mode = "args"
        else:
            target, mode = arg, None
    return [target, *arguments] if target else []


def scan_powershell(command: str, ctx: Ctx, depth: int = 0) -> Decision:
    """Judge the programs at command positions, not every word in the text."""
    if depth > MAX_DEPTH:
        return deny("命令嵌套层数过深，无法可靠判定，按保守策略拦截。")
    commands, subs, dynamic = _ps_parse(command)
    for sub in subs:
        d = scan_powershell(sub, ctx, depth + 1)
        if d.code == 2:
            return d
    for item in commands:
        tokens, called = list(item.tokens), item.called
        while len(tokens) >= 2 and not tokens[0][1] and tokens[0][0][:1] in ("$", "[") and tokens[1][0] in _PS_ASSIGN:
            tokens = tokens[2:]
        while tokens and not tokens[0][1] and tokens[0][0].lower() in (".", "return"):
            called = called or tokens[0][0] == "."
            tokens = tokens[1:]
        if not tokens or (tokens[0][1] and not called):
            continue  # nothing left, or a string expression rather than a command
        words = [t for t, _quoted in tokens]
        if words[0].startswith("$"):
            dynamic = dynamic or called
            continue
        base = _base(words[0])
        if base in _PS_START_PROCESS:
            words = _ps_start_process(words[1:])
            if not words:
                continue
            if words[0].startswith("$"):
                dynamic = True
                continue
        elif base in _PS_INVOKE_EXPRESSION:
            script = " ".join(w for w in words[1:] if w.lower() != "-command")
            if script.startswith("$"):
                dynamic = True
            d = scan_powershell(script, ctx, depth + 1)
            if d.code == 2:
                return d
            continue
        d = analyze_tokens(words, ctx, depth)
        if d.code == 2:
            return d
    if dynamic:
        return raw_scan_text(command, "PowerShell 动态调用（看不出实际程序）")
    return ALLOW


def evaluate_command(command, root: Path, cwd, shell: str = "bash") -> Decision:
    """Decide one shell command string.  shell: "bash" or "powershell"."""
    if not isinstance(command, str) or not command.strip():
        return ALLOW
    try:
        cwd_path = Path(cwd).resolve()
    except OSError:
        cwd_path = Path(cwd)
    ctx = Ctx(root=root, cwd=cwd_path)
    d = scan_string(command, ctx, 0)
    if d.code == 2 or shell != "powershell":
        return d
    return scan_powershell(command, ctx, 0)


def _analyze_make(args: list[str], ctx: Ctx, depth: int) -> Decision:
    flags_with_value = {"-C", "-f", "-j", "-I", "-o", "-W", "-l", "-E"}
    targets = []
    i = 0
    makefile = None
    while i < len(args):
        a = args[i]
        if a in flags_with_value:
            if a == "-f" and i + 1 < len(args):
                makefile = args[i + 1]
            i += 2
            continue
        if a.startswith("-") or _is_env_assign(a):
            i += 1
            continue
        targets.append(a)
        i += 1
    flash_words = ("flash", "burn", "program", "erase", "download", "dfu", "prog")
    for t in targets:
        tl = t.lower()
        if any(w == tl or tl.startswith(w + "-") or tl.endswith("-" + w) or ("-" + w) in tl for w in flash_words):
            return deny(f"make {t} 属于烧录目标，必须通过 run_tool.py 执行。")
    # Shallow scan of Makefile (or the given -f file) recipe lines.
    mk = None
    if makefile:
        mk = _resolve_path(makefile, ctx)
    else:
        for name in ("Makefile", "makefile", "GNUmakefile"):
            cand = ctx.cwd / name
            if cand.is_file():
                mk = cand
                break
    if mk is not None and mk.is_file():
        try:
            text = mk.read_text(encoding="utf-8", errors="ignore")[:262144]
        except OSError:
            text = ""
        d = raw_scan_text(text, f"{mk.name}")
        if d.code == 2:
            return d
    return ALLOW


def _analyze_python(args: list[str], ctx: Ctx, depth: int) -> Decision:
    i = 0
    # skip interpreter flags like -u, -B, -X utf8, -I, -s, -E
    while i < len(args):
        a = args[i]
        if a in ("-m",):
            if i + 1 >= len(args):
                return ALLOW
            module = args[i + 1].lower()
            rest = args[i + 2 :]
            spec = classify_tool(module) or classify_tool(module.replace("_", "-"))
            if spec is None and module in ("esptool", "esptool.py"):
                spec = _decide_version_only("esptool")
            if spec is not None:
                d = spec(rest)
                if d.code == 2:
                    return d
                return ALLOW
            if re.search(r"(flash|burn|program|erase|jlink|openocd|dfu|nrfjprog|stlink)", module):
                return deny(f"python -m {module} 疑似烧录/调试工具模块，必须通过 run_tool.py 执行。")
            return ALLOW
        if a in ("-c",):
            code = args[i + 1] if i + 1 < len(args) else ""
            d = raw_scan_text(code, "python -c")
            if d.code == 2:
                return d
            # also treat code as shell-ish and scan strings inside
            for sub in re.findall(r"""["']([^"']{3,})["']""", code):
                d = raw_scan_text(sub, "python -c")
                if d.code == 2:
                    return d
            # module execution inside code, e.g. subprocess.run(["openocd", ...]) is caught by raw_scan_text
            return ALLOW
        if a in ("-X", "-W"):
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        break
    if i >= len(args):
        return ALLOW
    script = args[i]
    rest = args[i + 1 :]
    base = _base(script)
    if base == "run_tool.py":
        return handle_run_tool(script, rest, ctx)
    if base.endswith(".py"):
        return _run_script_file(script, rest, ctx, depth)
    return ALLOW


# ---------------------------------------------------------------------------
# MCP guard
# ---------------------------------------------------------------------------

DEFAULT_MCP_READONLY = {
    "device_list",
    "device_discover",
    "mfg_doctor",
    "mfg_get",
    "rom_query_rte",
    "rom_verify_checksum",
}

KNOWN_MCP_READONLY = DEFAULT_MCP_READONLY | {
    "openocd_list_configs",
    "config_list",
    "config_get",
    "config_check",
    "build_list_options",
}

# Tool-name segments that indicate a state-changing operation.
_CHANGE_SEG = re.compile(
    r"(?:^|_)(?:flash|flashall|erase|erase_flash|write|program|reset|reboot|clear|create|delete|set|unset|init|"
    r"load|load_image|load_bootloader|start_gdb_server|generate|compile|localize|unlocalize)(?:_|$)"
    r"|(?:^|_)rom_config(?:_|$)"
    r"|otp.*program",
    re.I,
)


def mcp_short_name(tool_name: str) -> str:
    if "__" in tool_name:
        return tool_name.rsplit("__", 1)[-1]
    return tool_name


def evaluate_mcp(tool_name: str, root: Path, *, match_short: bool = False) -> Decision:
    """match_short: compare mcp_readonly entries by tool name only, for a harness
    whose server prefix differs from the one the entry was written with."""
    short = mcp_short_name(tool_name)
    low = short.lower()

    # 1) Change-causing tool names always denied (even if whitelisted).
    if _CHANGE_SEG.search(low):
        return deny(
            f"MCP 工具 {tool_name} 会改变探针/板子状态，必须通过 run_tool.py 登记的 verify 动作执行，不因 mcp_readonly 白名单放行。"
        )

    has_verify, whitelist = collect_mcp_whitelist(root)
    if match_short:
        whitelist = whitelist | {re.sub(r"[^a-z0-9]+", "_", mcp_short_name(w).lower()) for w in whitelist}
    if tool_name in whitelist or low in whitelist or low in {w.lower() for w in whitelist}:
        return ALLOW

    if low in KNOWN_MCP_READONLY:
        if has_verify:
            return deny(
                f"MCP 只读工具 {tool_name} 不在 verify.json 的 mcp_readonly 白名单内，拒绝直接使用。"
            )
        return ALLOW if low in DEFAULT_MCP_READONLY else deny(
            f"MCP 工具 {tool_name} 不在无 verify 技能时的固定只读清单内，拒绝直接使用。"
        )

    # Unknown tool name without change keywords -> allow.
    return ALLOW


# ---------------------------------------------------------------------------
# Payload evaluation
# ---------------------------------------------------------------------------


def evaluate_payload(payload, *, cwd=None, plugin_root=None, env=None, match_short=False):
    if not isinstance(payload, dict):
        return Decision(3, "hook payload is not a JSON object")
    env = os.environ if env is None else env
    tool_name = payload.get("tool_name") or ""
    tool_input = payload.get("tool_input") or {}
    payload_cwd = payload.get("cwd") or cwd or os.getcwd()
    session_id = payload.get("session_id")
    if not session_id:
        session_id = env.get("CLAUDE_CODE_SESSION_ID") if env.get("CLAUDE_CODE_SESSION_ID") else None
        # A sub-session without its own id still belongs to its parent.
        if not session_id and env.get("CLAUDE_CODE_CHILD_SESSION"):
            session_id = env.get("CLAUDE_CODE_CHILD_SESSION")

    root, in_scope = resolve_scope(payload_cwd, session_id, env)
    if tool_name in ("Bash", "PowerShell") and isinstance(tool_input, dict):
        selftest = selftest_decision(tool_input.get("command"), in_scope and root is not None)
        if selftest:
            return selftest
    if not in_scope or root is None:
        return ALLOW

    if tool_name in ("Bash", "PowerShell"):
        if not isinstance(tool_input, dict):
            return ALLOW
        return evaluate_command(tool_input.get("command"), root, payload_cwd,
                                shell="powershell" if tool_name == "PowerShell" else "bash")

    if tool_name.startswith("mcp__"):
        return evaluate_mcp(tool_name, root, match_short=match_short)

    return ALLOW


def _force_utf8():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def _read_stdin_utf8() -> str:
    """Read the hook payload as UTF-8 bytes, independent of the Windows locale.

    On a Chinese Windows install sys.stdin defaults to GBK/cp936, which mis-decodes
    raw UTF-8 Chinese text and can swallow the backslash of a JSON ``\\"`` escape,
    corrupting the JSON structure (~multi-KB commands with Chinese quotes).
    """
    buf = getattr(sys.stdin, "buffer", None)
    if buf is not None:
        data = buf.read()
    else:  # pragma: no cover - only when stdin has been replaced by a text stream
        data = sys.stdin.read().encode("utf-8")
    return data.decode("utf-8-sig")


def main(argv=None) -> int:
    _force_utf8()
    try:
        raw = _read_stdin_utf8()
    except UnicodeDecodeError as exc:
        sys.stderr.write(f"emb_stack guard: invalid hook JSON: stdin is not valid UTF-8: {exc}\n")
        return 3
    try:
        payload = json.loads(raw)
    except Exception as exc:  # -> shell raw fallback
        sys.stderr.write(f"emb_stack guard: invalid hook JSON: {exc}\n")
        return 3
    try:
        decision = evaluate_payload(payload)
    except Exception as exc:  # -> shell raw fallback
        sys.stderr.write(f"emb_stack guard: internal error: {exc}\n")
        return 3
    if decision.message:
        sys.stderr.write(decision.message.rstrip("\n") + "\n")
    return decision.code


if __name__ == "__main__":
    sys.exit(main())
