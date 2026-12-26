#!/usr/bin/env python3
"""embstack setup_rules.py — setup-embstack 的差异、备份、原子写入与 settings.json 合并。

配置目录：--config-dir DIR > 环境 CLAUDE_CONFIG_DIR > ~/.claude。
--harness antigravity：默认配置目录改为 ~/.gemini/config；写入时自动加 `trigger: always_on`
头部（没有合法 trigger 的规则会被静默丢弃）；不支持 settings_allow。
--harness codex：默认配置目录改为 CODEX_HOME 或 ~/.codex；规则写进 AGENTS.md 里
embstack:begin 与 embstack:end 两个标记之间，其余内容不动；同时生成实施子代理的角色文件
agents/embstack-embedded-agent.toml（列在 extra_files 里）；不支持 settings_allow。
conflict_edits 可以指向 AGENTS.md 本身，只作用于标记以外的内容，差异并进 rules_diff。
apply、remove 要带和 preview 同样的 --harness，否则找不到待执行记录。
落点：<config_dir>/rules/embstack.md；备份：<config_dir>/embstack-backup/<plan_id>/（绝不落在 rules/ 下）。

子命令（接口约定，供 setup-embstack 技能调用）：
  status  [--config-dir DIR]
      只读。stdout JSON：
      {config_dir, rules_path, rules_exists, rules_version, backup_root,
       settings_paths, conflict_candidates:[{path,line,text,reason}]}
  preview --spec <spec.json> [--config-dir DIR]
      不修改目标文件。算 diff、备份将被改的目标文件、写 pending.json（单次有效）。
      spec 结构：{"rules_content": str,
                  "conflict_edits": [{"path","find","replace","reason"}],
                  "settings_allow": ["Edit(.agents/plans/**)"]}
      stdout JSON：{plan_id, backup_dir, rules_path, rules_changed, rules_diff,
                    settings:{path, added, diff}, file_edits:[{path, diff}],
                    extra_files:[{path, changed, diff}],
                    conflict_candidates, warnings}
  apply --plan-id <id> [--config-dir DIR]
      校验 pending 存在、目标文件 sha256 与预览一致、每个 edit 的 find 恰好出现一次；
      任一不满足则不改任何文件并退出码 3（pending 同时失效，需重新 preview）。
      通过后原子写入：整体覆盖 embstack.md；按 find→replace 精确改授权过的冲突文件；
      settings.json 只做 JSON 合并（permissions.allow 追加去重，保留其他键）；
      写 manifest.json 并删除 pending.json。stdout 结果 JSON。
  commit --plan-id <id> [--config-dir DIR]
      兼容别名，行为与 apply 完全一致（新文档统一用 apply）。
  remove [--config-dir DIR]
      删除 embstack.md（codex：删除 AGENTS.md 里的 embstack 段和角色文件）；
      stdout JSON 列出 apply 留下的 backups 与可回退文件清单。

退出码：0 成功；2 用法/环境错误；3 校验失败需重新 preview。
"""
from __future__ import annotations

import argparse
import datetime
import difflib
import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import uuid
from pathlib import Path

RULES_VERSION_RE = re.compile(r"embstack:rules\s+version=(\S+)")
CONFLICT_PATTERNS = [
    (re.compile(r"(未|没有|未经).{0,8}(同意|授权|许可).{0,16}(不|禁止|勿|不要|不得).{0,8}(写|改|修改|编辑|动)"
                r"|不允许.{0,12}(写代码|修改文件|改文件)"
                r"|改(文件|代码)前.{0,12}(必须|先|需要).{0,8}(同意|确认|授权)"
                r"|(不|禁止|勿).{0,4}(写代码|修改文件).{0,10}(同意|授权|确认)"),
     "写文件禁令：可能与本规则第 4 节方案阶段可写文件清单冲突"),
    (re.compile(r"(回复|回答|对话).{0,10}(语言|必须|一律|只能)|必须说中文|回复语言|用中文(回复|回答)"),
     "回复语言规则：可能与协作规范重复或矛盾"),
    (re.compile(r"(子代理|subagent|agent).{0,16}(model|模型|effort|推理)"),
     "子代理模型路由：可能与 embstack 模型路由重复或矛盾"),
    # 这里拆开写旧名，是为了让静态校验器仍能检出旧 pstack 体系规则残留，不是残留本身。
    (re.compile(r"(编号问题|裸序号|\.agents/plans|embstack|pstack|" "pote" "to" r"|plan\.md)"),
     "旧规则/embstack 遗留：可能重复或需要迁移"),
]
MAX_SCAN_LINES = 3000
MAX_CANDIDATES_PER_FILE = 50


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


