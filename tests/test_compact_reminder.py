"""Tests for emb_stack compact_reminder.py (SessionStart matcher=compact)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO_ROOT / "plugins" / "embstack"
HOOKS_DIR = PLUGIN_ROOT / "hooks"
GUARD_SH = HOOKS_DIR / "guard.sh"
REMINDER_PY = HOOKS_DIR / "compact_reminder.py"

sys.path.insert(0, str(HOOKS_DIR))
import compact_reminder as cr  # noqa: E402

BASH = shutil.which("bash")


class CompactReminderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name) / "proj"
        self.root.mkdir()
        self.sessions = self.root / ".agents" / "local" / "sessions"
        self.sessions.mkdir(parents=True)
        (self.root / ".agents" / "plans").mkdir(parents=True)
        self.plan_dir = self.root / ".agents" / "plans" / "demo"
        self.plan_dir.mkdir(parents=True)
        (self.plan_dir / "plan.md").write_text("# plan\n", encoding="utf-8")
        self.env = {"CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)}

    def tearDown(self):
        self._tmp.cleanup()

    def write_marker(self, session_id="s1", slug="demo"):
        (self.sessions / f"{session_id}.json").write_text(
            json.dumps(
                {
                    "session_id": session_id,
                    "project_root": str(self.root),
                    "slug": slug,
                    "extra_field": "ignored",
                }
            ),
            encoding="utf-8",
        )

    def write_state(self, status, mode="assisted"):
        (self.plan_dir / "state.json").write_text(
            json.dumps({"slug": "demo", "status": status, "mode": mode}), encoding="utf-8"
        )

    def payload(self, session_id="s1", cwd=None):
        return {"session_id": session_id, "source": "compact", "cwd": str(cwd or self.root)}

    def test_drafting_injects_design_and_common(self):
        self.write_marker()
        self.write_state("drafting", "assisted")
        text = cr.build_reminder(self.payload(), self.env)
        self.assertIn(str(self.plan_dir / "plan.md"), text)
        self.assertIn(str(self.plan_dir / "state.json"), text)
        self.assertIn(str(PLUGIN_ROOT / "skills" / "design-assisted" / "SKILL.md"), text)
        self.assertIn(str(PLUGIN_ROOT / "references" / "design-common.md"), text)
        self.assertNotIn("embedded-mode", text)
        # absolute paths
        self.assertIn(str((PLUGIN_ROOT / "skills" / "design-assisted" / "SKILL.md").resolve()), text)

    def test_awaiting_user_wish_injects_wish_skill(self):
        self.write_marker()
        self.write_state("awaiting-user", "wish")
        text = cr.build_reminder(self.payload(), self.env)
        self.assertIn(str(PLUGIN_ROOT / "skills" / "design-wish" / "SKILL.md"), text)
        self.assertNotIn("design-assisted", text)
        self.assertIn(str(PLUGIN_ROOT / "references" / "design-common.md"), text)

    def test_unknown_mode_injects_both_design_skills(self):
        self.write_marker()
        self.write_state("drafting", "")
        text = cr.build_reminder(self.payload(), self.env)
        self.assertIn("design-assisted", text)
        self.assertIn("design-wish", text)

    def test_approved_executing_acceptance_pending_inject_embedded_mode(self):
        self.write_marker()
        for status in ("approved", "executing", "acceptance-pending"):
            with self.subTest(status=status):
                self.write_state(status)
                text = cr.build_reminder(self.payload(), self.env)
                self.assertIn(str(PLUGIN_ROOT / "skills" / "embedded-mode" / "SKILL.md"), text)
                self.assertIn(str(self.plan_dir / "plan.md"), text)
                self.assertIn(str(self.plan_dir / "state.json"), text)
                self.assertNotIn("design-common", text)

    def test_accepted_or_abandoned_no_injection(self):
        self.write_marker()
        for status in ("accepted", "abandoned"):
            with self.subTest(status=status):
                self.write_state(status)
                self.assertEqual(cr.build_reminder(self.payload(), self.env), "")

    def test_plain_chat_no_session_marker_no_injection(self):
        # project has plan marker, but this session never entered embstack
        self.assertEqual(cr.build_reminder(self.payload(session_id="other"), self.env), "")

    def test_other_session_marker_does_not_inject(self):
        self.write_marker(session_id="s1")
        self.write_state("executing")
        self.assertEqual(cr.build_reminder(self.payload(session_id="s2"), self.env), "")

    def test_no_session_id_no_injection(self):
        self.write_marker()
        self.write_state("executing")
        self.assertEqual(cr.build_reminder({"source": "compact", "cwd": str(self.root)}, self.env), "")

    def test_non_embstack_project_no_injection(self):
        other = Path(self._tmp.name) / "plain"
        other.mkdir()
        self.assertEqual(cr.build_reminder(self.payload(session_id="s1", cwd=other), self.env), "")

    def test_marker_without_slug_no_injection(self):
        (self.sessions / "s1.json").write_text(json.dumps({"session_id": "s1"}), encoding="utf-8")
        self.write_state("executing")
        self.assertEqual(cr.build_reminder(self.payload(), self.env), "")

    def test_missing_state_defaults_to_drafting(self):
        self.write_marker()
        text = cr.build_reminder(self.payload(), self.env)
        self.assertIn("design-common", text)

    def test_cwd_subdirectory(self):
        self.write_marker()
        self.write_state("executing")
        sub = self.root / "build"
        sub.mkdir()
        text = cr.build_reminder(self.payload(cwd=sub), self.env)
        self.assertIn("embedded-mode", text)

    def test_child_session_inherits_parent_marker(self):
        self.write_marker("s1")
        self.write_state("executing")
        text = cr.build_reminder(self.payload(session_id="child-x"), {"CLAUDE_CODE_CHILD_SESSION": "s1"})
        self.assertIn("embedded-mode", text)

    def test_stdout_plain_text_cli(self):
        self.write_marker()
        self.write_state("executing")
        r = subprocess.run(
            [sys.executable, str(REMINDER_PY)],
            input=json.dumps(self.payload()).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)},
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = r.stdout.decode("utf-8")
        self.assertIn("embedded-mode", out)
        self.assertIn("plan.md", out)

    def test_cli_plain_chat_no_output(self):
        self.write_marker()
        self.write_state("executing")
        r = subprocess.run(
            [sys.executable, str(REMINDER_PY)],
            input=json.dumps(self.payload(session_id="other")).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env={**os.environ, "CLAUDE_PLUGIN_ROOT": str(PLUGIN_ROOT)},
            timeout=60,
        )
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), b"")

    def test_cli_invalid_json_no_output(self):
        r = subprocess.run(
            [sys.executable, str(REMINDER_PY)],
            input=b"not json",
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.strip(), b"")

    @unittest.skipUnless(BASH, "bash not available")
    def test_guard_sh_compact_mode(self):
        self.write_marker()
        self.write_state("executing")
        r = subprocess.run(
            [BASH, str(GUARD_SH), "compact-reminder"],
            input=json.dumps(self.payload()).encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=60,
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertIn("embedded-mode", r.stdout.decode("utf-8", "replace"))


if __name__ == "__main__":
    unittest.main()
