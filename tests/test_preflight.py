"""Tests for scripts/preflight.py (setup check and start check)."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO_ROOT / "plugins" / "embstack"
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"
PREFLIGHT = SCRIPTS_DIR / "preflight.py"

sys.path.insert(0, str(SCRIPTS_DIR))
sys.path.insert(0, str(PLUGIN_ROOT / "hooks"))
import preflight as pf  # noqa: E402
import run_tool as rt  # noqa: E402


def write(path: Path, text: str, newline: str = "\n") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = text.replace("\n", newline).encode("utf-8")
    path.write_bytes(data)
    return path


def norm_sha(text: str) -> str:
    return hashlib.sha256(text.replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")).hexdigest()


class PreflightBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.root = self.dir / "proj"
        self.root.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *argv, env_extra=None):
        env = {k: v for k, v in os.environ.items() if k not in pf.SESSION_VARS.values()}
        env["PYTHONUTF8"] = "1"
        env.update(env_extra or {})
        r = subprocess.run([sys.executable, str(PREFLIGHT), *argv, "--project-root", str(self.root)],
                           capture_output=True, env=env, cwd=str(self.dir), timeout=60)
        out = json.loads(r.stdout.decode("utf-8"))
        return r.returncode, out

    def start(self, harness="codex", session="s1", slug=None, env_extra=None):
        argv = ["start", "--harness", harness]
        if session is not None:
            argv += ["--session-id", session]
        if slug:
            argv += ["--slug", slug]
        return self.run_cli(*argv, env_extra=env_extra)

    def add_plan(self, slug="demo", status="executing", target="board", target_kind="hardware",
                 plan_text="# 目标\n让灯闪起来\n", crlf=False, sha=None):
        d = self.root / ".agents" / "plans" / slug
        write(d / "plan.md", plan_text, "\r\n" if crlf else "\n")
        state = {"slug": slug, "target": target, "target_kind": target_kind, "mode": "assisted",
                 "status": status, "approved_at": "2026-12-26T00:00:00Z", "next_step": "改 main.c"}
        if status in ("approved", "executing", "acceptance-pending"):
            state["plan_sha256"] = sha if sha is not None else norm_sha(plan_text)
        write(d / "state.json", json.dumps(state, ensure_ascii=False, indent=2))
        return d

    def add_verify(self, target="board", target_kind="hardware"):
        d = self.root / ".agents" / "skills" / f"verify-{target}"
        write(d / "SKILL.md", "---\nname: verify-x\n---\n")
        write(d / "verify.json", json.dumps({"target": target, "target_kind": target_kind}))
        return d

    def add_contract(self, slug="demo"):
        contract = {"slug": slug, "link_confirm_mode": "link-only", "link_confirmed": True,
                    "safety": {"high_risk_whitelist": []}, "actions": []}
        path = self.root / ".agents" / "contracts" / "active" / f"{slug}.json"
        canon = json.dumps(contract, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        write(path, canon + "\n")
        write(self.root / ".agents" / "local" / "contracts" / f"{slug}.sha256",
              rt.contract_digest(contract) + "\n")
        return path


class StartFreshTests(PreflightBase):
    def test_fresh_project_creates_plans_gitignore_marker_and_passes(self):
        code, out = self.start(session="s1")
        self.assertEqual(code, 0, out)
        self.assertTrue(out["ok"])
        self.assertEqual(out["problems"], [])
        self.assertTrue((self.root / ".agents" / "plans").is_dir())
        lines = (self.root / ".agents" / ".gitignore").read_text(encoding="utf-8").splitlines()
        for line in pf.GITIGNORE_LINES:
            self.assertIn(line, lines)
        marker = json.loads((self.root / ".agents" / "local" / "sessions" / "s1.json").read_text(encoding="utf-8"))
        self.assertEqual(marker["session_id"], "s1")
        self.assertEqual(Path(marker["project_root"]), self.root.resolve())
        self.assertTrue(out["next"][-1].endswith("被拒绝才是正常）"))
        self.assertIn("embstack-guard-selftest", out["next"][-1])

    def test_harness_env_var_used(self):
        code, out = self.start(session=None, env_extra={"CODEX_SESSION_ID": "env-7"})
        self.assertEqual(code, 0, out)
        self.assertEqual(out["session"]["id"], "env-7")
        self.assertTrue((self.root / ".agents" / "local" / "sessions" / "env-7.json").is_file())

    def test_missing_session_id_writes_unknown_and_reports_problem(self):
        code, out = self.start(session=None)
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertTrue(any("会话 ID" in p for p in out["problems"]))
        self.assertTrue((self.root / ".agents" / "local" / "sessions" / "unknown.json").is_file())
        self.assertIn("embstack-guard-selftest", out["next"][-1])

    def test_invalid_session_id_rejected(self):
        code, out = self.start(session="../evil")
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertTrue((self.root / ".agents" / "local" / "sessions" / "unknown.json").is_file())

    def test_bad_usage_returns_2(self):
        r = subprocess.run([sys.executable, str(PREFLIGHT), "start"], capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        r = subprocess.run([sys.executable, str(PREFLIGHT), "start", "--harness", "nope"],
                           capture_output=True, timeout=60)
        self.assertEqual(r.returncode, 2)

    def test_rerun_keeps_slug_and_child_sessions(self):
        self.start(session="s1")
        p = self.root / ".agents" / "local" / "sessions" / "s1.json"
        data = json.loads(p.read_text(encoding="utf-8"))
        data["child_sessions"] = ["c1"]
        data["slug"] = "old"
        p.write_text(json.dumps(data), encoding="utf-8")
        code, out = self.start(session="s1")
        self.assertEqual(code, 0, out)
        data = json.loads(p.read_text(encoding="utf-8"))
        self.assertEqual(data["child_sessions"], ["c1"])
        self.assertEqual(data["slug"], "old")
        self.assertEqual(out["session"]["slug"], "old")

    def test_gitignore_fills_missing_lines_and_keeps_existing(self):
        gi = self.root / ".agents" / ".gitignore"
        write(gi, "# mine\n/contracts/\n/evidence/\n")
        code, out = self.start(session="s1")
        self.assertEqual(code, 0, out)
        text = gi.read_text(encoding="utf-8")
        self.assertIn("# mine", text)
        self.assertEqual(text.count("/contracts/"), 1)
        for line in pf.GITIGNORE_LINES:
            self.assertIn(line, text.splitlines())
        self.assertIn("/local/", out["gitignore_added"])
        code, out = self.start(session="s1")
        self.assertEqual(out["gitignore_added"], [])

    def test_gitignore_keeps_crlf_and_no_trailing_newline(self):
        gi = self.root / ".agents" / ".gitignore"
        gi.parent.mkdir(parents=True, exist_ok=True)
        gi.write_bytes(b"# mine\r\n/contracts/")
        self.start(session="s1")
        raw = gi.read_bytes()
        self.assertTrue(raw.startswith(b"# mine\r\n/contracts/\r\n"))
        self.assertNotIn(b"\n\n", raw.replace(b"\r\n", b"\n"))

    def test_write_failure_reports_problem(self):
        # 用同名文件占住 .agents，让建目录失败
        (self.root / ".agents").write_text("x", encoding="utf-8")
        code, out = self.start(session="s1")
        self.assertEqual(code, 1)
        self.assertFalse(out["ok"])
        self.assertTrue(any("写不进" in p for p in out["problems"]))

    def test_project_root_found_from_subdirectory(self):
        sub = self.root / "src" / "deep"
        sub.mkdir(parents=True)
        (self.root / ".agents" / "plans").mkdir(parents=True)
        env = {k: v for k, v in os.environ.items() if k not in pf.SESSION_VARS.values()}
        r = subprocess.run([sys.executable, str(PREFLIGHT), "start", "--harness", "codex", "--session-id", "s1"],
                           capture_output=True, env=env, cwd=str(sub), timeout=60)
        out = json.loads(r.stdout.decode("utf-8"))
        self.assertEqual(Path(out["project_root"]), self.root.resolve())
        self.assertTrue((self.root / ".agents" / "local" / "sessions" / "s1.json").is_file())


class StartRoutingTests(PreflightBase):
    def test_no_plan(self):
        code, out = self.start(session="s1")
        self.assertEqual(code, 0)
        self.assertTrue(out["next"][0].startswith("没有可用方案"))

    def test_approved_hardware_ready(self):
        self.add_plan(status="approved")
        self.add_verify()
        self.add_contract()
        code, out = self.start(session="s1")
        self.assertEqual(code, 0, out)
        p = out["plans"][0]
        self.assertEqual((p["plan_hash"], p["verify_skill"], p["contract"]), ("ok", "ok", "ok"))
        self.assertIn("executing", out["next"][0])
        self.assertEqual(p["goal"], "让灯闪起来")
        self.assertNotIn("哈希", out["next"][0])

    def test_crlf_plan_still_matches_hash(self):
        self.add_plan(crlf=True)
        self.add_verify()
        self.add_contract()
        code, out = self.start(session="s1")
        self.assertEqual(out["plans"][0]["plan_hash"], "ok", out)
        self.assertTrue(all("哈希" not in s for s in out["next"]))

    def test_hash_mismatch_stops_first(self):
        self.add_plan(sha="0" * 64, status="executing")
        self.add_verify(target_kind="software")  # 也有别的问题
        code, out = self.start(session="s1")
        p = out["plans"][0]
        self.assertEqual(p["plan_hash"], "不匹配")
        self.assertTrue(out["next"][0].startswith("停下：方案 demo 的 plan.md 哈希不匹配"))
        self.assertEqual(len(out["next"]), 2)  # 只有这一条加自测

    def test_missing_verify_and_contract_reported_in_order(self):
        self.add_plan(status="executing")
        code, out = self.start(session="s1")
        p = out["plans"][0]
        self.assertEqual(p["verify_skill"], "缺失")
        self.assertEqual(p["contract"], "缺失")
        self.assertIn("重新授权", out["next"][1])
        self.assertIn("create-verification-skill", out["next"][2])

    def test_target_kind_mismatch_and_bad_contract(self):
        self.add_plan(status="executing")
        self.add_verify(target_kind="software")
        path = self.add_contract()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["link_confirm_mode"] = "uid"  # 直接改合同，摘要对不上
        path.write_text(json.dumps(data), encoding="utf-8")
        code, out = self.start(session="s1")
        p = out["plans"][0]
        self.assertIn("不一致", p["verify_skill"])
        self.assertIn("摘要", p["contract"])
        self.assertIn("暂停", out["next"][1])
        self.assertIn("re-plan", out["next"][2])

    def test_software_target_needs_no_contract(self):
        self.add_plan(target="pc", target_kind="software")
        self.add_verify(target="pc", target_kind="software")
        code, out = self.start(session="s1")
        p = out["plans"][0]
        self.assertEqual(p["contract"], "不需要")
        self.assertEqual(len(out["next"]), 2)  # 继续执行 + 自测

    def test_acceptance_pending(self):
        self.add_plan(status="acceptance-pending")
        self.add_verify()
        self.add_contract()
        code, out = self.start(session="s1")
        self.assertIn("等待验收", out["next"][0])

    def test_multiple_active_asks_user(self):
        self.add_plan(slug="a", status="executing", target="b1")
        self.add_plan(slug="b", status="approved", target="b2")
        code, out = self.start(session="s1")
        self.assertTrue(out["next"][0].startswith("有多个方案"))
        self.assertIn("a", out["next"][0])
        self.assertIn("b", out["next"][0])
        self.assertIn("--slug", out["next"][0])

    def test_explicit_slug_picks_that_plan(self):
        self.add_plan(slug="a", status="executing", target="b1")
        self.add_plan(slug="b", status="approved", target="b2")
        self.add_verify(target="b2")
        self.add_contract("b")
        code, out = self.start(session="s1", slug="b")
        self.assertIn("executing", out["next"][0])
        self.assertNotIn("有多个方案", out["next"][0])

    def test_draft_only(self):
        self.add_plan(slug="wip", status="drafting", plan_text="# 目标\n做个上位机\n")
        code, out = self.start(session="s1")
        self.assertIn("还在设计", out["next"][0])
        self.assertNotIn("plan_hash", out["plans"][0])

    def test_active_preferred_over_draft_and_mentions_draft(self):
        self.add_plan(slug="done-work", status="approved")
        self.add_plan(slug="wip", status="awaiting-user")
        self.add_verify()
        self.add_contract()
        code, out = self.start(session="s1")
        self.assertIn("executing", out["next"][0])
        self.assertTrue(any("wip" in s for s in out["next"]))

    def test_marker_slug_ignored_after_finished(self):
        self.add_plan(slug="old", status="accepted")
        marker = self.root / ".agents" / "local" / "sessions" / "s1.json"
        write(marker, json.dumps({"session_id": "s1", "slug": "old"}))
        code, out = self.start(session="s1")
        self.assertTrue(out["next"][0].startswith("没有可用方案"), out["next"])
        self.assertEqual(out["plans"], [])

    def test_state_missing_reports_problem(self):
        write(self.root / ".agents" / "plans" / "broken" / "plan.md", "# 目标\nx\n")
        code, out = self.start(session="s1")
        self.assertEqual(code, 1)
        self.assertTrue(any("broken" in p for p in out["problems"]))

    def test_unknown_slug(self):
        code, out = self.start(session="s1", slug="ghost")
        self.assertIn("还没有落盘", out["next"][0])

    def test_verify_skill_listed(self):
        self.add_verify()
        code, out = self.start(session="s1")
        self.assertEqual(out["verify_skills"]["board"]["target_kind"], "hardware")


class SetupCheckTests(PreflightBase):
    def test_setup_reports_tools_plugin_and_rules(self):
        cfg = self.dir / "config"
        cfg.mkdir()
        code, out = self.run_cli("setup", "--harness", "claude-code", "--config-dir", str(cfg))
        self.assertIn(code, (0, 1))
        for key in ("python", "git", "bash", "plugin", "rules"):
            self.assertIn(key, out)
        self.assertIn("version", out["python"])
        self.assertTrue(out["plugin"]["root"].endswith("embstack"))
        self.assertIn("embstack.md", json.dumps(out["rules"], ensure_ascii=False))
        self.assertEqual(out["next"], [pf.SELFTEST_STEP])
        self.assertEqual(out["ok"], not out["problems"])

    def test_setup_other_harness_has_no_bash_key(self):
        code, out = self.run_cli("setup", "--harness", "codex", "--config-dir", str(self.dir / "cfg"))
        self.assertNotIn("bash", out)
        for key in ("python", "git", "plugin", "rules"):
            self.assertIn(key, out)


if __name__ == "__main__":
    unittest.main()