HARNESSES = ("claude-code", "antigravity", "codex")
ANTIGRAVITY_FRONTMATTER = "---\ntrigger: always_on\n---\n\n"
ANTIGRAVITY_RULE_MAX_BYTES = 24000
CODEX_DOC_MAX_BYTES = 32768  # project_doc_max_bytes 的默认值
CODEX_BEGIN = "<!-- embstack:begin 由 /embstack:setup-embstack 管理；重跑会覆盖到 embstack:end 为止的内容 -->"
CODEX_END = "<!-- embstack:end -->"
CODEX_BLOCK_RE = re.compile(r"<!-- embstack:begin\b[^\n]*?-->.*?<!-- embstack:end -->(?:\r?\n)?", re.S)
CODEX_ROLE_NAME = "embstack_embedded"
CODEX_ROLE_MARK = "# embstack:role "
AGENT_SOURCE = Path(__file__).resolve().parent.parent / "harness" / "claude-code" / "agents" / "embedded-agent.md"


def resolve_config_dir(arg=None, harness: str = "claude-code") -> Path:
    if arg:
        return Path(arg).expanduser().absolute()
    if harness == "antigravity":
        return (Path.home() / ".gemini" / "config").absolute()
    if harness == "codex":
        return Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex").expanduser().absolute()
    env = os.environ.get("CLAUDE_CONFIG_DIR")
    if env:
        return Path(env).expanduser().absolute()
    return (Path.home() / ".claude").absolute()


def rules_path_of(config_dir: Path, harness: str = "claude-code") -> Path:
    if harness == "codex":
        return config_dir / "AGENTS.md"
    return config_dir / "rules" / "embstack.md"


def split_codex_block(text: str):
    """把 AGENTS.md 拆成 (前文, embstack 段或 None, 后文)。标记不成对时抛 ValueError。"""
    begins, ends = text.count("<!-- embstack:begin"), text.count(CODEX_END)
    m = CODEX_BLOCK_RE.search(text)
    if begins != ends or begins > 1 or (begins == 1 and m is None):
        raise ValueError("AGENTS.md 里的 embstack:begin / embstack:end 标记不成对或有多段，请先手工修好")
    if m is None:
        return text, None, ""
    return text[:m.start()], m.group(0), text[m.end():]


def join_codex_block(before: str, had_block: bool, after: str, rules: str) -> str:
    nl = "\r\n" if "\r\n" in before + after else "\n"
    if before.strip("\ufeff") and not had_block:
        before += (nl if before.endswith("\n") else nl * 2)
    block = f"{CODEX_BEGIN}\n{rules.strip()}\n{CODEX_END}\n".replace("\r\n", "\n")
    return before + block.replace("\n", nl) + after


def codex_role_path(config_dir: Path) -> Path:
    return config_dir / "agents" / "embstack-embedded-agent.toml"


def codex_role_text() -> str:
    """实施子代理的 Codex 角色文件，由 Claude Code 那份定义生成，避免多存一份正文。"""
    text = AGENT_SOURCE.read_text(encoding="utf-8").replace("\r\n", "\n")
    _, head, body = text.split("---\n", 2)
    description = next(line.split(":", 1)[1].strip() for line in head.splitlines() if line.startswith("description:"))
    body = body.strip()
    if "'''" in body:
        raise ValueError("子代理定义正文含有三个单引号，无法写成 TOML 字面字符串")
    return (f"{CODEX_ROLE_MARK}由 /embstack:setup-embstack 生成；重跑该命令会覆盖本文件\n"
            f'name = "{CODEX_ROLE_NAME}"\n'
            f"description = {json.dumps(description, ensure_ascii=False)}\n"
            f"developer_instructions = '''\n{body}\n'''\n")


def backup_root_of(config_dir: Path) -> Path:
    return config_dir / "embstack-backup"


def is_within(child: Path, parent: Path) -> bool:
    try:
        c = os.path.normcase(os.path.realpath(str(child)))
        p = os.path.normcase(os.path.realpath(str(parent)))
    except OSError:
        c, p = os.path.normcase(str(child)), os.path.normcase(str(parent))
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file_or_none(path: Path):
    try:
        return sha256_bytes(path.read_bytes())
    except OSError:
        return None


def read_text(path: Path) -> str:
    raw = path.read_bytes()
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return raw.decode("utf-8", errors="replace")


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


def unified_diff(old: str, new: str, fromfile: str, tofile: str) -> str:
    lines = list(difflib.unified_diff(old.splitlines(keepends=True),
                                      new.splitlines(keepends=True),
                                      fromfile=fromfile, tofile=tofile))
    return "".join(lines)


