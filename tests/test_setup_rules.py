"""Tests for setup_rules.py (setup-embstack 的 diff/备份/原子写/JSON 合并/--remove)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "plugins" / "embstack" / "scripts" / "setup_rules.py"

RULES_TEXT = (
    "<!-- embstack:rules version=1 由 /embstack:setup-embstack 生成；重跑该命令会覆盖本文件 -->\n"
    "# embstack 全局规则\n\n"
    "## 方案阶段可自动写入的文件清单\n\n- .agents/plans/<slug>/plan.md\n"
)


class SetupRulesBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.base = Path(self._tmp.name)
        self.config = self.base / "claude"
        (self.config / "rules").mkdir(parents=True)
        self.rules_path = self.config / "rules" / "embstack.md"
        self.backup_root = self.config / "embstack-backup"
        self.claude_md = self.config / "CLAUDE.md"
        self.settings = self.config / "settings.json"
        self.claude_md.write_text(
            "# 通用规范\n- 和我对话必须说中文。\n- 未同意前不允许修改文件。\n", encoding="utf-8")
        self.settings.write_text(json.dumps({
            "model": "sonnet",
            "permissions": {"allow": ["Bash(git status)", "Edit(.agents/plans/**)"], "deny": ["Read(.env)", "Edit(.agents/plans/**)"]},
            "env": {"FOO": "bar"},
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        self.project = self.base / "project"
        self.project.mkdir()
        self.project_claude = self.project / "CLAUDE.md"
        self.project_claude.write_text("- 未同意前不允许修改文件。\n", encoding="utf-8")

    def tearDown(self):
        self._tmp.cleanup()

    def run_cli(self, *args, env_extra=None):
        env = os.environ.copy()
        env.pop("CLAUDE_CONFIG_DIR", None)
        if env_extra:
            env.update(env_extra)
        proc = subprocess.run(
            [sys.executable, str(SCRIPT)] + list(args),
            capture_output=True, text=True, encoding="utf-8", env=env, cwd=str(self.project),
        )
        return proc.returncode, proc.stdout, proc.stderr

    def write_spec(self, spec, name="spec.json"):
        p = self.base / name
        p.write_text(json.dumps(spec, ensure_ascii=False), encoding="utf-8")
        return p

    def preview(self, spec, name="spec.json", extra=()):
        sp = self.write_spec(spec, name)
        rc, out, err = self.run_cli("preview", "--spec", str(sp), "--config-dir", str(self.config), *extra)
        data = json.loads(out) if out.strip().startswith("{") else None
        return rc, data, err


class TestStatus(SetupRulesBase):
    def test_status_read_only_and_reports_conflicts(self):
        rc, out, err = self.run_cli("status", "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(Path(data["config_dir"]), self.config)
        self.assertEqual(Path(data["rules_path"]), self.rules_path)
        self.assertFalse(data["rules_exists"])
        self.assertIsNone(data["rules_version"])
        self.assertEqual(Path(data["backup_root"]), self.backup_root)
        self.assertFalse(self.rules_path.exists())
        self.assertFalse(self.backup_root.exists())
        paths = [c["path"] for c in data["conflict_candidates"]]
        self.assertIn(str(self.claude_md), paths)
        self.assertIn(str(self.settings), paths)
        reasons = " ".join(c["reason"] for c in data["conflict_candidates"] if c["path"] == str(self.claude_md))
        self.assertIn("写文件禁令", reasons)
        texts = [c["text"] for c in data["conflict_candidates"]]
        self.assertTrue(any("不允许修改文件" in t for t in texts))
        self.assertTrue(any("permissions.deny" in t for t in texts))
        # 项目 settings 若存在也列入 settings_paths
        self.assertIn(str(self.settings), data["settings_paths"])

    def test_status_reads_version(self):
        self.rules_path.write_text(RULES_TEXT, encoding="utf-8")
        rc, out, _ = self.run_cli("status", "--config-dir", str(self.config))
        data = json.loads(out)
        self.assertTrue(data["rules_exists"])
        self.assertEqual(data["rules_version"], "1")

    def test_config_dir_follows_env(self):
        rc, out, _ = self.run_cli("status", env_extra={"CLAUDE_CONFIG_DIR": str(self.config)})
        self.assertEqual(rc, 0)
        data = json.loads(out)
        self.assertEqual(Path(data["config_dir"]), self.config)


class TestPreviewCommit(SetupRulesBase):
    def spec(self, **kw):
        s = {"rules_content": RULES_TEXT, "conflict_edits": [], "settings_allow": []}
        s.update(kw)
        return s

    def test_preview_does_not_modify_targets_and_backs_up_outside_rules(self):
        edit = {"path": str(self.claude_md),
                "find": "- 未同意前不允许修改文件。",
                "replace": "- 未同意前不允许修改文件（方案阶段按规则清单落盘除外）。",
                "reason": "与可写清单冲突"}
        rc, data, err = self.preview(self.spec(conflict_edits=[edit],
                                               settings_allow=["Edit(.agents/plans/**)"]))
        self.assertEqual(rc, 0, err)
        self.assertTrue(data["rules_changed"])
        self.assertIn("embstack 全局规则", data["rules_diff"])
        self.assertEqual(data["settings"]["added"], [])  # 已存在，不重复添加
        self.assertEqual(len(data["file_edits"]), 1)
        self.assertIn("方案阶段按规则清单落盘除外", data["file_edits"][0]["diff"])
        # 目标文件未变
        self.assertFalse(self.rules_path.exists())
        self.assertIn("未同意前不允许修改文件。\n", self.claude_md.read_text(encoding="utf-8"))
        # 备份在 backup_root 下，不在 rules/ 下
        bdir = Path(data["backup_dir"])
        self.assertTrue(bdir.is_dir())
        self.assertTrue(str(bdir).startswith(str(self.backup_root)))
        self.assertNotIn("rules", bdir.relative_to(self.config).parts)
        self.assertTrue((bdir / "pending.json").is_file())
        self.assertTrue((bdir / "manifest.json").is_file())
        self.assertTrue((bdir / "embstack.md").is_file() is False)
        self.assertTrue((bdir / "settings.json").is_file())
        self.assertTrue((bdir / "CLAUDE.md").is_file())
        # 没有备份落到 rules/
        self.assertEqual(sorted(p.name for p in (self.config / "rules").iterdir()), [])

    def test_commit_writes_rules_edits_and_merges_settings(self):
        edit = {"path": str(self.claude_md),
                "find": "- 未同意前不允许修改文件。",
                "replace": "- 未同意前不允许修改文件（方案阶段例外）。",
                "reason": "冲突"}
        rc, data, err = self.preview(self.spec(
            conflict_edits=[edit],
            settings_allow=["Edit(.agents/plans/**)", "Edit(/.agents/plans/**)"]))
        self.assertEqual(rc, 0, err)
        self.assertEqual(data["settings"]["added"], ["Edit(/.agents/plans/**)"])
        plan_id = data["plan_id"]
        rc, out, err = self.run_cli("commit", "--plan-id", plan_id, "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        result = json.loads(out)
        self.assertTrue(result["committed"])
        self.assertEqual(result["settings_added"], ["Edit(/.agents/plans/**)"])
        # rules 写入且无 frontmatter
        self.assertEqual(self.rules_path.read_text(encoding="utf-8"), RULES_TEXT)
        self.assertFalse(self.rules_path.read_text(encoding="utf-8").startswith("---"))
        # 冲突文件按 find->replace 精确修改
        text = self.claude_md.read_text(encoding="utf-8")
        self.assertIn("方案阶段例外", text)
        self.assertNotIn("未同意前不允许修改文件。\n", text)
        # settings 合并且原有条目保留
        merged = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(merged["model"], "sonnet")
        self.assertEqual(merged["env"], {"FOO": "bar"})
        self.assertEqual(merged["permissions"]["deny"], ["Read(.env)", "Edit(.agents/plans/**)"])
        self.assertEqual(merged["permissions"]["allow"], [
            "Bash(git status)", "Edit(.agents/plans/**)", "Edit(/.agents/plans/**)"])
        # pending 已失效
        bdir = Path(data["backup_dir"])
        self.assertFalse((bdir / "pending.json").exists())
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        self.assertTrue(manifest["committed"])
        self.assertTrue(any(w["kind"] == "settings_merge" for w in manifest["writes"]))

    def test_second_commit_is_rejected(self):
        rc, data, _ = self.preview(self.spec())
        self.assertEqual(rc, 0)
        rc1, _, _ = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc1, 0)
        rc2, out2, _ = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc2, 3)
        self.assertFalse(json.loads(out2)["committed"])

    def test_commit_without_pending_is_rejected_and_changes_nothing(self):
        before = self.claude_md.read_bytes()
        rc, _, _ = self.run_cli("commit", "--plan-id", "does-not-exist", "--config-dir", str(self.config))
        self.assertEqual(rc, 3)
        self.assertFalse(self.rules_path.exists())
        self.assertEqual(self.claude_md.read_bytes(), before)

    def test_no_authorization_means_no_edits(self):
        # 未授权的冲突（CLAUDE.md）不出现在 conflict_edits 中，就绝不被改
        before = self.claude_md.read_bytes()
        sbefore = self.settings.read_bytes()
        rc, data, _ = self.preview(self.spec())
        self.assertEqual(rc, 0)
        rc, _, err = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        self.assertEqual(self.claude_md.read_bytes(), before)
        self.assertEqual(self.settings.read_bytes(), sbefore)
        self.assertTrue(self.rules_path.is_file())

    def test_commit_rejected_when_target_changed_after_preview(self):
        edit = {"path": str(self.claude_md),
                "find": "- 未同意前不允许修改文件。", "replace": "- 新规则。", "reason": "r"}
        rc, data, _ = self.preview(self.spec(conflict_edits=[edit]))
        self.assertEqual(rc, 0)
        # 用户/其他进程在预览后改了文件 -> sha256 变化
        self.claude_md.write_text("# 改了\n- 未同意前不允许修改文件。\n", encoding="utf-8")
        changed = self.claude_md.read_text(encoding="utf-8")
        rc, out, _ = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc, 3)
        self.assertFalse(json.loads(out)["committed"])
        self.assertEqual(self.claude_md.read_text(encoding="utf-8"), changed)
        self.assertFalse(self.rules_path.exists())
        # pending 已失效：即使把文件改回去也不能再 commit
        self.claude_md.write_text("# 通用规范\n- 和我对话必须说中文。\n- 未同意前不允许修改文件。\n",
                                  encoding="utf-8")
        rc2, _, _ = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc2, 3)

    def test_new_preview_invalidates_old_pending(self):
        rc1, data1, _ = self.preview(self.spec())
        self.assertEqual(rc1, 0)
        rc2, data2, _ = self.preview(self.spec(rules_content=RULES_TEXT + "\n新内容\n"), name="spec2.json")
        self.assertEqual(rc2, 0)
        rc_old, _, _ = self.run_cli("commit", "--plan-id", data1["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc_old, 3)
        rc_new, _, _ = self.run_cli("commit", "--plan-id", data2["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc_new, 0)

    def test_edit_find_must_appear_exactly_once(self):
        # 不出现
        edit0 = {"path": str(self.claude_md), "find": "不存在的片段", "replace": "x", "reason": "r"}
        rc, _, _ = self.preview(self.spec(conflict_edits=[edit0]))
        self.assertEqual(rc, 3)
        # 出现多次
        self.claude_md.write_text("重复行\n重复行\n", encoding="utf-8")
        edit2 = {"path": str(self.claude_md), "find": "重复行", "replace": "x", "reason": "r"}
        rc, _, _ = self.preview(self.spec(conflict_edits=[edit2]))
        self.assertEqual(rc, 3)
        self.assertFalse(self.rules_path.exists())

    def test_preview_rejects_frontmatter_and_missing_spec(self):
        rc, _, _ = self.preview({"rules_content": "---\nname: x\n---\n正文\n"})
        self.assertEqual(rc, 2)
        rc, _, _ = self.run_cli("preview", "--spec", str(self.base / "nope.json"), "--config-dir", str(self.config))
        self.assertEqual(rc, 2)

    def test_preview_rejects_editing_rules_file_directly(self):
        self.rules_path.write_text(RULES_TEXT, encoding="utf-8")
        edit = {"path": str(self.rules_path), "find": "全局规则", "replace": "x", "reason": "r"}
        rc, _, _ = self.preview(self.spec(conflict_edits=[edit]))
        self.assertEqual(rc, 2)

    def test_commit_rejects_if_settings_changed_after_preview(self):
        rc, data, _ = self.preview(self.spec(settings_allow=["Edit(/.agents/plans/**)"]))
        self.assertEqual(rc, 0)
        self.settings.write_text(json.dumps({"permissions": {"allow": []}}, indent=2), encoding="utf-8")
        rc, out, _ = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc, 3)
        self.assertFalse(self.rules_path.exists())

    def test_commit_creates_new_settings_file(self):
        self.settings.unlink()
        rc, data, _ = self.preview(self.spec(settings_allow=["Edit(.agents/plans/**)"]))
        self.assertEqual(rc, 0)
        self.assertEqual(data["settings"]["added"], ["Edit(.agents/plans/**)"])
        rc, _, err = self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        merged = json.loads(self.settings.read_text(encoding="utf-8"))
        self.assertEqual(merged["permissions"]["allow"], ["Edit(.agents/plans/**)"])

    def test_config_dir_env_followed_for_preview_and_write(self):
        sp = self.write_spec(self.spec())
        env = {"CLAUDE_CONFIG_DIR": str(self.config)}
        rc, out, err = self.run_cli("preview", "--spec", str(sp), env_extra=env)
        self.assertEqual(rc, 0, err)
        data = json.loads(out)
        self.assertEqual(Path(data["rules_path"]), self.rules_path)
        rc, _, err = self.run_cli("commit", "--plan-id", data["plan_id"], env_extra=env)
        self.assertEqual(rc, 0, err)
        self.assertTrue(self.rules_path.is_file())

    def test_config_dir_option_before_subcommand(self):
        sp = self.write_spec(self.spec())
        rc, out, err = self.run_cli("--config-dir", str(self.config), "preview", "--spec", str(sp))
        self.assertEqual(rc, 0, err)
        self.assertEqual(Path(json.loads(out)["rules_path"]), self.rules_path)

    def test_apply_subcommand_writes_rules(self):
        rc, data, err = self.preview(self.spec())
        self.assertEqual(rc, 0, err)
        rc, out, err = self.run_cli("apply", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        result = json.loads(out)
        self.assertTrue(result["committed"])
        self.assertEqual(self.rules_path.read_text(encoding="utf-8"), RULES_TEXT)
        self.assertFalse((Path(data["backup_dir"]) / "pending.json").exists())
        # 二次 apply 被拒绝（pending 已消费）
        rc2, out2, _ = self.run_cli("apply", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc2, 3)
        self.assertFalse(json.loads(out2)["committed"])

    def test_apply_and_commit_alias_equivalent(self):
        rc1, d1, err1 = self.preview(self.spec(rules_content=RULES_TEXT + "\napply 版\n"), name="spec-apply.json")
        self.assertEqual(rc1, 0, err1)
        rc_apply, out_apply, err_apply = self.run_cli(
            "apply", "--plan-id", d1["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc_apply, 0, err_apply)
        apply_result = json.loads(out_apply)
        apply_rules = self.rules_path.read_text(encoding="utf-8")

        rc2, d2, err2 = self.preview(self.spec(rules_content=RULES_TEXT + "\ncommit 版\n"), name="spec-commit.json")
        self.assertEqual(rc2, 0, err2)
        rc_commit, out_commit, err_commit = self.run_cli(
            "commit", "--plan-id", d2["plan_id"], "--config-dir", str(self.config))
        self.assertEqual(rc_commit, 0, err_commit)
        commit_result = json.loads(out_commit)
        commit_rules = self.rules_path.read_text(encoding="utf-8")

        # 两个子命令返回结构一致，只是 plan_id/backup_dir 不同
        self.assertEqual(set(apply_result), set(commit_result))
        self.assertTrue(apply_result["committed"] and commit_result["committed"])
        self.assertEqual(sorted(apply_result["settings_added"]), sorted(commit_result["settings_added"]))
        self.assertEqual([w["kind"] for w in apply_result["writes"]],
                         [w["kind"] for w in commit_result["writes"]])
        self.assertEqual(apply_rules, RULES_TEXT + "\napply 版\n")
        self.assertEqual(commit_rules, RULES_TEXT + "\ncommit 版\n")
        # 失败路径两个子命令也一致（exit 3，JSON committed=false）
        rc_a, out_a, err_a = self.run_cli("apply", "--plan-id", "missing", "--config-dir", str(self.config))
        rc_c, out_c, err_c = self.run_cli("commit", "--plan-id", "missing", "--config-dir", str(self.config))
        self.assertEqual((rc_a, rc_c), (3, 3))
        self.assertFalse(json.loads(out_a)["committed"])
        self.assertFalse(json.loads(out_c)["committed"])
        self.assertIn("setup_rules apply:", err_a)
        self.assertIn("setup_rules apply:", err_c)

    def test_remove_help_mentions_apply(self):
        rc, out, err = self.run_cli("--help")
        self.assertEqual(rc, 0, err)
        self.assertIn("apply", out)
        rc2, out2, err2 = self.run_cli("remove", "--help")
        self.assertEqual(rc2, 0, err2)
        self.assertIn("apply", out2)


class TestRemove(SetupRulesBase):
    def test_remove_deletes_rules_and_lists_backups(self):
        rc, data, _ = self.preview({"rules_content": RULES_TEXT, "conflict_edits": [],
                                    "settings_allow": ["Edit(.agents/plans/**)"]})
        self.assertEqual(rc, 0)
        self.run_cli("commit", "--plan-id", data["plan_id"], "--config-dir", str(self.config))
        self.assertTrue(self.rules_path.is_file())
        rc, out, err = self.run_cli("remove", "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        result = json.loads(out)
        self.assertTrue(result["removed"])
        self.assertFalse(self.rules_path.exists())
        self.assertIn(data["backup_dir"], result["backups"])
        paths = [r["path"] for r in result["revertible"]]
        self.assertIn(str(self.settings), paths)
        # 备份仍保留，用于回退
        self.assertTrue(Path(data["backup_dir"]).is_dir())

    def test_remove_when_missing_is_ok(self):
        rc, out, _ = self.run_cli("remove", "--config-dir", str(self.config))
        self.assertEqual(rc, 0)
        self.assertFalse(json.loads(out)["removed"])

    def test_legacy_remove_flag(self):
        self.rules_path.write_text(RULES_TEXT, encoding="utf-8")
        rc, out, _ = self.run_cli("--remove", "--config-dir", str(self.config))
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["removed"])
        self.assertFalse(self.rules_path.exists())

    def test_remove_follows_config_dir_env(self):
        self.rules_path.write_text(RULES_TEXT, encoding="utf-8")
        rc, out, _ = self.run_cli("remove", env_extra={"CLAUDE_CONFIG_DIR": str(self.config)})
        self.assertEqual(rc, 0)
        self.assertTrue(json.loads(out)["removed"])
        self.assertFalse(self.rules_path.exists())


class TestAntigravity(SetupRulesBase):
    HARNESS = ("--harness", "antigravity")

    def setUp(self):
        super().setUp()
        self.config = self.base / "gemini" / "config"
        (self.config / "rules").mkdir(parents=True)
        self.rules_path = self.config / "rules" / "embstack.md"

    def test_preview_apply_status_remove(self):
        rc, data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.run_cli("apply", "--plan-id", data["plan_id"], "--config-dir", str(self.config),
                                    *self.HARNESS)
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.rules_path.read_text(encoding="utf-8"),
                         "---\ntrigger: always_on\n---\n\n" + RULES_TEXT)
        rc, out, err = self.run_cli(*self.HARNESS, "status", "--config-dir", str(self.config))
        self.assertEqual(rc, 0, err)
        status = json.loads(out)
        self.assertEqual((status["harness"], status["rules_version"]), ("antigravity", "1"))
        rc, out, err = self.run_cli("remove", "--config-dir", str(self.config), *self.HARNESS)
        self.assertEqual(rc, 0, out + err)
        self.assertFalse(self.rules_path.exists())

    def test_rerun_with_same_content_is_unchanged(self):
        self.rules_path.write_bytes(("---\ntrigger: always_on\n---\n\n" + RULES_TEXT).encode("utf-8"))
        rc, data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        self.assertFalse(data["rules_changed"], data)

    def test_settings_allow_rejected(self):
        rc, _data, err = self.preview({"rules_content": RULES_TEXT, "settings_allow": ["Edit(.agents/plans/**)"]},
                                      extra=self.HARNESS)
        self.assertEqual(rc, 2)
        self.assertIn("settings_allow", err)

    def test_oversized_rules_warn(self):
        rc, data, err = self.preview({"rules_content": RULES_TEXT + "长" * 9000}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        self.assertTrue(any("24000" in w for w in data["warnings"]), data["warnings"])

    def test_conflicts_come_from_agents_md_not_claude_md(self):
        (self.project / "AGENTS.md").write_text("- 未同意前不允许修改文件。\n", encoding="utf-8")
        rc, out, err = self.run_cli("status", "--config-dir", str(self.config), "--project-root", str(self.project),
                                    *self.HARNESS)
        self.assertEqual(rc, 0, err)
        text = json.dumps(json.loads(out), ensure_ascii=False)
        self.assertIn("AGENTS.md", text)
        self.assertNotIn("CLAUDE.md", text)


class TestCodex(SetupRulesBase):
    HARNESS = ("--harness", "codex")
    USER = "# 我的规则\r\n- 和我对话必须说中文。\r\n- 未同意前不允许修改文件。\r\n"

    def setUp(self):
        super().setUp()
        self.config = self.base / "codex"
        self.config.mkdir()
        self.agents_md = self.config / "AGENTS.md"
        self.role = self.config / "agents" / "embstack-embedded-agent.toml"

    def cli(self, *args):
        return self.run_cli(*args, "--config-dir", str(self.config), *self.HARNESS)

    def install(self, rules=RULES_TEXT, **spec):
        rc, data, err = self.preview({"rules_content": rules, **spec}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        rc, out, err = self.cli("apply", "--plan-id", data["plan_id"])
        self.assertEqual(rc, 0, out + err)
        return data

    def test_user_content_survives_install_rerun_and_remove(self):
        self.agents_md.write_bytes(self.USER.encode("utf-8"))
        data = self.install()
        self.assertTrue(data["extra_files"][0]["changed"])
        text = self.agents_md.read_bytes().decode("utf-8")
        self.assertTrue(text.startswith(self.USER))
        self.assertNotIn("\n", text.replace("\r\n", ""))  # 换行风格跟随原文件
        self.assertIn("embstack 全局规则", text)
        # 段后面用户又加了内容，重跑只换中间那段
        self.agents_md.write_bytes((text + "- 后加的一条\r\n").encode("utf-8"))
        self.install(RULES_TEXT.replace("version=1", "version=2"))
        text = self.agents_md.read_bytes().decode("utf-8")
        self.assertEqual(text.count("embstack:begin"), 1)
        self.assertTrue(text.startswith(self.USER) and text.endswith("- 后加的一条\r\n"))
        status = json.loads(self.cli("status")[1])
        self.assertEqual((status["rules_exists"], status["rules_version"]), (True, "2"))
        self.assertTrue(all("embstack 全局规则" not in c["text"] for c in status["conflict_candidates"]))
        rc, out, err = self.cli("remove")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(self.agents_md.read_bytes().decode("utf-8"), self.USER + "- 后加的一条\r\n")
        self.assertFalse(self.role.exists())

    def test_created_file_is_removed_again(self):
        self.install()
        self.assertTrue(self.agents_md.is_file())
        self.assertTrue(json.loads(self.cli("remove")[1])["removed"])
        self.assertFalse(self.agents_md.exists())

    def test_rerun_unchanged(self):
        self.agents_md.write_bytes(self.USER.encode("utf-8"))
        self.install()
        rc, data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        self.assertFalse(data["rules_changed"], data["rules_diff"])
        self.assertFalse(data["extra_files"][0]["changed"])

    def test_role_file_matches_agent_definition(self):
        import tomllib
        self.install()
        role = tomllib.loads(self.role.read_text(encoding="utf-8"))
        self.assertEqual(role["name"], "embstack_embedded")
        self.assertTrue(role["description"])
        source = (REPO_ROOT / "plugins/embstack/harness/claude-code/agents/embedded-agent.md").read_text(encoding="utf-8")
        self.assertEqual(role["developer_instructions"].strip(), source.split("---\n", 2)[2].strip())

    def test_conflict_edit_in_agents_md(self):
        self.agents_md.write_bytes(self.USER.encode("utf-8"))
        edit = {"path": str(self.agents_md), "find": "未同意前不允许修改文件", "replace": "方案文件除外，未同意前不允许修改文件", "reason": "t"}
        data = self.install(conflict_edits=[edit])
        self.assertIn("方案文件除外", data["rules_diff"])
        self.assertIn("方案文件除外", self.agents_md.read_text(encoding="utf-8"))

    def test_refuses_what_it_cannot_edit_safely(self):
        for raw in ("<!-- embstack:begin x -->\n没有结束标记\n".encode("utf-8"), "中文".encode("gbk")):
            with self.subTest(raw=raw):
                self.agents_md.write_bytes(raw)
                rc, _data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
                self.assertEqual(rc, 3, err)
                self.assertEqual(self.cli("remove")[0], 2)
                self.assertEqual(self.agents_md.read_bytes(), raw)

    def test_changes_after_preview_are_rejected(self):
        for path in (self.agents_md, self.role):
            with self.subTest(path=path.name):
                rc, data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
                self.assertEqual(rc, 0, err)
                path.parent.mkdir(exist_ok=True)
                path.write_text("别人写的\n", encoding="utf-8")
                self.assertEqual(self.cli("apply", "--plan-id", data["plan_id"])[0], 3)
                self.assertEqual(path.read_text(encoding="utf-8"), "别人写的\n")
                path.unlink()

    def test_override_warning_and_settings_rejected(self):
        (self.config / "AGENTS.override.md").write_text("x\n", encoding="utf-8")
        rc, data, err = self.preview({"rules_content": RULES_TEXT}, extra=self.HARNESS)
        self.assertEqual(rc, 0, err)
        self.assertTrue(any("AGENTS.override.md" in w for w in data["warnings"]))
        rc, _data, _err = self.preview({"rules_content": RULES_TEXT, "settings_allow": ["Edit(x)"]}, extra=self.HARNESS)
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
