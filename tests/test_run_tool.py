"""Tests for run_tool.py — 合同、校验、身份/降级、探针锁、safe_stop、不可逆动作、software 闭环等."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_TOOL = REPO_ROOT / "plugins" / "embstack" / "scripts" / "run_tool.py"
SLUG = "demo"
TARGET = "dev"
SID = "sess-A"

RECORDER = r'''
import json, os, sys, time, pathlib
data = json.loads(sys.stdin.read())
root = pathlib.Path(data["project_root"])
aid = data.get("action_id")
local = root / ".agents" / "local"
local.mkdir(parents=True, exist_ok=True)
rec = {"action_id": aid, "params": data.get("params"), "probe_sn": data.get("probe_sn"),
       "link_id": data.get("link_id"), "env_probe": os.environ.get("EMBSTACK_PROBE_SN"),
       "env_link": os.environ.get("EMBSTACK_LINK_ID"), "uid": data.get("uid"),
       "level": data.get("identity_level"), "session_id": data.get("session_id")}
with open(local / "calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
sf = local / ("sleep_" + str(aid))
if sf.exists():
    try:
        time.sleep(float(sf.read_text(encoding="utf-8").strip() or "1"))
    except Exception:
        time.sleep(1)
if (local / ("fail_" + str(aid))).exists():
    sys.exit(3)
print("called " + str(aid))
'''

READ_UID = r'''
import json, os, sys, time, pathlib
data = json.loads(sys.stdin.read())
root = pathlib.Path(data["project_root"])
local = root / ".agents" / "local"
local.mkdir(parents=True, exist_ok=True)
with open(local / "calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps({"action_id": "read_uid", "probe_sn": data.get("probe_sn"),
                        "env_probe": os.environ.get("EMBSTACK_PROBE_SN")}) + "\n")
p = root / "fake_uid.json"
if not p.exists():
    print(json.dumps({"result": "unavailable",
                      "evidence": {"idcode": "0x1234", "chip": "HPM6E8Y"}}))
    sys.exit(0)
cfg = json.loads(p.read_text(encoding="utf-8"))
if cfg.get("sleep"):
    time.sleep(float(cfg["sleep"]))
if cfg.get("exit") is not None:
    sys.exit(int(cfg["exit"]))
if cfg.get("raw") is not None:
    print(cfg["raw"])
    sys.exit(0)
print(json.dumps(cfg))
'''

ENUM_PROBES = r'''
import json, os, sys, pathlib
root = pathlib.Path(os.environ.get("EMBSTACK_PROJECT_ROOT", "."))
p = root / "probes.json"
if not p.exists():
    print(json.dumps({"probes": [{"sn": "PROBE-1"}]}))
    sys.exit(0)
cfg = json.loads(p.read_text(encoding="utf-8"))
if isinstance(cfg, dict) and cfg.get("fail"):
    sys.exit(2)
print(json.dumps(cfg))
'''

PROTECT = r'''
import json, os, sys, pathlib
data = json.loads(sys.stdin.read())
root = pathlib.Path(data["project_root"])
local = root / ".agents" / "local"
local.mkdir(parents=True, exist_ok=True)
phase = data.get("phase", "")
with open(local / "protect.log", "a", encoding="utf-8") as f:
    f.write(json.dumps({"phase": phase, "link_id": data.get("link_id"),
                        "probe_sn": data.get("probe_sn"),
                        "env_link": os.environ.get("EMBSTACK_LINK_ID"),
                        "env_probe": os.environ.get("EMBSTACK_PROBE_SN")}) + "\n")
if phase == "before" and (local / "fault_before").exists():
    sys.exit(2)
if phase == "after" and (local / "fault_after").exists():
    sys.exit(2)
sys.exit(0)
'''


def raw_sha(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def norm_sha(text: str) -> str:
    if text.startswith("\ufeff"):
        text = text[1:]
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")


class RunToolBase(unittest.TestCase):
    TARGET = TARGET

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        self.verify_dir = self.root / ".agents" / "skills" / f"verify-{self.TARGET}"
        (self.verify_dir / "scripts").mkdir(parents=True)
        self.plan_dir = self.root / ".agents" / "plans" / SLUG
        self.plan_dir.mkdir(parents=True)
        self.proj_tool = self.verify_dir / "scripts" / "run_tool.py"
        shutil.copyfile(PLUGIN_TOOL, self.proj_tool)
        self.tool_sha = raw_sha(self.proj_tool)
        self.safety = self.default_safety()
        self.actions = {}
        self.verify_overrides = {}
        self.state = None
        self.session = SID
        self.write_script("read_uid.py", READ_UID)
        self.write_script("enum_probes.py", ENUM_PROBES)
        self.write_script("protect.py", PROTECT)
        self.default_actions()
        self.write_marker(SID)
        self.probes_cfg = None

    # ---------- scripts / actions ----------

    def write_script(self, name: str, content: str) -> str:
        p = self.verify_dir / "scripts" / name
        write_text(p, content)
        return raw_sha(p)

    def add_action(self, name: str, content: str = RECORDER, **props) -> None:
        script_name = props.pop("script_name", name + ".py")
        sha = self.write_script(script_name, content)
        action = {"name": name, "script": f"scripts/{script_name}", "sha256": sha,
                  "hazard": "high", "touches": "target", "effects": ["flash"], "timeout": 20}
        action.update(props)
        self.actions[name] = action

    def default_actions(self):
        self.add_action("read_uid", READ_UID, script_name="read_uid.py",
                        hazard="high", touches="probe", effects=["read"])
        self.add_action("flash", hazard="high", touches="target", effects=["flash"],
                        params={"type": "object", "properties": {
                            "addr": {"type": "integer", "default": 0},
                            "size": {"type": "integer", "default": 16}},
                            "required": [], "additionalProperties": False})
        self.add_action("reset", hazard="high", touches="target", effects=["reset"])
        self.add_action("drive", hazard="high", touches="target", effects=["actuate"],
                        protection_check={"command": ["scripts/protect.py"], "timeout": 20})
        self.add_action("safe_stop", hazard="high", touches="target", effects=["actuate"],
                        link_mode="probe")
        self.add_action("read_reg", hazard="none", touches="probe", effects=["read"])
        self.add_action("bad_attach", hazard="none", touches="probe", effects=["read", "attach"])
        self.add_action("otp_write", hazard="high", touches="target", effects=["program"],
                        irreversible=True, irreversible_kind="otp",
                        params={"type": "object", "properties": {
                            "offset": {"type": "integer", "default": 0},
                            "value": {"type": "integer", "default": 0}},
                            "required": [], "additionalProperties": False})

    def default_safety(self):
        return {
            "target": {"block_device": None, "uid_quality": "unique"},
            "limits": {"flash": {"addr": {"min": 0, "max": 100}, "size": {"min": 1, "max": 64}},
                       "otp_write": {"value": {"min": 0, "max": 255}}},
            "high_risk_whitelist": ["read_uid", "flash", "reset", "drive", "safe_stop"],
            "forbidden": ["erase_chip",
                          {"action_id": "flash", "param": "addr", "value": 99, "reason": "保留区"}],
            "safe_stop": "safe_stop",
            "authorization_scope": {
                "actions": ["read_uid", "flash", "reset", "drive", "safe_stop"],
                "irreversible": [],
            },
            "T": {"T1": {"value": None, "status": "T", "source": "待实测", "blocks": []}},
        }

    # ---------- project files ----------

    def plan_text(self) -> str:
        block = "```embstack-safety\n" + json.dumps(self.safety, ensure_ascii=False, indent=2) + "\n```"
        return (
            "# 方案\n\n## 1. 目标与范围\ntarget_kind: hardware\n\n"
            "## 2. 安全包络与高危动作\n" + block + "\n\n"
            "## 3. 方案\n略\n\n## 4. 验收标准\n- 启动日志 [硬门禁] 出处：src/main.c:1\n\n"
            "## 5. 验证计划\n略\n\n## 6. 方案比较与自检\n略\n\n"
            "## 7. 未决问题\n无\n\n## 8. 已否决的选项及理由\n- 无\n"
        )

    def make_verify(self, target_kind="hardware"):
        v = {
            "schema_version": 1,
            "target": self.TARGET,
            "target_kind": target_kind,
            "tool_sha256": self.tool_sha,
            "lock_ttl_seconds": 1800,
            "read_uid_evidence": ["idcode"],
            "probe_enum": {"script": "scripts/enum_probes.py"},
            "safety": self.safety if target_kind == "hardware" else {},
            "actions": self.actions,
        }
        v.update(self.verify_overrides)
        return v

    def refresh(self, target_kind="hardware", plan=None):
        plan_text = plan if plan is not None else self.plan_text()
        p = self.plan_dir / "plan.md"
        write_text(p, plan_text)
        if self.state is not None:
            self.state["plan_sha256"] = norm_sha(plan_text)
            write_text(self.plan_dir / "state.json",
                       json.dumps(self.state, ensure_ascii=False, indent=2))
        write_text(self.verify_dir / "verify.json",
                   json.dumps(self.make_verify(target_kind), ensure_ascii=False, indent=2))

    def make_hardware(self, status="executing", refresh=True):
        self.state = {
            "slug": SLUG, "target": self.TARGET, "target_kind": "hardware",
            "mode": "assisted", "size": "small", "status": status,
            "approved_at": "2026-12-24T00:00:00Z", "approval_words": "用户说开始闭环实施",
            "plan_sha256": "auto", "auth_ref": f".agents/contracts/active/{SLUG}.json",
            "updated_at": "2026-12-24T00:00:00Z",
        }
        if refresh:
            self.refresh()

    def write_marker(self, sid, slug=SLUG, children=None):
        write_text(self.root / ".agents" / "local" / "sessions" / f"{sid}.json",
                   json.dumps({"session_id": sid, "project_root": str(self.root),
                               "slug": slug, "child_sessions": children or []}, ensure_ascii=False))

    def write_uid(self, cfg):
        if cfg is None:
            p = self.root / "fake_uid.json"
            if p.exists():
                p.unlink()
            return
        write_text(self.root / "fake_uid.json", json.dumps(cfg, ensure_ascii=False))

    def write_probes(self, cfg):
        write_text(self.root / "probes.json", json.dumps(cfg, ensure_ascii=False))

    def fail_flag(self, action_id, on=True):
        p = self.root / ".agents" / "local" / f"fail_{action_id}"
        if on:
            write_text(p, "1")
        elif p.exists():
            p.unlink()

    def sleep_flag(self, action_id, secs=2.0):
        write_text(self.root / ".agents" / "local" / f"sleep_{action_id}", str(secs))

    # ---------- CLI ----------

    def env_for(self, session="__default__", extra=None):
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("CLAUDE_CODE_", "ANTIGRAVITY_", "CODEX_", "EMBSTACK_"))}
        if session == "__default__":
            session = self.session
        if session:
            env["CLAUDE_CODE_SESSION_ID"] = session
        if extra:
            env.update(extra)
        return env

    def cli(self, *args, use_plugin=False, session="__default__", env_extra=None, cwd=None):
        script = PLUGIN_TOOL if use_plugin else self.proj_tool
        env = self.env_for(session=session, extra=env_extra)
        cmd = [sys.executable, str(script)] + list(args)
        if "--project-root" not in args:
            cmd[2:2] = ["--project-root", str(self.root)]
        return subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", cwd=str(cwd or self.root), env=env)

    def run_action(self, action_id, params=None, *extra, **kw):
        args = ["run", action_id]
        if params is not None:
            args += ["--params", json.dumps(params)]
        args += list(extra)
        return self.cli(*args, **kw)

    def create_contract(self, use_plugin=True):
        r = self.cli("--create", "--slug", SLUG, "--approval-words", "用户说开始闭环实施",
                     use_plugin=use_plugin)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def confirm_link(self, sn="PROBE-1", alias=False, use_plugin=False):
        if alias:
            args = ["--confirm-probe", "--slug", SLUG]
            if sn is not None:
                args += ["--probe-sn", sn]
        else:
            args = ["--confirm-link", "--slug", SLUG]
            if sn is not None:
                args += ["--link-id", sn]
        r = self.cli(*args, use_plugin=use_plugin)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def confirm_probe(self, sn="PROBE-1"):
        return self.confirm_link(sn)

    def set_bench(self, power="off", actuators=None, note="user said so"):
        args = ["--set-bench", "--slug", SLUG, "--power", power, "--note", note]
        if actuators is not None:
            args += ["--actuators", actuators]
        r = self.cli(*args)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def bind(self, *extra):
        return self.cli("--bind-identity", "--slug", SLUG, *extra)

    def rebind(self, *extra):
        return self.cli("--rebind", "--slug", SLUG, *extra)

    def contract(self):
        return json.loads((self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json")
                          .read_text(encoding="utf-8"))

    def calls(self):
        p = self.root / ".agents" / "local" / "calls.jsonl"
        if not p.is_file():
            return []
        return [json.loads(line) for line in p.read_text(encoding="utf-8").splitlines() if line.strip()]

    def called_actions(self):
        return [c["action_id"] for c in self.calls()]

    def clear_calls(self):
        p = self.root / ".agents" / "local" / "calls.jsonl"
        if p.exists():
            p.unlink()

    def log_events(self, event=None):
        p = self.root / ".agents" / "local" / "log.jsonl"
        if not p.is_file():
            return []
        evs = [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]
        if event is not None:
            evs = [e for e in evs if e.get("event") == event]
        return evs

    def ready_bound(self, bench_power="off", benches=("off", "off")):
        """创建合同 + 确认探针 + 登记台架 + 绑定 UID（bound）。"""
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench(benches[0], benches[1])
        self.write_uid({"result": "ok", "uid": "UID-1234",
                        "evidence": {"idcode": "0xabc", "chip": "HPM6E8Y"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "bound")
        self.assertEqual(c["target_uid"], "UID-1234")
        if bench_power != benches[0]:
            self.set_bench(bench_power, "off")
        self.clear_calls()
        return c

    def make_none_hardware(self, keep_read_uid=False):
        """把 safety.target.uid_quality 设为 none（默认移除 read_uid 标准动作）。"""
        self.safety["target"]["uid_quality"] = "none"
        if not keep_read_uid:
            self.actions.pop("read_uid", None)
        self.safety["high_risk_whitelist"] = [a for a in self.safety["high_risk_whitelist"]
                                              if a != "read_uid"]
        self.safety["authorization_scope"]["actions"] = [
            a for a in self.safety["authorization_scope"]["actions"] if a != "read_uid"]
        self.make_hardware()

    def protect_log(self):
        p = self.root / ".agents" / "local" / "protect.log"
        if not p.is_file():
            return []
        return [json.loads(l) for l in p.read_text(encoding="utf-8").splitlines() if l.strip()]

    def rewrite_contract(self, mutate):
        """直接改写 active 合同并同步摘要（用于模拟旧合同/篡改）。"""
        path = self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        mutate(data)
        canon = json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        write_text(path, canon + "\n")
        write_text(self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256",
                   hashlib.sha256(canon.encode("utf-8")).hexdigest() + "\n")


class TestCanonicalAndContract(RunToolBase):
    def test_plan_crlf_bom_hash_stable_and_contract_digest_sync(self):
        self.ready_bound()
        # 用 BOM + CRLF 重写 plan.md：规范化哈希不变，plan 哈希校验通过
        p = self.plan_dir / "plan.md"
        p.write_bytes(b"\xef\xbb\xbf" + self.plan_text().replace("\n", "\r\n").encode("utf-8"))
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["flash"])
        # 规范 JSON：合同摘要 = canonical_json(contract) 的 sha256
        contract = self.contract()
        canon = json.dumps(contract, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        recorded = (self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256").read_text(
            encoding="utf-8").strip()
        self.assertEqual(recorded, hashlib.sha256(canon.encode("utf-8")).hexdigest())

    def test_contract_modified_only_by_subcommands_recomputes_digest(self):
        self.make_hardware()
        self.create_contract()
        d0 = (self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256").read_text().strip()
        self.assertEqual(d0, hashlib.sha256(json.dumps(
            self.contract(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")).hexdigest())
        self.confirm_probe()
        d1 = (self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256").read_text().strip()
        self.assertNotEqual(d0, d1)
        self.assertEqual(d1, hashlib.sha256(json.dumps(
            self.contract(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        ).encode("utf-8")).hexdigest())
        self.set_bench("off", "off")
        d2 = (self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256").read_text().strip()
        self.assertNotEqual(d1, d2)

    def test_plugin_copy_only_contract_subcommands(self):
        self.make_hardware()
        self.create_contract(use_plugin=True)
        # 插件副本允许 confirm-probe / set-bench / revoke / archive
        r = self.cli("--confirm-probe", "--slug", SLUG, "--probe-sn", "P1", use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("--set-bench", "--slug", SLUG, "--power", "off", "--actuators", "off",
                     use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        # bind-identity / rebind / log-low-hazard / authorize-irreversible / run 在插件副本被拒
        for args in (("--bind-identity", "--slug", SLUG), ("--rebind", "--slug", SLUG),
                     ("--log-low-hazard", "--slug", SLUG, "--action-id", "read_reg"),
                     ("--authorize-irreversible", "--slug", SLUG, "--action-id", "otp_write",
                      "--params", '{"value":1}', "--user-words", "同意")):
            r = self.cli(*args, use_plugin=True)
            self.assertEqual(r.returncode, 1, args)
        r = self.cli("run", "flash", use_plugin=True)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.called_actions(), [])
        r = self.cli("--revoke", "--slug", SLUG, use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertTrue(self.contract()["revoked"])
        r = self.cli("--archive", "--slug", SLUG, use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json").exists())

    def test_create_no_contract_blocks_safe_stop_works(self):
        self.make_hardware()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])

    def test_absent_when_no_verify_or_action(self):
        self.make_hardware()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)  # 没有合同 -> 拒绝（不是 absent）
        # 没有 verify.json
        (self.verify_dir / "verify.json").unlink()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 2)
        self.assertIn("absent", (r.stdout + r.stderr))
        self.refresh()
        r = self.run_action("no_such_action")
        self.assertEqual(r.returncode, 2)
        self.assertIn("absent", (r.stdout + r.stderr))

    def test_tool_sha_mismatch_hard_blocks_and_safe_stop_demands_power_off(self):
        self.ready_bound()
        self.verify_overrides["tool_sha256"] = "0" * 64
        self.refresh()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("maintain", r.stdout + r.stderr)
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])

    def test_contract_digest_tamper_invalidates_all_but_safe_stop(self):
        self.ready_bound()
        p = self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["approval_words"] = "被改了"
        write_text(p, json.dumps(data, ensure_ascii=False))
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("摘要", r.stdout + r.stderr)
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])

    def test_safety_hash_change_invalidates_contract(self):
        self.ready_bound()
        self.safety["limits"]["flash"]["addr"]["max"] = 50
        self.refresh()
        r = self.run_action("flash", {"addr": 10})
        self.assertEqual(r.returncode, 1)
        self.assertIn("safety", r.stdout + r.stderr)
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])

    def test_plan_hash_mismatch_rejected(self):
        self.ready_bound()
        p = self.plan_dir / "plan.md"
        p.write_text(p.read_text(encoding="utf-8") + "\n改动\n", encoding="utf-8")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("plan.md 哈希", r.stdout + r.stderr)
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_protocol_sha_warning_only(self):
        self.ready_bound()
        write_text(self.root / "docs" / "proto.md", "protocol v1\n")
        self.verify_overrides["protocol_sha256"] = [
            {"path": "docs/proto.md", "sha256": "0" * 64}]
        self.refresh()
        r = self.run_action("read_reg")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("protocol_sha256", r.stdout + r.stderr)
        self.assertTrue(self.log_events("protocol_sha256_warning"))

    def test_create_twice_rejected_and_supersede_same_target(self):
        self.ready_bound()
        r = self.cli("--create", "--slug", SLUG, "--approval-words", "再次")
        self.assertEqual(r.returncode, 1)
        # 同 target 另一 slug 新合同：旧合同撤销并归档
        other = "demo2"
        (self.root / ".agents" / "plans" / other).mkdir(parents=True)
        write_text(self.root / ".agents" / "plans" / other / "plan.md", self.plan_text())
        write_text(self.root / ".agents" / "plans" / other / "state.json", json.dumps({
            "slug": other, "target": self.TARGET, "target_kind": "hardware",
            "status": "approved", "updated_at": "2026-12-24T00:00:00Z"}, ensure_ascii=False))
        r = self.cli("--create", "--slug", other, "--approval-words", "开始")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json").exists())
        archived = json.loads((self.root / ".agents" / "contracts" / "archive" / f"{SLUG}.json")
                              .read_text(encoding="utf-8"))
        self.assertTrue(archived["revoked"])
        self.assertTrue(archived["archived"])
        self.assertTrue((self.root / ".agents" / "contracts" / "active" / f"{other}.json").exists())

    def test_parameters_defaults_limits_forbidden(self):
        self.ready_bound()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["params"], {"addr": 0, "size": 16})
        r = self.run_action("flash", {"addr": 50, "size": 8})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["params"], {"addr": 50, "size": 8})
        n = len(self.calls())
        r = self.run_action("flash", {"addr": 101})
        self.assertEqual(r.returncode, 1)
        self.assertIn("安全限值", r.stdout + r.stderr)
        r = self.run_action("flash", {"addr": 99})
        self.assertEqual(r.returncode, 1)
        self.assertIn("禁做项", r.stdout + r.stderr)
        r = self.run_action("flash", {"addr": 1, "unknown": 2})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(self.calls()), n)


class TestUnboundAndIdentity(RunToolBase):
    def test_unbound_matrix(self):
        self.make_hardware()
        self.create_contract()
        # 台架未登记：unbound 下什么都不能做（除 safe_stop）
        for aid in ("read_uid", "read_reg", "flash"):
            r = self.run_action(aid)
            self.assertEqual(r.returncode, 1, aid)
        self.set_bench("off", "off")
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)  # 读不到 UID 但 unbound 允许 read_uid
        r = self.run_action("read_reg")  # 只读探针枚举类
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)
        # 功率级上电、执行器/输出已关闭（如 EN 拉低）：同样视为安全，允许 read_uid
        self.set_bench("on", "off")
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)
        # 执行器/输出未关闭时不允许
        self.set_bench("on", "on")
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)

    def test_probe_unconfirmed_prevents_downgrade(self):
        self.make_hardware()
        self.create_contract()
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0x1"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "unbound")
        self.assertFalse(c["identity_hold"])
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)

    def test_bind_ok_unique_and_probe_passed_to_script(self):
        self.ready_bound()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.calls()[-1]
        self.assertEqual(c["action_id"], "flash")
        self.assertEqual(c["probe_sn"], "PROBE-1")
        self.assertEqual(c["link_id"], "PROBE-1")
        self.assertEqual(c["env_probe"], "PROBE-1")
        self.assertEqual(c["env_link"], "PROBE-1")
        self.assertEqual(c["uid"], "UID-1234")

    def test_weak_uid_degrades_to_probe_only(self):
        self.safety["target"]["uid_quality"] = "weak"
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "WEAK-1",
                        "evidence": {"chip": "HPM6E8Y", "idcode": "0x1"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["target_uid"], "WEAK-1")
        self.assertEqual(c["identity_reason"], "weak_uid")
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["flash"])

    def test_unavailable_degrades_to_probe_only(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0xabc"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["identity_reason"], "uid_unavailable")
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["flash"])

    def test_link_fail_variants_hold_unbound(self):
        variants = [
            {"exit": 1},
            {"raw": "this is not json"},
            {"result": "ok", "uid": "UID-1"},  # 无连接证据
            {"result": "ok", "uid": "UID-1", "evidence": {"idcode": "0x1", "target": "other-board"}},
            {"result": "link_fail", "evidence": {"idcode": "0x1"}},
        ]
        for i, cfg in enumerate(variants):
            with self.subTest(i=i):
                self.setUp()
                self.make_hardware()
                self.create_contract()
                self.confirm_probe()
                self.set_bench("off", "off")
                self.write_uid(cfg)
                r = self.bind()
                self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
                c = self.contract()
                self.assertEqual(c["identity_level"], "unbound")
                self.assertTrue(c["identity_hold"])
                r = self.run_action("flash")
                self.assertEqual(r.returncode, 1)

    def test_read_uid_timeout_is_link_fail(self):
        self.make_hardware()
        self.actions["read_uid"]["timeout"] = 0.4
        self.refresh()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        self.write_uid({"sleep": 1.5, "result": "ok", "uid": "UID-1",
                        "evidence": {"idcode": "0x1"}})
        r = self.bind()
        self.assertEqual(r.returncode, 1)
        c = self.contract()
        self.assertEqual(c["identity_level"], "unbound")
        self.assertTrue(c["identity_hold"])

    def test_bound_then_unavailable_sets_hold_and_rebind_downgrades(self):
        self.ready_bound()
        self.set_bench("off", "off")  # 清 uid_checked_session
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0xabc"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        c = self.contract()
        self.assertTrue(c["identity_hold"])
        self.assertEqual(c["identity_level"], "bound")
        r = self.rebind("--power", "off", "--actuators", "off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertFalse(c["identity_hold"])
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_rebind_link_fail_keeps_hold_then_ok_rebinds_new_uid(self):
        self.ready_bound()
        self.write_uid({"exit": 5})
        r = self.rebind("--power", "off", "--actuators", "off")
        self.assertEqual(r.returncode, 1)
        c = self.contract()
        self.assertTrue(c["identity_hold"])
        self.assertEqual(c["identity_level"], "bound")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.write_uid({"result": "ok", "uid": "UID-9999", "evidence": {"idcode": "0x2"}})
        r = self.rebind("--power", "off", "--actuators", "off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "bound")
        self.assertEqual(c["target_uid"], "UID-9999")
        self.assertFalse(c["identity_hold"])
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_reread_mismatch_hold_then_read_uid_clears(self):
        self.ready_bound()
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "UID-OTHER", "evidence": {"idcode": "0x3"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("identity_hold", r.stdout + r.stderr)
        c = self.contract()
        self.assertTrue(c["identity_hold"])
        # identity_hold 下只放行只读与 read_uid
        self.clear_calls()
        r = self.run_action("read_reg")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        # 复读一致 -> 自动解除
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.contract()["identity_hold"])
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_reread_link_fail_rejects_this_action_only(self):
        self.ready_bound()
        self.set_bench("off", "off")
        self.write_uid({"exit": 7})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertFalse(self.contract()["identity_hold"])
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_reread_skipped_when_power_on_outputs_not_off(self):
        self.ready_bound()
        self.set_bench("on", "on")
        self.write_uid({"result": "ok", "uid": "UID-OTHER", "evidence": {"idcode": "0x3"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.log_events("uid_reread_skipped_power_on"))
        self.assertEqual(self.contract()["target_uid"], "UID-1234")

    def test_reread_runs_when_power_on_outputs_off(self):
        # 功率级上电但执行器/输出已关闭：逻辑在电，能读 UID，正常复读
        self.ready_bound()
        self.set_bench("on", "off")
        self.assertIsNone(self.contract()["uid_checked_session"])
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(self.log_events("uid_reread_skipped_power_on"))
        self.assertIsNotNone(self.contract()["uid_checked_session"])

    def test_bind_identity_with_power_on_and_outputs_off(self):
        # 24 V 共电台架：断 24 V 会掉逻辑电，靠 EN 拉低关闭输出后读 UID
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("on", "off")
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.contract()["identity_level"], "bound")
        # 输出未关闭时拒绝读 UID
        self.set_bench("on", "on")
        r = self.bind()
        self.assertEqual(r.returncode, 1)
        self.assertIn("关闭", r.stdout + r.stderr)

    def test_probe_only_upgrades_to_bound_on_reread(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0xabc"}})
        self.assertEqual(self.bind().returncode, 0)
        self.assertEqual(self.contract()["identity_level"], "link-only")
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "UID-777", "evidence": {"idcode": "0xabc"}})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "bound")
        self.assertEqual(c["target_uid"], "UID-777")

    def test_acceptance_pending_only_readonly_and_read_uid(self):
        self.ready_bound()
        self.state["status"] = "acceptance-pending"
        self.refresh()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("acceptance-pending", r.stdout + r.stderr)
        r = self.run_action("read_reg")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.state["status"] = "executing"
        self.refresh()
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_other_plan_statuses_rejected(self):
        self.ready_bound()
        for status in ("drafting", "awaiting-user", "accepted", "abandoned"):
            self.state["status"] = status
            self.refresh()
            r = self.run_action("flash")
            self.assertEqual(r.returncode, 1, status)
            self.assertIn(status, r.stdout + r.stderr)

    def test_probe_sn_unsupported_tool_enumeration(self):
        self.ready_bound()
        self.verify_overrides["supports_probe_sn"] = False
        self.refresh()
        self.write_probes({"probes": [{"sn": "PROBE-1"}]})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["probe_sn"], "PROBE-1")
        self.write_probes({"probes": [{"sn": "OTHER"}]})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("不匹配", r.stdout + r.stderr)
        self.write_probes({"probes": [{"sn": "PROBE-1"}, {"sn": "PROBE-2"}]})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("只接一个", r.stdout + r.stderr)
        self.write_probes({"fail": True})
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)

    def test_single_probe_confirmed_no_sn_and_enum_failure(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_probe(None)
        self.set_bench("off", "off")
        self.write_probes({"fail": True})
        self.verify_overrides["supports_probe_sn"] = False
        self.refresh()
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0x1"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.contract()["link_id"])
        self.assertEqual(self.contract()["link_confirm_mode"], "single")
        self.assertTrue(self.contract()["link_confirmed"])
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_no_sn_link_passes_empty_without_enum(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_probe(None)
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0x1"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # 支持指定链路标识的工具：合同 link_id 为空就直接传空，不枚举
        self.assertIsNone(self.calls()[-1]["link_id"])
        self.assertIsNone(self.calls()[-1]["probe_sn"])
        self.assertIsNone(self.calls()[-1]["env_link"])
        self.assertIsNone(self.calls()[-1]["env_probe"])


class TestLocksAndSessions(RunToolBase):
    def _now(self):
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def _old(self):
        return "2000-01-01T00:00:00Z"

    def write_lock(self, **kw):
        path = self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock"
        data = {"owner_token": "tok-other", "target": self.TARGET, "action_id": "other",
                "slug": "other", "pid": 999999, "started_at": self._now(),
                "heartbeat_at": self._now(), "irreversible": False, "kind": "action"}
        data.update(kw)
        write_text(path, json.dumps(data, sort_keys=True, separators=(",", ":")))
        return path

    def spawn_sleeper(self, secs=30):
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        p = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({secs})"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        def _cleanup(proc=p):
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        self.addCleanup(_cleanup)
        return p

    def test_stale_lock_taken_over(self):
        self.ready_bound()
        self.write_lock(heartbeat_at=self._old(), action_id="old")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.log_events("lock_takeover"))
        self.assertFalse((self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock").exists())

    def test_busy_lock_rejects_and_releases_after_run(self):
        self.ready_bound()
        self.write_lock(action_id="other")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("锁被占用", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])
        (self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock").unlink()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse((self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock").exists())

    def test_session_no_id_no_markers_rejected(self):
        self.ready_bound()
        shutil.rmtree(self.root / ".agents" / "local" / "sessions")
        r = self.run_action("flash", session="")
        self.assertEqual(r.returncode, 1)
        self.assertIn("会话", r.stdout + r.stderr)

    def test_session_fallback_to_latest_marker(self):
        self.ready_bound()
        r = self.run_action("flash", session="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        evs = [e for e in self.log_events("session_resolved") if e.get("source") == "fallback"]
        self.assertTrue(evs)

    def test_session_fallback_picks_newest_of_several(self):
        self.ready_bound()
        sessions = self.root / ".agents" / "local" / "sessions"
        stale = json.loads((sessions / f"{SID}.json").read_text(encoding="utf-8"))
        stale.update(session_id="sess-old", updated_at="2020-01-01T00:00:00Z")
        old = sessions / "sess-old.json"
        old.write_text(json.dumps(stale), encoding="utf-8")
        os.utime(old, (1577836800, 1577836800))
        r = self.run_action("flash", session="")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_other_harness_session_variables(self):
        self.ready_bound()
        r = self.run_action("flash", session="", env_extra={"ANTIGRAVITY_ROOT_CONVERSATION_ID": SID})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # 从 Claude Code 里启动 Antigravity：两个变量都在，用本项目有标记的那个
        self.clear_calls()
        self.set_bench("off", "off")
        r = self.run_action("flash", session="outer-claude",
                            env_extra={"ANTIGRAVITY_ROOT_CONVERSATION_ID": SID})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # Codex 子代理：THREAD 是子代理自己的，SESSION 指向主会话
        self.clear_calls()
        self.set_bench("off", "off")
        r = self.run_action("flash", session="", env_extra={"CODEX_SESSION_ID": SID, "CODEX_THREAD_ID": "child-1"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("flash", session="", env_extra={"ANTIGRAVITY_ROOT_CONVERSATION_ID": "sess-B"})
        self.assertEqual(r.returncode, 1)
        self.assertIn("会话不匹配", r.stdout + r.stderr)

    def test_session_mismatch_rejected(self):
        self.ready_bound()
        r = self.run_action("flash", session="sess-B")
        self.assertEqual(r.returncode, 1)
        self.assertIn("会话不匹配", r.stdout + r.stderr)
        r = self.run_action("flash", None, "--session-id", "sess-Z")
        self.assertEqual(r.returncode, 1)

    def test_child_session_treated_as_parent(self):
        self.ready_bound()
        # env 标明是子会话，父会话为 sess-A
        r = self.run_action("flash", session="sess-C",
                            env_extra={"CLAUDE_CODE_CHILD_SESSION": "sess-A"})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        # 标记里登记 child_sessions 也可匹配
        self.clear_calls()
        self.write_marker(SID, children=["sess-C"])
        self.set_bench("off", "off")
        r = self.run_action("flash", session="sess-C")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stdin_session_id_and_child(self):
        self.ready_bound()
        env = self.env_for(session="")
        env["EMBSTACK_SESSION_FROM_STDIN"] = "1"
        cmd = [sys.executable, str(self.proj_tool), "--project-root", str(self.root),
               "run", "flash"]
        r = subprocess.run(cmd, input=json.dumps({"session_id": SID}), capture_output=True,
                           text=True, encoding="utf-8", env=env, cwd=str(self.root))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.clear_calls()
        r = subprocess.run(cmd, input=json.dumps({"session_id": "sess-C", "is_child_session": True,
                                                  "parent_session_id": SID}),
                           capture_output=True, text=True, encoding="utf-8", env=env,
                           cwd=str(self.root))
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_log_py_jsonl_and_tsv(self):
        log_py = REPO_ROOT / "plugins" / "embstack" / "scripts" / "log.py"
        r = subprocess.run([sys.executable, str(log_py), "event", "demo_event", "--message", "你好",
                            "--slug", SLUG, "--project-root", str(self.root)],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        rows = self.log_events("demo_event")
        self.assertEqual(rows[-1]["message"], "你好")
        tsv = self.root / "decisions.tsv"
        r = subprocess.run([sys.executable, str(log_py), "tsv", "--logfile", str(tsv),
                            "--phase", "合同项", "--decision", "done: 做了 X", "--why", "理由",
                            "--evidence", "a.c:1", "--result", "ok"],
                           capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = tsv.read_text(encoding="utf-8").splitlines()
        self.assertEqual(lines[0], "ts\tphase\tdecision\twhy\tevidence\tresult")
        self.assertEqual(len(lines[1].split("\t")), 6)


class TestLowHazardAndTAndProtection(RunToolBase):
    def test_low_hazard_new_action_logged_and_hash_change_rejected(self):
        self.ready_bound()
        c0 = self.contract()
        self.add_action("low_new", hazard="none", touches="probe", effects=["read"])
        self.refresh()  # 只改 actions，不改 safety
        r = self.run_action("low_new")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        log = c["low_hazard_log"]
        self.assertEqual(len(log), 1)
        self.assertEqual(log[0]["action_id"], "low_new")
        self.assertEqual(log[0]["event"], "register")
        self.assertEqual(c["safety_sha256"], c0["safety_sha256"])
        # 二次运行不重复记
        r = self.run_action("low_new")
        self.assertEqual(r.returncode, 0)
        self.assertEqual(len(self.contract()["low_hazard_log"]), 1)
        # 修改低危脚本并更新 verify sha → 记 update
        sha2 = self.write_script("low_new.py", RECORDER + "\n# changed\n")
        self.actions["low_new"]["sha256"] = sha2
        self.refresh()
        r = self.run_action("low_new")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.contract()["low_hazard_log"]
        self.assertEqual(len(log), 2)
        self.assertEqual(log[-1]["event"], "update")
        self.assertEqual(log[-1]["sha256"], sha2)

    def test_low_script_hash_mismatch_rejected(self):
        self.ready_bound()
        self.add_action("low_new", hazard="none", touches="probe", effects=["read"])
        self.refresh()
        # 脚本改了但 verify.sha256 没更新
        write_text(self.verify_dir / "scripts" / "low_new.py", RECORDER + "\n# tampered\n")
        r = self.run_action("low_new")
        self.assertEqual(r.returncode, 1)
        self.assertIn("sha256", r.stdout + r.stderr)

    def test_low_script_must_be_in_scripts_dir(self):
        self.ready_bound()
        write_text(self.verify_dir / "outside.py", RECORDER)
        self.actions["low_out"] = {"name": "low_out", "script": "outside.py",
                                    "sha256": raw_sha(self.verify_dir / "outside.py"),
                                    "hazard": "none", "touches": "probe", "effects": ["read"]}
        self.refresh()
        r = self.run_action("low_out")
        self.assertEqual(r.returncode, 1)
        self.assertIn("scripts/", r.stdout + r.stderr)
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "low_out")
        self.assertEqual(r.returncode, 1)

    def test_mislabeled_hazard_rejected(self):
        self.ready_bound()
        r = self.run_action("bad_attach")
        self.assertEqual(r.returncode, 1)
        self.assertIn("分类", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])

    def test_high_action_not_whitelisted_rejected(self):
        self.ready_bound()
        self.add_action("drive2", hazard="high", touches="target", effects=["actuate"])
        self.refresh()
        r = self.run_action("drive2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("白名单", r.stdout + r.stderr)

    def test_log_low_hazard_subcommand_rules(self):
        self.ready_bound()
        self.add_action("low_new", hazard="none", touches="probe", effects=["read"])
        self.refresh()
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "low_new")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        log = self.contract()["low_hazard_log"]
        self.assertEqual(log[-1]["source"], "log-low-hazard")
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "flash")
        self.assertEqual(r.returncode, 1)
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "bad_attach")
        self.assertEqual(r.returncode, 1)
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "not_exist")
        self.assertEqual(r.returncode, 1)

    def test_unresolved_t_blocks_and_depends_rejected(self):
        self.safety["T"]["T1"] = {"value": None, "status": "T", "source": "待实测",
                                   "blocks": ["flash"]}
        self.actions["reset"]["depends_on"] = ["T1"]
        self.ready_bound()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("T", r.stdout + r.stderr)
        r = self.run_action("reset")
        self.assertEqual(r.returncode, 1)
        self.assertIn("T1", r.stdout + r.stderr)
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_confirmed_t_allows_and_unknown_depends_rejected(self):
        self.safety["T"]["T1"] = {"value": 50, "status": "confirmed", "source": "实测",
                                   "blocks": ["flash"]}
        self.actions["reset"]["depends_on"] = ["T1"]
        self.add_action("reset2", hazard="high", touches="target", effects=["reset"],
                        depends_on=["T9"])
        self.safety["high_risk_whitelist"].append("reset2")
        self.ready_bound()
        for aid in ("flash", "reset"):
            r = self.run_action(aid)
            self.assertEqual(r.returncode, 0, aid + r.stdout + r.stderr)
        r = self.run_action("reset2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("T9", r.stdout + r.stderr)

    def test_probe_only_still_enforces_limits_and_t(self):
        self.safety["T"]["T1"] = {"value": None, "status": "T", "source": "x", "blocks": ["drive"]}
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0x1"}})
        self.assertEqual(self.bind().returncode, 0)
        self.assertEqual(self.contract()["identity_level"], "link-only")
        r = self.run_action("flash", {"addr": 500})
        self.assertEqual(r.returncode, 1)
        self.assertIn("安全限值", r.stdout + r.stderr)
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 1)
        self.assertIn("T", r.stdout + r.stderr)

    def test_protection_check_before_triggers_safe_stop(self):
        self.ready_bound()
        write_text(self.root / ".agents" / "local" / "fault_before", "1")
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 1)
        self.assertIn("protection_check", r.stdout + r.stderr)
        acts = self.called_actions()
        self.assertNotIn("drive", acts)
        self.assertIn("safe_stop", acts)
        self.assertTrue(self.log_events("protection_triggered"))

    def test_protection_check_after_triggers_safe_stop(self):
        self.ready_bound()
        write_text(self.root / ".agents" / "local" / "fault_after", "1")
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 1)
        acts = self.called_actions()
        self.assertEqual(acts[:2], ["drive", "safe_stop"])
        evs = [e for e in self.log_events("protection_triggered") if e.get("phase") == "after"]
        self.assertTrue(evs)

    def test_protection_trigger_without_safe_stop_registered_halts_and_demands_power_off(self):
        self.ready_bound()
        del self.actions["safe_stop"]
        self.refresh()
        write_text(self.root / ".agents" / "local" / "fault_before", "1")
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertTrue((self.root / ".agents" / "local" / "hardware_halt.json").is_file())
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)

    def test_safe_stop_failure_halts_all_hardware_and_clear_halt(self):
        self.ready_bound()
        write_text(self.root / ".agents" / "local" / "fault_before", "1")
        self.fail_flag("safe_stop")
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertTrue((self.root / ".agents" / "local" / "hardware_halt.json").is_file())
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("停止", r.stdout + r.stderr)
        r = self.cli("--clear-halt", "--slug", SLUG)
        self.assertEqual(r.returncode, 1)
        r = self.cli("--clear-halt", "--slug", SLUG, "--user-words", "用户确认已断电")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.fail_flag("safe_stop", False)
        (self.root / ".agents" / "local" / "fault_before").unlink()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestSafeStopScenarios(RunToolBase):
    def _now(self):
        import datetime
        return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    def write_lock(self, **kw):
        path = self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock"
        data = {"owner_token": "tok-other", "target": self.TARGET, "action_id": "other",
                "slug": "other", "pid": 999999, "started_at": self._now(),
                "heartbeat_at": self._now(), "irreversible": False, "kind": "action"}
        data.update(kw)
        write_text(path, json.dumps(data, sort_keys=True, separators=(",", ":")))
        return path

    def spawn_sleeper(self, secs=30):
        kwargs = {}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        else:
            kwargs["start_new_session"] = True
        p = subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({secs})"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **kwargs)
        def _cleanup(proc=p):
            if proc.poll() is None:
                proc.kill()
            try:
                proc.wait(timeout=5)
            except Exception:
                pass
        self.addCleanup(_cleanup)
        return p

    def test_revoked_and_archived(self):
        self.ready_bound()
        r = self.cli("--revoke", "--slug", SLUG, "--reason", "用户口头撤销")
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("撤销", r.stdout + r.stderr)
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])
        # 归档
        r = self.cli("--archive", "--slug", SLUG)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertFalse((self.root / ".agents" / "contracts" / "active" / f"{SLUG}.json").exists())
        self.assertTrue((self.root / ".agents" / "contracts" / "archive" / f"{SLUG}.json").exists())
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_archived_bound_contract_safe_stop_uses_recorded_probe(self):
        self.ready_bound()
        self.assertEqual(self.cli("--archive", "--slug", SLUG).returncode, 0)
        self.verify_overrides["supports_probe_sn"] = False
        self.refresh()
        self.write_probes({"probes": [{"sn": "OTHER"}]})
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("确认是否真的停住", r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["action_id"], "safe_stop")
        self.assertEqual(self.calls()[-1]["probe_sn"], "OTHER")

    def test_unbound_new_contract_safe_stop_works(self):
        self.make_hardware()
        self.create_contract()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])
        self.assertEqual(self.calls()[-1]["probe_sn"], "PROBE-1")

    def test_never_recorded_probe_multiple_probes_requires_power_off(self):
        self.make_hardware()
        self.create_contract()
        self.write_probes({"probes": [{"sn": "P1"}, {"sn": "P2"}]})
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertTrue((self.root / ".agents" / "local" / "hardware_halt.json").is_file())
        self.assertEqual(self.called_actions(), [])

    def test_identity_hold_acceptance_and_safety_change_do_not_block_safe_stop(self):
        self.ready_bound()
        # identity_hold
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "UID-X", "evidence": {"idcode": "0x1"}})
        self.assertEqual(self.run_action("flash").returncode, 1)
        self.assertTrue(self.contract()["identity_hold"])
        self.clear_calls()
        self.assertEqual(self.run_action("safe_stop").returncode, 0)
        # acceptance-pending
        self.state["status"] = "acceptance-pending"
        self.refresh()
        self.clear_calls()
        self.assertEqual(self.run_action("safe_stop").returncode, 0)
        # safety 漂移（合同失效）
        self.safety["limits"]["flash"]["addr"]["max"] = 1
        self.refresh()
        self.clear_calls()
        self.assertEqual(self.run_action("safe_stop").returncode, 0)

    def test_safe_stop_ignores_session_mismatch(self):
        self.ready_bound()
        r = self.run_action("safe_stop", session="sess-B")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["safe_stop"])

    def test_safe_stop_script_sha_mismatch_fails_and_halts(self):
        self.ready_bound()
        write_text(self.verify_dir / "scripts" / "safe_stop.py", RECORDER + "\n# tampered\n")
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertTrue((self.root / ".agents" / "local" / "hardware_halt.json").is_file())
        self.assertEqual(self.called_actions(), [])

    def test_safe_stop_failure_halts_and_clear_halt(self):
        self.ready_bound()
        self.fail_flag("safe_stop")
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        r = self.cli("--clear-halt", "--slug", SLUG)
        self.assertEqual(r.returncode, 1)
        r = self.cli("--clear-halt", "--slug", SLUG, "--user-words", "已断电并排除故障")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.fail_flag("safe_stop", False)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_stale_lock_taken_over_by_safe_stop(self):
        self.ready_bound()
        self.write_lock(heartbeat_at="2000-01-01T00:00:00Z", action_id="flash")
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertTrue(self.log_events("safe_stop_lock_takeover"))

    def test_safe_stop_terminates_running_owner_action(self):
        self.ready_bound()
        sleeper = self.spawn_sleeper(30)
        self.write_lock(pid=sleeper.pid, action_id="flash", irreversible=False)
        r = self.run_action("safe_stop", None, "--wait", "5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("safe_stop", self.called_actions())
        deadline = time.time() + 5
        while time.time() < deadline and sleeper.poll() is None:
            time.sleep(0.1)
        self.assertIsNotNone(sleeper.poll(), "占用锁的动作应被终止")
        self.assertTrue(self.log_events("safe_stop_terminate_owner"))

    def test_safe_stop_does_not_kill_irreversible_owner_and_demands_power_off(self):
        self.ready_bound()
        sleeper = self.spawn_sleeper(30)
        self.write_lock(pid=sleeper.pid, action_id="otp_write", irreversible=True)
        r = self.run_action("safe_stop", None, "--wait", "0")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertIn("irreversible", r.stdout + r.stderr)
        self.assertIsNone(sleeper.poll(), "irreversible 动作不应被强行终止")
        self.assertNotIn("safe_stop", self.called_actions())
        # 若 irreversible 动作很快结束，则等待后停机
        def drop_lock():
            time.sleep(0.5)
            lp = self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock"
            try:
                lp.unlink()
            except OSError:
                pass
        t = threading.Thread(target=drop_lock, daemon=True)
        t.start()
        r = self.run_action("safe_stop", None, "--wait", "5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("safe_stop", self.called_actions())

    def test_safe_stop_waits_for_another_safe_stop(self):
        self.ready_bound()
        self.write_lock(action_id="safe_stop", kind="safe_stop")

        def drop_lock():
            time.sleep(0.4)
            lp = self.root / ".agents" / "local" / "locks" / f"{self.TARGET}.lock"
            try:
                lp.unlink()
            except OSError:
                pass
        threading.Thread(target=drop_lock, daemon=True).start()
        r = self.run_action("safe_stop", None, "--wait", "5")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("safe_stop", self.called_actions())


class TestIrreversible(RunToolBase):
    def authorize(self, action_id="otp_write", params=None, words="用户同意烧 OTP", *extra):
        args = ["--authorize-irreversible", "--slug", SLUG, "--action-id", action_id]
        if params is not None:
            args += ["--params", json.dumps(params)]
        if words is not None:
            args += ["--user-words", words]
        return self.cli(*(args + list(extra)))

    def grant_summary(self):
        c = self.contract()
        return json.dumps(c["irreversible_grants"], sort_keys=True, ensure_ascii=False)

    def test_preauthorized_matches_exact_params_with_defaults(self):
        self.safety["authorization_scope"]["irreversible"] = [
            {"action_id": "otp_write", "params": {"value": 5}, "reason": "写序列号"}]
        self.ready_bound()
        r = self.run_action("otp_write", {"value": 5})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["params"], {"offset": 0, "value": 5})
        n = len(self.calls())
        r = self.run_action("otp_write", {"value": 6})
        self.assertEqual(r.returncode, 1)
        self.assertIn("预授权", r.stdout + r.stderr)
        r = self.run_action("otp_write", {})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(len(self.calls()), n)

    def test_preauthorized_params_with_t_do_not_match(self):
        self.safety["authorization_scope"]["irreversible"] = [
            {"action_id": "otp_write",
             "params": {"value": {"value": None, "status": "T", "source": "待定"}}, "reason": "x"}]
        self.ready_bound()
        r = self.run_action("otp_write", {"value": 5})
        self.assertEqual(r.returncode, 1)
        self.assertIn("预授权", r.stdout + r.stderr)

    def test_not_preauthorized_rejected_before_running(self):
        self.ready_bound()
        r = self.run_action("otp_write", {"value": 5})
        self.assertEqual(r.returncode, 1)
        self.assertIn("询问", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])

    def test_authorize_records_grant_single_use_and_keeps_safety_hash(self):
        self.ready_bound()
        c0 = self.contract()
        r = self.authorize("otp_write", {"value": 7})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c1 = self.contract()
        self.assertEqual(c1["safety_sha256"], c0["safety_sha256"])
        self.assertEqual(len(c1["irreversible_grants"]), 1)
        g = c1["irreversible_grants"][0]
        self.assertEqual(g["params"], {"offset": 0, "value": 7})
        self.assertFalse(g["consumed"])
        self.assertEqual(g["script_sha256"], self.actions["otp_write"]["sha256"])
        self.assertEqual(g["user_words"], "用户同意烧 OTP")
        # 合同摘要已同步重算
        digest = (self.root / ".agents" / "local" / "contracts" / f"{SLUG}.sha256").read_text().strip()
        canon = json.dumps(c1, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        self.assertEqual(digest, hashlib.sha256(canon.encode("utf-8")).hexdigest())
        # 执行一次 OK，grant 被消费
        r = self.run_action("otp_write", {"value": 7})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["otp_write"])
        self.assertTrue(self.contract()["irreversible_grants"][0]["consumed"])
        self.assertEqual(self.contract()["safety_sha256"], c0["safety_sha256"])
        # 第二次拒绝
        r = self.run_action("otp_write", {"value": 7})
        self.assertEqual(r.returncode, 1)
        # 合同保持有效
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_grant_params_and_script_must_match(self):
        self.ready_bound()
        self.assertEqual(self.authorize("otp_write", {"value": 7}).returncode, 0)
        r = self.run_action("otp_write", {"value": 8})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.called_actions(), [])
        # 脚本变化后授权作废
        sha2 = self.write_script("otp_write.py", RECORDER + "\n# v2\n")
        self.actions["otp_write"]["sha256"] = sha2
        self.refresh()
        r = self.run_action("otp_write", {"value": 7})
        self.assertEqual(r.returncode, 1)
        # 重新授权后可用
        self.assertEqual(self.authorize("otp_write", {"value": 7}, "再次同意").returncode, 0)
        r = self.run_action("otp_write", {"value": 7})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_authorize_validation_errors(self):
        self.ready_bound()
        r = self.authorize("not_registered", {"value": 1})
        self.assertEqual(r.returncode, 1)
        self.add_action("otp_nokind", hazard="high", touches="target", effects=["program"],
                        irreversible=True)
        self.refresh()
        r = self.authorize("otp_nokind", {})
        self.assertEqual(r.returncode, 1)
        r = self.run_action("otp_nokind")
        self.assertEqual(r.returncode, 1)
        r = self.authorize("flash", {"addr": 1})
        self.assertEqual(r.returncode, 1)
        r = self.authorize("otp_write", {"value": 300})
        self.assertEqual(r.returncode, 1)
        self.assertIn("安全限值", r.stdout + r.stderr)
        r = self.authorize("otp_write", {"value": 1}, None)
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.contract()["irreversible_grants"], [])

    def test_forbidden_irreversible_cannot_be_authorized(self):
        self.safety["forbidden"].append(
            {"action_id": "otp_write", "param": "value", "value": 4, "reason": "保留"})
        self.ready_bound()
        r = self.authorize("otp_write", {"value": 4})
        self.assertEqual(r.returncode, 1)
        self.assertIn("禁做项", r.stdout + r.stderr)

    def test_timeout_consumes_grant(self):
        self.ready_bound()
        self.assertEqual(self.authorize("otp_write", {"value": 3}).returncode, 0)
        self.sleep_flag("otp_write", 3)
        r = self.run_action("otp_write", {"value": 3}, "--timeout", "0.4")
        self.assertEqual(r.returncode, 1)
        self.assertTrue(self.contract()["irreversible_grants"][0]["consumed"])
        (self.root / ".agents" / "local" / "sleep_otp_write").unlink()
        r = self.run_action("otp_write", {"value": 3})
        self.assertEqual(r.returncode, 1)
        self.assertIn("询问", r.stdout + r.stderr)

    def test_grant_does_not_bypass_unbound_probe_only_acceptance_revoked(self):
        # unbound：授权了也不能执行
        self.make_hardware()
        self.create_contract()
        self.confirm_probe()
        self.set_bench("off", "off")
        r = self.authorize("otp_write", {"value": 2})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        r = self.run_action("otp_write", {"value": 2})
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)
        # probe-only 下同规则：授权后可用
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0x1"}})
        self.assertEqual(self.bind().returncode, 0)
        self.clear_calls()
        r = self.run_action("otp_write", {"value": 2})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["otp_write"])

    def test_grant_does_not_bypass_acceptance_pending_or_hold_or_revoked(self):
        self.ready_bound()
        self.assertEqual(self.authorize("otp_write", {"value": 2}).returncode, 0)
        self.state["status"] = "acceptance-pending"
        self.refresh()
        r = self.run_action("otp_write", {"value": 2})
        self.assertEqual(r.returncode, 1)
        self.assertIn("acceptance-pending", r.stdout + r.stderr)
        self.state["status"] = "executing"
        self.refresh()
        # identity_hold
        self.set_bench("off", "off")
        self.write_uid({"result": "ok", "uid": "UID-X", "evidence": {"idcode": "0x1"}})
        self.assertEqual(self.run_action("flash").returncode, 1)
        self.assertTrue(self.contract()["identity_hold"])
        r = self.run_action("otp_write", {"value": 2})
        self.assertEqual(r.returncode, 1)
        self.assertIn("identity_hold", r.stdout + r.stderr)
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        self.assertEqual(self.run_action("read_uid").returncode, 0)
        self.assertFalse(self.contract()["identity_hold"])
        self.assertEqual(self.run_action("otp_write", {"value": 2}).returncode, 0)
        # revoked
        self.assertEqual(self.cli("--revoke", "--slug", SLUG).returncode, 0)
        self.assertEqual(self.authorize("otp_write", {"value": 2}).returncode, 1)

    def test_mid_session_new_irreversible_registered_then_authorized(self):
        self.ready_bound()
        c0 = self.contract()
        self.add_action("otp_new", hazard="high", touches="target", effects=["program"],
                        irreversible=True, irreversible_kind="fuse",
                        params={"type": "object", "properties": {
                            "value": {"type": "integer", "default": 0}},
                            "required": [], "additionalProperties": False})
        self.refresh()
        r = self.run_action("otp_new", {"value": 1})
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.contract()["safety_sha256"], c0["safety_sha256"])
        r = self.authorize("otp_new", {"value": 1}, "用户同意烧熔丝")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.contract()["safety_sha256"], c0["safety_sha256"])
        r = self.run_action("otp_new", {"value": 1})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("otp_new", self.called_actions())
        # 合同仍有效
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class TestSoftware(RunToolBase):
    TARGET = "host"

    def make_software(self, status="executing"):
        self.safety = {}
        self.actions = {}
        self.add_action("self_test", hazard="none", touches="none", effects=["read"],
                        script_name="self_test.py")
        self.add_action("host_task", hazard="none", touches="none", effects=["read"],
                        script_name="host_task.py")
        self.state = {
            "slug": SLUG, "target": "host", "target_kind": "software", "mode": "wish",
            "size": "small", "status": status, "plan_sha256": "auto",
            "auth_ref": None, "updated_at": "2026-12-24T00:00:00Z",
        }
        self.refresh(target_kind="software")

    def test_runs_without_contract_for_any_plan_status(self):
        for status in ("approved", "executing", "acceptance-pending", "accepted"):
            self.make_software(status)
            self.clear_calls()
            r = self.run_action("self_test")
            self.assertEqual(r.returncode, 0, f"{status}: {r.stdout}{r.stderr}")
            self.assertEqual(self.called_actions(), ["self_test"])
            self.assertFalse((self.root / ".agents" / "contracts").exists())

    def test_tool_sha_hard_block_and_session_required(self):
        self.make_software()
        self.verify_overrides["tool_sha256"] = "0" * 64
        self.refresh(target_kind="software")
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("maintain", r.stdout + r.stderr)
        self.verify_overrides.pop("tool_sha256")
        self.refresh(target_kind="software")
        shutil.rmtree(self.root / ".agents" / "local" / "sessions")
        r = self.run_action("self_test", session="")
        self.assertEqual(r.returncode, 1)
        self.write_marker(SID)
        r = self.run_action("self_test", session="sess-B")
        self.assertEqual(r.returncode, 1)
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_absent_and_classification(self):
        self.make_software()
        r = self.run_action("no_such")
        self.assertEqual(r.returncode, 2)
        self.add_action("bad", hazard="none", touches="none", effects=["read", "attach"],
                        script_name="bad.py")
        self.refresh(target_kind="software")
        r = self.run_action("bad")
        self.assertEqual(r.returncode, 1)
        self.assertIn("分类", r.stdout + r.stderr)

    def test_limits_and_t_from_verify_safety(self):
        self.make_software()
        self.actions["self_test"]["params"] = {
            "type": "object", "properties": {"n": {"type": "integer", "default": 10}},
            "required": [], "additionalProperties": False}
        self.verify_overrides["safety"] = {"limits": {"self_test": {"n": {"max": 5}}}}
        self.refresh(target_kind="software")
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("安全限值", r.stdout + r.stderr)
        r = self.run_action("self_test", {"n": 3})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.verify_overrides["safety"] = {
            "T": {"T1": {"value": None, "status": "T", "source": "x", "blocks": ["self_test"]}}}
        self.refresh(target_kind="software")
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("T", r.stdout + r.stderr)
        self.verify_overrides["safety"] = {
            "T": {"T1": {"value": 1, "status": "confirmed", "source": "x", "blocks": ["self_test"]}}}
        self.refresh(target_kind="software")
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_protection_check_stops_local_action(self):
        self.make_software()
        self.actions["self_test"]["protection_check"] = {"command": ["scripts/protect.py"]}
        self.refresh(target_kind="software")
        write_text(self.root / ".agents" / "local" / "fault_before", "1")
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 1)
        self.assertIn("protection_check", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])
        self.assertTrue(self.log_events("protection_triggered"))

    def test_low_hazard_logged_to_local_slug_json(self):
        self.make_software()
        r = self.run_action("self_test")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        local = json.loads((self.root / ".agents" / "local" / f"{SLUG}.json").read_text(
            encoding="utf-8"))
        self.assertEqual(local["low_hazard_log"][0]["action_id"], "self_test")
        r = self.cli("--log-low-hazard", "--slug", SLUG, "--action-id", "host_task")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        local = json.loads((self.root / ".agents" / "local" / f"{SLUG}.json").read_text(
            encoding="utf-8"))
        self.assertEqual(local["low_hazard_log"][-1]["action_id"], "host_task")
        self.assertEqual(local["low_hazard_log"][-1]["source"], "log-low-hazard")



class TestLinkIdentityContract(RunToolBase):
    def test_contract_link_fields_and_confirm_link(self):
        self.make_hardware()
        self.create_contract()
        c = self.contract()
        self.assertIsNone(c["link_id"])
        self.assertIsNone(c["link_confirm_mode"])
        self.assertFalse(c["link_confirmed"])
        self.assertEqual(c["identity_level"], "unbound")
        self.confirm_link("LINK-A")
        c = self.contract()
        self.assertEqual(c["link_id"], "LINK-A")
        self.assertEqual(c["link_confirm_mode"], "id")
        self.assertTrue(c["link_confirmed"])

    def test_confirm_link_single_mode(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_link(None)
        c = self.contract()
        self.assertIsNone(c["link_id"])
        self.assertEqual(c["link_confirm_mode"], "single")
        self.assertTrue(c["link_confirmed"])

    def test_confirm_probe_and_probe_sn_alias_equivalent(self):
        outcomes = []
        for use_alias in (False, True):
            with self.subTest(alias=use_alias):
                self.setUp()
                self.make_hardware()
                self.create_contract()
                self.confirm_link("SN-9", alias=use_alias)
                c = self.contract()
                outcomes.append((c["link_id"], c["link_confirm_mode"], c["link_confirmed"]))
                self.assertEqual(c["history"][-1]["op"], "confirm-link")
        self.assertEqual(outcomes[0], outcomes[1])
        self.assertEqual(outcomes[0], ("SN-9", "id", True))

    def test_plugin_copy_accepts_confirm_link(self):
        self.make_hardware()
        self.create_contract(use_plugin=True)
        r = self.cli("--confirm-link", "--slug", SLUG, "--link-id", "PL-1", use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["link_id"], "PL-1")
        self.assertEqual(c["link_confirm_mode"], "id")
        r = self.cli("--set-bench", "--slug", SLUG, "--power", "off", "--actuators", "off",
                     use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        r = self.cli("--confirm-link", "--slug", SLUG, use_plugin=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.contract()["link_confirm_mode"], "single")
        self.assertIsNone(self.contract()["link_id"])

    def test_legacy_contract_rejected_with_rebuild_hint(self):
        for legacy_kind in ("probe_sn", "probe-only-level"):
            with self.subTest(legacy=legacy_kind):
                self.setUp()
                self.ready_bound()
                if legacy_kind == "probe_sn":
                    def mut(c):
                        c["probe_sn"] = "PROBE-1"
                        c["probe_confirmed"] = True
                else:
                    def mut(c):
                        c["identity_level"] = "probe-only"
                self.rewrite_contract(mut)
                r = self.run_action("flash")
                self.assertEqual(r.returncode, 1)
                out = r.stdout + r.stderr
                self.assertIn("旧合同", out)
                self.assertIn("--create", out)
                self.assertIn("maintain", out)
                # safe_stop 始终可用
                self.clear_calls()
                r = self.run_action("safe_stop")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                # --create 可重建旧合同
                r = self.cli("--create", "--slug", SLUG, "--approval-words", "重建合同")
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                c = self.contract()
                self.assertNotIn("probe_sn", c)
                self.assertIn("link_confirm_mode", c)


class TestLinkModeAndDirect(RunToolBase):
    def test_link_mode_direct_does_not_enumerate_and_passes_contract_link(self):
        self.ready_bound()
        self.add_action("can_send", hazard="none", touches="probe", effects=["read"],
                        link_mode="direct")
        self.refresh()
        self.write_probes({"fail": True})
        self.clear_calls()
        r = self.run_action("can_send")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["link_id"], "PROBE-1")
        self.assertEqual(self.calls()[-1]["probe_sn"], "PROBE-1")
        self.assertEqual(self.calls()[-1]["env_link"], "PROBE-1")

    def test_default_direct_when_no_probe_enum(self):
        self.ready_bound()
        self.verify_overrides["probe_enum"] = None
        self.refresh()
        self.write_probes({"fail": True})  # 枚举脚本会失败：若被调用则会出错
        self.clear_calls()
        r = self.run_action("read_reg")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["link_id"], "PROBE-1")

    def test_action_level_supports_probe_sn_overrides_verify(self):
        self.actions["flash"]["supports_probe_sn"] = True
        self.verify_overrides["supports_probe_sn"] = False
        self.ready_bound()
        self.write_probes({"probes": [{"sn": "OTHER-1"}, {"sn": "OTHER-2"}]})
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["link_id"], "PROBE-1")


class TestSafeStopLinkRules(RunToolBase):
    def test_safe_stop_missing_link_mode_rejected(self):
        self.make_hardware()
        self.create_contract()
        self.actions["safe_stop"].pop("link_mode")
        self.refresh()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("link_mode", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])

    def test_safe_stop_direct_uses_contract_link_without_probe_enum(self):
        self.actions["safe_stop"]["link_mode"] = "direct"
        self.verify_overrides["probe_enum"] = None
        self.make_hardware()
        self.create_contract()
        self.confirm_link("CAN-0")
        self.set_bench("off", "off")
        self.write_probes({"fail": True})
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.calls()[-1]
        self.assertEqual(c["action_id"], "safe_stop")
        self.assertEqual(c["link_id"], "CAN-0")
        self.assertEqual(c["probe_sn"], "CAN-0")

    def test_safe_stop_active_single_no_link_does_not_use_archive(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_link("OLD-ARCHIVE")
        self.set_bench("off", "off")
        self.assertEqual(self.cli("--archive", "--slug", SLUG).returncode, 0)
        # 新合同：single 且无 link_id
        self.create_contract()
        self.confirm_link(None)
        self.write_probes({"probes": [{"sn": "P1"}, {"sn": "P2"}]})  # 若枚举会报多个
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.calls()[-1]["link_id"])
        out = r.stdout + r.stderr
        self.assertIn("确认", out)

    def test_safe_stop_active_single_no_link_supports_false_no_enum(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_link(None)
        self.verify_overrides["supports_probe_sn"] = False
        self.refresh()
        self.write_probes({"probes": [{"sn": "P1"}, {"sn": "P2"}]})
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIsNone(self.calls()[-1]["link_id"])

    def test_safe_stop_active_missing_falls_back_to_archive_link(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_link("ARCH-LINK")
        self.set_bench("off", "off")
        self.assertEqual(self.cli("--archive", "--slug", SLUG).returncode, 0)
        self.write_probes({"probes": [{"sn": "X1"}, {"sn": "X2"}]})
        self.clear_calls()
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.calls()[-1]["link_id"], "ARCH-LINK")

    def test_safe_stop_probe_supports_true_enum_zero_or_multi_demands_power_off(self):
        self.make_hardware()
        self.create_contract()
        for probes in ({"probes": []}, {"probes": [{"sn": "P1"}, {"sn": "P2"}]}, {"fail": True}):
            with self.subTest(probes=probes):
                self.setUp()
                self.make_hardware()
                self.create_contract()
                self.write_probes(probes)
                r = self.run_action("safe_stop")
                self.assertEqual(r.returncode, 1)
                self.assertIn("断电", r.stdout + r.stderr)
                self.assertTrue((self.root / ".agents" / "local" / "hardware_halt.json").is_file())
                self.assertEqual(self.called_actions(), [])

    def test_safe_stop_probe_not_supports_recorded_multi_still_errors(self):
        self.make_hardware()
        self.create_contract()
        self.confirm_link("REC-1")
        self.verify_overrides["supports_probe_sn"] = False
        self.refresh()
        self.write_probes({"probes": [{"sn": "REC-1"}, {"sn": "REC-2"}]})
        r = self.run_action("safe_stop")
        self.assertEqual(r.returncode, 1)
        self.assertIn("断电", r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), [])


class TestNoneUidQuality(RunToolBase):
    def test_none_confirm_then_bench_migrates_and_is_idempotent(self):
        self.make_none_hardware()
        self.create_contract()
        self.confirm_link("L-NONE")
        c = self.contract()
        self.assertEqual(c["identity_level"], "unbound")
        self.set_bench("off", "off")
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["identity_reason"], "uid_quality_none")
        # 重复调用幂等
        self.set_bench("off", "off")
        self.confirm_link("L-NONE")
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["identity_reason"], "uid_quality_none")

    def test_none_bench_then_confirm_migrates(self):
        self.make_none_hardware()
        self.create_contract()
        self.set_bench("off", "off")
        self.assertEqual(self.contract()["identity_level"], "unbound")
        self.confirm_link("L-NONE")
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["identity_reason"], "uid_quality_none")

    def test_none_outputs_on_does_not_migrate_until_outputs_off(self):
        self.make_none_hardware()
        self.create_contract()
        self.confirm_link("L-NONE")
        r = self.set_bench("on", "on")
        self.assertIn("未关闭", r.stdout + r.stderr)
        self.assertEqual(self.contract()["identity_level"], "unbound")
        r = self.confirm_link("L-NONE")
        self.assertIn("未关闭", r.stdout + r.stderr)
        self.assertEqual(self.contract()["identity_level"], "unbound")
        self.set_bench("off", "on")
        self.assertEqual(self.contract()["identity_level"], "unbound")
        # 功率级上电、输出关闭也算安全状态
        self.set_bench("on", "off")
        c = self.contract()
        self.assertEqual(c["identity_level"], "link-only")
        self.assertEqual(c["identity_reason"], "uid_quality_none")

    def test_none_no_read_uid_reread_and_flash_allowed_with_limits(self):
        self.make_none_hardware()
        self.create_contract()
        self.confirm_link("L-NONE")
        self.set_bench("off", "off")
        self.clear_calls()
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.called_actions(), ["flash"])
        c = self.contract()
        self.assertIsNone(c["uid_checked_session"])
        self.assertIsNone(c["target_uid"])
        self.assertEqual(c["identity_level"], "link-only")
        r = self.run_action("flash", {"addr": 500})
        self.assertEqual(r.returncode, 1)
        self.assertIn("安全限值", r.stdout + r.stderr)

    def test_none_bind_and_rebind_rejected(self):
        self.make_none_hardware()
        self.create_contract()
        self.confirm_link("L-NONE")
        self.set_bench("off", "off")
        r = self.bind()
        self.assertEqual(r.returncode, 1)
        self.assertIn("uid_quality=none", r.stdout + r.stderr)
        r = self.rebind()
        self.assertEqual(r.returncode, 1)
        self.assertIn("uid_quality=none", r.stdout + r.stderr)

    def test_none_with_registered_read_uid_rejected(self):
        self.make_none_hardware(keep_read_uid=True)
        self.refresh()
        r = self.cli("--create", "--slug", SLUG, "--approval-words", "开始")
        self.assertEqual(r.returncode, 1)
        self.assertIn("read_uid", r.stdout + r.stderr)
        # 手工写一份合同（绕过 create）后，执行 read_uid / flash 也被拒
        self.make_hardware()
        self.rewrite_plan_safety_none_keep_read_uid()
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 1)
        self.assertIn("read_uid", r.stdout + r.stderr)
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("read_uid", r.stdout + r.stderr)

    def rewrite_plan_safety_none_keep_read_uid(self):
        """写一份含 uid_quality=none 且仍登记 read_uid 的 plan/verify，并手工落一份合同（仅测试用）。"""
        # 通过 rewrite_contract 无法建合同；直接复用 create 之前的状态：临时把 read_uid 从 verify 移除建合同
        acts = dict(self.actions)
        self.actions.pop("read_uid", None)
        self.refresh()
        self.create_contract()
        self.actions = acts
        self.refresh()

    def test_none_unbound_until_link_confirmed(self):
        self.make_none_hardware()
        self.create_contract()
        self.set_bench("off", "off")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)
        self.confirm_link("L-NONE")
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_none_link_change_requires_bench_safe_and_keeps_link_only(self):
        self.make_none_hardware()
        self.create_contract()
        self.confirm_link("L-1")
        self.set_bench("off", "off")
        self.set_bench("on", "on")
        r = self.cli("--confirm-link", "--slug", SLUG, "--link-id", "L-2")
        self.assertEqual(r.returncode, 1)
        self.assertIn("关闭", r.stdout + r.stderr)
        self.set_bench("on", "off")
        self.confirm_link("L-2")
        c = self.contract()
        self.assertEqual(c["link_id"], "L-2")
        self.assertEqual(c["identity_level"], "link-only")
        self.assertIsNone(c["uid_checked_session"])


class TestLinkChangeAndEvidence(RunToolBase):
    def test_link_change_requires_bench_safe_and_resets_identity(self):
        self.ready_bound()
        self.assertIsNotNone(self.contract()["uid_checked_session"])
        self.set_bench("on", "on")
        r = self.cli("--confirm-link", "--slug", SLUG, "--link-id", "NEW-LINK")
        self.assertEqual(r.returncode, 1)
        self.assertIn("关闭", r.stdout + r.stderr)
        self.assertEqual(self.contract()["link_id"], "PROBE-1")
        self.assertEqual(self.contract()["identity_level"], "bound")
        self.set_bench("on", "off")
        r = self.cli("--confirm-link", "--slug", SLUG, "--link-id", "NEW-LINK")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["link_id"], "NEW-LINK")
        self.assertEqual(c["link_confirm_mode"], "id")
        self.assertEqual(c["identity_level"], "unbound")
        self.assertIsNone(c["target_uid"])
        self.assertIsNone(c["uid_checked_session"])
        self.assertTrue(self.log_events("contract_link_change"))
        r = self.run_action("flash")
        self.assertEqual(r.returncode, 1)
        self.assertIn("unbound", r.stdout + r.stderr)
        self.write_uid({"result": "ok", "uid": "UID-1234", "evidence": {"idcode": "0xabc"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.contract()["identity_level"], "bound")

    def test_link_confirm_same_value_does_not_reset_identity(self):
        self.ready_bound()
        self.set_bench("off", "off")
        r = self.cli("--confirm-link", "--slug", SLUG, "--link-id", "PROBE-1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "bound")
        self.assertEqual(c["target_uid"], "UID-1234")

    def test_link_change_omitting_link_id_becomes_single(self):
        self.ready_bound()
        self.set_bench("off", "off")
        r = self.cli("--confirm-link", "--slug", SLUG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertIsNone(c["link_id"])
        self.assertEqual(c["link_confirm_mode"], "single")
        self.assertEqual(c["identity_level"], "unbound")
        self.assertIsNone(c["target_uid"])

    def test_read_uid_evidence_missing_or_empty_rejected(self):
        for val in ([], None):
            with self.subTest(value=val):
                self.setUp()
                self.make_hardware()
                self.verify_overrides["read_uid_evidence"] = val
                self.refresh()
                self.create_contract()
                self.confirm_link("L-1")
                self.set_bench("off", "off")
                self.write_uid({"result": "ok", "uid": "UID-1", "evidence": {"idcode": "0x1"}})
                r = self.bind()
                self.assertEqual(r.returncode, 1)
                self.assertIn("read_uid_evidence", r.stdout + r.stderr)
                r = self.run_action("read_uid")
                self.assertEqual(r.returncode, 1)
                self.assertIn("read_uid_evidence", r.stdout + r.stderr)

    def test_read_uid_evidence_application_layer_and_unavailable_link_only(self):
        self.make_hardware()
        self.verify_overrides["read_uid_evidence"] = ["can_ack", "fw_version"]
        self.refresh()
        self.create_contract()
        self.confirm_link("CAN-1")
        self.set_bench("off", "off")
        # 只带 SWD 默认字段（idcode/chip）不算证据 -> link_fail
        self.write_uid({"result": "ok", "uid": "UID-APP",
                        "evidence": {"idcode": "0x1", "chip": "HPM"}})
        r = self.bind()
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.contract()["identity_level"], "unbound")
        self.assertTrue(self.contract()["identity_hold"])
        # 应用层证据齐全 -> ok
        self.write_uid({"result": "ok", "uid": "UID-APP",
                        "evidence": {"can_ack": "1", "fw_version": "1.2.3"}})
        r = self.bind()
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        c = self.contract()
        self.assertEqual(c["identity_level"], "bound")
        self.assertEqual(c["target_uid"], "UID-APP")
        self.assertEqual(c["identity_evidence"]["evidence"]["can_ack"], "1")
        # unavailable + 证据齐全 -> link-only
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable",
                        "evidence": {"can_ack": "1", "fw_version": "1.2.3"}})
        r = self.rebind("--power", "off", "--actuators", "off")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(self.contract()["identity_level"], "link-only")
        self.assertFalse(self.contract()["identity_hold"])
        # unavailable 但缺证据 -> link_fail，不降级
        self.set_bench("off", "off")
        self.write_uid({"result": "unavailable", "evidence": {"idcode": "0x1"}})
        r = self.run_action("read_uid")
        self.assertEqual(r.returncode, 1)
        self.assertEqual(self.contract()["identity_level"], "link-only")
        self.assertTrue(self.contract()["identity_hold"])

    def test_protection_check_gets_link_and_probe_fields(self):
        self.ready_bound()
        r = self.run_action("drive")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        rows = self.protect_log()
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(row["link_id"], "PROBE-1")
            self.assertEqual(row["probe_sn"], "PROBE-1")
            self.assertEqual(row["env_link"], "PROBE-1")
            self.assertEqual(row["env_probe"], "PROBE-1")

    def test_status_shows_link_fields(self):
        self.ready_bound()
        r = self.cli("--status", "--slug", SLUG)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        out = json.loads(r.stdout)
        c = out["contract"]
        self.assertEqual(c["link_id"], "PROBE-1")
        self.assertEqual(c["link_confirm_mode"], "id")
        self.assertTrue(c["link_confirmed"])
        self.assertNotIn("probe_sn", c)
        self.assertNotIn("probe_confirmed", c)


class TestMiscScripts(unittest.TestCase):
    def test_resolve_plugin_root_installed_and_cache(self):
        script = REPO_ROOT / "plugins" / "embstack" / "scripts" / "resolve_plugin_root.py"
        with tempfile.TemporaryDirectory() as td:
            cfg = Path(td) / "claude"
            (cfg / "plugins").mkdir(parents=True)
            inst = cfg / "some" / "install" / "embstack"
            (inst / ".claude-plugin").mkdir(parents=True)
            (inst / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
            (inst / "skills").mkdir()
            (cfg / "plugins" / "installed_plugins.json").write_text(json.dumps({
                "version": 2,
                "plugins": {"embstack@market": [{"installPath": str(inst), "version": "1.0.0"}]},
            }), encoding="utf-8")
            env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CONFIG_DIR", "CLAUDE_PLUGIN_ROOT")}
            r = subprocess.run([sys.executable, str(script), "--config-dir", str(cfg)],
                               capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertEqual(Path(r.stdout.strip()), inst)
            r = subprocess.run([sys.executable, str(script), "--config-dir", str(cfg), "--json"],
                               capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(json.loads(r.stdout)["source"], "installed_plugins")
            (cfg / "plugins" / "installed_plugins.json").unlink()
            cache = cfg / "plugins" / "cache" / "market" / "embstack" / "1.2.3"
            (cache / ".claude-plugin").mkdir(parents=True)
            (cache / ".claude-plugin" / "plugin.json").write_text("{}", encoding="utf-8")
            (cache / "skills").mkdir()
            r = subprocess.run([sys.executable, str(script), "--config-dir", str(cfg), "--json"],
                               capture_output=True, text=True, encoding="utf-8", env=env)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads(r.stdout)
            self.assertEqual(data["source"], "cache")
            self.assertEqual(Path(data["plugin_root"]), cache)

    def test_resolve_plugin_root_own_location_and_copies(self):
        src = REPO_ROOT / "plugins" / "embstack" / "scripts" / "resolve_plugin_root.py"
        with tempfile.TemporaryDirectory() as td:
            home = Path(td) / "home"
            agy = home / ".gemini" / "config" / "plugins" / "embstack"
            claude = home / ".claude" / "plugins" / "cache" / "m" / "embstack" / "0.1.0"
            codex = home / ".codex" / "plugins" / "cache" / "embstack" / "embstack" / "0.4.0"
            for root, manifest in ((agy, ".antigravity-plugin"), (claude, ".claude-plugin"), (codex, ".codex-plugin")):
                (root / manifest).mkdir(parents=True)
                (root / manifest / "plugin.json").write_text('{"name": "embstack"}', encoding="utf-8")
                (root / "skills").mkdir()
            copy = Path(td) / "proj" / "verify-x" / "scripts" / "resolve_plugin_root.py"
            copy.parent.mkdir(parents=True)
            shutil.copy(src, copy)
            base = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY", "CODEX"))}
            base.update(HOME=str(home), USERPROFILE=str(home))

            def run(script, **extra):
                r = subprocess.run([sys.executable, str(script), "--json"], capture_output=True, text=True,
                                   encoding="utf-8", env={**base, **extra})
                self.assertEqual(r.returncode, 0, r.stderr)
                return Path(json.loads(r.stdout)["plugin_root"])

            # 插件自己的脚本：返回自己，不去找别的 harness 装的旧版本
            self.assertEqual(run(src), src.parent.parent)
            # 复制到项目里的副本：按当前 harness 找
            self.assertEqual(run(copy), claude)
            self.assertEqual(run(copy, ANTIGRAVITY_AGENT="1"), agy)
            self.assertEqual(run(copy, ANTIGRAVITY_AGENT="1", CLAUDECODE="1"), claude)
            self.assertEqual(run(copy, CODEX_THREAD_ID="t"), codex)
            shutil.rmtree(home / ".claude")
            self.assertEqual(run(copy), agy)
            shutil.rmtree(home / ".gemini")
            self.assertEqual(run(copy), codex)

    def test_check_diff_guard_only_warns_code(self):
        script = REPO_ROOT / "plugins" / "embstack" / "scripts" / "check_diff_guard.py"
        git = shutil.which("git")
        if not git:
            self.skipTest("git not available")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            subprocess.run([git, "init", "-q"], cwd=str(root), check=True)
            subprocess.run([git, "config", "user.email", "t@example.com"], cwd=str(root), check=True)
            subprocess.run([git, "config", "user.name", "t"], cwd=str(root), check=True)
            (root / "README.md").write_text("base\n", encoding="utf-8")
            (root / "main.c").write_text("int main(){return 0;}\n", encoding="utf-8")
            subprocess.run([git, "add", "."], cwd=str(root), check=True)
            subprocess.run([git, "commit", "-q", "-m", "init"], cwd=str(root), check=True)
            (root / "README.md").write_text("base\nmore\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(script), "--project-root", str(root), "--json"],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0)
            data = json.loads(r.stdout)
            self.assertTrue(data["git"])
            self.assertEqual(data["warnings"], [])
            (root / "main.c").write_text("int main(){return 1;}\n", encoding="utf-8")
            r = subprocess.run([sys.executable, str(script), "--project-root", str(root), "--json"],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 0)
            data = json.loads(r.stdout)
            self.assertTrue(any("main.c" in w for w in data["warnings"]))
            r = subprocess.run([sys.executable, str(script), "--project-root", str(root), "--strict"],
                               capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(r.returncode, 1)

    def test_schema_files_are_valid_json(self):
        schemas = REPO_ROOT / "plugins" / "embstack" / "docs" / "schemas"
        for name in ("state.schema.json", "verify.schema.json", "contract.schema.json"):
            data = json.loads((schemas / name).read_text(encoding="utf-8"))
            self.assertIn("$schema", data, name)
            self.assertIsInstance(data.get("properties"), dict, name)
        verify = json.loads((schemas / "verify.schema.json").read_text(encoding="utf-8"))
        self.assertEqual(verify["required"][0], "schema_version")


if __name__ == "__main__":
    unittest.main()