def _scan_text_file(path: Path, candidates: list) -> None:
    try:
        text = read_text(path)
    except OSError:
        return
    # embstack 自己写的那段不算冲突；换成等量空行，行号不变。
    text = CODEX_BLOCK_RE.sub(lambda m: "\n" * m.group(0).count("\n"), text)
    count = 0
    for lineno, line in enumerate(text.splitlines()[:MAX_SCAN_LINES], start=1):
        stripped = line.strip()
        if not stripped:
            continue
        for pattern, reason in CONFLICT_PATTERNS:
            if pattern.search(stripped):
                candidates.append({"path": str(path), "line": lineno,
                                   "text": stripped[:200], "reason": reason})
                count += 1
                break
        if count >= MAX_CANDIDATES_PER_FILE:
            break


def _scan_settings(path: Path, candidates: list) -> None:
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        if path.exists():
            candidates.append({"path": str(path), "line": 0, "text": "<无法解析的 JSON>",
                               "reason": "settings.json 无法解析：写入前需用户确认"})
        return
    if not isinstance(data, dict):
        return
    perms = data.get("permissions")
    if not isinstance(perms, dict):
        return
    for bucket in ("deny", "ask"):
        entries = perms.get(bucket)
        if not isinstance(entries, list):
            continue
        for e in entries:
            if not isinstance(e, str):
                continue
            if (".agents/plans" in e or ".agents" in e) and ("Edit" in e or "Write" in e or e.strip() == ".agents"):
                candidates.append({"path": str(path), "line": 0, "text": f"permissions.{bucket}: {e}",
                                   "reason": f"权限拦截：permissions.{bucket} 可能拦住方案目录写入"})
            elif re.match(r"^(Edit|Write|MultiEdit)\((\.agents|\*\*|/)", e) and ".agents/plans" not in e:
                candidates.append({"path": str(path), "line": 0, "text": f"permissions.{bucket}: {e}",
                                   "reason": f"权限拦截：可能拦住方案目录写入"})
    allow = perms.get("allow")
    if isinstance(allow, list):
        for e in allow:
            if isinstance(e, str) and ".agents/local" in e:
                candidates.append({"path": str(path), "line": 0, "text": f"permissions.allow: {e}",
                                   "reason": "权限放宽：不应放行 .agents/local/（含合同摘要与探针锁）"})


def collect_conflict_candidates(config_dir: Path, project_dir: Path | None = None, harness: str = "claude-code"):
    candidates = []
    rules_dir = config_dir / "rules"
    if rules_dir.is_dir():
        try:
            for f in sorted(rules_dir.glob("*.md")):
                if f.name == "embstack.md":
                    continue
                _scan_text_file(f, candidates)
        except OSError:
            pass
    proj = project_dir or Path.cwd()
    if harness == "antigravity":
        for folder in (config_dir, config_dir.parent, proj):
            for name in ("AGENTS.md", "GEMINI.md"):
                if (folder / name).is_file():
                    _scan_text_file(folder / name, candidates)
        return candidates, []
    if harness == "codex":
        for folder in (config_dir, proj):
            for name in ("AGENTS.override.md", "AGENTS.md"):
                if (folder / name).is_file():
                    _scan_text_file(folder / name, candidates)
        return candidates, []
    for claude_md in (config_dir / "CLAUDE.md",):
        if claude_md.is_file():
            _scan_text_file(claude_md, candidates)
    proj_claude = proj / "CLAUDE.md"
    if proj_claude.is_file() and not is_within(proj_claude, config_dir):
        _scan_text_file(proj_claude, candidates)
    settings_paths = [config_dir / "settings.json"]
    proj_settings = proj / ".claude" / "settings.json"
    if proj_settings.is_file() and not is_within(proj_settings, config_dir):
        settings_paths.append(proj_settings)
    for sp in settings_paths:
        if sp.is_file():
            _scan_settings(sp, candidates)
    return candidates, settings_paths


def rules_status(harness: str, config_dir=None, project_root=None) -> dict:
    """只读：规则文件状态与冲突候选。status 子命令和 preflight.py 共用。"""
    cfg = resolve_config_dir(config_dir, harness)
    rp = rules_path_of(cfg, harness)
    exists = rp.is_file()
    version = None
    block = ""
    if exists and harness == "codex":
        try:
            block = split_codex_block(read_text(rp))[1] or ""
        except ValueError as exc:
            print(f"setup_rules status: {exc}", file=sys.stderr)
        exists = bool(block)
    if exists:
        try:
            head = "\n".join((block or read_text(rp)).splitlines()[:6])  # Antigravity 的文件前面有头部
            m = RULES_VERSION_RE.search(head)
            version = m.group(1) if m else None
        except OSError:
            pass
    candidates, settings_paths = collect_conflict_candidates(
        cfg, Path(project_root) if project_root else None, harness)
    return {
        "harness": harness,
        "config_dir": str(cfg),
        "rules_path": str(rp),
        "rules_exists": exists,
        "rules_version": version,
        "backup_root": str(backup_root_of(cfg)),
        "settings_paths": [str(p) for p in settings_paths],
        "conflict_candidates": candidates,
    }


