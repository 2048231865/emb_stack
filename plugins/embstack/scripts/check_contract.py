#!/usr/bin/env python3
"""embstack check_contract.py — 方案批准前校验（只读，不修改任何文件）。

校验项：
  1. 结构校验：state.json 字段、plan.md 关键章节、safety 围栏 JSON；
  2. 批准前“未决问题”必须为空（--draft 可跳过此项）；
  3. 安全包络必填项（hardware target）：数值限值 limits、高危白名单
     high_risk_whitelist、safe_stop、target.uid_quality（unique|weak|none）；
     这些字段、预授权不可逆动作的参数值与可选的 target.link_kind
     不允许留 T；
  4. `[硬门禁]` 验收标准必须有出处（file:line 或手册页码）；`[观测]` 仅观测；
  5. 与 verify.json 的引用检查（白名单/actions 差集、安全包络漂移、depends_on、
     uid_quality=none 不得登记 read_uid、unique/weak 必须有非空 read_uid_evidence、
     action link_mode 取值与 probe_enum 一致性、safe_stop 必须显式写 link_mode 等）。

约定（与 run_tool.py 一致）：
  - safety.limits 为对象：{"<action_id>": {"<param>": {"min":..,"max":..,"enum":[..]}}}
  - safety.high_risk_whitelist 为 action_id 列表
  - safety.safe_stop 为 action_id 字符串或字符串列表
  - safety.target = {"block_device": ..., "uid_quality": "unique|weak|none",
                     "link_kind"?: "debug_probe|adapter|endpoint|none"}
  - safety.authorization_scope.irreversible = [{"action_id","params","reason"}]
  - safety.forbidden = [action_id 或 {"action_id","param"?,"value"?,"reason"?}]
  - safety.T = {"T1": {"value": ..., "status": "T|confirmed", "source": ..., "blocks": [...]}}
  - irreversible 动作未预授权、未进白名单属于合法差集，不算 safety 漂移，不报错也不删除。

退出码：0 通过；1 有错误（--strict 时警告也算）；2 用法/文件缺失。
用法：check_contract.py <plan.md 或方案目录> [--draft] [--strict] [--json]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ALL_STATUSES = ("drafting", "awaiting-user", "approved", "executing",
                "acceptance-pending", "accepted", "abandoned")
IRREVERSIBLE_KINDS = ("otp", "fuse", "read_protection", "bootloader_no_recovery")
UID_QUALITIES = ("unique", "weak", "none")
LINK_KINDS = ("debug_probe", "adapter", "endpoint", "none")
LINK_MODES = ("probe", "direct")
SAFETY_FENCE_RE = re.compile(
    r"^[ \t]*```embstack-safety[ \t]*\r?\n(.*?)^[ \t]*```[ \t]*$",
    re.MULTILINE | re.DOTALL,
)
HEADING_RE = re.compile(r"^(#{1,6})\s+(.*?)\s*#*\s*$")
EMPTY_MARKERS = {"无", "（无）", "(无)", "- 无", "无。", "暂无", "none", "n/a", "na", "—", "-", "空"}
FILE_LINE_RE = re.compile(r"[\w./\\-]+\.[A-Za-z0-9_]+:\d+|[\w./\\-]+:\d+")
PAGE_RE = re.compile(r"(?:\bp{1,2}\.?\s*\d+|\bpage\s*\d+|第\s*\d+\s*页|页码\s*\d+|手册[^\n]{0,20}\d+)")


def normalize_text(text: str) -> str:
    if text.startswith("\ufeff"):
        text = text[1:]
    return text.replace("\r\n", "\n").replace("\r", "\n")


def canonical_json(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def json_hash(obj) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


def sha256_file_raw(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def load_json(path: Path, default=None):
    try:
        return json.loads(normalize_text(path.read_text(encoding="utf-8", errors="replace")))
    except (OSError, ValueError):
        return default


def is_t_marker(value) -> bool:
    return isinstance(value, dict) and (
        str(value.get("status", "")).upper() == "T"
        or ("value" in value and value.get("value") is None and "status" in value)
    )


def iter_t_markers(value, path=""):
    if is_t_marker(value):
        yield path, value
        return
    if isinstance(value, dict):
        for k, v in value.items():
            yield from iter_t_markers(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from iter_t_markers(v, f"{path}[{i}]")


def has_t_marker(value) -> bool:
    return any(True for _ in iter_t_markers(value))


def is_nonempty_evidence(value) -> bool:
    if isinstance(value, str):
        return bool(value.strip())
    if isinstance(value, list):
        return bool(value) and all(isinstance(x, str) and x.strip() for x in value)
    if isinstance(value, dict):
        return bool(value)
    return False


def extract_safety(plan_text: str):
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


def parse_sections(plan_text: str):
    """返回 [(level, title, [content lines])]。"""
    sections = []
    current = None
    for line in normalize_text(plan_text).splitlines():
        m = HEADING_RE.match(line)
        if m:
            current = [len(m.group(1)), m.group(2).strip(), []]
            sections.append(current)
        elif current is not None:
            current[2].append(line)
    return [(lv, title, lines) for lv, title, lines in sections]


def find_sections(sections, keyword: str):
    out = []
    for idx, (lv, title, lines) in enumerate(sections):
        if keyword in title:
            content = []
            for nxt in sections[idx + 1:]:
                if nxt[0] <= lv:
                    break
                content.extend(nxt[2])
            content.extend(lines)
            out.append((lv, title, content, lines))
    return out


def unresolved_questions(lines) -> list[str]:
    left = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("<!--") and line.endswith("-->"):
            continue
        norm = line.strip("*_ `").strip().lower()
        if norm in EMPTY_MARKERS:
            continue
        if re.fullmatch(r"[-*+]\s*无[。.]?", line):
            continue
        left.append(line)
    return left


def find_verify(root: Path, target: str):
    skills = root / ".agents" / "skills"
    if not skills.is_dir():
        return None, None
    cand = skills / f"verify-{target}"
    if (cand / "verify.json").is_file():
        data = load_json(cand / "verify.json")
        if isinstance(data, dict):
            return cand, data
    for d in sorted(skills.iterdir()):
        if d.is_dir() and d.name.startswith("verify-") and (d / "verify.json").is_file():
            data = load_json(d / "verify.json")
            if isinstance(data, dict) and data.get("target") == target:
                return d, data
    return None, None


def check_plan(plan_path: Path, draft: bool = False, project_root: Path | None = None):
    errors = []
    warnings = []

    def err(code, message):
        errors.append({"code": code, "message": message})

    def warn(code, message):
        warnings.append({"code": code, "message": message})

    if plan_path.is_dir():
        plan_dir = plan_path
        plan_md = plan_dir / "plan.md"
    else:
        plan_md = plan_path
        plan_dir = plan_path.parent
    if not plan_md.is_file():
        return None, [{"code": "missing-plan", "message": f"找不到 {plan_md}"}], []
    plan_text = normalize_text(plan_md.read_text(encoding="utf-8", errors="replace"))
    root = project_root or (plan_dir.parent.parent if plan_dir.parent.name == "plans" else plan_dir.parent)
    if project_root is None:
        # .agents/plans/<slug>/ -> root 为上三级
        try:
            if plan_dir.parent.name == "plans" and plan_dir.parent.parent.name == ".agents":
                root = plan_dir.parent.parent.parent
        except IndexError:
            pass

    # --- state.json ---
    state = load_json(plan_dir / "state.json")
    target_kind = None
    target = None
    if not isinstance(state, dict):
        err("state-missing", "缺少或无法解析 state.json")
    else:
        for key in ("slug", "target", "target_kind", "status", "updated_at"):
            if key not in state or state.get(key) in (None, ""):
                err("state-field", f"state.json 缺少必填字段 {key}")
        if state.get("status") not in (None, "") and state.get("status") not in ALL_STATUSES:
            err("state-status", f"state.json status 非法：{state.get('status')!r}")
        if state.get("target_kind") not in (None, "", "hardware", "software"):
            err("state-target-kind", f"state.json target_kind 非法：{state.get('target_kind')!r}")
        target_kind = state.get("target_kind")
        target = state.get("target")
    if target_kind not in ("hardware", "software"):
        m = re.search(r"target_kind\s*[:：=]\s*`?(hardware|software)`?", plan_text)
        if m:
            target_kind = m.group(1)
            if isinstance(state, dict):
                warn("target-kind-inferred", "state.json 缺少 target_kind，按 plan.md 文本推断")
        else:
            target_kind = "hardware"
            if isinstance(state, dict):
                warn("target-kind-default", "未找到 target_kind，按 hardware 校验安全包络")

    # --- sections ---
    sections = parse_sections(plan_text)
    titles = [t for _lv, t, _lines in sections]
    if not any("未决问题" in t for t in titles):
        err("missing-section", "plan.md 缺少“未决问题”一节")
    for kw, name in (("目标", "目标与范围"), ("安全包络", "安全包络与高危动作"),
                     ("验收标准", "验收标准"), ("验证计划", "验证计划"),
                     ("已否决", "已否决的选项及理由")):
        if not any(kw in t for t in titles):
            warn("missing-section", f"plan.md 缺少“{name}”一节")
    if not draft:
        for _lv, _title, content, _lines in find_sections(sections, "未决问题"):
            left = unresolved_questions(content)
            if left:
                sample = "；".join(left[:3])
                err("unresolved-questions", f"“未决问题”不为空（批准前必须为空）：{sample}")

    # --- hard gate provenance ---
    for lineno, line in enumerate(plan_text.splitlines(), start=1):
        if "[硬门禁]" in line or "【硬门禁】" in line:
            if not (FILE_LINE_RE.search(line) or PAGE_RE.search(line)):
                err("hard-gate-no-source",
                    f"第 {lineno} 行的 [硬门禁] 缺少出处（需 file:line 或手册页码）：{line.strip()[:120]}")

    # --- safety ---
    safety, serr = extract_safety(plan_text)
    if serr:
        if target_kind == "hardware":
            err("safety-missing", serr)
        else:
            warn("safety-missing", f"{serr}（software target 可省略，视为空对象）")
            safety = {}
    if not isinstance(safety, dict):
        safety = {}

    if target_kind == "hardware" and isinstance(safety, dict) and safety:
        tgt = safety.get("target")
        if not isinstance(tgt, dict):
            err("safety-target", "safety 缺少 target 对象（含 uid_quality / block_device）")
        else:
            q = tgt.get("uid_quality")
            if q not in UID_QUALITIES:
                if has_t_marker(q) or q is None or q == "":
                    err("safety-t", f"safety.target.uid_quality 必填且不允许留 T（当前 {q!r}）")
                else:
                    err("safety-uid-quality", f"safety.target.uid_quality 必须是 unique|weak|none，当前 {q!r}")
            if "link_kind" in tgt:
                lk = tgt.get("link_kind")
                if has_t_marker(lk):
                    err("safety-t", "safety.target.link_kind 不允许留 T")
                elif lk not in LINK_KINDS:
                    err("safety-link-kind",
                        f"safety.target.link_kind 必须是 debug_probe|adapter|endpoint|none，当前 {lk!r}")
            if "block_device" not in tgt:
                warn("safety-block-device", "safety.target 缺少 block_device（无块设备目标可写 null）")
        ss = safety.get("safe_stop")
        valid_ss = (isinstance(ss, str) and ss.strip()) or \
            (isinstance(ss, list) and bool(ss) and all(isinstance(x, str) and x.strip() for x in ss))
        if not valid_ss:
            err("safety-safe-stop", f"safety.safe_stop 必填且不允许留 T（当前 {ss!r}）")
        if "limits" not in safety:
            err("safety-limits", "safety 缺少 limits（安全数值限值）")
        elif not isinstance(safety.get("limits"), dict):
            err("safety-limits", "safety.limits 必须是对象 {action_id: {param: {min,max,enum}}}")
        if "high_risk_whitelist" not in safety:
            err("safety-whitelist", "safety 缺少 high_risk_whitelist（高危动作白名单）")
        elif not isinstance(safety.get("high_risk_whitelist"), list):
            err("safety-whitelist", "safety.high_risk_whitelist 必须是 action_id 列表")
        elif not all(isinstance(x, str) for x in safety.get("high_risk_whitelist")):
            err("safety-whitelist", "safety.high_risk_whitelist 只能包含 action_id 字符串")
        if "forbidden" not in safety:
            warn("safety-forbidden", "safety 缺少 forbidden（禁做项）")
        elif not isinstance(safety.get("forbidden"), list):
            err("safety-forbidden", "safety.forbidden 必须是列表")
        scope = safety.get("authorization_scope")
        if scope is not None and not isinstance(scope, dict):
            err("safety-scope", "safety.authorization_scope 必须是对象")
        if isinstance(scope, dict):
            irrev = scope.get("irreversible")
            if irrev is not None and not isinstance(irrev, list):
                err("safety-scope", "safety.authorization_scope.irreversible 必须是列表")
            elif isinstance(irrev, list):
                seen = set()
                for i, entry in enumerate(irrev):
                    if not isinstance(entry, dict):
                        err("safety-scope", f"authorization_scope.irreversible[{i}] 必须是对象")
                        continue
                    aid = entry.get("action_id")
                    if not isinstance(aid, str) or not aid.strip():
                        err("safety-scope", f"authorization_scope.irreversible[{i}] 缺少 action_id")
                        continue
                    params = entry.get("params", {})
                    if not isinstance(params, dict):
                        err("safety-scope", f"预授权不可逆动作 {aid} 的 params 必须是对象")
                    elif has_t_marker(params):
                        err("safety-t", f"预授权不可逆动作 {aid} 的参数值不允许留 T")
                    if aid in seen:
                        warn("safety-scope", f"预授权不可逆动作 {aid} 重复列出")
                    seen.add(aid)
        # 禁 T 字段
        for label, value in (
            ("limits", safety.get("limits")),
            ("high_risk_whitelist", safety.get("high_risk_whitelist")),
            ("safe_stop", safety.get("safe_stop")),
            ("target.uid_quality", (safety.get("target") or {}).get("uid_quality")
             if isinstance(safety.get("target"), dict) else None),
        ):
            for path, _marker in iter_t_markers(value):
                if label == "limits" or label in ("high_risk_whitelist", "safe_stop", "target.uid_quality"):
                    err("safety-t", f"safety.{label} 不允许留 T（位置 {path or label}）")
                    break
        # T 表结构
        tmap = safety.get("T")
        if tmap is not None:
            if not isinstance(tmap, dict):
                err("safety-T", "safety.T 必须是 {id: {value,status,source,blocks}} 对象")
            else:
                for tid, entry in tmap.items():
                    if not isinstance(entry, dict):
                        err("safety-T", f"safety.T.{tid} 必须是对象")
                        continue
                    if "status" not in entry:
                        warn("safety-T", f"safety.T.{tid} 缺少 status")
                    if "blocks" in entry and not isinstance(entry.get("blocks"), list):
                        err("safety-T", f"safety.T.{tid}.blocks 必须是 action_id 列表")
                    if "value" not in entry and "status" in entry:
                        warn("safety-T", f"safety.T.{tid} 缺少 value")
    elif target_kind == "software":
        if isinstance(safety.get("limits"), dict):
            for path, _m in iter_t_markers(safety.get("limits")):
                err("safety-t", f"safety.limits 不允许留 T（位置 {path}）")
                break

    # --- 引用警告（verify.json）---
    verify_dir, verify = (None, None)
    if target:
        verify_dir, verify = find_verify(root, str(target))
    if verify is None:
        if target_kind == "hardware":
            warn("verify-missing", f"尚未生成 verify-{target}（执行阶段由 create-verification-skill 创建）")
    else:
        if verify.get("target_kind") and target_kind and verify.get("target_kind") != target_kind:
            err("verify-target-kind",
                f"verify.json target_kind={verify.get('target_kind')} 与 state target_kind={target_kind} 不一致（需 re-plan）")
        if target and verify.get("target") and verify.get("target") != target:
            err("verify-target", f"verify.json target={verify.get('target')} 与 state target={target} 不一致")
        actions = verify.get("actions") if isinstance(verify.get("actions"), dict) else {}
        tmap = safety.get("T") if isinstance(safety.get("T"), dict) else {}
        unresolved_t = {tid for tid, e in tmap.items()
                        if isinstance(e, dict) and (str(e.get("status", "")).upper() == "T" or e.get("value") is None)}
        if target_kind == "hardware" and isinstance(safety, dict) and safety:
            v_safety = verify.get("safety") if isinstance(verify.get("safety"), dict) else {}
            if json_hash(v_safety) != json_hash(safety):
                warn("safety-drift", "verify.json 的 safety 与 plan.md 安全包络不一致（漂移）；"
                                     "需从 plan.md 恢复并重新生成合同")
        whitelist = safety.get("high_risk_whitelist") if isinstance(safety, dict) else None
        whitelist = whitelist if isinstance(whitelist, list) else []
        scope = safety.get("authorization_scope") if isinstance(safety, dict) else None
        preauth_irrev = set()
        if isinstance(scope, dict) and isinstance(scope.get("irreversible"), list):
            for e in scope["irreversible"]:
                if isinstance(e, dict) and isinstance(e.get("action_id"), str):
                    preauth_irrev.add(e["action_id"])
        safe_stop = safety.get("safe_stop") if isinstance(safety, dict) else None
        ss_ids = [safe_stop] if isinstance(safe_stop, str) else (safe_stop if isinstance(safe_stop, list) else [])
        for sid in ss_ids:
            if isinstance(sid, str) and sid and sid not in actions:
                warn("ref-safe-stop", f"safe_stop 动作 {sid} 未在 verify.json.actions 登记")
        for aid in whitelist:
            if isinstance(aid, str) and aid not in actions:
                warn("ref-whitelist", f"白名单动作 {aid} 未在 verify.json.actions 登记")
        limits = safety.get("limits") if isinstance(safety, dict) and isinstance(safety.get("limits"), dict) else {}
        for aid in limits:
            if aid not in actions:
                warn("ref-limits", f"limits 中的动作 {aid} 未在 verify.json.actions 登记")
        for aid in sorted(preauth_irrev):
            if aid not in actions:
                warn("ref-irreversible", f"预授权不可逆动作 {aid} 未在 verify.json.actions 登记")
        if target_kind == "hardware" and isinstance(safety, dict):
            tgt_s = safety.get("target") if isinstance(safety.get("target"), dict) else {}
            uq = tgt_s.get("uid_quality")
            if uq in ("unique", "weak") and not is_nonempty_evidence(verify.get("read_uid_evidence")):
                err("verify-read-uid-evidence",
                    "verify.json.read_uid_evidence 必须非空（uid_quality 为 unique/weak 时列出读取渠道的连接证据字段名）")
            if uq == "none" and "read_uid" in actions:
                err("verify-read-uid-none",
                    "safety.target.uid_quality=none 时 verify.json.actions 不得登记 read_uid")
        probe_enum = bool(verify.get("probe_enum"))
        top_supports = verify.get("supports_probe_sn")
        ss_id_set = {s for s in ss_ids if isinstance(s, str) and s}
        for aid, action in actions.items():
            if not isinstance(action, dict):
                continue
            lm = action.get("link_mode")
            if lm is not None and lm not in LINK_MODES:
                err("verify-link-mode",
                    f"verify.json 动作 {aid} 的 link_mode 只能是 probe 或 direct，当前 {lm!r}")
            if aid in ss_id_set and lm is None:
                err("verify-safe-stop-link-mode",
                    f"safe_stop 动作 {aid} 必须显式写 link_mode（probe 或 direct）")
            eff = lm if lm in LINK_MODES else ("probe" if probe_enum else "direct")
            if eff == "probe" and not probe_enum:
                supports = action.get("supports_probe_sn", top_supports)
                if supports is not True:
                    err("verify-probe-enum",
                        f"verify.json 动作 {aid} 为 link_mode=probe 但顶层没有 probe_enum"
                        f" 且 supports_probe_sn 不为 true（无法枚举探针）")
            if action.get("irreversible") is True:
                if action.get("irreversible_kind") not in IRREVERSIBLE_KINDS:
                    err("verify-irreversible-kind",
                        f"verify.json 动作 {aid} 标了 irreversible 但缺少合法 irreversible_kind")
                # 未预授权、未进白名单的 irreversible 动作属于合法差集：不警告、不删除
            elif action.get("hazard") == "high" and target_kind == "hardware" and aid not in whitelist:
                warn("ref-high-not-whitelisted",
                     f"高危动作 {aid} 未进白名单且不是 irreversible 合法差集")
            deps = action.get("depends_on") or []
            if isinstance(deps, str):
                deps = [deps]
            for dep in deps:
                if dep not in tmap:
                    warn("ref-depends-on", f"动作 {aid} 的 depends_on 引用了未定义的 T：{dep}")
                elif dep in unresolved_t:
                    warn("ref-depends-on", f"动作 {aid} 依赖未确认的 T：{dep}（运行时会被拒绝）")
        for tid, entry in tmap.items():
            if isinstance(entry, dict) and isinstance(entry.get("blocks"), list):
                for aid in entry["blocks"]:
                    if aid not in actions:
                        warn("ref-T-blocks", f"T {tid} 的 blocks 引用了未登记动作：{aid}")
        # tool_sha256 / protocol_sha256
        if verify_dir is not None:
            tool = verify_dir / "scripts" / "run_tool.py"
            expected = verify.get("tool_sha256")
            if not expected:
                warn("verify-tool-sha", "verify.json 缺少 tool_sha256")
            elif tool.is_file():
                try:
                    if sha256_file_raw(tool).lower() != str(expected).lower():
                        warn("verify-tool-sha", "verify.json.tool_sha256 与 run_tool.py 当前哈希不一致（需重绑）")
                except OSError:
                    pass
        proto = verify.get("protocol_sha256")
        entries = []
        if isinstance(proto, dict):
            entries = [{"path": k, "sha256": v} for k, v in proto.items()]
        elif isinstance(proto, list):
            entries = proto
        for e in entries or []:
            if not isinstance(e, dict):
                continue
            p = Path(str(e.get("path", "")))
            if not p.is_absolute():
                p = root / p
            if not p.is_file():
                warn("verify-protocol", f"protocol_sha256 指向的文件不存在：{e.get('path')}")
            else:
                try:
                    raw = sha256_file_raw(p)
                    norm = hashlib.sha256(normalize_text(
                        p.read_text(encoding="utf-8", errors="replace")).encode("utf-8")).hexdigest()
                    if str(e.get("sha256", "")).lower() not in (raw.lower(), norm.lower()):
                        warn("verify-protocol", f"protocol_sha256 哈希不一致（仅警告）：{e.get('path')}")
                except OSError:
                    pass

    result = {
        "ok": not errors,
        "plan": str(plan_md),
        "target": target,
        "target_kind": target_kind,
        "errors": errors,
        "warnings": warnings,
    }
    return result, errors, warnings


def _force_utf8_stdio():
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass


def main(argv=None) -> int:
    _force_utf8_stdio()
    p = argparse.ArgumentParser(prog="check_contract.py",
                                description="方案批准前校验（只读）")
    p.add_argument("plan", help="plan.md 或方案目录")
    p.add_argument("--draft", action="store_true", help="设计稿模式：跳过“未决问题为空”检查")
    p.add_argument("--strict", action="store_true", help="警告也视为失败")
    p.add_argument("--json", action="store_true")
    p.add_argument("--project-root", default=None)
    args = p.parse_args(argv)
    plan_path = Path(args.plan)
    if not plan_path.exists():
        print(f"check_contract: 找不到 {plan_path}", file=sys.stderr)
        return 2
    result, errors, warnings = check_plan(plan_path, draft=args.draft,
                                          project_root=Path(args.project_root) if args.project_root else None)
    if result is None:
        print(f"check_contract: {errors[0]['message']}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
    else:
        for e in errors:
            print(f"ERROR [{e['code']}] {e['message']}")
        for w in warnings:
            print(f"WARN  [{w['code']}] {w['message']}")
        if errors:
            print(f"check_contract: 未通过（{len(errors)} 个错误，{len(warnings)} 个警告）")
        elif warnings and args.strict:
            print(f"check_contract: 未通过 --strict（{len(warnings)} 个警告）")
        else:
            print(f"check_contract: 通过（{len(warnings)} 个警告）")
    if errors:
        return 1
    if args.strict and warnings:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
