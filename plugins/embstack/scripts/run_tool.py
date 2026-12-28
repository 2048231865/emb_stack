#!/usr/bin/env python3
"""embstack run_tool.py — 登记动作的唯一执行入口 + 授权合同管理（标准库，Windows/Linux 兼容）。

用法概览：
  run_tool.py run <action_id> [--params JSON] [--slug SLUG] [--session-id SID]
  run_tool.py --create --slug SLUG [--approval-words TEXT]
  run_tool.py --confirm-link --slug SLUG [--link-id ID]   （兼容别名 --confirm-probe / --probe-sn）
  run_tool.py --bind-identity --slug SLUG
  run_tool.py --rebind --slug SLUG [--power off|on] [--actuators off|on]
  run_tool.py --set-bench --slug SLUG --power off|on [--actuators off|on] [--note TEXT]
  run_tool.py --log-low-hazard --slug SLUG --action-id A [--params JSON]
  run_tool.py --authorize-irreversible --slug SLUG --action-id A --params JSON --user-words TEXT
  run_tool.py --revoke --slug SLUG [--reason TEXT]
  run_tool.py --archive --slug SLUG
  run_tool.py --status --slug SLUG
  run_tool.py --clear-halt --slug SLUG --user-words TEXT

退出码：0 成功；1 被拒绝/失败；2 absent（未登记/未设置）；3 用法错误。

信任模型：防误操作和防篡改留痕，不是对抗性安全边界。
"""
from __future__ import annotations

import argparse
import copy
import datetime
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path

VERSION = "1.0.0"

def _detect_plugin_root() -> Path | None:
    """仅当本文件确实位于 embstack 插件目录（<plugin>/scripts/run_tool.py）时返回插件根。"""
    cand = Path(__file__).resolve().parent.parent
    try:
        if (cand / ".claude-plugin" / "plugin.json").is_file():
            return cand
        if (cand / "skills" / "embedded-mode" / "SKILL.md").is_file():
            return cand
    except OSError:
        pass
    return None


_PLUGIN_ROOT_DETECTED = _detect_plugin_root()
PLUGIN_ROOT = _PLUGIN_ROOT_DETECTED or Path(__file__).resolve().parent.parent

RC_OK = 0
RC_REJECT = 1
RC_ABSENT = 2
RC_USAGE = 3

IRREVERSIBLE_KINDS = ("otp", "fuse", "read_protection", "bootloader_no_recovery")
ALLOWED_EFFECTS = {"read", "attach", "write", "erase", "reset", "halt", "flash", "program", "actuate"}
MUTATING_EFFECTS = ALLOWED_EFFECTS - {"read"}
ALLOWED_TOUCHES = {"none", "probe", "target"}
HARDWARE_ACTION_STATUSES = ("approved", "executing", "acceptance-pending")
ALL_STATUSES = ("drafting", "awaiting-user", "approved", "executing",
                "acceptance-pending", "accepted", "abandoned")
DEFAULT_LOCK_TTL = 1800
DEFAULT_TIMEOUT = 300
DEFAULT_SAFE_STOP_WAIT = 30
LINK_MODES = ("probe", "direct")
UID_QUALITIES = ("unique", "weak", "none")
LEGACY_CONTRACT_KEYS = ("probe_sn", "probe_confirmed", "probe_sn_source",
                        "probe_confirmed_at", "probe_confirm_note")