def cmd_status(args) -> int:
    out = rules_status(args.harness, args.config_dir, args.project_root)
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _load_spec(spec_path: Path):
    try:
        data = json.loads(spec_path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取 spec：{exc}")
    if not isinstance(data, dict):
        raise ValueError("spec 必须是 JSON 对象")
    rules_content = data.get("rules_content")
    if not isinstance(rules_content, str) or not rules_content.strip():
        raise ValueError("spec.rules_content 必须是非空字符串")
    if rules_content.startswith("---"):
        # 规则文件不带 frontmatter
        first_line = rules_content.splitlines()[0].strip()
        if first_line == "---":
            raise ValueError("rules_content 不允许带 frontmatter（第一行应为版本标记注释）")
    edits = data.get("conflict_edits", [])
    if edits is None:
        edits = []
    if not isinstance(edits, list):
        raise ValueError("spec.conflict_edits 必须是列表")
    norm_edits = []
    for i, e in enumerate(edits):
        if not isinstance(e, dict):
            raise ValueError(f"conflict_edits[{i}] 必须是对象")
        p = e.get("path")
        find = e.get("find")
        replace = e.get("replace")
        if not isinstance(p, str) or not p.strip():
            raise ValueError(f"conflict_edits[{i}].path 缺失")
        if not isinstance(find, str) or find == "":
            raise ValueError(f"conflict_edits[{i}].find 必须是非空字符串")
        if not isinstance(replace, str):
            raise ValueError(f"conflict_edits[{i}].replace 必须是字符串")
        norm_edits.append({"path": p, "find": find, "replace": replace,
                           "reason": e.get("reason", "")})
    settings_allow = data.get("settings_allow", [])
    if settings_allow is None:
        settings_allow = []
    if not isinstance(settings_allow, list) or not all(isinstance(x, str) and x.strip() for x in settings_allow):
        raise ValueError("spec.settings_allow 必须是字符串列表")
    return {"rules_content": rules_content, "conflict_edits": norm_edits,
            "settings_allow": settings_allow}


def _merge_settings(existing: dict, allow_items: list):
    """不修改入参：返回 (new_dict, added_list)。"""
    data = json.loads(json.dumps(existing)) if existing else {}
    perms = data.get("permissions")
    if not isinstance(perms, dict):
        perms = {}
        data["permissions"] = perms
    allow = perms.get("allow")
    if not isinstance(allow, list):
        allow = []
        perms["allow"] = allow
    added = []
    for item in allow_items:
        if item not in allow:
            allow.append(item)
            added.append(item)
    return data, added


def _invalidate_all_pending(backup_root: Path) -> None:
    if not backup_root.is_dir():
        return
    for d in backup_root.iterdir():
        if d.is_dir():
            p = d / "pending.json"
            if p.is_file():
                try:
                    p.unlink()
                except OSError:
                    pass


def _same_path(a, b) -> bool:
    return os.path.normcase(str((Path.cwd() / Path(a).expanduser()).absolute())) == os.path.normcase(str(b))


def cmd_preview(args) -> int:
    cfg = resolve_config_dir(args.config_dir, args.harness)
    spec_path = Path(args.spec)
    try:
        spec = _load_spec(spec_path)
    except ValueError as exc:
        print(f"setup_rules preview: {exc}", file=sys.stderr)
        return 2
    codex = args.harness == "codex"
    if args.harness != "claude-code" and spec["settings_allow"]:
        print(f"setup_rules preview: {args.harness} 没有对应的 settings.json 放行项，请去掉 settings_allow", file=sys.stderr)
        return 2
    rp = rules_path_of(cfg, args.harness)
    rules_dir = rp.parent
    backup_root = backup_root_of(cfg)
    codex_parts = None
    if codex:
        try:
            old = rp.read_bytes().decode("utf-8") if rp.is_file() else ""
            codex_parts = split_codex_block(old)
        except UnicodeDecodeError:
            print(f"setup_rules preview: {rp} 不是 UTF-8 编码，请先转换再重试", file=sys.stderr)
            return 3
        except ValueError as exc:
            print(f"setup_rules preview: {exc}", file=sys.stderr)
            return 3
    elif is_within(backup_root, rules_dir):
        print("setup_rules preview: 备份目录不能位于 rules/ 下", file=sys.stderr)
        return 2
    stamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%d-%H%M%S")
    plan_id = f"{stamp}-{uuid.uuid4().hex[:8]}"
    backup_dir = backup_root / plan_id
    backup_dir.mkdir(parents=True, exist_ok=False)
    _invalidate_all_pending(backup_root)

    warnings = []
    backups = []
    backup_names = set()

    def backup_target(target: Path, label: str):
        existed = target.is_file()
        sha = sha256_file_or_none(target) if existed else None
        bfile = None
        if existed:
            base = label or target.name
            bfile = base
            n = 1
            while bfile in backup_names:
                n += 1
                bfile = f"{n}-{base}"
            backup_names.add(bfile)
            shutil.copyfile(str(target), str(backup_dir / bfile))
        backups.append({"target_path": str(target), "backup_file": bfile,
                        "existed": existed, "sha256_before": sha})
        return existed, sha

    # --- rules ---
    rules_existed, rules_sha = backup_target(rp, rp.name)
    old_rules = read_text(rp) if rules_existed else ""
    new_rules = spec["rules_content"]
    if args.harness == "antigravity":
        new_rules = ANTIGRAVITY_FRONTMATTER + new_rules
        size = len(new_rules.encode("utf-8"))
        if size > ANTIGRAVITY_RULE_MAX_BYTES:
            warnings.append(f"规则文件 {size} 字节，超过 Antigravity 单文件上限 {ANTIGRAVITY_RULE_MAX_BYTES}，超出部分会被截断，请精简")
    if codex:
        before, block, after = codex_parts
        for i, e in enumerate(spec["conflict_edits"]):
            if not _same_path(e["path"], rp):
                continue
            count = before.count(e["find"]) + after.count(e["find"])
            if count != 1:
                print(f"setup_rules preview: conflict_edits[{i}] 的 find 在 {rp} 的 embstack 段以外出现 {count} 次（必须恰好 1 次）",
                      file=sys.stderr)
                return 3
            before, after = before.replace(e["find"], e["replace"]), after.replace(e["find"], e["replace"])
        spec["conflict_edits"] = [e for e in spec["conflict_edits"] if not _same_path(e["path"], rp)]
        new_rules = join_codex_block(before, block is not None, after, new_rules)
        size = len(new_rules.encode("utf-8"))
        if size > CODEX_DOC_MAX_BYTES:
            warnings.append(f"AGENTS.md 共 {size} 字节，超过 Codex 默认上限 {CODEX_DOC_MAX_BYTES}，超出部分可能被截断，请精简")
        if (cfg / "AGENTS.override.md").is_file():
            warnings.append(f"{cfg / 'AGENTS.override.md'} 存在，Codex 会改读它而忽略 AGENTS.md，写入的规则不会生效")
    rules_changed = (not rules_existed) or (old_rules != new_rules)
    rules_diff = unified_diff(old_rules, new_rules, str(rp) + ("" if rules_existed else " (new)"), str(rp))

    # --- extra files ---
    extra_out = []
    pending_extra = []
    if codex:
        role_path = codex_role_path(cfg)
        role_new = codex_role_text()
        existed, sha = backup_target(role_path, role_path.name)
        role_old = read_text(role_path) if existed else ""
        extra_out.append({"path": str(role_path), "changed": role_old != role_new,
                          "diff": unified_diff(role_old, role_new, str(role_path) + ("" if existed else " (new)"),
                                               str(role_path))})
        pending_extra.append({"path": str(role_path), "existed": existed, "sha256_before": sha,
                              "new_content": role_new})

    # --- conflict edits ---
    file_edits = []
    pending_edits = []
    for i, e in enumerate(spec["conflict_edits"]):
        raw_path = Path(e["path"]).expanduser()
        target = raw_path if raw_path.is_absolute() else (Path.cwd() / raw_path)
        target = target.absolute()
        if os.path.normcase(str(target)) == os.path.normcase(str(rp)):
            print("setup_rules preview: conflict_edits 不能指向 embstack.md（规则文件由 rules_content 覆盖）",
                  file=sys.stderr)
            return 2
        if not target.is_file():
            print(f"setup_rules preview: conflict_edits 目标不存在：{target}", file=sys.stderr)
            return 2
        existed, sha = backup_target(target, target.name)
        if not existed:
            print(f"setup_rules preview: 无法备份 {target}", file=sys.stderr)
            return 2
        old_text = read_text(target)
        count = old_text.count(e["find"])
        if count != 1:
            print(f"setup_rules preview: conflict_edits[{i}] 的 find 在 {target} 中出现 {count} 次（必须恰好 1 次）",
                  file=sys.stderr)
            return 3
        new_text = old_text.replace(e["find"], e["replace"], 1)
        if new_text == old_text:
            warnings.append(f"conflict_edits[{i}] 的 find 与 replace 相同，{target} 不会变化")
        file_edits.append({"path": str(target),
                           "diff": unified_diff(old_text, new_text, str(target), str(target)),
                           "find": e["find"], "replace": e["replace"], "reason": e.get("reason", "")})
        pending_edits.append({
            "path": str(target), "find": e["find"], "replace": e["replace"],
            "reason": e.get("reason", ""), "sha256_before": sha,
        })

    # --- settings ---
    settings_path = cfg / "settings.json"
    settings_out = {"path": str(settings_path), "added": [], "diff": ""}
    pending_settings = None
    if spec["settings_allow"]:
        existed, sha = backup_target(settings_path, "settings.json")
        if existed:
            try:
                existing = json.loads(read_text(settings_path))
                if not isinstance(existing, dict):
                    raise ValueError("顶层不是对象")
            except ValueError as exc:
                print(f"setup_rules preview: settings.json 无法解析：{exc}", file=sys.stderr)
                return 3
        else:
            existing = {}
        merged, added = _merge_settings(existing, spec["settings_allow"])
        before_text = json.dumps(existing, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        after_text = json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        settings_out = {
            "path": str(settings_path),
            "added": added,
            "diff": unified_diff(before_text, after_text,
                                 str(settings_path) + ("" if existed else " (new)"), str(settings_path)),
        }
        if not added:
            warnings.append("settings_allow 里的条目都已存在，settings.json 不会变化")
        pending_settings = {
            "path": str(settings_path), "existed": existed, "sha256_before": sha,
            "allow": added, "merged": merged,
        }
    else:
        settings_out["path"] = str(settings_path)

    candidates, _sp = collect_conflict_candidates(
        cfg, Path(args.project_root) if args.project_root else None, args.harness)

    pending = {
        "plan_id": plan_id,
        "created_at": now_iso(),
        "config_dir": str(cfg),
        "rules": {"path": str(rp), "existed": rules_existed, "sha256_before": rules_sha,
                  "new_content": new_rules, "changed": rules_changed},
        "edits": pending_edits,
        "extra_files": pending_extra,
        "settings": pending_settings,
        "backups": backups,
    }
    manifest = {
        "plan_id": plan_id,
        "created_at": pending["created_at"],
        "backup_dir": str(backup_dir),
        "committed": False,
        "backups": backups,
        "writes": [],
    }
    atomic_write_text(backup_dir / "manifest.json",
                      json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    atomic_write_text(backup_dir / "pending.json",
                      json.dumps(pending, ensure_ascii=False, indent=2, sort_keys=True) + "\n")

    out = {
        "plan_id": plan_id,
        "backup_dir": str(backup_dir),
        "rules_path": str(rp),
        "rules_changed": rules_changed,
        "rules_diff": rules_diff,
        "settings": settings_out,
        "file_edits": [{"path": fe["path"], "diff": fe["diff"], "reason": fe["reason"]}
                       for fe in file_edits],
        "extra_files": extra_out,
        "conflict_candidates": candidates,
        "warnings": warnings,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _fail_commit(backup_dir: Path | None, plan_id: str, message: str) -> int:
    if backup_dir is not None:
        p = backup_dir / "pending.json"
        if p.is_file():
            try:
                p.unlink()
            except OSError:
                pass
    print(json.dumps({"plan_id": plan_id, "committed": False, "error": message,
                      "re_preview_required": True}, ensure_ascii=False))
    print(f"setup_rules apply: {message}", file=sys.stderr)
    return 3


def cmd_commit(args) -> int:
    cfg = resolve_config_dir(args.config_dir, args.harness)
    plan_id = args.plan_id
    backup_root = backup_root_of(cfg)
    backup_dir = backup_root / plan_id
    pending_path = backup_dir / "pending.json"
    if not pending_path.is_file():
        return _fail_commit(None, plan_id, "找不到待执行记录 pending.json（可能已使用或已失效），请重新 preview")
    try:
        pending = json.loads(pending_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _fail_commit(backup_dir, plan_id, f"pending.json 无法解析：{exc}")
    if pending.get("plan_id") != plan_id:
        return _fail_commit(backup_dir, plan_id, "pending.json 的 plan_id 不匹配")

    rp = Path(pending["rules"]["path"])
    rules_existed = bool(pending["rules"]["existed"])
    rules_sha_before = pending["rules"].get("sha256_before")

    # ---------- 第一阶段：全部校验，不改任何文件 ----------
    if args.harness != "codex" and is_within(backup_root, rp.parent):
        return _fail_commit(backup_dir, plan_id, "备份目录不能位于 rules/ 下")
    if not rp.is_file():
        if rules_existed:
            return _fail_commit(backup_dir, plan_id,
                                f"{rp.name} 在预览后被删除：{rp}；差异已变化，请重新 preview")
    else:
        if not rules_existed:
            return _fail_commit(backup_dir, plan_id,
                                f"{rp.name} 在预览后被创建：{rp}；差异已变化，请重新 preview")
        cur = sha256_file_or_none(rp)
        if cur != rules_sha_before:
            return _fail_commit(backup_dir, plan_id,
                                f"{rp.name} 在预览后被修改：差异已变化，请重新 preview")
    for x in pending.get("extra_files") or []:
        if sha256_file_or_none(Path(x["path"])) != x.get("sha256_before"):
            return _fail_commit(backup_dir, plan_id, f"{x['path']} 在预览后已变化，请重新 preview")

    edits_plan = []
    for i, e in enumerate(pending.get("edits") or []):
        target = Path(e["path"])
        cur = sha256_file_or_none(target)
        if cur is None or cur != e.get("sha256_before"):
            return _fail_commit(backup_dir, plan_id,
                                f"被授权修改的文件 {target} 在预览后已变化（或不存在），请重新 preview")
        try:
            old_text = read_text(target)
        except OSError as exc:
            return _fail_commit(backup_dir, plan_id, f"无法读取 {target}：{exc}")
        cnt = old_text.count(e["find"])
        if cnt != 1:
            return _fail_commit(backup_dir, plan_id,
                                f"{target} 中 find 片段出现 {cnt} 次（必须恰好 1 次），请重新 preview")
        new_text = old_text.replace(e["find"], e["replace"], 1)
        edits_plan.append({"path": target, "new_text": new_text, "edit": e})

    settings_plan = None
    if pending.get("settings"):
        sp = Path(pending["settings"]["path"])
        cur = sha256_file_or_none(sp)
        expected = pending["settings"].get("sha256_before")
        if expected is None:
            if cur is not None:
                return _fail_commit(backup_dir, plan_id,
                                    f"{sp} 在预览后被创建：差异已变化，请重新 preview")
            existing = {}
        else:
            if cur != expected:
                return _fail_commit(backup_dir, plan_id,
                                    f"{sp} 在预览后被修改：差异已变化，请重新 preview")
            try:
                existing = json.loads(read_text(sp))
                if not isinstance(existing, dict):
                    raise ValueError("顶层不是对象")
            except ValueError as exc:
                return _fail_commit(backup_dir, plan_id, f"{sp} 无法解析：{exc}")
        merged, added = _merge_settings(existing, pending["settings"].get("allow") or [])
        if added != (pending["settings"].get("allow") or []):
            # 预览后 allow 列表被部分满足：仍可写，但只记实际新增
            pass
        settings_plan = {"path": sp, "merged": merged, "added": added,
                         "new_text": json.dumps(merged, ensure_ascii=False, indent=2, sort_keys=True) + "\n"}

    # ---------- 第二阶段：写入 ----------
    writes = []
    new_rules = pending["rules"]["new_content"]
    before = sha256_file_or_none(rp)
    atomic_write_text(rp, new_rules)
    writes.append({"path": str(rp), "kind": "rules", "sha256_before": before,
                   "sha256_after": sha256_file_or_none(rp)})
    for x in pending.get("extra_files") or []:
        target = Path(x["path"])
        atomic_write_text(target, x["new_content"])
        writes.append({"path": str(target), "kind": "extra_file", "sha256_before": x.get("sha256_before"),
                       "sha256_after": sha256_file_or_none(target)})
    for item in edits_plan:
        target = item["path"]
        before = sha256_file_or_none(target)
        atomic_write_text(target, item["new_text"])
        writes.append({"path": str(target), "kind": "conflict_edit",
                       "reason": item["edit"].get("reason", ""),
                       "sha256_before": before, "sha256_after": sha256_file_or_none(target)})
    if settings_plan:
        before = sha256_file_or_none(settings_plan["path"])
        atomic_write_text(settings_plan["path"], settings_plan["new_text"])
        writes.append({"path": str(settings_plan["path"]), "kind": "settings_merge",
                       "added": settings_plan["added"],
                       "sha256_before": before, "sha256_after": sha256_file_or_none(settings_plan["path"])})

    manifest_path = backup_dir / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        manifest = {"plan_id": plan_id, "backups": pending.get("backups", [])}
    manifest.update({
        "committed": True,
        "committed_at": now_iso(),
        "writes": writes,
        "settings_added": settings_plan["added"] if settings_plan else [],
    })
    atomic_write_text(manifest_path, json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True) + "\n")
    try:
        pending_path.unlink()
    except OSError:
        pass
    out = {
        "plan_id": plan_id,
        "backup_dir": str(backup_dir),
        "committed": True,
        "rules_path": str(rp),
        "writes": writes,
        "settings_added": settings_plan["added"] if settings_plan else [],
        "next_step": "提醒用户新开会话后规则才会自动加载",
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def _remove_codex(cfg: Path, rp: Path) -> bool:
    """只删 embstack 写入的那一段和角色文件，AGENTS.md 其余内容原样保留。"""
    removed = False
    if rp.is_file():
        before, block, after = split_codex_block(rp.read_bytes().decode("utf-8"))
        if block is not None:
            nl = "\r\n" if "\r\n" in block else "\n"
            if before.endswith(nl * 2):
                before = before[:-len(nl)]  # 写入时补的空行
            if (before + after).strip("\ufeff \t\r\n"):
                atomic_write_text(rp, before + after)
            else:
                rp.unlink()
            removed = True
    role = codex_role_path(cfg)
    if role.is_file() and read_text(role).startswith(CODEX_ROLE_MARK):
        role.unlink()
        removed = True
    return removed


def cmd_remove(args) -> int:
    cfg = resolve_config_dir(args.config_dir, args.harness)
    rp = rules_path_of(cfg, args.harness)
    removed = False
    if args.harness == "codex":
        try:
            removed = _remove_codex(cfg, rp)
        except (OSError, ValueError) as exc:
            print(f"setup_rules remove: 无法从 {rp} 移除：{exc}", file=sys.stderr)
            return 2
    elif rp.is_file():
        try:
            rp.unlink()
            removed = True
        except OSError as exc:
            print(f"setup_rules remove: 无法删除 {rp}：{exc}", file=sys.stderr)
            return 2
    backup_root = backup_root_of(cfg)
    backups = []
    revertible = []
    if backup_root.is_dir():
        try:
            dirs = sorted([d for d in backup_root.iterdir() if d.is_dir()], key=lambda p: p.name, reverse=True)
        except OSError:
            dirs = []
        for d in dirs:
            backups.append(str(d))
            manifest = None
            try:
                manifest = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass
            written_paths = set()
            if isinstance(manifest, dict):
                for w in manifest.get("writes") or []:
                    if isinstance(w, dict) and w.get("path"):
                        written_paths.add(str(w["path"]))
                for b in manifest.get("backups") or []:
                    if not isinstance(b, dict) or not b.get("existed"):
                        continue
                    tpath = str(b.get("target_path", ""))
                    bfile = b.get("backup_file")
                    committed = bool(manifest.get("committed"))
                    note = "按备份回退" if committed and tpath in written_paths else "仅备份（当时未被修改）"
                    revertible.append({
                        "path": tpath,
                        "backup_file": str(d / bfile) if bfile else None,
                        "backup_dir": str(d),
                        "written": tpath in written_paths,
                        "note": note,
                    })
    out = {
        "removed": removed,
        "rules_path": str(rp),
        "backups": backups,
        "revertible": revertible,
    }
    print(json.dumps(out, ensure_ascii=False, indent=2, sort_keys=True))
    return 0


def build_parser():
    p = argparse.ArgumentParser(prog="setup_rules.py", description="embstack setup 规则写入工具")
    p.add_argument("--config-dir", default=None, help="配置目录（默认 CLAUDE_CONFIG_DIR 或 ~/.claude）")
    p.add_argument("--project-root", default=None)
    p.add_argument("--harness", choices=HARNESSES, default="claude-code", help="规则写给哪个 harness")
    sub = p.add_subparsers(dest="cmd")

    ps = sub.add_parser("status")
    ps.add_argument("--config-dir", default=argparse.SUPPRESS)
    ps.add_argument("--project-root", default=argparse.SUPPRESS)

    pp = sub.add_parser("preview")
    pp.add_argument("--spec", required=True)
    pp.add_argument("--config-dir", default=argparse.SUPPRESS)
    pp.add_argument("--project-root", default=argparse.SUPPRESS)

    p_ap = sub.add_parser("apply", help="按 pending 执行已预览的写入（失败需重新 preview）")
    p_ap.add_argument("--plan-id", required=True)
    p_ap.add_argument("--config-dir", default=argparse.SUPPRESS)

    p_co = sub.add_parser("commit", help="apply 的兼容别名，行为一致")
    p_co.add_argument("--plan-id", required=True)
    p_co.add_argument("--config-dir", default=argparse.SUPPRESS)

    p_rm = sub.add_parser("remove", help="删除 embstack.md 并列出 apply 留下的备份与可回退文件",
                          description="删除 embstack.md；列出 apply 留下的备份与可回退文件")
    p_rm.add_argument("--config-dir", default=argparse.SUPPRESS)
    for one in (ps, pp, p_ap, p_co, p_rm):
        one.add_argument("--harness", choices=HARNESSES, default=argparse.SUPPRESS)
    return p


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8_stdio()
    argv = list(sys.argv[1:] if argv is None else argv)
    # 兼容 `setup_rules.py --remove`（技能文档早期写法）
    if "--remove" in argv and not any(a in argv for a in ("status", "preview", "apply", "commit", "remove")):
        argv = [a for a in argv if a != "--remove"] + ["remove"]
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "cmd", None):
        parser.print_usage(sys.stderr)
        return 2
    try:
        if args.cmd == "status":
            return cmd_status(args)
        if args.cmd == "preview":
            return cmd_preview(args)
        if args.cmd in ("apply", "commit"):
            return cmd_commit(args)
        if args.cmd == "remove":
            return cmd_remove(args)
    except OSError as exc:
        print(f"setup_rules: 环境错误：{exc}", file=sys.stderr)
        return 2
    return 2


if __name__ == "__main__":
    sys.exit(main())