SAFETY_FENCE_RE = re.compile(
    r"^[ \t]*```embstack-safety[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)


# ---------------------------------------------------------------------------
# 基础：文本规范化、哈希、JSON
# ---------------------------------------------------------------------------


def normalize_text(text: str) -> str:
    """UTF-8 文本规范化：去 BOM，CRLF/CR -> LF。"""
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def sha256_text_normalized(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def read_text_normalized(path: Path) -> str:
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        text = raw.decode("utf-8", errors="replace")
    return normalize_text(text)


def sha256_file_raw(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sha256_file_normalized(path: Path) -> str:
    return sha256_text_normalized(read_text_normalized(path))


def canonical_json(obj) -> str:
    """规范化 JSON：sort_keys=True, separators=(',', ':'), ensure_ascii=False。"""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def json_hash(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def load_json(path: Path, default=None):
    try:
        return json.loads(read_text_normalized(path))
    except (OSError, ValueError):
        return default


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
            fh.flush()
            try:
                os.fsync(fh.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def atomic_write_text(path: Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def write_canonical_json(path: Path, obj) -> None:
    atomic_write_text(path, canonical_json(obj) + "\n")


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value) -> float | None:
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=datetime.timezone.utc)
        return dt.timestamp()
    except ValueError:
        return None


def same_path(a, b) -> bool:
    try:
        return os.path.normcase(os.path.realpath(str(a))) == os.path.normcase(os.path.realpath(str(b)))
    except OSError:
        return os.path.normcase(str(a)) == os.path.normcase(str(b))


def is_within(child: Path, parent: Path) -> bool:
    try:
        c = os.path.normcase(os.path.realpath(str(child)))
        p = os.path.normcase(os.path.realpath(str(parent)))
    except OSError:
        c, p = os.path.normcase(str(child)), os.path.normcase(str(parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


# ---------------------------------------------------------------------------
# 日志（与 log.py 相同的 JSONL 格式）
# ---------------------------------------------------------------------------


def log_event(root: Path, event_name: str, **fields) -> None:
    try:
        path = root / ".agents" / "local" / "log.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        rec = {"ts": now_iso(), "event": event_name, "pid": os.getpid()}
        for k, v in fields.items():
            if v is not None:
                rec[k] = v
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False, sort_keys=True) + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# 安全包络 / T / 参数 schema
# ---------------------------------------------------------------------------


def extract_plan_safety(plan_text: str):
    """从 plan.md 提取 ```embstack-safety 围栏 JSON。返回 (obj, error)。"""
    m = SAFETY_FENCE_RE.search(normalize_text(plan_text))
    if not m:
        return None, "plan.md 中没有 embstack-safety 围栏"
    try:
        obj = json.loads(m.group(1))
    except ValueError as exc:
        return None, f"embstack-safety 不是合法 JSON：{exc}"
    if not isinstance(obj, dict):
        return None, "embstack-safety 必须是 JSON 对象"
    return obj, None


def is_t_marker(value) -> bool:
    return isinstance(value, dict) and (
        str(value.get("status", "")).upper() == "T"
        or ("value" in value and value.get("value") is None and "status" in value)
    )


def contains_t_marker(value) -> bool:
    if is_t_marker(value):
        return True
    if isinstance(value, dict):
        return any(contains_t_marker(v) for v in value.values())
    if isinstance(value, list):
        return any(contains_t_marker(v) for v in value)
    return False


def iter_t_markers(value, path=""):
    """递归列出所有 T 标记，产出 (path, marker)。"""
    if is_t_marker(value):
        yield path, value
        return
    if isinstance(value, dict):
        for k, v in value.items():
            yield from iter_t_markers(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from iter_t_markers(v, f"{path}[{i}]")


def collect_t_defs(safety) -> dict:
    """收集 T 定义：safety.T 映射 + 带 id 的内联 T。返回 id -> entry。"""
    defs = {}
    if not isinstance(safety, dict):
        return defs
    tmap = safety.get("T")
    if isinstance(tmap, dict):
        for tid, entry in tmap.items():
            if isinstance(entry, dict):
                d = dict(entry)
                d.setdefault("id", tid)
                defs[str(tid)] = d
    return defs


def t_is_unresolved(entry) -> bool:
    if not isinstance(entry, dict):
        return True
    status = str(entry.get("status", "")).upper()
    if status == "T":
        return True
    if entry.get("value") is None:
        return True
    return False


def action_t_block_reason(safety, action_id: str, action: dict):
    """返回阻止该动作的未确认 T 原因，无则 None。"""
    if not isinstance(safety, dict):
        return None
    defs = collect_t_defs(safety)
    depends = action.get("depends_on") or []
    if isinstance(depends, str):
        depends = [depends]
    for dep in depends:
        if dep not in defs:
            return f"depends_on 引用了未知的 T：{dep}"
        if t_is_unresolved(defs[dep]):
            return f"依赖未确认的 T：{dep}"
    for tid, entry in defs.items():
        blocks = entry.get("blocks") or []
        if isinstance(blocks, str):
            blocks = [blocks]
        if action_id in blocks and t_is_unresolved(entry):
            return f"T {tid} 未确认且 blocks 包含 {action_id}"
    limits = safety.get("limits")
    if isinstance(limits, dict):
        per_action = limits.get(action_id)
        if isinstance(per_action, dict):
            for pname, rule in per_action.items():
                if contains_t_marker(rule):
                    return f"参数限值 {action_id}.{pname} 含未确认 T"
    return None


def _check_typed_value(value, schema: dict, path: str, errors: list):
    if is_t_marker(value):
        errors.append(f"参数 {path} 不能是 T 结构")
        return value
    t = schema.get("type")
    if isinstance(t, list):
        type_opts = t
    elif isinstance(t, str):
        type_opts = [t]
    else:
        type_opts = []
    if type_opts:
        ok = False
        for opt in type_opts:
            if opt == "object" and isinstance(value, dict):
                ok = True
            elif opt == "string" and isinstance(value, str):
                ok = True
            elif opt == "integer" and isinstance(value, int) and not isinstance(value, bool):
                ok = True
            elif opt == "number" and isinstance(value, (int, float)) and not isinstance(value, bool):
                ok = True
            elif opt == "boolean" and isinstance(value, bool):
                ok = True
            elif opt == "array" and isinstance(value, list):
                ok = True
            elif opt == "null" and value is None:
                ok = True
            if ok:
                break
        if not ok:
            errors.append(f"参数 {path} 类型应为 {type_opts}")
            return value
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"参数 {path} 必须属于 {schema['enum']}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"参数 {path} 小于最小值 {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"参数 {path} 大于最大值 {schema['maximum']}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"参数 {path} 长度小于 {schema['minLength']}")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            errors.append(f"参数 {path} 长度大于 {schema['maxLength']}")
    return value


def _normalize_value(value, schema: dict, path: str, errors: list):
    if not isinstance(schema, dict):
        return value
    if is_t_marker(value):
        errors.append(f"参数 {path} 不能是 T 结构")
        return value
    if schema.get("type") == "object" or "properties" in schema:
        if not isinstance(value, dict):
            errors.append(f"参数 {path} 必须是对象")
            return value
        props = schema.get("properties") or {}
        out = {}
        for k in props:
            sub = props[k] if isinstance(props[k], dict) else {}
            if k in value:
                out[k] = _normalize_value(value[k], sub, f"{path}.{k}" if path else k, errors)
            elif "default" in sub:
                out[k] = _normalize_value(copy.deepcopy(sub["default"]), sub,
                                          f"{path}.{k}" if path else k, errors)
        for k in schema.get("required") or []:
            if k not in out:
                errors.append(f"缺少必填参数 {path}.{k}" if path else f"缺少必填参数 {k}")
        for k, v in value.items():
            if k in props:
                continue
            if schema.get("additionalProperties") is True:
                out[k] = v
            else:
                errors.append(f"未知参数 {path}.{k}" if path else f"未知参数 {k}")
        return out
    _check_typed_value(value, schema, path, errors)
    if schema.get("type") == "array" and isinstance(value, list) and isinstance(schema.get("items"), dict):
        return [_normalize_value(v, schema["items"], f"{path}[{i}]", errors)
                for i, v in enumerate(value)]
    return value


def normalize_params(schema, params):
    """补 schema 默认值并校验。返回 (normalized, errors)。"""
    if params is None:
        params = {}
    if isinstance(params, str):
        try:
            params = json.loads(params) if params.strip() else {}
        except ValueError as exc:
            return None, [f"--params 不是合法 JSON：{exc}"]
    if not isinstance(params, dict):
        return None, ["params 必须是 JSON 对象"]
    if not isinstance(schema, dict) or not schema:
        schema = {"type": "object", "properties": {}}
    errors = []
    out = _normalize_value(params, schema, "", errors)
    return out, errors


def normalize_params_lenient(schema, params):
    """安全停机用：尽量补默认值，忽略校验错误。"""
    if isinstance(params, str):
        try:
            params = json.loads(params) if params.strip() else {}
        except ValueError:
            params = {}
    if not isinstance(params, dict):
        params = {}
    props = (schema or {}).get("properties") if isinstance(schema, dict) else None
    out = {}
    if isinstance(props, dict):
        for k, sub in props.items():
            if k in params:
                out[k] = params[k]
            elif isinstance(sub, dict) and "default" in sub:
                out[k] = copy.deepcopy(sub["default"])
    for k, v in params.items():
        out.setdefault(k, v)
    return out


def classification_error(action: dict):
    """按 touches + effects 强制分类。返回错误字符串或 None。"""
    if not isinstance(action, dict):
        return "动作不是对象"
    hazard = action.get("hazard")
    effects = action.get("effects")
    touches = action.get("touches")
    if hazard not in ("none", "high"):
        return f"hazard 非法：{hazard!r}"
    if not isinstance(effects, list) or not all(isinstance(e, str) for e in effects):
        return "effects 必须是字符串列表"
    bad = [e for e in effects if e not in ALLOWED_EFFECTS]
    if bad:
        return f"effects 含未知项：{bad}"
    if touches not in ALLOWED_TOUCHES:
        return f"touches 非法：{touches!r}"
    if hazard == "none":
        if any(e in MUTATING_EFFECTS for e in effects) or not set(effects) <= {"read"}:
            return "hazard=none 的动作 effects 只能是 read（含 attach/write/erase/reset/halt/flash/program/actuate 必须 hazard=high）"
    if action.get("irreversible") is True:
        if action.get("irreversible_kind") not in IRREVERSIBLE_KINDS:
            return "irreversible=true 的动作必须带合法 irreversible_kind"
    if action.get("irreversible_kind") is not None and action.get("irreversible_kind") not in IRREVERSIBLE_KINDS:
        return f"irreversible_kind 非法：{action.get('irreversible_kind')!r}"
    return None


def action_is_irreversible(action: dict) -> bool:
    return isinstance(action, dict) and action.get("irreversible") is True


def is_readonly_action(action: dict) -> bool:
    if not isinstance(action, dict):
        return False
    if action.get("hazard") != "none":
        return False
    effects = action.get("effects") or []
    if not isinstance(effects, list):
        return False
    return set(effects) <= {"read"} and all(e in ALLOWED_EFFECTS for e in effects)


def check_limits(safety, action_id: str, params: dict):
    """返回超限错误或 None。"""
    if not isinstance(safety, dict) or not isinstance(params, dict):
        return None
    limits = safety.get("limits")
    if not isinstance(limits, dict):
        return None
    per_action = limits.get(action_id)
    if not isinstance(per_action, dict):
        return None
    for pname, rule in per_action.items():
        if contains_t_marker(rule):
            return f"参数限值 {action_id}.{pname} 含未确认 T"
        if not isinstance(rule, dict):
            continue
        if pname not in params:
            continue
        val = params[pname]
        if contains_t_marker(val):
            return f"参数 {pname} 不能是 T 结构"
        if "enum" in rule and val not in rule["enum"]:
            return f"参数 {pname}={val!r} 不在允许值 {rule['enum']} 内"
        if isinstance(val, (int, float)) and not isinstance(val, bool):
            if "min" in rule and isinstance(rule["min"], (int, float)) and val < rule["min"]:
                return f"参数 {pname}={val} 小于安全限值 min={rule['min']}"
            if "max" in rule and isinstance(rule["max"], (int, float)) and val > rule["max"]:
                return f"参数 {pname}={val} 大于安全限值 max={rule['max']}"
        elif "min" in rule or "max" in rule:
            return f"参数 {pname} 非数值，无法与安全限值比较"
    return None


def check_forbidden(safety, action_id: str, action: dict, params: dict):
    if not isinstance(safety, dict):
        return None
    entries = safety.get("forbidden") or []
    if not isinstance(entries, list):
        return None
    for entry in entries:
        if isinstance(entry, str):
            if entry == action_id or entry == action.get("name"):
                return f"动作 {action_id} 被安全包络禁做项禁止"
        elif isinstance(entry, dict):
            if entry.get("action_id") != action_id:
                continue
            if "param" in entry:
                if isinstance(params, dict) and params.get(entry["param"]) == entry.get("value"):
                    return (f"动作 {action_id} 的 {entry['param']}={entry.get('value')!r} "
                            f"被禁做项禁止：{entry.get('reason', '')}")
            else:
                return f"动作 {action_id} 被禁做项禁止：{entry.get('reason', '')}"
    return None


def find_preauthorized_irreversible(safety, action_id: str, normalized_params: dict, schema):
    """在 safety.authorization_scope.irreversible 中按 action_id + 精确参数值匹配。"""
    if not isinstance(safety, dict):
        return None
    scope = safety.get("authorization_scope")
    if not isinstance(scope, dict):
        return None
    entries = scope.get("irreversible") or []
    if not isinstance(entries, list):
        return None
    target_hash = json_hash(normalized_params)
    for entry in entries:
        if not isinstance(entry, dict) or entry.get("action_id") != action_id:
            continue
        raw = entry.get("params")
        if raw is None:
            raw = {}
        if contains_t_marker(raw):
            continue
        pre_norm, errs = normalize_params(schema, raw)
        if errs:
            continue
        if json_hash(pre_norm) == target_hash:
            return entry
    return None


# ---------------------------------------------------------------------------
# 路径与上下文
# ---------------------------------------------------------------------------


class Ctx:
    def __init__(self, root: Path, script_path: Path, plugin_root: Path, env: dict, args):
        self.root = root
        self.script_path = script_path
        self.plugin_root = plugin_root
        self.is_plugin_copy = (_PLUGIN_ROOT_DETECTED is not None and
                               same_path(script_path, _PLUGIN_ROOT_DETECTED / "scripts" / "run_tool.py"))
        self.plugin_available = _PLUGIN_ROOT_DETECTED is not None
        self.env = env
        self.args = args
        self._stdin_payload = None
        self._stdin_loaded = False

    @property
    def agents(self) -> Path:
        return self.root / ".agents"

    def plan_dir(self, slug: str) -> Path:
        return self.agents / "plans" / slug

    @property
    def active_dir(self) -> Path:
        return self.agents / "contracts" / "active"

    @property
    def archive_dir(self) -> Path:
        return self.agents / "contracts" / "archive"

    def contract_path(self, slug: str) -> Path:
        return self.active_dir / f"{slug}.json"

    def summary_path(self, slug: str) -> Path:
        return self.agents / "local" / "contracts" / f"{slug}.sha256"

    @property
    def lock_dir(self) -> Path:
        return self.agents / "local" / "locks"

    def lock_path(self, target: str) -> Path:
        return self.lock_dir / f"{target}.lock"

    @property
    def sessions_dir(self) -> Path:
        return self.agents / "local" / "sessions"

    @property
    def halt_path(self) -> Path:
        return self.agents / "local" / "hardware_halt.json"

    def local_slug_path(self, slug: str) -> Path:
        return self.agents / "local" / f"{slug}.json"

    def stdin_payload(self):
        if self._stdin_loaded:
            return self._stdin_payload
        self._stdin_loaded = True
        want = bool(getattr(self.args, "stdin_json", False)) or \
            self.env.get("EMBSTACK_SESSION_FROM_STDIN") == "1"
        if not want:
            return None
        try:
            if not sys.stdin.isatty():
                raw = sys.stdin.read()
                if raw and raw.strip():
                    self._stdin_payload = json.loads(raw)
        except Exception:
            self._stdin_payload = None
        return self._stdin_payload


def emit(msg: str, err: bool = False) -> None:
    print(msg, file=sys.stderr if err else sys.stdout)


def reject(ctx, msg: str, event: str = "reject", rc: int = RC_REJECT, **fields) -> int:
    emit(f"[run_tool] 拒绝：{msg}", err=True)
    if ctx is not None:
        log_event(ctx.root, event, decision="reject", message=msg, **fields)
    return rc


# ---------------------------------------------------------------------------
# 方案、verify.json、合同
# ---------------------------------------------------------------------------


def load_plan_state(root: Path, slug: str):
    return load_json(root / ".agents" / "plans" / slug / "state.json")


def all_plan_states(root: Path):
    out = []
    plans_dir = root / ".agents" / "plans"
    if not plans_dir.is_dir():
        return out
    for d in sorted(plans_dir.iterdir()):
        if not d.is_dir():
            continue
        st = load_json(d / "state.json")
        if isinstance(st, dict):
            out.append((d.name, st))
    return out


def list_verify_dirs(root: Path):
    out = []
    skills = root / ".agents" / "skills"
    if not skills.is_dir():
        return out
    for d in sorted(skills.iterdir()):
        if d.is_dir() and d.name.startswith("verify-") and (d / "verify.json").is_file():
            out.append(d)
    return out


def find_verify_dir(root: Path, target: str):
    """按目录名 verify-<target> 或 verify.json.target 查找。返回 (dir, data) 或 (None, None)。"""
    skills = root / ".agents" / "skills"
    best = None
    for d in list_verify_dirs(root):
        data = load_json(d / "verify.json")
        if not isinstance(data, dict):
            continue
        if d.name == f"verify-{target}" and (data.get("target") == target or "target" not in data):
            best = (d, data)
            break
        if data.get("target") == target and best is None:
            best = (d, data)
    if best is None:
        # 目录存在但 verify.json 不合法
        d = skills / f"verify-{target}"
        if (d / "verify.json").is_file():
            data = load_json(d / "verify.json")
            if isinstance(data, dict):
                return d, data
        return None, None
    return best


def resolve_plan_and_verify(ctx: Ctx):
    """返回 (slug, state, verify_dir, verify, err_tuple)。

    err_tuple 为 (rc, message)。findings:
      - 找不到 verify.json（或没有可用方案）时返回 (RC_ABSENT, ...)。
      - 歧义/状态不一致返回 (RC_REJECT, ...)。
    """
    root = ctx.root
    slug = getattr(ctx.args, "slug", None)
    state = None
    if slug:
        state = load_plan_state(root, slug)
        if state is None:
            return slug, None, None, None, (RC_REJECT, f"找不到方案状态 .agents/plans/{slug}/state.json")
    else:
        states = all_plan_states(root)
        active = [(s, st) for s, st in states
                  if str(st.get("status", "")).lower() in HARDWARE_ACTION_STATUSES]
        chosen = None
        if len(active) == 1:
            chosen = active[0]
        elif len(active) > 1:
            names = ", ".join(s for s, _ in active)
            return None, None, None, None, (RC_REJECT, f"有多个可用方案（{names}），请用 --slug 指定")
        elif not active and len(states) == 1:
            chosen = states[0]
        elif not active and len(states) > 1:
            names = ", ".join(s for s, _ in states)
            return None, None, None, None, (RC_REJECT, f"有多个方案（{names}），请用 --slug 指定")
        if chosen is not None:
            slug, state = chosen

    if state is not None:
        target = state.get("target")
        if not target:
            return slug, state, None, None, (RC_REJECT, f"方案 {slug} 的 state.json 缺少 target")
        vdir, verify = find_verify_dir(root, str(target))
        if verify is None:
            return slug, state, None, None, (RC_ABSENT, f"absent：没有 verify-{target}/verify.json")
        return slug, state, vdir, verify, None

    # 没有方案状态：仅在只有一个 verify 时使用（software 可独立运行）
    vdirs = list_verify_dirs(root)
    if not vdirs:
        return None, None, None, None, (RC_ABSENT, "absent：项目中没有 verify-<target>/verify.json")
    if len(vdirs) > 1:
        return None, None, None, None, (RC_REJECT, "有多个 verify-<target> 且无方案状态，请用 --slug 指定")
    vdir = vdirs[0]
    verify = load_json(vdir / "verify.json")
    if not isinstance(verify, dict):
        return None, None, None, None, (RC_ABSENT, f"absent：{vdir}/verify.json 无法读取")
    return None, None, vdir, verify, None


def script_sha_for_action(verify_dir: Path, action: dict):
    """返回 (script_path, sha256) 或 (None, None)。"""
    script_rel = action.get("script")
    if not isinstance(script_rel, str) or not script_rel.strip():
        return None, None
    script = Path(script_rel)
    if not script.is_absolute():
        script = verify_dir / script_rel
    return script, None


def resolve_action_script(verify_dir: Path, action: dict):
    """返回 (path, error)。脚本必须位于 verify 目录内。"""
    script_rel = action.get("script")
    if not isinstance(script_rel, str) or not script_rel.strip():
        return None, "动作未声明 script"
    p = Path(script_rel)
    if not p.is_absolute():
        p = verify_dir / script_rel
    try:
        p = p.resolve()
    except OSError:
        pass
    if not is_within(p, verify_dir):
        return None, f"脚本不在 verify 目录内：{script_rel}"
    if not p.is_file():
        return None, f"脚本不存在：{script_rel}"
    return p, None


def check_tool_sha(verify: dict, script_path: Path):
    """返回 (ok, message)。tool_sha256 按脚本文件原始字节 sha256 计算（与 guard 一致）。"""
    expected = verify.get("tool_sha256")
    try:
        actual = sha256_file_raw(script_path)
    except OSError:
        return False, "无法读取当前 run_tool.py"
    if not isinstance(expected, str) or not expected.strip():
        return False, "verify.json 缺少 tool_sha256，无法验证 run_tool.py 哈希（硬阻断）"
    if actual.lower() != expected.strip().lower():
        return False, ("run_tool.py 哈希与 verify.json.tool_sha256 不匹配（硬阻断）；"
                       "请运行 maintain-verification-skill 重绑哈希")
    return True, None


def check_protocol_hashes(ctx: Ctx, verify: dict):
    """protocol_sha256 不一致时只警告并记录。返回告警列表。"""
    warnings = []
    proto = verify.get("protocol_sha256")
    entries = []
    if isinstance(proto, dict):
        entries = [{"path": k, "sha256": v} for k, v in proto.items()]
    elif isinstance(proto, list):
        entries = proto
    for e in entries or []:
        if not isinstance(e, dict):
            continue
        path_rel = e.get("path")
        expected = e.get("sha256")
        if not isinstance(path_rel, str) or not isinstance(expected, str):
            continue
        p = Path(path_rel)
        if not p.is_absolute():
            p = ctx.root / path_rel
        if not p.is_file():
            warnings.append(f"protocol_sha256：协议文件不存在 {path_rel}")
            continue
        raw = sha256_file_raw(p)
        norm = sha256_file_normalized(p)
        if expected.lower() not in (raw.lower(), norm.lower()):
            warnings.append(f"protocol_sha256：协议文件哈希不一致 {path_rel}（仅警告，不阻断）")
    return warnings


def contract_digest(contract: dict) -> str:
    return json_hash(contract)


def contract_link_confirmed(contract) -> bool:
    """派生 link_confirmed（= link_confirm_mode != null）。"""
    if not isinstance(contract, dict):
        return False
    if "link_confirm_mode" in contract:
        return contract.get("link_confirm_mode") in ("id", "single")
    return bool(contract.get("link_confirmed"))


def legacy_contract_reason(contract) -> str | None:
    """v20 之前的旧合同（probe_sn/probe_confirmed/probe-only）不再接受。"""
    if not isinstance(contract, dict):
        return None
    if contract.get("identity_level") == "probe-only":
        return "旧合同含 identity_level=probe-only"
    present = [k for k in LEGACY_CONTRACT_KEYS if k in contract]
    if present:
        return f"旧合同含已废弃字段 {', '.join(present)}"
    return None


def load_contract_file(path: Path):
    data = load_json(path)
    if not isinstance(data, dict):
        return None
    return data


def load_active_contract(ctx: Ctx, slug: str):
    """返回 (contract, invalid_reason)。contract 不存在返回 (None, None)。"""
    path = ctx.contract_path(slug)
    if not path.is_file():
        return None, None
    contract = load_contract_file(path)
    if contract is None:
        return None, "合同文件无法解析"
    legacy = legacy_contract_reason(contract)
    if legacy:
        return contract, (f"{legacy}：v20 已改为 link_id/link_confirm_mode/link-only；"
                          "请用 --create 重建合同，或运行 maintain-verification-skill 重绑")
    summary_path = ctx.summary_path(slug)
    try:
        recorded = read_text_normalized(summary_path).strip()
    except OSError:
        return contract, "合同摘要文件缺失（.agents/local/contracts/<slug>.sha256）"
    if not recorded or recorded.lower() != contract_digest(contract).lower():
        return contract, "合同摘要不一致（合同被直接修改或损坏，整份合同失效）"
    return contract, None


def save_active_contract(ctx: Ctx, slug: str, contract: dict) -> None:
    contract["link_confirmed"] = contract_link_confirmed(contract)
    contract["updated_at"] = now_iso()
    write_canonical_json(ctx.contract_path(slug), contract)
    atomic_write_text(ctx.summary_path(slug), contract_digest(contract) + "\n")


def archive_contract(ctx: Ctx, slug: str, contract: dict, reason: str | None = None) -> Path:
    """把合同从 active 移到 archive，重算摘要，返回归档路径。"""
    ctx.archive_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = ctx.archive_dir / f"{slug}.json"
    if dest.exists():
        dest = ctx.archive_dir / f"{slug}.{stamp}.json"
    contract = dict(contract)
    contract["archived"] = True
    contract["archived_at"] = now_iso()
    if reason:
        contract["archive_reason"] = reason
    contract["updated_at"] = now_iso()
    write_canonical_json(dest, contract)
    active = ctx.contract_path(slug)
    if active.exists():
        try:
            active.unlink()
        except OSError:
            pass
    atomic_write_text(ctx.summary_path(slug), contract_digest(contract) + "\n")
    return dest


def all_contracts(ctx: Ctx):
    """枚举 active 与 archive 下所有可解析合同，返回 [(path, contract)]。"""
    out = []
    for d in (ctx.active_dir, ctx.archive_dir):
        if not d.is_dir():
            continue
        for p in sorted(d.glob("*.json")):
            data = load_contract_file(p)
            if isinstance(data, dict):
                out.append((p, data))
    return out


def resolve_slug_for_contract_op(ctx: Ctx, required: bool = True):
    slug = getattr(ctx.args, "slug", None)
    if slug:
        return slug
    if required:
        return None
    return None


def create_contract(ctx: Ctx, slug: str, target: str, target_kind: str, approval_words: str,
                    safety: dict, plan_sha: str | None, state: dict | None = None) -> dict:
    now = now_iso()
    contract = {
        "schema_version": 1,
        "slug": slug,
        "target": target,
        "target_kind": target_kind,
        "created_at": now,
        "updated_at": now,
        "approval_words": approval_words,
        "authorization_scope": copy.deepcopy(safety.get("authorization_scope") or {}),
        "safety_sha256": json_hash(safety),
        "plan": {
            "slug": slug,
            "path": f".agents/plans/{slug}/plan.md",
            "plan_sha256": plan_sha,
        },
        "link_id": None,
        "link_confirm_mode": None,
        "link_confirmed": False,
        "link_confirm_at": None,
        "link_confirm_note": None,
        "target_uid": None,
        "identity_level": "unbound",
        "identity_reason": None,
        "identity_updated_at": None,
        "identity_evidence": None,
        "identity_hold": False,
        "identity_hold_reason": None,
        "identity_hold_at": None,
        "uid_checked_session": None,
        "bench": None,
        "revoked": False,
        "revoked_at": None,
        "revoked_reason": None,
        "archived": False,
        "archived_at": None,
        "irreversible_grants": [],
        "low_hazard_log": [],
        "mcp_log": [],
        "history": [],
    }
    contract["history"].append({
        "at": now, "op": "create", "target": target, "target_kind": target_kind,
        "safety_sha256": contract["safety_sha256"],
        "approval_words": approval_words,
    })
    return contract


# ---------------------------------------------------------------------------
# 会话来源
# ---------------------------------------------------------------------------


# 会话标记对应主会话。Antigravity 的 ROOT、Codex 的 SESSION 在子代理里仍指向主会话
# （ANTIGRAVITY_CONVERSATION_ID、CODEX_THREAD_ID 则是子代理自己的）。
SESSION_ENV_VARS = ("CLAUDE_CODE_SESSION_ID", "ANTIGRAVITY_ROOT_CONVERSATION_ID", "CODEX_SESSION_ID")


def look_like_session_id(val) -> bool:
    if not isinstance(val, str):
        return False
    v = val.strip()
    return len(v) >= 3 and v.lower() not in ("1", "true", "yes", "on", "0", "false", "no", "off")


def resolve_session(ctx: Ctx):
    """返回 dict: {sid, source, is_child, parent}；sid 可为 None。"""
    env = ctx.env
    args = ctx.args
    payload = ctx.stdin_payload()
    sid = None
    source = None
    is_child = bool(env.get("CLAUDE_CODE_CHILD_SESSION"))
    parent = None
    if getattr(args, "session_id", None):
        sid = str(args.session_id).strip()
        source = "arg"
    elif isinstance(payload, dict) and payload.get("session_id"):
        sid = str(payload.get("session_id")).strip()
        source = "stdin"
        if payload.get("is_child_session") or payload.get("child_session"):
            is_child = True
            if payload.get("parent_session_id"):
                parent = str(payload.get("parent_session_id"))
    elif any(env.get(v) for v in SESSION_ENV_VARS):
        # 从一个 harness 里启动另一个时，两边的变量会同时存在：优先用本项目有会话标记的那个。
        ids = [str(env[v]).strip() for v in SESSION_ENV_VARS if env.get(v)]
        sid = next((i for i in ids if (ctx.sessions_dir / f"{i}.json").is_file()), ids[0])
        source = "env"
    elif env.get("CLAUDE_CODE_HOST_SESSION_ID"):
        sid = str(env.get("CLAUDE_CODE_HOST_SESSION_ID")).strip()
        source = "env_host"
    if is_child:
        child_val = env.get("CLAUDE_CODE_CHILD_SESSION")
        if look_like_session_id(child_val) and child_val != sid:
            parent = str(child_val).strip()
    if not sid:
        # 回退：取 .agents/local/sessions/ 最近更新的一份并记日志
        sdir = ctx.sessions_dir
        files = []
        if sdir.is_dir():
            for f in sdir.glob("*.json"):
                try:
                    files.append((f.stat().st_mtime, f))
                except OSError:
                    continue
        if files:
            files.sort(key=lambda x: x[0], reverse=True)
            f = files[0][1]
            data = load_json(f)
            if isinstance(data, dict) and data.get("session_id"):
                sid = str(data["session_id"])
            else:
                sid = f.stem
            source = "fallback"
    return {"sid": sid, "source": source, "is_child": is_child, "parent": parent}


def session_marker_match(ctx: Ctx, session: dict):
    """返回 (matched, markers_exist)。没有会话标记文件时 matched=True（不阻断）。"""
    sid = session.get("sid")
    sdir = ctx.sessions_dir
    marker_files = []
    if sdir.is_dir():
        marker_files = sorted(sdir.glob("*.json"))
    if not marker_files:
        return True, False
    if not sid:
        return False, True
    candidates = [sid]
    if session.get("parent"):
        candidates.append(session["parent"])
    for c in candidates:
        if (sdir / f"{c}.json").is_file():
            return True, True
    for f in marker_files:
        data = load_json(f)
        if not isinstance(data, dict):
            continue
        if str(data.get("session_id", "")) == sid:
            return True, True
        children = data.get("child_sessions") or []
        if isinstance(children, str):
            children = [children]
        if sid in children:
            return True, True
    return False, True


# ---------------------------------------------------------------------------
# 探针枚举 / 探针选择
# ---------------------------------------------------------------------------


def enumerate_probes(ctx: Ctx, verify_dir: Path, verify: dict, timeout: float = 30.0):
    """运行 verify.probe_enum 脚本，返回 (ok, list[str], message)。"""
    cfg = verify.get("probe_enum")
    if isinstance(cfg, str):
        cfg = {"script": cfg}
    if not isinstance(cfg, dict) or not cfg.get("script"):
        return False, [], "verify.json 未配置 probe_enum，无法枚举探针"
    script = Path(cfg["script"])
    if not script.is_absolute():
        script = verify_dir / cfg["script"]
    if not script.is_file():
        return False, [], f"探针枚举脚本不存在：{cfg['script']}"
    expected = cfg.get("sha256")
    if isinstance(expected, str) and expected.strip():
        try:
            if sha256_file_raw(script).lower() != expected.strip().lower():
                return False, [], "探针枚举脚本哈希不匹配"
        except OSError:
            return False, [], "无法读取探针枚举脚本"
    cmd = build_script_cmd(script, cfg)
    env = os.environ.copy()
    env.update({"EMBSTACK_PROBE_ENUM": "1", "EMBSTACK_TARGET": str(verify.get("target", "")),
                "EMBSTACK_PROJECT_ROOT": str(ctx.root)})
    try:
        proc = subprocess.run(
            cmd, cwd=str(verify_dir),
            input=canonical_json({"action": "probe_enum", "target": verify.get("target"),
                                  "project_root": str(ctx.root)}),
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=float(cfg.get("timeout", timeout)), env=env,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, [], f"探针枚举失败：{exc}"
    if proc.returncode != 0:
        return False, [], f"探针枚举脚本退出码 {proc.returncode}"
    data = parse_json_output(proc.stdout)
    probes = []
    if isinstance(data, list):
        probes = data
    elif isinstance(data, dict):
        if isinstance(data.get("probes"), list):
            probes = data["probes"]
    sns = []
    for p in probes:
        if isinstance(p, str):
            sns.append(p)
        elif isinstance(p, dict) and p.get("sn") is not None:
            sns.append(str(p["sn"]))
    return True, sns, None


def parse_json_output(stdout: str):
    text = (stdout or "").strip()
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        pass
    # 取最后一个可解析的 JSON 行/块
    for line in reversed(text.splitlines()):
        line = line.strip()
        if line.startswith("{") or line.startswith("["):
            try:
                return json.loads(line)
            except ValueError:
                continue
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        try:
            return json.loads(text[start:end + 1])
        except ValueError:
            return None
    return None


def script_supports_probe_sn(action: dict, verify: dict) -> bool:
    if "supports_probe_sn" in action:
        return bool(action.get("supports_probe_sn"))
    if "supports_probe_sn" in verify:
        return bool(verify.get("supports_probe_sn"))
    return True


def action_is_safe_stop(verify: dict, action_id: str, action: dict, safety=None) -> bool:
    for sf in (safety, verify.get("safety") if isinstance(verify.get("safety"), dict) else None):
        if isinstance(sf, dict):
            ss = sf.get("safe_stop")
            if isinstance(ss, list) and action_id in ss:
                return True
            if isinstance(ss, str) and action_id == ss:
                return True
    return isinstance(action, dict) and action.get("is_safe_stop") is True


def resolve_link_mode(verify: dict, action_id: str, action: dict, safety=None):
    """返回 (link_mode, error)。

    - 显式 link_mode=probe|direct 直接使用。
    - 省略时：verify 顶层有 probe_enum 则 probe，否则 direct。
    - safe_stop 必须显式写 link_mode，缺失报错拒绝执行。
    """
    raw = action.get("link_mode")
    if raw is not None:
        if raw not in LINK_MODES:
            return None, f"动作 {action_id} 的 link_mode 非法：{raw!r}（应为 probe | direct）"
        return raw, None
    if action_is_safe_stop(verify, action_id, action, safety):
        return None, (f"safe_stop 动作 {action_id} 必须显式声明 link_mode（probe | direct），"
                      "不靠推断；缺失则拒绝执行")
    if verify.get("probe_enum"):
        return "probe", None
    return "direct", None


def latest_recorded_link_id(ctx: Ctx, target: str):
    """取同 target 最近一份记录过链路标识的合同（含 archive）。返回 (link_id, contract_slug)。"""
    best = None
    best_ts = -1.0
    for path, c in all_contracts(ctx):
        if c.get("target") != target:
            continue
        sn = c.get("link_id")
        if not isinstance(sn, str) or not sn.strip():
            # 兼容旧归档合同
            sn = c.get("probe_sn")
        if not isinstance(sn, str) or not sn.strip():
            continue
        ts = parse_iso(c.get("updated_at")) or parse_iso(c.get("archived_at")) or 0.0
        try:
            ts = max(ts, path.stat().st_mtime)
        except OSError:
            pass
        if ts > best_ts:
            best_ts = ts
            best = (sn, c.get("slug"))
    return best if best else (None, None)


def active_contracts_for_target(ctx: Ctx, target: str, slug=None):
    """返回同 target 的 active 合同列表 [(path, contract)]（未归档/未删除的文件）。"""
    out = []
    if not ctx.active_dir.is_dir():
        return out
    for path in sorted(ctx.active_dir.glob("*.json")):
        if slug and path.stem != slug:
            continue
        c = load_contract_file(path)
        if not isinstance(c, dict):
            continue
        if c.get("target") != target or c.get("archived"):
            continue
        out.append((path, c))
    return out


# ---------------------------------------------------------------------------
# 探针锁
# ---------------------------------------------------------------------------


class LockBusy(Exception):
    pass


def read_lock(path: Path):
    if not path.is_file():
        return None
    data = load_json(path)
    if not isinstance(data, dict):
        return {"_corrupt": True}
    return data


def lock_age(lock: dict):
    ts = parse_iso(lock.get("heartbeat_at")) or parse_iso(lock.get("started_at"))
    if ts is None:
        return None
    return time.time() - ts


def lock_is_stale(lock: dict, ttl: float) -> bool:
    if not isinstance(lock, dict) or lock.get("_corrupt"):
        return True
    age = lock_age(lock)
    if age is None:
        return True
    return age > ttl


def write_lock(path: Path, data: dict) -> None:
    write_canonical_json(path, data)


def release_lock(path: Path, token: str) -> None:
    lock = read_lock(path)
    if lock and lock.get("owner_token") == token:
        try:
            path.unlink()
        except OSError:
            pass


class LockKeeper:
    """运行动作期间持有探针锁并定期心跳。"""

    def __init__(self, path: Path, data: dict, ttl: float):
        self.path = path
        self.data = data
        self.token = data.get("owner_token")
        self.interval = max(0.2, min(60.0, ttl / 4.0))
        self._stop = threading.Event()
        self._thread = None

    def start(self):
        self._thread = threading.Thread(target=self._loop, daemon=True)
        self._thread.start()

    def _loop(self):
        while not self._stop.wait(self.interval):
            lock = read_lock(self.path)
            if not lock or lock.get("owner_token") != self.token:
                return
            lock["heartbeat_at"] = now_iso()
            try:
                write_lock(self.path, lock)
            except OSError:
                return

    def stop_and_release(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        release_lock(self.path, self.token)


def acquire_lock(ctx: Ctx, target: str, ttl: float, action_id: str, slug, session_id,
                 irreversible: bool = False):
    """获取探针锁。过期无心跳可接管；被占用则抛 LockBusy。返回 (path, token, data)。"""
    path = ctx.lock_path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    existing = read_lock(path)
    now = time.time()
    if existing is not None:
        if lock_is_stale(existing, ttl):
            log_event(ctx.root, "lock_takeover", target=target, previous_action=existing.get("action_id"),
                      previous_owner=existing.get("owner_token"), slug=slug)
        else:
            raise LockBusy(f"target {target} 的探针锁被占用（action={existing.get('action_id')} "
                           f"pid={existing.get('pid')}）；请等待当前动作结束")
    token = uuid.uuid4().hex
    data = {
        "owner_token": token,
        "owner": f"session={session_id} pid={os.getpid()}",
        "target": target,
        "action_id": action_id,
        "slug": slug,
        "pid": os.getpid(),
        "session_id": session_id,
        "started_at": now_iso(),
        "heartbeat_at": now_iso(),
        "irreversible": bool(irreversible),
        "kind": "action",
        "value": now,
        "ttl": ttl,
    }
    write_lock(path, data)
    return path, token, data


def pid_alive_rough(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0:
        return False
    if pid == os.getpid():
        return True
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/NH"],
                                 capture_output=True, text=True, timeout=10)
            return str(pid) in (out.stdout or "")
        os.kill(pid, 0)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def kill_pid_tree(pid) -> bool:
    if not isinstance(pid, int) or pid <= 0 or pid == os.getpid():
        return False
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"],
                           capture_output=True, timeout=15)
            return True
        import signal as _signal
        try:
            os.killpg(os.getpgid(pid), _signal.SIGTERM)
        except OSError:
            os.kill(pid, _signal.SIGTERM)
        deadline = time.time() + 2.0
        while time.time() < deadline:
            if not pid_alive_rough(pid):
                return True
            time.sleep(0.05)
        try:
            os.killpg(os.getpgid(pid), _signal.SIGKILL)
        except OSError:
            try:
                os.kill(pid, _signal.SIGKILL)
            except OSError:
                pass
        return True
    except Exception:
        return False


# ---------------------------------------------------------------------------
# 脚本执行
# ---------------------------------------------------------------------------


def build_script_cmd(script: Path, cfg: dict):
    interp = cfg.get("interpreter")
    args = [str(a) for a in (cfg.get("args") or [])]
    if interp:
        return [str(interp), str(script)] + args
    if script.suffix.lower() == ".py":
        return [sys.executable, str(script)] + args
    return [str(script)] + args


def run_action_process(cmd, cwd: Path, env: dict, stdin_text: str, timeout: float):
    """运行子进程。返回 (rc, stdout, stderr, timed_out)；rc=-1 表示无法启动。"""
    kwargs = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
    else:
        kwargs["start_new_session"] = True
    try:
        proc = subprocess.Popen(
            cmd, cwd=str(cwd), env=env,
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, encoding="utf-8", errors="replace", **kwargs,
        )
    except OSError as exc:
        return -1, "", f"无法启动：{exc}", False
    try:
        out, err = proc.communicate(stdin_text, timeout=timeout)
        return proc.returncode, out or "", err or "", False
    except subprocess.TimeoutExpired:
        kill_pid_tree(proc.pid)
        try:
            out, err = proc.communicate(timeout=3)
        except Exception:
            out, err = "", ""
        return -9, out or "", (err or "") + f"\n[run_tool] 动作超时（{timeout}s）", True


def build_action_env(ctx: Ctx, verify: dict, action_id: str, link_id, slug, session_id,
                     contract: dict | None = None):
    env = os.environ.copy()
    target = str(verify.get("target", ""))
    env.update({
        "EMBSTACK_ACTION_ID": action_id,
        "EMBSTACK_TARGET": target,
        "EMBSTACK_PROJECT_ROOT": str(ctx.root),
        "EMBSTACK_SLUG": slug or "",
        "EMBSTACK_SESSION_ID": session_id or "",
    })
    if link_id:
        env["EMBSTACK_LINK_ID"] = str(link_id)
        env["EMBSTACK_PROBE_SN"] = str(link_id)
    else:
        env.pop("EMBSTACK_LINK_ID", None)
        env.pop("EMBSTACK_PROBE_SN", None)
    if contract:
        if contract.get("target_uid"):
            env["EMBSTACK_UID"] = str(contract["target_uid"])
        else:
            env.pop("EMBSTACK_UID", None)
        bench = contract.get("bench") or {}
        if isinstance(bench, dict) and bench.get("power"):
            env["EMBSTACK_BENCH_POWER"] = str(bench.get("power"))
        if isinstance(bench, dict) and bench.get("actuators"):
            env["EMBSTACK_BENCH_ACTUATORS"] = str(bench.get("actuators"))
    return env


def build_action_payload(ctx: Ctx, verify_dir: Path, verify: dict, action_id: str, params: dict,
                         link_id, slug, session_id, contract: dict | None = None):
    return {
        "action_id": action_id,
        "params": params,
        "link_id": link_id,
        "probe_sn": link_id,
        "target": verify.get("target"),
        "target_kind": verify.get("target_kind"),
        "project_root": str(ctx.root),
        "verify_dir": str(verify_dir),
        "slug": slug,
        "session_id": session_id,
        "uid": contract.get("target_uid") if contract else None,
        "bench": contract.get("bench") if contract else None,
        "identity_level": contract.get("identity_level") if contract else None,
    }


def forward_output(out: str, err: str) -> None:
    if out:
        sys.stdout.write(out)
        if not out.endswith("\n"):
            sys.stdout.write("\n")
    if err:
        sys.stderr.write(err)
        if not err.endswith("\n"):
            sys.stderr.write("\n")


def build_check_cmd(verify_dir: Path, check: dict):
    cmd = check.get("command")
    if cmd is None and check.get("script"):
        cmd = check.get("script")
    args = [str(a) for a in (check.get("args") or [])]
    if isinstance(cmd, str):
        p = Path(cmd)
        if not p.is_absolute():
            p = verify_dir / cmd
        if p.is_file():
            base = [sys.executable, str(p)] if p.suffix.lower() == ".py" else [str(p)]
        else:
            base = shlex.split(cmd, posix=(os.name != "nt"))
            if base:
                cand = verify_dir / base[0]
                if not Path(base[0]).is_absolute() and cand.is_file():
                    base[0] = str(cand)
    elif isinstance(cmd, list) and cmd:
        base = [str(x) for x in cmd]
        cand = verify_dir / base[0]
        if not Path(base[0]).is_absolute() and cand.is_file():
            base[0] = str(cand)
        if base[0].lower().endswith(".py") and Path(base[0]).is_file():
            base = [sys.executable] + base
    else:
        return None
    return base + args


def evaluate_protection(ctx: Ctx, verify_dir: Path, verify: dict, action_id: str, params: dict,
                        link_id, checks, phase: str):
    """运行 protection_check。返回 (triggered, notes)。"""
    if not checks:
        return False, []
    if isinstance(checks, dict):
        checks = [checks]
    notes = []
    triggered = False
    for chk in checks:
        if not isinstance(chk, dict):
            continue
        phases = chk.get("phases") or chk.get("when")
        if phases and phase not in phases:
            continue
        cmd = build_check_cmd(verify_dir, chk)
        if not cmd:
            notes.append("protection_check 缺少可执行 command")
            continue
        payload = {
            "action_id": action_id, "params": params, "phase": phase,
            "link_id": link_id, "probe_sn": link_id, "target": verify.get("target"),
            "project_root": str(ctx.root),
        }
        env = os.environ.copy()
        env.update({
            "EMBSTACK_ACTION_ID": action_id, "EMBSTACK_PROTECTION_PHASE": phase,
            "EMBSTACK_TARGET": str(verify.get("target", "")),
            "EMBSTACK_PROJECT_ROOT": str(ctx.root),
        })
        if link_id:
            env["EMBSTACK_LINK_ID"] = str(link_id)
            env["EMBSTACK_PROBE_SN"] = str(link_id)
        else:
            env.pop("EMBSTACK_LINK_ID", None)
            env.pop("EMBSTACK_PROBE_SN", None)
        rc, out, err, timed = run_action_process(
            cmd, verify_dir, env, canonical_json(payload), float(chk.get("timeout", 30)))
        is_trig = False
        if timed:
            is_trig = True
        elif rc == -1:
            is_trig = True
        if rc != 0 and not timed and rc != -1:
            codes = chk.get("trigger_exit_codes")
            if codes is None:
                is_trig = True
            elif rc in codes:
                is_trig = True
        contains = chk.get("trigger_if_stdout_contains")
        if isinstance(contains, str):
            contains = [contains]
        if isinstance(contains, list) and any(isinstance(s, str) and s in out for s in contains):
            is_trig = True
        pat = chk.get("trigger_if_stdout_matches")
        if isinstance(pat, str) and pat:
            try:
                if re.search(pat, out or ""):
                    is_trig = True
            except re.error:
                pass
        tj = chk.get("trigger_if_json")
        if isinstance(tj, dict):
            data = parse_json_output(out)
            if isinstance(data, dict):
                key = tj.get("field")
                if key in data and data.get(key) == tj.get("equals", True):
                    is_trig = True
        note = (f"phase={phase} rc={rc} stdout={out.strip()[:200]!r} "
                f"stderr={err.strip()[:200]!r}")
        if is_trig:
            triggered = True
            notes.append("触发：" + note)
        else:
            notes.append("通过：" + note)
    return triggered, notes


def set_halt(ctx: Ctx, reason: str, target: str, detail=None) -> None:
    write_canonical_json(ctx.halt_path, {
        "at": now_iso(), "reason": reason, "target": target, "detail": detail,
    })
    log_event(ctx.root, "hardware_halt", reason=reason, target=target, detail=detail)


def halt_reason(ctx: Ctx):
    if not ctx.halt_path.is_file():
        return None
    data = load_json(ctx.halt_path, {}) or {}
    return data.get("reason") or "halted"


# ---------------------------------------------------------------------------
# safe_stop
# ---------------------------------------------------------------------------


def find_safe_stop_action_id(verify: dict, action_id: str, action: dict):
    return action_is_safe_stop(verify, action_id, action)


def resolve_safe_stop_recorded_link(ctx: Ctx, target: str):
    """按 4.3 规则确定 safe_stop 的“记录标识”。

    返回 (recorded_link, single_no_id, source)：
      - 当前 active 合同存在（未归档）：用它自身的 link_id；若为 single 且无 link_id，
        single_no_id=True（直接传空、不枚举、不取归档）。
      - active 合同缺失时才回退最近一份有 link_id 的归档合同。
    """
    slug = getattr(ctx.args, "slug", None)
    actives = active_contracts_for_target(ctx, target, slug=slug or None)
    if actives:
        chosen = actives[0][1]
        link = chosen.get("link_id")
        if not isinstance(link, str) or not link.strip():
            link = chosen.get("probe_sn") if "link_id" not in chosen else None
        link = link.strip() if isinstance(link, str) and link.strip() else None
        mode = chosen.get("link_confirm_mode")
        if mode == "single" and not link:
            return None, True, "active-single"
        return link, False, "active"
    rec, _rec_slug = latest_recorded_link_id(ctx, target)
    return rec, False, ("archive" if rec else "none")


def determine_safe_stop_link(ctx: Ctx, verify_dir: Path, verify: dict, action: dict,
                             link_mode: str):
    """确定 safe_stop 用哪个链路标识。返回 (link_id, error, mismatch_note, note)。

    规则见 plan §4.3：active 合同自身优先；active 缺失才回退归档；direct 不枚举；
    probe+supports 记录标识非空传它否则枚举；probe+不支持指定时运行前枚举。
    """
    target = str(verify.get("target") or "")
    supports = script_supports_probe_sn(action, verify)
    recorded, single_no_id, _source = resolve_safe_stop_recorded_link(ctx, target)

    if single_no_id:
        return None, None, None, "用户确认只接了这一个连接（single，无 link_id）：直接用默认连接停机，停机后请人确认是否真的停住"

    if link_mode == "direct":
        return recorded, None, None, None

    # link_mode == "probe"
    if supports:
        if recorded:
            return recorded, None, None, None
        enum_ok, sns, enum_msg = enumerate_probes(ctx, verify_dir, verify)
        if enum_ok and len(sns) == 1:
            return sns[0], None, None, None
        detail = f"枚举到 {len(sns)} 个探针" if enum_ok else (enum_msg or "无法枚举探针")
        return None, f"没有记录链路标识，且{detail}，无法确定链路；请立即断电", None, None
    # 不支持指定标识：必须枚举且只接了一个
    enum_ok, sns, enum_msg = enumerate_probes(ctx, verify_dir, verify)
    if not enum_ok or not sns:
        return None, f"工具不支持指定链路标识，且无法枚举探针（{enum_msg or '无探针'}）；请立即断电", None, None
    if len(sns) != 1:
        return None, f"工具不支持指定链路标识，且枚举到 {len(sns)} 个探针；仍无法确定，请立即断电", None, None
    note = None
    if recorded and sns[0] != recorded:
        note = (f"链路标识与记录不一致（记录={recorded} 实际={sns[0]}）；"
                "停机后请人确认是否真的停住，没停住就立即断电")
    return sns[0], None, note, None


def acquire_safe_stop_lock(ctx: Ctx, target: str, ttl: float, safe_stop_id: str, slug,
                           session_id, wait_s: float):
    """返回 (ok, path, token, data, message, urgent)。"""
    path = ctx.lock_path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + max(0.0, float(wait_s))
    urgent = False
    while True:
        lock = read_lock(path)
        if lock is None:
            break
        if lock_is_stale(lock, ttl):
            log_event(ctx.root, "safe_stop_lock_takeover", target=target,
                      previous_action=lock.get("action_id"), slug=slug)
            break
        acting = lock.get("action_id")
        if acting == safe_stop_id or lock.get("kind") == "safe_stop":
            if time.time() >= deadline:
                return False, None, None, None, "另一个 safe_stop 仍在运行，等待超时", urgent
            time.sleep(0.1)
            continue
        if lock.get("irreversible"):
            urgent = True
            emit("[run_tool] !!! 占用锁的是 irreversible 动作，不能强行终止：请立即断电（断开功率级/执行器电源）!!!",
                 err=True)
            log_event(ctx.root, "safe_stop_waits_irreversible", target=target,
                      owner_action=acting, pid=lock.get("pid"), slug=slug)
            if time.time() >= deadline:
                return (False, None, None, None,
                        "irreversible 动作仍在运行，未强行终止；已要求立即断电（断开功率级/执行器电源）", True)
            time.sleep(0.1)
            continue
        pid = lock.get("pid")
        kill_pid_tree(pid)
        log_event(ctx.root, "safe_stop_terminate_owner", target=target, pid=pid,
                  owner_action=acting, slug=slug)
        emit(f"[run_tool] 已终止占用探针锁的动作 {acting}（pid={pid}），继续停机", err=True)
        cur = read_lock(path)
        if cur is not None and cur.get("owner_token") == lock.get("owner_token"):
            try:
                path.unlink()
            except OSError:
                pass
        break
    token = uuid.uuid4().hex
    data = {
        "owner_token": token,
        "owner": f"session={session_id} pid={os.getpid()}",
        "target": target,
        "action_id": safe_stop_id,
        "slug": slug,
        "pid": os.getpid(),
        "session_id": session_id,
        "started_at": now_iso(),
        "heartbeat_at": now_iso(),
        "irreversible": False,
        "kind": "safe_stop",
        "ttl": ttl,
    }
    write_lock(path, data)
    return True, path, token, data, None, urgent


def do_safe_stop(ctx: Ctx, verify_dir: Path, verify: dict, action_id: str, action: dict,
                 params_raw, wait_s: float | None = None, timeout_override=None) -> int:
    """safe_stop 始终可用：只要求动作已登记、脚本 sha256 匹配（tool_sha 已在调用方检查）。"""
    target = str(verify.get("target") or "")
    slug = getattr(ctx.args, "slug", None)
    session = resolve_session(ctx)
    sid = session.get("sid")
    log_event(ctx.root, "safe_stop_begin", action_id=action_id, target=target, slug=slug,
              session=sid, session_source=session.get("source"))

    script, serr = resolve_action_script(verify_dir, action)
    if serr or script is None:
        set_halt(ctx, "safe_stop_missing_script", target, serr)
        emit(f"[run_tool] safe_stop 失败：{serr}；停止全部硬件动作，请立即断电！", err=True)
        return RC_REJECT
    try:
        actual_sha = sha256_file_raw(script)
    except OSError as exc:
        set_halt(ctx, "safe_stop_script_unreadable", target, str(exc))
        emit("[run_tool] safe_stop 失败：无法读取脚本；停止全部硬件动作，请立即断电！", err=True)
        return RC_REJECT
    expected_sha = action.get("sha256")
    if not isinstance(expected_sha, str) or actual_sha.lower() != expected_sha.strip().lower():
        set_halt(ctx, "safe_stop_script_sha_mismatch", target,
                 {"expected": expected_sha, "actual": actual_sha})
        emit("[run_tool] safe_stop 失败：脚本 sha256 与 verify.json 不匹配；停止全部硬件动作，请立即断电！",
             err=True)
        return RC_REJECT

    schema = action.get("params") if isinstance(action.get("params"), dict) else {}
    params = normalize_params_lenient(schema, params_raw)

    link_mode, lmerr = resolve_link_mode(verify, action_id, action)
    if lmerr:
        set_halt(ctx, "safe_stop_link_mode_missing", target, lmerr)
        emit(f"[run_tool] safe_stop 失败：{lmerr}；请立即断电", err=True)
        return RC_REJECT
    link_id, perr, mismatch_note, confirm_note = determine_safe_stop_link(
        ctx, verify_dir, verify, action, link_mode)
    if perr:
        set_halt(ctx, "safe_stop_link_unknown", target, perr)
        emit(f"[run_tool] safe_stop 失败：{perr}", err=True)
        return RC_REJECT
    if mismatch_note:
        emit(f"[run_tool] 注意：{mismatch_note}", err=True)
    if confirm_note:
        emit(f"[run_tool] 提示：{confirm_note}")

    ttl = float(verify.get("lock_ttl_seconds", DEFAULT_LOCK_TTL))
    if wait_s is None:
        wait_s = float(getattr(ctx.args, "wait", DEFAULT_SAFE_STOP_WAIT) or 0)
    ok, lock_path, token, lock_data, lmsg, urgent = acquire_safe_stop_lock(
        ctx, target, ttl, action_id, slug, sid, wait_s)
    if not ok:
        set_halt(ctx, "safe_stop_lock_blocked", target, lmsg)
        emit(f"[run_tool] safe_stop 失败：{lmsg}", err=True)
        return RC_REJECT

    keeper = LockKeeper(lock_path, lock_data, ttl)
    keeper.start()
    env = build_action_env(ctx, verify, action_id, link_id, slug, sid, None)
    payload = build_action_payload(ctx, verify_dir, verify, action_id, params, link_id, slug, sid, None)
    cmd = build_script_cmd(script, action)
    timeout = float(timeout_override or action.get("timeout") or 60)
    rc, out, err, timed = run_action_process(cmd, ctx.root, env, canonical_json(payload), timeout)
    keeper.stop_and_release()
    forward_output(out, err)
    if rc == 0 and not timed:
        if mismatch_note:
            emit(f"[run_tool] 警告：{mismatch_note}", err=True)
        log_event(ctx.root, "safe_stop_done", action_id=action_id, target=target, slug=slug,
                  link_id=link_id, link_mode=link_mode, result="ok")
        emit(f"[run_tool] safe_stop 完成：{action_id}（target={target}）")
        return RC_OK
    set_halt(ctx, "safe_stop_failed", target, {"rc": rc, "timed_out": timed})
    emit("[run_tool] safe_stop 失败：停止全部硬件动作，请立即断电！", err=True)
    log_event(ctx.root, "safe_stop_done", action_id=action_id, target=target, slug=slug,
              link_id=link_id, link_mode=link_mode, result="failed", rc=rc, timed_out=timed)
    return RC_REJECT


# ---------------------------------------------------------------------------
# 身份：read_uid 执行与结果应用
# ---------------------------------------------------------------------------


def uid_quality_from_safety(safety) -> str | None:
    if not isinstance(safety, dict):
        return None
    tgt = safety.get("target")
    if not isinstance(tgt, dict):
        return None
    q = tgt.get("uid_quality")
    return q if isinstance(q, str) else None


def bench_registered(bench) -> bool:
    return isinstance(bench, dict) and bench.get("power") in ("off", "on")


def bench_safe(bench) -> bool:
    """台架处于安全状态：执行器/输出已关闭（如 EN 拉低），且台架已登记。

    功率级可以上电：逻辑与功率级共电的台架断电后读不到 UID，只要输出已关闭就允许读 UID 和登记为安全状态。
    """
    return bench_registered(bench) and bench.get("actuators", "off") == "off"


def resolve_read_probe(ctx: Ctx, verify_dir: Path, verify: dict, action: dict, contract: dict | None):
    supports = script_supports_probe_sn(action, verify)
    sn = contract.get("link_id") if contract else None
    confirmed = contract_link_confirmed(contract) if contract else False
    if supports:
        # 支持指定链路标识：直接传合同 link_id（为空则传空），不枚举
        return sn, None
    enum_ok, sns, msg = enumerate_probes(ctx, verify_dir, verify)
    if enum_ok:
        if len(sns) == 1:
            if sn and sns[0] != sn:
                return None, f"链路标识不匹配：合同={sn} 实际={sns[0]}"
            return sns[0], None
        if len(sns) == 0:
            if confirmed and sn is None:
                return None, None
            return None, "没有枚举到探针"
        return None, f"枚举到 {len(sns)} 个探针，无法确定用哪个；请先 --confirm-link 指定 --link-id"
    if confirmed and sn is None:
        return None, None
    return None, f"无法确定链路（{msg}）"


def run_read_uid(ctx: Ctx, verify_dir: Path, verify: dict, contract: dict | None, slug,
                 sid, timeout_override=None):
    """执行已登记的 read_uid。

    返回 (outcome, info, error)：
      outcome ∈ {"ok", "unavailable", "link_fail", None}；None 表示配置错误（error 有说明）。
      info = {"uid", "evidence", "result", "reason", "rc", "probe_sn"}
    """
    actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    action = actions.get("read_uid")
    if not isinstance(action, dict):
        return None, {}, "verify.json 未登记标准动作 read_uid"
    required_keys = verify.get("read_uid_evidence")
    if (not isinstance(required_keys, list) or not required_keys
            or not all(isinstance(k, str) and k.strip() for k in required_keys)):
        return None, {}, ("verify.json 缺 read_uid_evidence（uid_quality≠none 时必须声明读取渠道的连接证据字段名）；"
                          "请用 maintain-verification-skill 补全")
    script, serr = resolve_action_script(verify_dir, action)
    if serr or script is None:
        return None, {}, f"read_uid 脚本无效：{serr}"
    try:
        actual_sha = sha256_file_raw(script)
    except OSError as exc:
        return None, {}, f"无法读取 read_uid 脚本：{exc}"
    exp = action.get("sha256")
    if not isinstance(exp, str) or actual_sha.lower() != exp.strip().lower():
        return None, {}, "read_uid 脚本 sha256 与 verify.json 不一致"
    params, perrs = normalize_params(action.get("params"), None)
    if perrs:
        return None, {}, "read_uid 参数 schema 校验失败：" + "; ".join(perrs)
    probe_sn, perr = resolve_read_probe(ctx, verify_dir, verify, action, contract)
    if perr:
        return None, {}, perr
    target = str(verify.get("target") or "")
    ttl = float(verify.get("lock_ttl_seconds", DEFAULT_LOCK_TTL))
    lock_path = token = lock_data = None
    keeper = None
    if action.get("touches", "probe") != "none":
        try:
            lock_path, token, lock_data = acquire_lock(
                ctx, target, ttl, "read_uid", slug, sid, irreversible=False)
        except LockBusy as exc:
            return None, {}, str(exc)
        keeper = LockKeeper(lock_path, lock_data, ttl)
        keeper.start()
    env = build_action_env(ctx, verify, "read_uid", probe_sn, slug, sid, contract)
    payload = build_action_payload(ctx, verify_dir, verify, "read_uid", params, probe_sn, slug, sid, contract)
    cmd = build_script_cmd(script, action)
    timeout = float(timeout_override or action.get("timeout") or 60)
    rc, out, err, timed = run_action_process(cmd, ctx.root, env, canonical_json(payload), timeout)
    if keeper:
        keeper.stop_and_release()
    base = {"link_id": probe_sn, "probe_sn": probe_sn, "rc": rc}
    if timed:
        return "link_fail", dict(base, result="link_fail", reason="read_uid 超时"), None
    if rc != 0:
        return "link_fail", dict(base, result="link_fail", reason=f"read_uid 退出码 {rc}"), None
    data = parse_json_output(out)
    if not isinstance(data, dict):
        return "link_fail", dict(base, result="link_fail", reason="read_uid 输出无法解析为 JSON"), None
    result = str(data.get("result", "")).strip().lower()
    evidence = data.get("evidence")
    if not isinstance(evidence, dict):
        evidence = {}
    # 连接证据校验：只认 verify.json.read_uid_evidence 声明的字段（无默认 SWD 字段）
    ev_ok = all(isinstance(evidence.get(k), str) and evidence.get(k).strip() for k in required_keys)
    ev_target = evidence.get("target")
    if ev_ok and isinstance(ev_target, str) and ev_target.strip() and ev_target.strip() != target:
        ev_ok = False
        reason_ev = f"连接证据的 target={ev_target!r} 与 target={target!r} 不符"
    else:
        reason_ev = ("缺少连接证据（read_uid_evidence 要求字段 "
                     f"{required_keys} 全部非空）；按 link_fail 处理")
    info = dict(base, evidence=evidence, result=result, raw=data)
    if result == "link_fail":
        info["reason"] = str(data.get("reason") or "脚本报告 link_fail")
        return "link_fail", info, None
    if not ev_ok:
        info["reason"] = reason_ev
        return "link_fail", info, None
    if result == "unavailable":
        return "unavailable", info, None
    if result != "ok":
        info["reason"] = f"未知 result={result!r}"
        return "link_fail", info, None
    uid = data.get("uid")
    if not isinstance(uid, str) or not uid.strip():
        info["reason"] = "result=ok 但缺少 uid"
        return "link_fail", info, None
    uid = uid.strip()
    info["uid"] = uid
    low = uid.lower().replace(":", "").replace(" ", "")
    if low and (set(low) <= {"0"} or set(low) <= {"f"}):
        return "unavailable", info, None
    return "ok", info, None


def apply_identity_result(contract: dict, safety: dict, outcome: str, info: dict,
                          is_bind_op: bool, source_op: str, sid: str | None):
    """把身份判定结果写入合同（不落盘）。返回 (changed, message, gate_ok)。

    gate_ok=False 表示身份异常被写入 identity_hold（调用方应拒绝动作）。
    """
    now = now_iso()
    changed = False
    gate_ok = True
    msg = ""
    level = contract.get("identity_level") or "unbound"
    quality = uid_quality_from_safety(safety) or "unique"
    link_confirmed = contract_link_confirmed(contract)
    bench_ok = bench_registered(contract.get("bench"))

    def set_hold(reason):
        nonlocal changed, gate_ok
        contract["identity_hold"] = True
        contract["identity_hold_reason"] = reason
        contract["identity_hold_at"] = now
        changed = True
        gate_ok = False

    def clear_hold():
        nonlocal changed
        if contract.get("identity_hold"):
            contract["identity_hold"] = False
            contract["identity_hold_reason"] = None
            contract["identity_hold_at"] = None
            changed = True

    contract["identity_evidence"] = {k: v for k, v in (info or {}).items() if k != "raw"}
    contract["identity_updated_at"] = now
    changed = True

    if outcome == "link_fail":
        set_hold("link_fail")
        msg = f"UID 读取 link_fail（{info.get('reason', '')}）：不降级，写入 identity_hold，硬件暂停"
    elif outcome == "unavailable":
        if level == "bound":
            if is_bind_op and link_confirmed and bench_ok:
                contract["identity_level"] = "link-only"
                contract["identity_reason"] = "uid_unavailable"
                clear_hold()
                msg = "重新判定：读不到 UID（链路标识已确认且台架状态已登记），降为 link-only"
            else:
                set_hold("uid_unavailable_after_bound")
                msg = "合同原本为 bound 但读不到 UID：写入 identity_hold，请用户确认"
        elif level == "link-only":
            if is_bind_op:
                clear_hold()
            msg = "UID 不可用：保持 link-only"
        else:  # unbound
            if link_confirmed and bench_ok:
                contract["identity_level"] = "link-only"
                contract["identity_reason"] = "uid_unavailable"
                clear_hold()
                msg = "UID 不可用：链路标识已确认且台架状态已登记，自动降级为 link-only（链路标识 + 台架状态）"
            else:
                msg = "UID 不可用，但链路标识未确认或台架状态未登记：保持 unbound，不降级"
    elif outcome == "ok":
        uid = info.get("uid")
        if quality == "weak":
            prev = contract.get("target_uid")
            if level in ("bound", "link-only") and prev and prev != uid and not is_bind_op:
                set_hold("weak_uid_changed")
                msg = "weak UID 值发生变化：写入 identity_hold，请用户确认"
            else:
                contract["target_uid"] = uid
                if level == "bound":
                    # weak 不应为 bound；按降级处理
                    if link_confirmed and bench_ok:
                        contract["identity_level"] = "link-only"
                        contract["identity_reason"] = "weak_uid"
                        clear_hold()
                        msg = "weak UID：降级为 link-only"
                    else:
                        msg = "weak UID：链路/台架未确认，保持现状"
                elif link_confirmed and bench_ok:
                    contract["identity_level"] = "link-only"
                    contract["identity_reason"] = "weak_uid"
                    clear_hold()
                    msg = "weak UID 已记下，按降级规则处理为 link-only"
                elif is_bind_op:
                    msg = "weak UID 已记下；链路标识未确认或台架状态未登记，保持 unbound，不降级"
                else:
                    msg = "weak UID 已记下"
                if is_bind_op and contract["identity_level"] in ("bound", "link-only") and sid:
                    contract["uid_checked_session"] = sid
        else:  # unique
            prev = contract.get("target_uid")
            if level == "bound":
                if prev and prev != uid and not is_bind_op:
                    set_hold("uid_mismatch")
                    msg = f"读到的 UID 与合同不符：合同={prev} 实际={uid}；写入 identity_hold"
                elif prev and prev != uid and is_bind_op:
                    contract["target_uid"] = uid
                    clear_hold()
                    msg = f"重新判定：UID 已重新绑定（旧={prev} 新={uid}），保持 bound"
                else:
                    contract["target_uid"] = uid
                    clear_hold()
                    msg = "UID 复读一致"
            elif level == "link-only":
                if prev and prev != uid and not is_bind_op:
                    set_hold("uid_mismatch")
                    msg = "读到 UID 与记录不一致：写入 identity_hold"
                else:
                    contract["target_uid"] = uid
                    contract["identity_level"] = "bound"
                    contract["identity_reason"] = None
                    clear_hold()
                    msg = "读到 UID（uid_quality=unique）：link-only 升级为 bound"
            else:  # unbound
                if not is_bind_op:
                    if prev and prev != uid:
                        set_hold("uid_mismatch")
                        msg = "读到 UID 与记录不一致：写入 identity_hold"
                    else:
                        contract["target_uid"] = uid
                        msg = "记录到 UID（未走 --bind-identity，不改变 identity_level）"
                else:
                    if prev and prev != uid:
                        set_hold("uid_mismatch")
                        msg = "读到 UID 与记录不一致：写入 identity_hold"
                    else:
                        contract["target_uid"] = uid
                        contract["identity_level"] = "bound"
                        contract["identity_reason"] = None
                        clear_hold()
                        msg = "读到 UID（uid_quality=unique）：绑定为 bound"
            if gate_ok and sid and is_bind_op:
                contract["uid_checked_session"] = sid
    else:
        msg = f"未知身份结果：{outcome}"

    if gate_ok and sid and is_bind_op:
        contract["uid_checked_session"] = sid
    contract["identity_history"] = (contract.get("identity_history") or [])[-20:]
    contract["identity_history"].append({
        "at": now, "op": source_op, "outcome": outcome, "result_level": contract.get("identity_level"),
        "hold": contract.get("identity_hold"), "message": msg,
    })
    return changed, msg, gate_ok


# ---------------------------------------------------------------------------
# 低危动作日志
# ---------------------------------------------------------------------------


def low_hazard_entry(ctx: Ctx, action_id: str, action: dict, script_sha: str, session,
                     source: str):
    return {
        "at": now_iso(), "action_id": action_id, "script": action.get("script"),
        "sha256": script_sha, "source": source, "session": session,
        "params_schema": action.get("params"),
    }


def record_low_hazard(ctx: Ctx, slug, contract, verify_dir: Path, action_id: str, action: dict,
                      script_sha: str, session, source: str, always: bool = False):
    """把低危动作登记/更新记入合同（hardware）或 .agents/local/<slug>.json（software）。"""
    entry = low_hazard_entry(ctx, action_id, action, script_sha, session, source)
    if contract is not None:
        log = contract.setdefault("low_hazard_log", [])
        prior = [e for e in log if isinstance(e, dict) and e.get("action_id") == action_id]
        if prior and prior[-1].get("sha256") == script_sha and not always:
            return None
        entry["event"] = "update" if prior else "register"
        log.append(entry)
        contract["updated_at"] = now_iso()
        write_canonical_json(ctx.contract_path(slug), contract)
        atomic_write_text(ctx.summary_path(slug), contract_digest(contract) + "\n")
        log_event(ctx.root, "low_hazard_log", slug=slug, action_id=action_id,
                  event=entry["event"], sha256=script_sha, source=source)
        return entry
    # software / 无合同：记 .agents/local/<slug>.json
    key = slug or str((contract or {}).get("slug") or "") or "adhoc"
    path = ctx.local_slug_path(key)
    local = load_json(path, {})
    if not isinstance(local, dict):
        local = {}
    log = local.get("low_hazard_log")
    if not isinstance(log, list):
        log = []
    prior = [e for e in log if isinstance(e, dict) and e.get("action_id") == action_id]
    if prior and prior[-1].get("sha256") == script_sha and not always:
        return None
    entry["event"] = "update" if prior else "register"
    log.append(entry)
    local["low_hazard_log"] = log
    local["slug"] = key
    local["updated_at"] = now_iso()
    write_canonical_json(path, local)
    log_event(ctx.root, "low_hazard_log", slug=key, action_id=action_id,
              event=entry["event"], sha256=script_sha, source=source)
    return entry


def find_matching_grant(contract: dict, action_id: str, params: dict, script_sha: str):
    target_hash = json_hash(params)
    for g in contract.get("irreversible_grants") or []:
        if not isinstance(g, dict):
            continue
        if g.get("action_id") != action_id:
            continue
        if g.get("consumed"):
            continue
        if str(g.get("script_sha256", "")).lower() != script_sha.lower():
            continue
        if g.get("params_hash") != target_hash:
            continue
        return g
    return None


def resolve_link_for_run(ctx: Ctx, verify_dir: Path, verify: dict, action: dict, contract: dict,
                         link_mode: str):
    """普通动作选链路（plan §4.3）。返回 (link_id, error)。"""
    lk = contract.get("link_id") if contract else None
    lk = lk.strip() if isinstance(lk, str) and lk.strip() else None
    if link_mode == "direct":
        return lk, None
    supports = script_supports_probe_sn(action, verify)
    if supports:
        # 支持指定链路标识：传合同 link_id（为空则传空），不枚举
        return lk, None
    single_confirmed = (contract or {}).get("link_confirm_mode") == "single"
    enum_ok, sns, msg = enumerate_probes(ctx, verify_dir, verify)
    if not enum_ok:
        if single_confirmed and lk is None:
            return None, None
        return None, f"工具不支持指定链路标识，且探针枚举失败（{msg}）"
    if len(sns) != 1:
        return None, f"工具不支持指定链路标识，要求只接一个探针；实际枚举到 {len(sns)} 个，请人工确认"
    if lk and str(sns[0]) != lk:
        return None, f"链路标识不匹配：合同={lk} 实际={sns[0]}"
    return sns[0], None


# ---------------------------------------------------------------------------
# 硬件动作门禁
# ---------------------------------------------------------------------------


def hardware_gate_check(ctx: Ctx, slug, state, verify_dir: Path, verify: dict, target: str,
                        target_kind: str, action_id: str, action: dict, params: dict, sid, session: dict):
    """返回 (rc, msg, data)。rc 非 None 表示拒绝。data={contract, safety, link_id, grant}。"""
    if not isinstance(state, dict):
        return RC_REJECT, "缺少方案状态 state.json", None
    status = str(state.get("status", "")).lower()
    if status not in HARDWARE_ACTION_STATUSES:
        return RC_REJECT, f"方案状态为 {status or 'unknown'}：硬件动作只在 approved/executing/acceptance-pending 放行", None
    plan_dir = ctx.plan_dir(slug)
    plan_path = plan_dir / "plan.md"
    if state.get("plan_sha256") and plan_path.is_file():
        plan_sha = sha256_text_normalized(read_text_normalized(plan_path))
        if plan_sha.lower() != str(state.get("plan_sha256")).lower():
            return (RC_REJECT,
                    "plan.md 哈希与 state.plan_sha256 不匹配（优先级高于 safety 哈希）：请停下，请用户重新批准或回滚", None)
    if state.get("target_kind") and state.get("target_kind") != target_kind:
        return RC_REJECT, (f"verify.json 的 target_kind={target_kind} 与 state.json 的 "
                           f"{state.get('target_kind')} 不一致：需停下走 re-plan"), None
    if state.get("target") and state.get("target") != target:
        return RC_REJECT, f"verify.json 的 target={target} 与 state.json 的 {state.get('target')} 不一致", None
    hr = halt_reason(ctx)
    if hr:
        return RC_REJECT, (f"硬件已处于停止状态（reason={hr}）：停止全部硬件动作，请人工断电确认后用 "
                           "--clear-halt 解除"), None
    contract, invalid = load_active_contract(ctx, slug)
    if contract is None:
        return RC_REJECT, f"没有授权合同 .agents/contracts/active/{slug}.json（硬件动作需要合同）", None
    if invalid:
        return RC_REJECT, invalid, None
    if contract.get("revoked"):
        return RC_REJECT, "合同已撤销（revoked）：阻止后续动作，只保留 safe_stop", None
    if contract.get("archived"):
        return RC_REJECT, "合同已归档：只保留 safe_stop", None
    if contract.get("target") != target:
        return RC_REJECT, f"合同 target={contract.get('target')} 与 verify.json target={target} 不一致", None
    if not plan_path.is_file():
        return RC_REJECT, "找不到 plan.md，无法校验安全包络", None
    safety, perr = extract_plan_safety(read_text_normalized(plan_path))
    if perr:
        return RC_REJECT, perr, None
    contract_safety_sha = str(contract.get("safety_sha256", ""))
    if json_hash(safety) != contract_safety_sha:
        return RC_REJECT, "safety 哈希与合同不一致：整份合同失效（除 safe_stop 外全部拒绝）；请重新口头授权并生成新合同", None
    verify_safety = verify.get("safety") if isinstance(verify.get("safety"), dict) else {}
    if json_hash(verify_safety) != contract_safety_sha:
        return RC_REJECT, "verify.json 的 safety 与合同 safety 哈希不一致：整份合同失效；请从 plan.md 恢复并重新生成合同", None
    quality = uid_quality_from_safety(safety)
    if quality not in UID_QUALITIES:
        return RC_REJECT, "安全包络缺少合法 target.uid_quality（unique|weak|none）", None
    actions_cfg = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    if quality == "none" and "read_uid" in actions_cfg:
        return (RC_REJECT,
                "uid_quality=none 的 target 不得登记 read_uid 动作；请从 verify.json 移除 read_uid 并重算 safety 流程", None)

    readonly = is_readonly_action(action)
    is_read_uid = action_id == "read_uid"
    if status == "acceptance-pending" and not (readonly or is_read_uid):
        return RC_REJECT, "方案处于 acceptance-pending：只放行只读动作和身份复读（read_uid）", None
    if contract.get("identity_hold") and not (readonly or is_read_uid):
        return RC_REJECT, "identity_hold：硬件暂停，只放行只读动作和身份复读（read_uid）", None

    tblock = action_t_block_reason(safety, action_id, action)
    if tblock:
        return RC_REJECT, tblock, None
    lerr = check_limits(safety, action_id, params)
    if lerr:
        return RC_REJECT, lerr, None
    ferr = check_forbidden(safety, action_id, action, params)
    if ferr:
        return RC_REJECT, ferr, None

    bench = contract.get("bench")
    level = contract.get("identity_level") or "unbound"
    if level not in ("unbound", "bound", "link-only"):
        return RC_REJECT, f"合同 identity_level 非法：{level!r}", None
    if level == "unbound":
        if not bench_safe(bench):
            return RC_REJECT, "unbound 阶段台架状态必须已登记且执行器/输出已关闭（--set-bench --actuators off；功率级可上电）", None
        if not (is_read_uid or readonly):
            if quality == "none":
                return (RC_REJECT,
                        "unbound 阶段（uid_quality=none：链路标识未确认，或台架未登记为执行器已关闭）除 safe_stop 外"
                        "只允许只读动作与链路确认（--confirm-link）", None)
            return RC_REJECT, "unbound 阶段（含链路标识未确认）除 safe_stop 外只允许 read_uid、只读动作和探针枚举", None
        if is_read_uid:
            eff = set(action.get("effects") or [])
            if eff & {"halt", "reset", "write", "erase", "flash", "program", "actuate"}:
                return RC_REJECT, "unbound 阶段的 read_uid 不允许 halt/reset/写目标", None
    else:
        if not contract_link_confirmed(contract):
            return RC_REJECT, "链路标识未确认：请先运行 --confirm-link（--link-id <id>，单连接时省略）", None
        if action.get("touches") == "target" and not readonly and not is_read_uid and not bench_registered(bench):
            return RC_REJECT, "台架状态未登记：请先用 --set-bench 记录功率级/执行器状态", None

    link_mode, lmerr = resolve_link_mode(verify, action_id, action, safety)
    if lmerr:
        return RC_REJECT, lmerr, None
    link_id = None
    if action.get("touches") != "none":
        link_id, perr2 = resolve_link_for_run(ctx, verify_dir, verify, action, contract, link_mode)
        if perr2:
            return RC_REJECT, perr2, None

    # 本会话第一次执行改变板子状态的动作前自动复读 UID（uid_quality=none 时不复读、uid_checked_session 不参与）
    if (quality != "none" and level in ("bound", "link-only") and not readonly and not is_read_uid
            and contract.get("uid_checked_session") != sid):
        if isinstance(bench, dict) and bench.get("power") == "on" and not bench_safe(bench):
            log_event(ctx.root, "uid_reread_skipped_power_on", slug=slug, action_id=action_id, session=sid)
            emit("[run_tool] 功率级上电且执行器/输出未关闭，不能复读 UID：跳过复读并放行（已记日志）", err=True)
        else:
            outcome, info, rerr = run_read_uid(ctx, verify_dir, verify, contract, slug, sid)
            if rerr:
                return RC_REJECT, f"身份复读失败：{rerr}", None
            if outcome == "link_fail":
                log_event(ctx.root, "uid_reread_link_fail", slug=slug, action_id=action_id, session=sid,
                          reason=info.get("reason"))
                return RC_REJECT, f"身份复读 link_fail（{info.get('reason', '')}）：拒绝本次动作，下次动作再试", None
            if outcome == "unavailable" and level == "bound":
                contract["identity_hold"] = True
                contract["identity_hold_reason"] = "uid_unavailable_after_bound"
                contract["identity_hold_at"] = now_iso()
                contract["identity_evidence"] = {k: v for k, v in info.items() if k != "raw"}
                save_active_contract(ctx, slug, contract)
                log_event(ctx.root, "identity_hold", slug=slug, reason="uid_unavailable_after_bound", session=sid)
                return RC_REJECT, "身份复读：合同为 bound 但读不到 UID，已写入 identity_hold，请用户确认", None
            if outcome == "ok":
                uid = info.get("uid")
                q = quality
                prev_uid = contract.get("target_uid")
                if q == "weak":
                    if prev_uid and prev_uid != uid:
                        contract["identity_hold"] = True
                        contract["identity_hold_reason"] = "weak_uid_changed"
                        contract["identity_hold_at"] = now_iso()
                        contract["identity_evidence"] = {k: v for k, v in info.items() if k != "raw"}
                        save_active_contract(ctx, slug, contract)
                        return RC_REJECT, "身份复读：weak UID 值发生变化，已写入 identity_hold", None
                    contract["target_uid"] = uid
                    contract["uid_checked_session"] = sid
                    contract["identity_evidence"] = {k: v for k, v in info.items() if k != "raw"}
                    save_active_contract(ctx, slug, contract)
                    log_event(ctx.root, "uid_reread_ok", slug=slug, action_id=action_id, session=sid)
                else:
                    if level == "bound" and prev_uid and prev_uid != uid:
                        contract["identity_hold"] = True
                        contract["identity_hold_reason"] = "uid_mismatch"
                        contract["identity_hold_at"] = now_iso()
                        contract["identity_evidence"] = {k: v for k, v in info.items() if k != "raw"}
                        save_active_contract(ctx, slug, contract)
                        log_event(ctx.root, "identity_hold", slug=slug, reason="uid_mismatch", session=sid)
                        return RC_REJECT, f"UID 与合同不符（合同={prev_uid} 读到={uid}）：写入 identity_hold，请用户确认", None
                    if level == "link-only":
                        contract["identity_level"] = "bound"
                        contract["identity_reason"] = None
                        log_event(ctx.root, "identity_upgrade", slug=slug, to="bound", session=sid)
                        emit("[run_tool] link-only 读到 UID：升级为 bound（已记日志）")
                    contract["target_uid"] = uid
                    contract["identity_hold"] = False
                    contract["identity_hold_reason"] = None
                    contract["identity_hold_at"] = None
                    contract["uid_checked_session"] = sid
                    contract["identity_evidence"] = {k: v for k, v in info.items() if k != "raw"}
                    save_active_contract(ctx, slug, contract)
                    log_event(ctx.root, "uid_reread_ok", slug=slug, action_id=action_id, session=sid)
            else:  # link-only + unavailable
                contract["uid_checked_session"] = sid
                contract["identity_hold"] = False
                save_active_contract(ctx, slug, contract)
                log_event(ctx.root, "uid_reread_unavailable_link_only", slug=slug, action_id=action_id, session=sid)

    grant = None
    if action_is_irreversible(action):
        if action.get("irreversible_kind") not in IRREVERSIBLE_KINDS:
            return RC_REJECT, "不可逆动作缺少合法 irreversible_kind，不算不可逆，必须回设计自检", None
        pre = find_preauthorized_irreversible(safety, action_id, params, action.get("params"))
        if pre is not None:
            log_event(ctx.root, "irreversible_preauthorized", slug=slug, action_id=action_id, session=sid)
        else:
            script_tmp, _ = resolve_action_script(verify_dir, action)
            try:
                cur_sha = sha256_file_raw(script_tmp) if script_tmp else ""
            except OSError:
                cur_sha = ""
            grant = find_matching_grant(contract, action_id, params, cur_sha)
            if grant is None:
                return (RC_REJECT,
                        f"不可逆动作 {action_id} 不在预授权范围，也没有有效单次授权：动手前请停下单独询问用户"
                        "（说清做什么、为什么、不可逆后果）；用户同意后运行 --authorize-irreversible 再执行", None)
    else:
        if action.get("hazard") == "high":
            whitelist = safety.get("high_risk_whitelist")
            if not isinstance(whitelist, list) or action_id not in whitelist:
                return (RC_REJECT,
                        f"高危动作 {action_id} 未在安全包络白名单内：高危动作必须回设计自检并重新批准", None)

    return None, None, {"contract": contract, "safety": safety, "link_id": link_id, "grant": grant}


def trigger_protection_response(ctx: Ctx, verify_dir: Path, verify: dict, plan_safety, target_kind: str,
                                target: str, action_id: str, notes, phase: str, slug, sid, wait_s=None):
    """protection_check 触发后的处理：调用 safe_stop 或（无 safe_stop）设置硬件停止。"""
    log_event(ctx.root, "protection_triggered", slug=slug, action_id=action_id, phase=phase,
              notes=notes, session=sid)
    emit(f"[run_tool] protection_check 触发（动作{'前' if phase == 'before' else '后'}）："
         + "; ".join(notes), err=True)
    if target_kind != "hardware":
        emit("[run_tool] software target：protection_check 触发，停止本机动作并记录", err=True)
        return
    safety = plan_safety if isinstance(plan_safety, dict) else {}
    ss_cfg = safety.get("safe_stop")
    ss_id = ss_cfg if isinstance(ss_cfg, str) else None
    actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    ss_action = actions.get(ss_id) if ss_id else None
    if ss_id and isinstance(ss_action, dict):
        rc_ss = do_safe_stop(ctx, verify_dir, verify, ss_id, ss_action, {}, wait_s=wait_s, timeout_override=None)
        if rc_ss != RC_OK:
            emit("[run_tool] safe_stop 失败：停止全部硬件动作，请立即断电！", err=True)
    else:
        set_halt(ctx, "protection_triggered_without_safe_stop", target, notes)
        emit("[run_tool] 没有登记 safe_stop：停止全部硬件动作，请立即断电！", err=True)


# ---------------------------------------------------------------------------
# run <action_id>
# ---------------------------------------------------------------------------


def cmd_run(ctx: Ctx, action_id, params_raw) -> int:
    if not action_id:
        emit("用法：run_tool.py run <action_id> [--params JSON] [--slug SLUG]", err=True)
        return RC_USAGE
    if ctx.is_plugin_copy:
        return reject(ctx, "插件目录的 run_tool.py 不执行任何板级动作；请使用项目 "
                           ".agents/skills/verify-<target>/scripts/run_tool.py")
    slug, state, verify_dir, verify, err = resolve_plan_and_verify(ctx)
    if err:
        rc, msg = err
        emit(f"[run_tool] {msg}", err=True)
        log_event(ctx.root, "absent" if rc == RC_ABSENT else "reject", action_id=action_id, message=msg)
        return rc
    target = str(verify.get("target") or (state or {}).get("target") or "")
    target_kind = str(verify.get("target_kind") or "hardware")
    if target_kind not in ("hardware", "software"):
        return reject(ctx, f"verify.json target_kind 非法：{target_kind!r}", action_id=action_id)
    actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    action = actions.get(action_id)
    if not isinstance(action, dict):
        emit(f"[run_tool] absent：verify.json 没有登记动作 {action_id}（不执行任何替代操作）", err=True)
        log_event(ctx.root, "absent", action_id=action_id, slug=slug, target=target)
        return RC_ABSENT

    ok_tool, tool_msg = check_tool_sha(verify, ctx.script_path)
    if not ok_tool:
        if find_safe_stop_action_id(verify, action_id, action):
            emit("[run_tool] run_tool.py 自身哈希不匹配（执行的代码不可信）：拒绝执行 safe_stop，请立即断电！",
                 err=True)
            log_event(ctx.root, "tool_sha_mismatch", action_id=action_id, message="safe_stop refused; power off")
            return RC_REJECT
        return reject(ctx, tool_msg, action_id=action_id, slug=slug)

    if find_safe_stop_action_id(verify, action_id, action):
        wait_s = getattr(ctx.args, "wait", None)
        return do_safe_stop(ctx, verify_dir, verify, action_id, action, params_raw, wait_s=wait_s)

    for w in check_protocol_hashes(ctx, verify):
        emit("[run_tool] 警告：" + w, err=True)
        log_event(ctx.root, "protocol_sha256_warning", message=w, slug=slug, action_id=action_id)

    cerr = classification_error(action)
    if cerr:
        return reject(ctx, f"动作 {action_id} 分类/schema 非法：{cerr}", action_id=action_id, slug=slug)
    script, serr = resolve_action_script(verify_dir, action)
    if serr or script is None:
        return reject(ctx, serr, action_id=action_id, slug=slug)
    try:
        actual_sha = sha256_file_raw(script)
    except OSError as exc:
        return reject(ctx, f"无法读取动作脚本：{exc}", action_id=action_id, slug=slug)
    exp_sha = action.get("sha256")
    if not isinstance(exp_sha, str) or actual_sha.lower() != exp_sha.strip().lower():
        return reject(ctx, f"动作 {action_id} 的脚本 sha256 与 verify.json 不一致", action_id=action_id, slug=slug)
    if action.get("hazard") == "none" and not is_within(script, verify_dir / "scripts"):
        return reject(ctx, f"低危动作 {action_id} 的脚本必须位于 {verify_dir.name}/scripts/ 内",
                      action_id=action_id, slug=slug)

    params, perrs = normalize_params(action.get("params"), params_raw)
    if perrs:
        return reject(ctx, "参数校验失败：" + "; ".join(perrs), action_id=action_id, slug=slug)

    session = resolve_session(ctx)
    sid = session.get("sid")
    if not sid:
        return reject(ctx, "无会话来源：环境没有会话 ID，且 .agents/local/sessions/ 没有任何记录；拒绝执行",
                      action_id=action_id, slug=slug)
    matched, _markers = session_marker_match(ctx, session)
    log_event(ctx.root, "session_resolved", slug=slug, action_id=action_id, session=sid,
              source=session.get("source"), is_child=session.get("is_child"), marker_matched=matched)
    if not matched:
        return reject(ctx, f"会话不匹配：当前会话 {sid} 在 .agents/local/sessions/ 没有对应标记",
                      action_id=action_id, slug=slug)
    if session.get("source") == "fallback":
        emit(f"[run_tool] 环境无会话 ID：使用 .agents/local/sessions/ 最近的会话 {sid}（已记日志）", err=True)

    contract = None
    plan_safety = verify.get("safety") if isinstance(verify.get("safety"), dict) else {}
    link_id = None
    grant = None
    if target_kind == "hardware":
        rc, msg, data = hardware_gate_check(ctx, slug, state, verify_dir, verify, target,
                                            target_kind, action_id, action, params, sid, session)
        if rc is not None:
            return reject(ctx, msg, action_id=action_id, slug=slug)
        contract = data["contract"]
        plan_safety = data["safety"]
        link_id = data["link_id"]
        grant = data.get("grant")
        if action_id == "read_uid":
            outcome, info, rerr = run_read_uid(ctx, verify_dir, verify, contract, slug, sid)
            if rerr:
                return reject(ctx, f"read_uid 失败：{rerr}", action_id=action_id, slug=slug)
            changed, imsg, _gate_ok = apply_identity_result(
                contract, plan_safety, outcome, info, is_bind_op=False,
                source_op="run_read_uid", sid=sid)
            if changed:
                save_active_contract(ctx, slug, contract)
            emit(f"[run_tool] {imsg}（result={outcome}）")
            log_event(ctx.root, "read_uid_result", slug=slug, action_id=action_id, outcome=outcome,
                      message=imsg, session=sid, evidence=info.get("evidence"))
            return RC_OK if outcome in ("ok", "unavailable") else RC_REJECT
    else:
        tblock = action_t_block_reason(plan_safety, action_id, action)
        if tblock:
            return reject(ctx, tblock, action_id=action_id, slug=slug)
        lerr = check_limits(plan_safety, action_id, params)
        if lerr:
            return reject(ctx, lerr, action_id=action_id, slug=slug)
        ferr = check_forbidden(plan_safety, action_id, action, params)
        if ferr:
            return reject(ctx, ferr, action_id=action_id, slug=slug)

    protection = action.get("protection_check")
    wait_s = getattr(ctx.args, "wait", None)
    if protection:
        triggered, notes = evaluate_protection(ctx, verify_dir, verify, action_id, params,
                                               link_id, protection, "before")
        for n in notes:
            log_event(ctx.root, "protection_check", slug=slug, action_id=action_id, phase="before", note=n)
        if triggered:
            trigger_protection_response(ctx, verify_dir, verify, plan_safety, target_kind, target,
                                        action_id, notes, "before", slug, sid, wait_s=wait_s)
            return RC_REJECT

    if target_kind == "hardware" and grant is not None:
        grant["consumed"] = True
        grant["consumed_at"] = now_iso()
        grant["consumed_by_session"] = sid
        save_active_contract(ctx, slug, contract)
        log_event(ctx.root, "irreversible_grant_consumed", slug=slug, action_id=action_id,
                  session=sid, params_hash=grant.get("params_hash"))
        emit(f"[run_tool] 单次不可逆授权已消费（动作开始执行）：{action_id}")

    if action.get("hazard") == "none":
        record_low_hazard(ctx, slug, contract if target_kind == "hardware" else None, verify_dir,
                          action_id, action, actual_sha, sid, "run")

    lock_keeper = None
    if target_kind == "hardware" and action.get("touches", "probe") != "none":
        ttl = float(verify.get("lock_ttl_seconds", DEFAULT_LOCK_TTL))
        try:
            lock_path, _token, lock_data = acquire_lock(
                ctx, target, ttl, action_id, slug, sid,
                irreversible=action_is_irreversible(action))
        except LockBusy as exc:
            return reject(ctx, str(exc), action_id=action_id, slug=slug)
        lock_keeper = LockKeeper(lock_path, lock_data, ttl)
        lock_keeper.start()

    env = build_action_env(ctx, verify, action_id, link_id, slug, sid, contract)
    payload = build_action_payload(ctx, verify_dir, verify, action_id, params, link_id, slug, sid, contract)
    if grant is not None:
        payload["irreversible_grant"] = {
            "action_id": grant.get("action_id"), "authorized_at": grant.get("authorized_at"),
            "user_words": grant.get("user_words"),
        }
    cmd = build_script_cmd(script, action)
    timeout = float(getattr(ctx.args, "timeout", None) or action.get("timeout") or DEFAULT_TIMEOUT)
    started = time.time()
    try:
        rc, out, errout, timed = run_action_process(cmd, ctx.root, env, canonical_json(payload), timeout)
    finally:
        if lock_keeper is not None:
            lock_keeper.stop_and_release()
    forward_output(out, errout)

    post_triggered = False
    post_notes = []
    if protection:
        post_triggered, post_notes = evaluate_protection(ctx, verify_dir, verify, action_id, params,
                                                         link_id, protection, "after")
        for n in post_notes:
            log_event(ctx.root, "protection_check", slug=slug, action_id=action_id, phase="after", note=n)

    log_event(ctx.root, "action_run", slug=slug, action_id=action_id, target=target,
              target_kind=target_kind, session=sid, rc=rc, timed_out=timed,
              duration_ms=int((time.time() - started) * 1000), hazard=action.get("hazard"),
              touches=action.get("touches"), link_id=link_id, probe_sn=link_id,
              irreversible=action_is_irreversible(action), grant_consumed=grant is not None,
              post_protection_triggered=post_triggered)

    if post_triggered:
        trigger_protection_response(ctx, verify_dir, verify, plan_safety, target_kind, target,
                                    action_id, post_notes, "after", slug, sid, wait_s=wait_s)
        return RC_REJECT
    if timed:
        emit(f"[run_tool] 动作超时：{action_id}（{timeout}s）", err=True)
        return RC_REJECT
    if rc != 0:
        emit(f"[run_tool] 动作失败：{action_id}（退出码 {rc}）", err=True)
        return RC_REJECT
    emit(f"[run_tool] 动作完成：{action_id}（target={target}）")
    return RC_OK


# ---------------------------------------------------------------------------
# 合同子命令
# ---------------------------------------------------------------------------


def sanitize_words(ctx: Ctx, words) -> str:
    s = str(words or "").strip()
    root_str = str(ctx.root)
    s = s.replace(root_str, "<project>")
    s = s.replace(root_str.replace("\\", "/"), "<project>")
    return s


def require_active_contract(ctx: Ctx, slug: str, check_digest: bool = True):
    contract, invalid = load_active_contract(ctx, slug)
    if contract is None:
        return None, f"找不到 active 合同 .agents/contracts/active/{slug}.json"
    if check_digest and invalid:
        return None, invalid
    if contract.get("revoked"):
        return None, "合同已撤销（revoked）"
    if contract.get("archived"):
        return None, "合同已归档"
    return contract, None


def update_bench(ctx: Ctx, slug: str, contract: dict, power: str, actuators, note) -> dict:
    if power not in ("off", "on"):
        raise ValueError("--power 必须是 off 或 on")
    prev = contract.get("bench") if isinstance(contract.get("bench"), dict) else {}
    if actuators is None:
        if power == "off":
            act = "off"
        else:
            act = prev.get("actuators") or "on"
    else:
        act = actuators
    if act not in ("off", "on"):
        raise ValueError("--actuators 必须是 off 或 on")
    bench = {
        "power": power,
        "actuators": act,
        "note": note,
        "updated_at": now_iso(),
        "confirmed_by": "user",
    }
    contract["bench"] = bench
    contract["uid_checked_session"] = None
    return bench


def uid_quality_for_slug(ctx: Ctx, slug: str, contract=None):
    plan_path = ctx.plan_dir(slug) / "plan.md"
    if plan_path.is_file():
        safety, perr = extract_plan_safety(read_text_normalized(plan_path))
        if not perr:
            q = uid_quality_from_safety(safety)
            if q:
                return q
    target = (contract or {}).get("target")
    if target:
        _vd, verify = find_verify_dir(ctx.root, str(target))
        if isinstance(verify, dict):
            q = uid_quality_from_safety(verify.get("safety"))
            if q:
                return q
    return None


def migrate_none_identity(ctx: Ctx, slug: str, contract: dict):
    """uid_quality=none 的迁移：link_confirmed + 台架已登记且执行器/输出已关闭 -> link-only。返回 (changed, message)。"""
    quality = uid_quality_for_slug(ctx, slug, contract)
    if quality != "none":
        return False, None
    if not contract_link_confirmed(contract):
        return False, None
    bench = contract.get("bench")
    if not bench_registered(bench):
        return False, "uid_quality=none：链路已确认，但台架状态未登记；请先用 --set-bench 登记台架状态（执行器/输出关闭）"
    if not bench_safe(bench):
        return False, (f"uid_quality=none：台架登记为 power={bench.get('power')} "
                       f"actuators={bench.get('actuators')}，执行器/输出未关闭，保持 unbound；"
                       "请关闭执行器/输出并用 --set-bench 登记")
    if (contract.get("identity_level") == "link-only"
            and contract.get("identity_reason") == "uid_quality_none"):
        return False, None
    contract["identity_level"] = "link-only"
    contract["identity_reason"] = "uid_quality_none"
    contract["identity_updated_at"] = now_iso()
    return True, "uid_quality=none：链路已确认且台架已登记为执行器/输出关闭 -> identity_level=link-only（链路标识 + 台架状态）"


def cmd_create(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    state = load_plan_state(ctx.root, slug)
    target = getattr(ctx.args, "target", None) or (state or {}).get("target")
    target_kind = getattr(ctx.args, "target_kind", None) or (state or {}).get("target_kind")
    if not target or not target_kind:
        return reject(ctx, "缺少 target / target_kind（state.json 或参数）", op="create", slug=slug)
    if target_kind not in ("hardware", "software"):
        return reject(ctx, f"target_kind 非法：{target_kind!r}", op="create", slug=slug)
    if target_kind == "software":
        emit(f"[run_tool] software target（{target}）：不需要授权合同，不创建合同。")
        log_event(ctx.root, "contract_create", slug=slug, target=target, target_kind="software",
                  result="skipped")
        return RC_OK
    plan_path = ctx.plan_dir(slug) / "plan.md"
    if not plan_path.is_file():
        return reject(ctx, f"找不到 {plan_path}，无法计算 safety 哈希", op="create", slug=slug)
    plan_text = read_text_normalized(plan_path)
    safety, perr = extract_plan_safety(plan_text)
    if perr:
        return reject(ctx, perr, op="create", slug=slug)
    if uid_quality_from_safety(safety) == "none":
        _vd, _vfy = find_verify_dir(ctx.root, str(target))
        _acts = (_vfy or {}).get("actions") if isinstance(_vfy, dict) else {}
        if isinstance(_acts, dict) and "read_uid" in _acts:
            return reject(ctx, "uid_quality=none 的 target 不得登记 read_uid 动作；"
                               "请先从 verify.json.actions 移除 read_uid 再创建合同",
                          op="create", slug=slug)
    approval_words = getattr(ctx.args, "approval_words", None)
    if not approval_words and isinstance(state, dict):
        approval_words = state.get("approval_words")
    approval_words = sanitize_words(ctx, approval_words)
    if not approval_words:
        return reject(ctx, "缺少 --approval-words（用户口头授权原话摘要）", op="create", slug=slug)

    # 同 slug 已存在有效 active 合同：要求先撤销/归档（旧 v20 前合同直接归档重建）
    existing, _invalid = load_active_contract(ctx, slug)
    if existing is not None:
        if existing.get("revoked"):
            archive_contract(ctx, slug, existing, reason="replaced by new contract")
        elif legacy_contract_reason(existing):
            archive_contract(ctx, slug, existing, reason="legacy contract rebuilt by --create")
            log_event(ctx.root, "contract_legacy_rebuilt", slug=slug, target=target)
        else:
            return reject(ctx, f"slug {slug} 已有 active 合同；请先 --revoke / --archive 再创建",
                          op="create", slug=slug)

    # 同 target 旧合同撤销并归档
    if ctx.active_dir.is_dir():
        for p in sorted(ctx.active_dir.glob("*.json")):
            if p.stem == slug:
                continue
            other = load_contract_file(p)
            if not isinstance(other, dict) or other.get("target") != target:
                continue
            other_slug = other.get("slug") or p.stem
            other["revoked"] = True
            other["revoked_at"] = now_iso()
            other["revoked_reason"] = f"superseded by contract {slug}"
            archive_contract(ctx, other_slug, other, reason=f"superseded by {slug}")
            log_event(ctx.root, "contract_superseded", slug=other_slug, by=slug, target=target)

    plan_sha = sha256_text_normalized(plan_text)
    contract = create_contract(ctx, slug, str(target), target_kind, approval_words, safety,
                               plan_sha, state)
    save_active_contract(ctx, slug, contract)
    log_event(ctx.root, "contract_create", slug=slug, target=target, target_kind="hardware",
              safety_sha256=contract["safety_sha256"], approval_words=approval_words)
    emit(f"[run_tool] 已创建授权合同：{ctx.contract_path(slug)}")
    emit(f"[run_tool] safety_sha256={contract['safety_sha256']}，摘要已写入 {ctx.summary_path(slug)}")
    return RC_OK


def cmd_confirm_link(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    contract, err = require_active_contract(ctx, slug)
    if err:
        return reject(ctx, err, op="confirm-link", slug=slug)
    raw = getattr(ctx.args, "link_id", None)
    link_id = str(raw).strip() if raw is not None else ""
    link_id = link_id or None
    mode = "id" if link_id else "single"
    old_id = contract.get("link_id") or None
    old_mode = contract.get("link_confirm_mode")
    changed = old_mode is not None and (old_id != link_id or old_mode != mode)
    quality = uid_quality_for_slug(ctx, slug, contract)
    now = now_iso()
    if changed:
        if not bench_safe(contract.get("bench")):
            return reject(ctx,
                          "换链路前台架必须已登记为执行器/输出已关闭（--set-bench --actuators off；功率级可上电）；已拒绝",
                          op="confirm-link", slug=slug, link_change=True)
        contract["uid_checked_session"] = None
        contract["identity_hold"] = False
        contract["identity_hold_reason"] = None
        contract["identity_hold_at"] = None
        if quality == "none":
            contract["target_uid"] = None
            contract["identity_level"] = "unbound"
            contract["identity_reason"] = None
        else:
            contract["identity_level"] = "unbound"
            contract["identity_reason"] = None
            contract["target_uid"] = None
        contract["identity_updated_at"] = now
        log_event(ctx.root, "contract_link_change", slug=slug,
                  old_link_id=old_id, old_link_confirm_mode=old_mode,
                  link_id=link_id, link_confirm_mode=mode)
    contract["link_id"] = link_id
    contract["link_confirm_mode"] = mode
    contract["link_confirmed"] = True
    contract["link_confirm_at"] = now
    contract["link_confirm_note"] = getattr(ctx.args, "note", None)
    contract.setdefault("history", []).append({
        "at": now, "op": "confirm-link", "link_id": link_id,
        "link_confirm_mode": mode, "changed": changed,
    })
    mig_changed, mig_msg = migrate_none_identity(ctx, slug, contract)
    save_active_contract(ctx, slug, contract)
    log_event(ctx.root, "contract_confirm_link", slug=slug, link_id=link_id,
              link_confirm_mode=mode, changed=changed,
              identity_level=contract.get("identity_level"))
    if link_id:
        emit(f"[run_tool] 链路标识已确认（id）：{link_id}")
    else:
        emit("[run_tool] 已记录“用户确认只接了一个连接”（single，无 link_id）")
    if changed:
        if quality == "none":
            emit(f"[run_tool] 链路变更：已清空 uid_checked_session，identity_level="
                 f"{contract.get('identity_level')}")
        else:
            emit(f"[run_tool] 链路变更：已清空 uid_checked_session 并重置身份为 "
                 f"{contract.get('identity_level')}，需重新 --bind-identity")
    if mig_msg:
        emit(f"[run_tool] {mig_msg}")
    return RC_OK


def cmd_set_bench(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    contract, err = require_active_contract(ctx, slug)
    if err:
        return reject(ctx, err, op="set-bench", slug=slug)
    power = getattr(ctx.args, "power", None)
    try:
        bench = update_bench(ctx, slug, contract, power, getattr(ctx.args, "actuators", None),
                             getattr(ctx.args, "note", None))
    except ValueError as exc:
        return reject(ctx, str(exc), op="set-bench", slug=slug, rc=RC_USAGE)
    mig_changed, mig_msg = migrate_none_identity(ctx, slug, contract)
    contract.setdefault("history", []).append({
        "at": now_iso(), "op": "set-bench", "bench": bench,
        "identity_level": contract.get("identity_level"),
    })
    save_active_contract(ctx, slug, contract)
    log_event(ctx.root, "contract_set_bench", slug=slug, power=bench["power"],
              actuators=bench["actuators"], note=bench.get("note"),
              identity_level=contract.get("identity_level"))
    emit(f"[run_tool] 台架状态已更新：power={bench['power']} actuators={bench['actuators']}"
         "（已清除 uid_checked_session）")
    if mig_msg:
        emit(f"[run_tool] {mig_msg}")
    return RC_OK


def cmd_bind_identity(ctx: Ctx, rebind: bool = False) -> int:
    op = "rebind" if rebind else "bind-identity"
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    contract, err = require_active_contract(ctx, slug)
    if err:
        return reject(ctx, err, op=op, slug=slug)
    quality = uid_quality_for_slug(ctx, slug, contract)
    if quality == "none":
        return reject(ctx, f"uid_quality=none 的 target 不走 --{op}（不读 UID、不绑定身份；"
                           "身份依据为链路标识 + 台架状态）；若想改用 UID 必须回设计改 safety.target.uid_quality 并重新批准",
                      op=op, slug=slug)
    verify_dir, verify = find_verify_dir(ctx.root, str(contract.get("target")))
    if verify is None:
        return reject(ctx, f"找不到 verify-{contract.get('target')}/verify.json", op=op, slug=slug, rc=RC_ABSENT)
    ok_tool, tool_msg = check_tool_sha(verify, ctx.script_path)
    if not ok_tool:
        return reject(ctx, tool_msg, op=op, slug=slug)
    if rebind and (getattr(ctx.args, "power", None) or getattr(ctx.args, "actuators", None)):
        try:
            update_bench(ctx, slug, contract, getattr(ctx.args, "power", None),
                         getattr(ctx.args, "actuators", None), getattr(ctx.args, "note", None))
        except ValueError as exc:
            return reject(ctx, str(exc), op=op, slug=slug, rc=RC_USAGE)
    bench = contract.get("bench")
    if not bench_safe(bench):
        return reject(ctx, "读 UID 前台架状态必须是已登记且执行器/输出已关闭（--set-bench --actuators off；功率级可上电）",
                      op=op, slug=slug)
    session = resolve_session(ctx)
    sid = session.get("sid")
    outcome, info, rerr = run_read_uid(ctx, verify_dir, verify, contract, slug, sid)
    if rerr:
        return reject(ctx, f"read_uid 失败：{rerr}", op=op, slug=slug)
    safety, _perr = extract_plan_safety(read_text_normalized(ctx.plan_dir(slug) / "plan.md")) \
        if (ctx.plan_dir(slug) / "plan.md").is_file() else (verify.get("safety") or {}, None)
    changed, msg, gate_ok = apply_identity_result(
        contract, safety, outcome, info, is_bind_op=True, source_op=op, sid=sid)
    contract.setdefault("history", []).append({
        "at": now_iso(), "op": op, "outcome": outcome,
        "identity_level": contract.get("identity_level"), "message": msg,
    })
    save_active_contract(ctx, slug, contract)
    emit(f"[run_tool] {msg}（outcome={outcome}）")
    log_event(ctx.root, "identity_" + ("rebind" if rebind else "bind"), slug=slug, outcome=outcome,
              identity_level=contract.get("identity_level"), identity_hold=contract.get("identity_hold"),
              message=msg, evidence=info.get("evidence"), session=sid)
    if outcome == "link_fail" or not gate_ok:
        return RC_REJECT
    return RC_OK


def cmd_authorize_irreversible(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    action_id = getattr(ctx.args, "action_id", None)
    if not slug or not action_id:
        return RC_USAGE
    if ctx.is_plugin_copy:
        return reject(ctx, "插件目录的 run_tool.py 不处理不可逆授权（需要 verify.json 已登记该动作）",
                      op="authorize-irreversible", slug=slug)
    contract, err = require_active_contract(ctx, slug)
    if err:
        return reject(ctx, err, op="authorize-irreversible", slug=slug)
    target = str(contract.get("target"))
    verify_dir, verify = find_verify_dir(ctx.root, target)
    if verify is None:
        return reject(ctx, f"找不到 verify-{target}/verify.json", op="authorize-irreversible",
                      slug=slug, rc=RC_ABSENT)
    ok_tool, tool_msg = check_tool_sha(verify, ctx.script_path)
    if not ok_tool:
        return reject(ctx, tool_msg, op="authorize-irreversible", slug=slug)
    actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    action = actions.get(action_id)
    if not isinstance(action, dict):
        return reject(ctx, f"动作 {action_id} 未在 verify.json.actions 登记，不能授权",
                      op="authorize-irreversible", slug=slug)
    if not action_is_irreversible(action) or action.get("irreversible_kind") not in IRREVERSIBLE_KINDS:
        return reject(ctx, f"动作 {action_id} 未标 irreversible 或缺少合法 irreversible_kind，不适用单次授权",
                      op="authorize-irreversible", slug=slug)
    script, serr = resolve_action_script(verify_dir, action)
    if serr or script is None:
        return reject(ctx, f"动作脚本无效：{serr}", op="authorize-irreversible", slug=slug)
    try:
        script_sha = sha256_file_raw(script)
    except OSError as exc:
        return reject(ctx, f"无法读取动作脚本：{exc}", op="authorize-irreversible", slug=slug)
    if str(action.get("sha256", "")).lower() != script_sha.lower():
        return reject(ctx, "动作脚本 sha256 与 verify.json 不一致，先修好再授权",
                      op="authorize-irreversible", slug=slug)
    params, perrs = normalize_params(action.get("params"), getattr(ctx.args, "params", None))
    if perrs:
        return reject(ctx, "参数校验失败：" + "; ".join(perrs), op="authorize-irreversible", slug=slug)
    if contains_t_marker(params):
        return reject(ctx, "不可逆动作的精确参数值不得为 T", op="authorize-irreversible", slug=slug)
    plan_safety, perr = extract_plan_safety(read_text_normalized(ctx.plan_dir(slug) / "plan.md")) \
        if (ctx.plan_dir(slug) / "plan.md").is_file() else (verify.get("safety") or {}, None)
    lerr = check_limits(plan_safety, action_id, params)
    if lerr:
        return reject(ctx, lerr, op="authorize-irreversible", slug=slug)
    ferr = check_forbidden(plan_safety, action_id, action, params)
    if ferr:
        return reject(ctx, ferr, op="authorize-irreversible", slug=slug)
    user_words = sanitize_words(ctx, getattr(ctx.args, "user_words", None))
    if not user_words:
        return reject(ctx, "缺少 --user-words（用户明确同意的原话摘要）", op="authorize-irreversible", slug=slug)
    session = resolve_session(ctx)
    grant = {
        "grant_id": uuid.uuid4().hex,
        "action_id": action_id,
        "irreversible_kind": action.get("irreversible_kind"),
        "params": params,
        "params_hash": json_hash(params),
        "user_words": user_words,
        "authorized_at": now_iso(),
        "script_sha256": script_sha,
        "consumed": False,
        "consumed_at": None,
        "session": session.get("sid"),
    }
    contract.setdefault("irreversible_grants", []).append(grant)
    contract.setdefault("history", []).append({
        "at": grant["authorized_at"], "op": "authorize-irreversible", "action_id": action_id,
        "params_hash": grant["params_hash"], "script_sha256": script_sha,
    })
    save_active_contract(ctx, slug, contract)
    log_event(ctx.root, "authorize_irreversible", slug=slug, action_id=action_id,
              params_hash=grant["params_hash"], script_sha256=script_sha,
              safety_sha_after=json_hash(plan_safety))
    emit(f"[run_tool] 已写入单次不可逆授权（grant_id={grant['grant_id']}）：{action_id}，"
         f"params={canonical_json(params)}；不影响 safety 哈希，合同仍有效；只可用一次")
    return RC_OK


def cmd_log_low_hazard(ctx: Ctx) -> int:
    slug = require_slug(ctx, optional=True)
    action_id = getattr(ctx.args, "action_id", None)
    if not action_id:
        return RC_USAGE
    if ctx.is_plugin_copy:
        return reject(ctx, "插件目录的 run_tool.py 不处理 --log-low-hazard", op="log-low-hazard", slug=slug)
    contract = None
    verify = None
    verify_dir = None
    if slug:
        contract, err = require_active_contract(ctx, slug)
        if err and (load_plan_state(ctx.root, slug) or {}).get("target_kind") != "software":
            return reject(ctx, err, op="log-low-hazard", slug=slug)
        if err:
            contract = None
    state = load_plan_state(ctx.root, slug) if slug else None
    target = None
    if contract:
        target = contract.get("target")
    elif isinstance(state, dict):
        target = state.get("target")
    if not target:
        return reject(ctx, "找不到 target（需要 active 合同或方案状态）", op="log-low-hazard", slug=slug)
    verify_dir, verify = find_verify_dir(ctx.root, str(target))
    if verify is None:
        return reject(ctx, f"找不到 verify-{target}/verify.json", op="log-low-hazard", slug=slug, rc=RC_ABSENT)
    actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
    action = actions.get(action_id)
    if not isinstance(action, dict):
        return reject(ctx, f"动作 {action_id} 未在 verify.json.actions 登记，不能登记低危动作",
                      op="log-low-hazard", slug=slug)
    cerr = classification_error(action)
    if cerr:
        return reject(ctx, f"动作 {action_id} 分类非法：{cerr}", op="log-low-hazard", slug=slug)
    if action.get("hazard") != "none":
        return reject(ctx, f"动作 {action_id} 不是低危动作（hazard != none）；高危动作必须回设计自检",
                      op="log-low-hazard", slug=slug)
    script, serr = resolve_action_script(verify_dir, action)
    if serr or script is None:
        return reject(ctx, serr, op="log-low-hazard", slug=slug)
    if not is_within(script, verify_dir / "scripts"):
        return reject(ctx, f"低危动作脚本必须位于 {verify_dir.name}/scripts/ 内", op="log-low-hazard", slug=slug)
    try:
        script_sha = sha256_file_raw(script)
    except OSError as exc:
        return reject(ctx, f"无法读取脚本：{exc}", op="log-low-hazard", slug=slug)
    if str(action.get("sha256", "")).lower() != script_sha.lower():
        return reject(ctx, "动作脚本 sha256 与 verify.json 不一致", op="log-low-hazard", slug=slug)
    session = resolve_session(ctx)
    entry = record_low_hazard(ctx, slug, contract, verify_dir, action_id, action, script_sha,
                              session.get("sid"), "log-low-hazard", always=True)
    emit(f"[run_tool] 已记录低危动作（{entry['event']}）：{action_id} sha256={script_sha}")
    log_event(ctx.root, "low_hazard_log", slug=slug, action_id=action_id, event=entry["event"], sha256=script_sha)
    return RC_OK


def cmd_revoke(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    path = ctx.contract_path(slug)
    contract = load_contract_file(path)
    if contract is None:
        return reject(ctx, f"找不到 active 合同 {path}", op="revoke", slug=slug)
    contract["revoked"] = True
    contract["revoked_at"] = now_iso()
    contract["revoked_reason"] = getattr(ctx.args, "reason", None) or "user revoked"
    contract.setdefault("history", []).append({
        "at": contract["revoked_at"], "op": "revoke", "reason": contract["revoked_reason"],
    })
    save_active_contract(ctx, slug, contract)
    log_event(ctx.root, "contract_revoke", slug=slug, target=contract.get("target"),
              reason=contract["revoked_reason"])
    emit(f"[run_tool] 合同已撤销：{slug}；后续动作被阻止，只保留 safe_stop")
    return RC_OK


def cmd_archive(ctx: Ctx) -> int:
    slug = require_slug(ctx)
    if not slug:
        return RC_USAGE
    path = ctx.contract_path(slug)
    contract = load_contract_file(path)
    if contract is None:
        return reject(ctx, f"找不到 active 合同 {path}", op="archive", slug=slug)
    dest = archive_contract(ctx, slug, contract, reason=getattr(ctx.args, "reason", None) or "archived")
    log_event(ctx.root, "contract_archive", slug=slug, target=contract.get("target"), archive_path=str(dest))
    emit(f"[run_tool] 合同已归档：{dest}")
    return RC_OK


def cmd_clear_halt(ctx: Ctx) -> int:
    if ctx.is_plugin_copy:
        return reject(ctx, "插件目录的 run_tool.py 不处理 --clear-halt", op="clear-halt")
    if not ctx.halt_path.is_file():
        emit("[run_tool] 当前没有硬件停止标记")
        return RC_OK
    user_words = sanitize_words(ctx, getattr(ctx.args, "user_words", None))
    if not user_words:
        return reject(ctx, "解除硬件停止标记需要 --user-words（用户确认已断电/已处理的摘要）", op="clear-halt")
    try:
        ctx.halt_path.unlink()
    except OSError as exc:
        return reject(ctx, f"无法删除停止标记：{exc}", op="clear-halt")
    log_event(ctx.root, "clear_halt", user_words=user_words)
    emit("[run_tool] 已解除硬件停止标记（请确认现场已断电并排除故障）")
    return RC_OK


def cmd_status(ctx: Ctx) -> int:
    slug = require_slug(ctx, optional=True)
    out = {"slug": slug}
    if slug:
        state = load_plan_state(ctx.root, slug)
        out["state"] = state
        contract, invalid = load_active_contract(ctx, slug)
        out["contract_path"] = str(ctx.contract_path(slug))
        out["contract_exists"] = ctx.contract_path(slug).is_file()
        out["contract_invalid"] = invalid
        if contract:
            out["contract"] = {
                "target": contract.get("target"), "target_kind": contract.get("target_kind"),
                "identity_level": contract.get("identity_level"),
                "identity_reason": contract.get("identity_reason"),
                "link_id": contract.get("link_id"),
                "link_confirm_mode": contract.get("link_confirm_mode"),
                "link_confirmed": contract_link_confirmed(contract),
                "identity_hold": contract.get("identity_hold"),
                "uid_checked_session": contract.get("uid_checked_session"),
                "bench": contract.get("bench"), "revoked": contract.get("revoked"),
                "archived": contract.get("archived"),
                "safety_sha256": contract.get("safety_sha256"),
                "irreversible_grants": contract.get("irreversible_grants"),
                "low_hazard_log": contract.get("low_hazard_log"),
            }
    emit(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return RC_OK


def require_slug(ctx: Ctx, optional: bool = False):
    slug = getattr(ctx.args, "slug", None)
    if slug:
        return str(slug).strip()
    if optional:
        return None
    return None


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

FLAG_OPS = (
    "create", "confirm_link", "bind_identity", "rebind", "set_bench",
    "log_low_hazard", "authorize_irreversible", "revoke", "archive", "status", "clear_halt",
)
PLUGIN_ALLOWED_OPS = {"create", "confirm_link", "set_bench", "revoke", "archive"}


def build_parser():
    p = argparse.ArgumentParser(
        prog="run_tool.py",
        description="embstack 登记动作执行入口与授权合同管理",
    )
    p.add_argument("rest", nargs="*", help="run <action_id>")
    p.add_argument("--project-root", default=None)
    p.add_argument("--slug")
    p.add_argument("--session-id")
    p.add_argument("--stdin-json", action="store_true")
    p.add_argument("--target")
    p.add_argument("--target-kind", choices=["hardware", "software"])
    p.add_argument("--approval-words")
    p.add_argument("--link-id", "--probe-sn", dest="link_id")
    p.add_argument("--power", choices=["off", "on"])
    p.add_argument("--actuators", choices=["off", "on"])
    p.add_argument("--note")
    p.add_argument("--action-id")
    p.add_argument("--params")
    p.add_argument("--user-words")
    p.add_argument("--reason")
    p.add_argument("--wait", type=float, default=None)
    p.add_argument("--timeout", type=float, default=None)
    p.add_argument("--json", action="store_true")
    p.add_argument("--version", action="store_true")
    for op in FLAG_OPS:
        if op == "confirm_link":
            p.add_argument("--confirm-link", "--confirm-probe", action="store_true", dest="confirm_link")
        else:
            p.add_argument("--" + op.replace("_", "-"), action="store_true", dest=op)
    return p


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


_VALUE_OPTS = {
    "--project-root", "--slug", "--session-id", "--target", "--target-kind",
    "--approval-words", "--link-id", "--probe-sn", "--power", "--actuators", "--note",
    "--action-id", "--params", "--user-words", "--reason", "--wait", "--timeout",
}


def _normalize_argv(argv):
    """把 `run <action_id>` 位置参数挪到末尾，允许选项写在它后面。"""
    argv = list(argv)
    out = []
    run_pair = None
    i = 0
    while i < len(argv):
        tok = argv[i]
        if tok in _VALUE_OPTS and i + 1 < len(argv):
            out.extend([tok, argv[i + 1]])
            i += 2
            continue
        if tok == "run" and run_pair is None and i + 1 < len(argv) and not argv[i + 1].startswith("-"):
            run_pair = ["run", argv[i + 1]]
            i += 2
            continue
        out.append(tok)
        i += 1
    if run_pair is not None:
        out.extend(run_pair)
    return out


def main(argv=None) -> int:
    _force_utf8_stdio()
    parser = build_parser()
    raw_argv = sys.argv[1:] if argv is None else list(argv)
    args = parser.parse_args(_normalize_argv(raw_argv))
    if args.version:
        print(VERSION)
        return RC_OK
    project_root = args.project_root or os.environ.get("EMBSTACK_PROJECT_ROOT") or os.getcwd()
    root = Path(project_root).absolute()
    ctx = Ctx(root, Path(__file__).resolve(), PLUGIN_ROOT, os.environ, args)

    ops = [op for op in FLAG_OPS if getattr(args, op)]
    if args.rest and args.rest[0] == "run":
        if ops:
            emit("不能在 run 的同时使用合同子命令", err=True)
            return RC_USAGE
        if len(args.rest) > 2:
            emit("用法：run_tool.py run <action_id> [--params JSON]", err=True)
            return RC_USAGE
        action_id = args.rest[1] if len(args.rest) > 1 else args.action_id
        return cmd_run(ctx, action_id, args.params)
    if args.rest:
        emit(f"未知子命令：{args.rest[0]}（支持 run <action_id> 或 --<合同子命令>）", err=True)
        return RC_USAGE
    if len(ops) != 1:
        parser.print_usage(sys.stderr)
        return RC_USAGE
    op = ops[0]
    if ctx.is_plugin_copy and op not in PLUGIN_ALLOWED_OPS:
        return reject(ctx, f"插件目录的 run_tool.py 只处理不碰板的合同子命令"
                           "（--create/--confirm-link（兼容 --confirm-probe）/--set-bench/--revoke/--archive）",
                      op=op)
    if op in ("create", "confirm_link", "set_bench", "bind_identity", "rebind",
              "authorize_irreversible", "log_low_hazard", "revoke", "archive"):
        if not getattr(args, "slug", None):
            emit(f"--{op.replace('_', '-')} 需要 --slug", err=True)
            return RC_USAGE
    try:
        if op == "create":
            return cmd_create(ctx)
        if op == "confirm_link":
            return cmd_confirm_link(ctx)
        if op == "set_bench":
            if not args.power:
                emit("--set-bench 需要 --power off|on", err=True)
                return RC_USAGE
            return cmd_set_bench(ctx)
        if op == "bind_identity":
            return cmd_bind_identity(ctx, rebind=False)
        if op == "rebind":
            return cmd_bind_identity(ctx, rebind=True)
        if op == "log_low_hazard":
            return cmd_log_low_hazard(ctx)
        if op == "authorize_irreversible":
            return cmd_authorize_irreversible(ctx)
        if op == "revoke":
            return cmd_revoke(ctx)
        if op == "archive":
            return cmd_archive(ctx)
        if op == "clear_halt":
            return cmd_clear_halt(ctx)
        if op == "status":
            return cmd_status(ctx)
    except Exception as exc:  # 防御：未预期异常也要留日志
        log_event(ctx.root, "run_tool_error", op=op, error=repr(exc))
        emit(f"[run_tool] 内部错误：{exc}", err=True)
        return RC_REJECT
    return RC_USAGE


if __name__ == "__main__":
    sys.exit(main())





