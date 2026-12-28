"""Tests for emb_stack static_check.py (structure, residue, schema, verify.json)."""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
PLUGIN_ROOT = REPO_ROOT / "plugins" / "embstack"
SCRIPTS_DIR = PLUGIN_ROOT / "scripts"

sys.path.insert(0, str(SCRIPTS_DIR))
import static_check as sc  # noqa: E402


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


GOOD_SAFETY = {
    "high_risk_whitelist": ["read_uid", "flash_app", "safe_stop"],
    "limits": {"vbus_max_mv": 24000},
    "forbidden": ["erase_all"],
    "authorization_scope": {
        "irreversible": [
            {"action_id": "write_otp", "params": {"word": 3, "value": 0x1234}, "reason": "已拍板"},
        ],
    },
    "safe_stop": "safe_stop",
    "target": {"block_device": None, "uid_quality": "unique", "has_actuator": True},
}

SKILL_MD = """---
name: verify-demo
description: "Demo target verification skill."
disable-model-invocation: true
---

## Launch
x
## Doctor
x
## Drive
x
## Evidence
x
## Cleanup
x
## Helpers
x
## Isolate
x
## Golden smoke
x
"""

FEATURE_MD = """# Demo

Short.

## Sub-features

- a

## How to get to it (user POV)

- b

## Driving it with run_tool

- c

## Gotchas

- d
"""


def make_verify_dir(root: Path, *, verify_overrides: dict | None = None,
                    skip_files: tuple[str, ...] = ()) -> Path:
    vd = root / ".agents" / "skills" / "verify-demo"
    run_tool = write(vd / "scripts" / "run_tool.py", "# run_tool copy\n")
    scripts = {
        "read_uid.py": "# read uid\n",
        "flash_app.py": "# flash\n",
        "safe_stop.py": "# stop\n",
        "write_otp.py": "# otp\n",
        "read_status.py": "# read\n",
    }
    for name, body in scripts.items():
        if name not in skip_files:
            write(vd / "scripts" / name, body)
    write(vd / "SKILL.md", SKILL_MD)
    write(vd / "features" / "README.md", "# Demo map\n")
    write(vd / "features" / "demo.md", FEATURE_MD)

    def action(aid, script, hazard, touches, effects, **extra):
        p = vd / "scripts" / script
        a = {
            "name": aid, "script": f"scripts/{script}",
            "sha256": sha(p) if p.is_file() else "0" * 64,
            "hazard": hazard, "touches": touches, "effects": effects,
        }
        a.update(extra)
        return a

    data = {
        "schema_version": 1,
        "target": "demo",
        "target_kind": "hardware",
        "tool_sha256": sha(run_tool),
        "protocol_sha256": None,
        "read_uid_evidence": ["idcode", "chip_model"],
        "safety": GOOD_SAFETY,
        "actions": {
            "read_uid": action("read_uid", "read_uid.py", "high", "probe", ["read", "attach"]),
            "flash_app": action("flash_app", "flash_app.py", "high", "target", ["flash", "write"]),
            "safe_stop": action("safe_stop", "safe_stop.py", "high", "target", ["actuate"],
                                link_mode="direct"),
            "write_otp": action("write_otp", "write_otp.py", "high", "target", ["write"],
                                irreversible=True, irreversible_kind="otp"),
            "read_status": action("read_status", "read_status.py", "none", "target", ["read"]),
        },
        "mcp_readonly": [{"tool": "mcp__demo__status", "reason": "只查询"}],
    }
    if verify_overrides:
        data.update(verify_overrides)
    write(vd / "verify.json", json.dumps(data, ensure_ascii=False, indent=2))
    return vd


class StaticCheckTestBase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()


class VerifySchemaTests(StaticCheckTestBase):
    def test_good_hardware_verify_passes(self):
        vd = make_verify_dir(self.tmp)
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)
        # 未预授权的不可逆动作是合法差集：只 WARN，不报错
        self.assertTrue(any("合法差集" in w and "write_otp" in w for w in r.warnings), r.warnings)

    def test_software_empty_safety_passes(self):
        def patch(d):
            d["target_kind"] = "software"
            d["safety"] = {}
            d["actions"] = {
                "build": {"name": "build", "script": "scripts/run_tool.py",
                          "sha256": sha(self._vd / "scripts" / "run_tool.py"),
                          "hazard": "none", "touches": "none", "effects": ["read"]},
            }
        self._vd = make_verify_dir(self.tmp, verify_overrides={})
        data = json.loads((self._vd / "verify.json").read_text(encoding="utf-8"))
        patch(data)
        (self._vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(self._vd)
        self.assertTrue(r.ok, r.errors)

    def test_missing_schema_version_and_target_kind(self):
        r = sc.validate_verify_data({"target": "demo"}, None)
        joined = "\n".join(r.errors)
        self.assertIn("schema_version", joined)
        self.assertIn("target_kind", joined)

    def test_protocol_sha256_inside_safety_rejected(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["protocol_sha256"] = {"path": "proto.h", "sha256": "0" * 64}
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("protocol_sha256 不得放进 safety" in e for e in r.errors), r.errors)

    def test_missing_uid_quality_rejected(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["target"].pop("uid_quality")
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("uid_quality" in e for e in r.errors), r.errors)

    def test_t_value_in_critical_safety_rejected(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["limits"]["vbus_max_mv"] = {"value": None, "status": "T", "source": "手册待查"}
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("未确认 T" in e for e in r.errors), r.errors)

    def test_t_value_in_preauthorized_params_rejected(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["authorization_scope"]["irreversible"][0]["params"]["value"] = {
            "value": None, "status": "T", "source": "待确认"}
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("预授权不可逆动作参数值不允许留 T" in e for e in r.errors), r.errors)

    def test_t_value_in_noncritical_safety_allowed(self):
        ok = json.loads(json.dumps(GOOD_SAFETY))
        ok["target"]["notes"] = {"value": None, "status": "T", "source": "后续实测"}
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": ok})
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def test_high_hazard_rule_by_touches_effects(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["read_status"]["effects"] = ["read", "attach"]
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("必须 hazard: high" in e for e in r.errors), r.errors)

    def test_irreversible_requires_valid_kind(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["write_otp"]["irreversible_kind"] = "bogus"
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("irreversible_kind" in e for e in r.errors), r.errors)

    def test_irreversible_true_without_kind_rejected(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["write_otp"].pop("irreversible_kind")
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("irreversible_kind" in e for e in r.errors), r.errors)

    def test_whitelisted_action_missing_from_actions(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["high_risk_whitelist"].append("erase_chip")
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("白名单有但 actions 没有" in e and "erase_chip" in e for e in r.errors), r.errors)

    def test_high_action_not_whitelisted_is_drift(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["safety"]["high_risk_whitelist"] = ["read_uid", "safe_stop"]
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("不在白名单" in e and "flash_app" in e for e in r.errors), r.errors)

    def test_legacy_whitelist_key_rejected(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["whitelist"] = bad.pop("high_risk_whitelist")
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("high_risk_whitelist" in e for e in r.errors), r.errors)

    def test_actions_as_list_rejected(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"] = [dict(a, action_id=aid) for aid, a in data["actions"].items()]
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("actions 必须是以 action_id 为键的对象映射" in e for e in r.errors), r.errors)

    def test_irreversible_unwhitelisted_is_legal_diff_not_error(self):
        diff = sc.whitelist_diff(GOOD_SAFETY, [
            {"action_id": "read_uid", "hazard": "high"},
            {"action_id": "flash_app", "hazard": "high"},
            {"action_id": "safe_stop", "hazard": "high"},
            {"action_id": "write_otp", "hazard": "high", "irreversible": True},
        ], "hardware")
        self.assertEqual(diff["irreversible_legal_diff"], ["write_otp"])
        self.assertEqual(diff["high_not_whitelisted"], [])
        self.assertEqual(diff["whitelist_missing_actions"], [])

    def test_missing_read_uid_and_safe_stop_rejected(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"] = {k: a for k, a in data["actions"].items() if k not in ("read_uid", "safe_stop")}
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        joined = "\n".join(r.errors)
        self.assertIn("必须登记标准动作 read_uid", joined)
        self.assertIn("safe_stop", joined)

    def test_safe_stop_required_when_actuator_present(self):
        bad = json.loads(json.dumps(GOOD_SAFETY))
        bad["safe_stop"] = ""
        vd = make_verify_dir(self.tmp, verify_overrides={"safety": bad})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("safe_stop" in e for e in r.errors), r.errors)

    def test_tool_sha_mismatch_rejected(self):
        vd = make_verify_dir(self.tmp, verify_overrides={"tool_sha256": "0" * 64})
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("tool_sha256" in e for e in r.errors), r.errors)

    def test_action_script_outside_scripts_rejected(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["read_uid"]["script"] = "../evil.py"
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("脚本必须放在 verify-<target>/scripts/ 内" in e for e in r.errors), r.errors)

    def test_missing_script_and_sha_mismatch(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["flash_app"]["sha256"] = "a" * 64
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("sha256 不匹配" in e for e in r.errors), r.errors)

    def test_missing_skill_section_and_features_section(self):
        vd = make_verify_dir(self.tmp)
        write(vd / "SKILL.md", SKILL_MD.replace("## Isolate\nx\n", ""))
        write(vd / "features" / "demo.md", FEATURE_MD.replace("## Gotchas", "## Notes"))
        r = sc.check_verify_dir(vd)
        joined = "\n".join(r.errors)
        self.assertIn("Isolate", joined)
        self.assertIn("Gotchas", joined)

    def test_verify_skill_frontmatter_required(self):
        vd = make_verify_dir(self.tmp)
        write(vd / "SKILL.md", SKILL_MD.replace("disable-model-invocation: true\n", ""))
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("disable-model-invocation" in e for e in r.errors), r.errors)

    def test_dir_name_must_match_target(self):
        vd = make_verify_dir(self.tmp)
        renamed = vd.parent / "verify-other"
        vd.rename(renamed)
        r = sc.check_verify_dir(renamed)
        self.assertTrue(any("不一致" in e for e in r.errors), r.errors)

    # ---- uid_quality=none / read_uid_evidence ----
    def _set_safety_none(self, vd: Path, *, drop_read_uid: bool, drop_evidence: bool):
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["safety"]["target"]["uid_quality"] = "none"
        data["safety"]["high_risk_whitelist"] = [
            x for x in data["safety"]["high_risk_whitelist"] if x != "read_uid"]
        if drop_read_uid:
            data["actions"].pop("read_uid", None)
        if drop_evidence:
            data.pop("read_uid_evidence", None)
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def test_uid_quality_none_passes_without_read_uid_and_evidence(self):
        vd = make_verify_dir(self.tmp)
        self._set_safety_none(vd, drop_read_uid=True, drop_evidence=True)
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def test_uid_quality_none_with_read_uid_action_rejected(self):
        vd = make_verify_dir(self.tmp)
        self._set_safety_none(vd, drop_read_uid=False, drop_evidence=True)
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("uid_quality=none" in e and "read_uid" in e for e in r.errors), r.errors)

    def test_unique_requires_nonempty_read_uid_evidence(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data.pop("read_uid_evidence")
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("read_uid_evidence" in e for e in r.errors), r.errors)
        # 空列表同样报错
        data["read_uid_evidence"] = []
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r2 = sc.check_verify_dir(vd)
        self.assertTrue(any("read_uid_evidence" in e for e in r2.errors), r2.errors)

    def test_application_layer_read_uid_evidence_allowed(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["read_uid_evidence"] = ["can_ack", "fw_version"]
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def test_link_kind_valid_invalid_and_t(self):
        vd = make_verify_dir(self.tmp)
        for kind in ("debug_probe", "adapter", "endpoint", "none"):
            data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
            data["safety"]["target"]["link_kind"] = kind
            (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            r = sc.check_verify_dir(vd)
            self.assertTrue(r.ok, f"{kind}: {r.errors}")
        data["safety"]["target"]["link_kind"] = "serial"
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("link_kind" in e for e in r.errors), r.errors)
        data["safety"]["target"]["link_kind"] = {"value": None, "status": "T", "source": "待查"}
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("link_kind" in e and "T" in e for e in r.errors), r.errors)
        # 其它未知 target 键仍然允许
        data["safety"]["target"]["link_kind"] = "adapter"
        data["safety"]["target"]["custom_note"] = "ok"
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def _set_action(self, vd: Path, aid: str, **fields):
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"][aid].update(fields)
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data

    def test_link_mode_invalid_value_rejected(self):
        vd = make_verify_dir(self.tmp)
        self._set_action(vd, "read_status", link_mode="serial")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("link_mode" in e for e in r.errors), r.errors)

    def test_link_mode_direct_without_probe_enum_ok(self):
        vd = make_verify_dir(self.tmp)
        self._set_action(vd, "read_status", link_mode="direct")
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def test_link_mode_probe_without_probe_enum_and_no_supports_rejected(self):
        vd = make_verify_dir(self.tmp)
        self._set_action(vd, "read_status", link_mode="probe")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("probe_enum" in e for e in r.errors), r.errors)
        # supports_probe_sn=true 时允许（直接传 link_id，不枚举）
        self._set_action(vd, "read_status", supports_probe_sn=True)
        r2 = sc.check_verify_dir(vd)
        self.assertTrue(r2.ok, r2.errors)
        # 顶层 supports_probe_sn=true 同样允许
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["read_status"].pop("supports_probe_sn")
        data["supports_probe_sn"] = True
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r3 = sc.check_verify_dir(vd)
        self.assertTrue(r3.ok, r3.errors)

    def test_link_mode_probe_with_probe_enum_ok(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["probe_enum"] = {"cmd": "pyocd list --json"}
        data["actions"]["read_uid"]["link_mode"] = "probe"
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(r.ok, r.errors)

    def test_safe_stop_requires_explicit_link_mode(self):
        vd = make_verify_dir(self.tmp)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["actions"]["safe_stop"].pop("link_mode")
        (vd / "verify.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        r = sc.check_verify_dir(vd)
        self.assertTrue(any("safe_stop" in e and "link_mode" in e for e in r.errors), r.errors)


class PlanAndStateTests(StaticCheckTestBase):
    def _project(self, *, state_overrides=None, safety=None, unresolved="- 无\n",
                 status="approved", hash_override=None) -> Path:
        proj = self.tmp / "proj"
        plan_dir = proj / ".agents" / "plans" / "demo"
        state = {
            "slug": "demo", "target": "demo", "target_kind": "hardware",
            "mode": "assisted", "size": "small", "status": status,
            "current_topic": "", "next_step": "", "approved_at": "2026-12-24T00:00:00Z",
            "approval_words": "开始闭环实施", "plan_sha256": "0" * 64,
            "auth_ref": ".agents/contracts/active/demo.json", "updated_at": "2026-12-24T00:00:00Z",
        }
        if state_overrides:
            state.update(state_overrides)
        plan = (
            "# 方案\n\n## 目标与范围\nx\n\n## 安全包络与高危动作\n\n```embstack-safety\n"
            + json.dumps(safety if safety is not None else GOOD_SAFETY, ensure_ascii=False)
            + "\n```\n\n## 验收标准\nx\n\n## 验证计划\nx\n\n## 预计风险\nx\n\n"
            + "## 未决问题\n" + unresolved + "\n## 已否决的选项及理由\nx\n"
        )
        if state.get("status") in {"approved", "executing", "acceptance-pending", "accepted"}:
            state["plan_sha256"] = hash_override or sc.sha256_normalized_plan(plan)
        write(plan_dir / "plan.md", plan)
        write(plan_dir / "state.json", json.dumps(state, ensure_ascii=False, indent=2))
        write(proj / ".agents" / ".gitignore", "/contracts/\n")
        make_verify_dir(proj)
        # verify.json safety 与 plan 一致
        vj = proj / ".agents" / "skills" / "verify-demo" / "verify.json"
        data = json.loads(vj.read_text(encoding="utf-8"))
        data["safety"] = safety if safety is not None else GOOD_SAFETY
        vj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return proj

    def test_good_project_passes(self):
        proj = self._project()
        r = sc.check_project(proj)
        self.assertTrue(r.ok, r.errors)

    def test_unresolved_questions_nonempty_rejects_approved(self):
        proj = self._project(unresolved="- 还没定\n")
        r = sc.check_project(proj)
        self.assertTrue(any("未决问题" in e and "必须为空" in e for e in r.errors), r.errors)

    def test_drafting_can_have_unresolved_questions(self):
        proj = self._project(status="drafting", unresolved="- 还没定\n")
        r = sc.check_project(proj)
        self.assertFalse(any("必须为空" in e for e in r.errors), r.errors)

    def test_plan_hash_mismatch_detected(self):
        proj = self._project(hash_override="f" * 64)
        r = sc.check_project(proj)
        self.assertTrue(any("plan.md 哈希" in e for e in r.errors), r.errors)

    def test_verify_safety_drift_from_plan_detected(self):
        other = json.loads(json.dumps(GOOD_SAFETY))
        other["limits"]["vbus_max_mv"] = 12000
        proj = self._project(safety=other)
        data = json.loads((proj / ".agents/skills/verify-demo/verify.json").read_text(encoding="utf-8"))
        data["safety"] = GOOD_SAFETY
        (proj / ".agents/skills/verify-demo/verify.json").write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_project(proj)
        self.assertTrue(any("safety 漂移" in e for e in r.errors), r.errors)

    def test_target_kind_mismatch_detected(self):
        proj = self._project()
        vj = proj / ".agents/skills/verify-demo/verify.json"
        data = json.loads(vj.read_text(encoding="utf-8"))
        data["target_kind"] = "software"
        vj.write_text(json.dumps(data), encoding="utf-8")
        r = sc.check_project(proj)
        self.assertTrue(any("target_kind" in e and "不一致" in e for e in r.errors), r.errors)

    def test_plan_without_safety_fence_rejected(self):
        proj = self._project()
        pp = proj / ".agents/plans/demo/plan.md"
        pp.write_text(pp.read_text(encoding="utf-8").replace("embstack-safety", "text"), encoding="utf-8")
        data, err = sc.parse_plan_safety(pp.read_text(encoding="utf-8"))
        self.assertIsNone(data)
        self.assertIn("embstack-safety", err)

    def test_uid_quality_none_project_passes(self):
        safety = json.loads(json.dumps(GOOD_SAFETY))
        safety["target"]["uid_quality"] = "none"
        safety["high_risk_whitelist"] = [x for x in safety["high_risk_whitelist"] if x != "read_uid"]
        proj = self._project(safety=safety)
        vj = proj / ".agents/skills/verify-demo/verify.json"
        data = json.loads(vj.read_text(encoding="utf-8"))
        data["safety"] = safety
        data["actions"].pop("read_uid", None)
        data.pop("read_uid_evidence", None)
        vj.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        r = sc.check_project(proj)
        self.assertTrue(r.ok, r.errors)

    def test_crlf_plan_hash_stable(self):
        text = "# 方案\n\n内容\n"
        self.assertEqual(sc.sha256_normalized_plan(text), sc.sha256_normalized_plan(text.replace("\n", "\r\n")))
        self.assertEqual(sc.sha256_normalized_plan("\ufeff" + text), sc.sha256_normalized_plan(text))

    def test_state_validation(self):
        base = {
            "slug": "demo", "target": "demo", "target_kind": "hardware",
            "mode": "assisted", "size": "small", "status": "drafting",
            "current_topic": "", "next_step": "", "approved_at": None,
            "approval_words": None, "plan_sha256": None, "auth_ref": None,
            "updated_at": "2026-12-24T00:00:00Z",
        }
        r = sc.validate_state_data(base)
        self.assertTrue(r.ok, r.errors)
        bad = dict(base, status="nope", target_kind="fpga", auth_ref="C:/Users/x/contract.json")
        r = sc.validate_state_data(bad)
        joined = "\n".join(r.errors)
        self.assertIn("status", joined)
        self.assertIn("target_kind", joined)
        self.assertIn("相对路径", joined)
        r = sc.validate_state_data({"slug": "demo"})
        self.assertTrue(any("缺少字段 target" in e for e in r.errors), r.errors)


class ResidueAndFrontmatterTests(StaticCheckTestBase):
    def _skill_tree(self, files: dict[str, str]) -> Path:
        root = self.tmp / "skills"
        for rel, text in files.items():
            write(root / rel, text)
        return root

    def test_residual_patterns_detected(self):
        root = self._skill_tree({
            "x/SKILL.md": "see ~/.cursor/projects/a and agent-transcripts\n"
                          "open a PR with gh in a worktree\n"
                          "pstack-models\npoteto-mode\n/embstack:ok\n",
        })
        r = sc.scan_residuals(root, self.tmp)
        joined = "\n".join(r.errors)
        for needle in ("~/.cursor/projects", "agent-transcripts", "PR/pull request", "pstack-models", "poteto"):
            self.assertIn(needle, joined)

    def test_word_boundary_avoids_false_positives(self):
        root = self._skill_tree({"x/SKILL.md": "ghost high science probability title pull_request\n"})
        r = sc.scan_residuals(root, self.tmp)
        self.assertTrue(r.ok, r.errors)

    def test_cursor_path_allowed_only_for_maintain_migration_line(self):
        root = self._skill_tree({
            "maintain-verification-skill/SKILL.md": "把旧 `.cursor/skills/verify-<target>/` 迁移到规范目录\n",
            "other/SKILL.md": "put it in `.cursor/skills/verify-x/`\n",
        })
        root2 = self.tmp
        # scan_residuals 按 label_root 下 skills/<skill>/... 判断技能名
        r = sc.scan_residuals(root, root2)
        self.assertEqual(len(r.errors), 1, r.errors)
        self.assertIn("other/SKILL.md", r.errors[0])

    def test_bare_skill_name_detected(self):
        root = self._skill_tree({"x/SKILL.md": "run `/show-me-your-work` first\n"})
        r = sc.scan_residuals(root, self.tmp)
        self.assertTrue(any("裸技能名" in e for e in r.errors), r.errors)

    def test_embstack_prefixed_command_allowed(self):
        root = self._skill_tree({"x/SKILL.md": "run `/embstack:show-me-your-work` first\n"})
        r = sc.scan_residuals(root, self.tmp)
        self.assertTrue(r.ok, r.errors)

    def test_frontmatter_checks(self):
        broken = {
            "skills/show-me-your-work/SKILL.md": "---\nname: wrong\n---\nbody\n",
        }
        # 直接用 parse_frontmatter + 规则逐条验证（不依赖 59 个技能目录）
        fm, _ = sc.parse_frontmatter(broken["skills/show-me-your-work/SKILL.md"])
        self.assertEqual(fm["name"], "wrong")
        self.assertNotEqual(fm.get("disable-model-invocation"), "true")
        self.assertFalse(fm.get("description"))
        fm2, _ = sc.parse_frontmatter("---\nname: a\ndescription: \"x\"\ndisable-model-invocation: true\n---\n")
        self.assertEqual(fm2["description"], "x")
        self.assertEqual(fm2["disable-model-invocation"], "true")

    def test_skill_variables_rejected_except_setup(self):
        plugin = self.tmp / "plugin"
        write(plugin / "skills" / "show-me-your-work" / "SKILL.md",
              "---\nname: show-me-your-work\ndescription: d\ndisable-model-invocation: true\n---\n${CLAUDE_SKILL_DIR} $ARGUMENTS\n")
        write(plugin / "skills" / "setup-embstack" / "SKILL.md",
              "---\nname: setup-embstack\ndescription: d\ndisable-model-invocation: true\n---\n$ARGUMENTS\n")
        r = sc.check_skill_variables(plugin)
        joined = "\n".join(r.errors)
        self.assertIn("show-me-your-work", joined)
        self.assertIn("CLAUDE_SKILL_DIR", joined)
        self.assertIn("ARGUMENTS", joined)
        self.assertNotIn("setup-embstack", joined)

    def test_allowed_tools_rejected(self):
        plugin = self.tmp / "plugin"
        write(plugin / "skills" / "show-me-your-work" / "SKILL.md",
              "---\nname: show-me-your-work\ndescription: d\ndisable-model-invocation: true\nallowed-tools: Read\n---\nbody\n")
        r = sc.check_skill_variables(plugin)
        self.assertTrue(any("allowed-tools" in e for e in r.errors), r.errors)

    def test_design_common_shared_reference(self):
        plugin = self.tmp / "plugin"
        write(plugin / "references" / "design-common.md", "# common\n")
        write(plugin / "skills" / "design-assisted" / "SKILL.md", "read references/design-common.md\n")
        write(plugin / "skills" / "design-wish" / "SKILL.md", "no common mention\n")
        r = sc.check_design_common(plugin)
        self.assertTrue(any("design-wish" in e for e in r.errors), r.errors)
        write(plugin / "skills" / "design-common" / "SKILL.md", "x\n")
        r = sc.check_design_common(plugin)
        self.assertTrue(any("不应放在 skills/" in e for e in r.errors), r.errors)

    def test_skill_list_expects_59(self):
        plugin = self.tmp / "plugin"
        for name in ["architect", "arena"]:
            write(plugin / "skills" / name / "SKILL.md", "---\nname: x\n---\n")
        r = sc.check_skill_list(plugin)
        self.assertTrue(any("应为 59" in e for e in r.errors), r.errors)
        self.assertTrue(any("缺少技能目录" in e for e in r.errors), r.errors)

    def test_sha256_normalization(self):
        self.assertEqual(len(sc.sha256_normalized_plan("a")), 64)
        a = sc.canonical_json({"b": 1, "a": "中文"})
        b = sc.canonical_json({"a": "中文", "b": 1})
        self.assertEqual(a, b)
        self.assertIn("中文", a)


class HarnessTests(StaticCheckTestBase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.plugin = self.repo / "plugins" / "embstack"
        ignore = shutil.ignore_patterns("__pycache__", "node_modules")
        shutil.copytree(PLUGIN_ROOT, self.plugin, ignore=ignore)
        shutil.copytree(REPO_ROOT / ".claude-plugin", self.repo / ".claude-plugin")

    def errors(self):
        return "\n".join(sc.check_harnesses(self.repo).errors)

    def replace(self, rel, old, new):
        p = self.plugin / rel
        text = p.read_text(encoding="utf-8")
        self.assertIn(old, text)
        p.write_text(text.replace(old, new), encoding="utf-8")

    def test_repo_is_consistent(self):
        self.assertEqual(self.errors(), "")

    def test_version_drift(self):
        p = self.plugin / ".antigravity-plugin" / "plugin.json"
        d = json.loads(p.read_text(encoding="utf-8"))
        d["version"] = "9.9.9"
        p.write_text(json.dumps(d), encoding="utf-8")
        self.assertIn("版本号不一致", self.errors())

    def test_agent_body_drift_and_missing_tools(self):
        p = self.plugin / "agents" / "embedded-agent.md"
        original = p.read_text(encoding="utf-8")
        p.write_text(original + "\n多出一句\n", encoding="utf-8")
        self.assertIn("子代理定义正文不一致", self.errors())
        p.write_text(original.replace("tools:\n", "x-tools:\n"), encoding="utf-8")
        self.assertIn("必须列出 tools", self.errors())
        p.write_text(original.replace("tools:\n", "tools:\n  - call_mcp_tool\n"), encoding="utf-8")
        self.assertIn("不能写 call_mcp_tool", self.errors())

    def test_hook_script_missing(self):
        (self.plugin / "hooks" / "guard_antigravity.py").unlink()
        self.assertIn("指向的脚本不存在：hooks/guard_antigravity.py", self.errors())

    def test_term_missing_from_table(self):
        self.replace("docs/harness/antigravity.md", "AskUserQuestion", "XX")
        self.assertIn("`AskUserQuestion`，对照表里没有对应行", self.errors())

    def test_codex_layer(self):
        self.replace("skills/tdd/agents/openai.yaml", "false", "true")
        self.assertIn("skills/tdd/agents/openai.yaml", self.errors())
        self.replace(".codex-plugin/plugin.json", "./harness/codex/hooks.json", "./hooks/hooks.json")
        self.assertIn("hooks 必须指向", self.errors())
        self.replace("docs/harness/codex.md", "## setup 差异", "## 别的")
        self.assertIn("setup 差异", self.errors())

    def test_cli_dispatch_doc_guard(self):
        self.replace("harness/antigravity/cli-dispatch/SKILL.md", "## 约束", "参考 /pstack:arena 与 ~/.gemini/config/skills/cli-dispatch\n\n## 约束")
        errors = self.errors()
        self.assertIn("`pstack`", errors)
        self.assertIn("`~/.gemini/config/skills/`", errors)

    def test_self_check_in_real_install_layouts(self):
        # Antigravity 的安装目录和仓库布局同名；Claude Code、Codex 的缓存用版本号命名
        for rel in ("config/plugins/embstack", "plugins/cache/embstack/embstack/0.4.0"):
            with self.subTest(layout=rel):
                installed = self.tmp / "home" / rel
                shutil.copytree(self.plugin, installed)
                proc = subprocess.run([sys.executable, str(installed / "scripts" / "static_check.py"), "--json"],
                                      capture_output=True, text=True, encoding="utf-8", cwd=str(self.tmp))
                self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        # 在仓库里运行时仍查仓库级文件
        (self.repo / "LICENSE").write_text("MIT\n", encoding="utf-8")
        script = self.plugin / "scripts" / "static_check.py"
        run = lambda: subprocess.run([sys.executable, str(script)], capture_output=True, text=True,  # noqa: E731
                                     encoding="utf-8", cwd=str(self.tmp))
        self.assertEqual(run().returncode, 0)
        (self.repo / "LICENSE").unlink()
        self.assertIn("LICENSE", run().stdout)

    def test_missing_manifest(self):
        (self.plugin / ".antigravity-plugin" / "plugin.json").unlink()
        self.assertIn("harness antigravity 缺少文件", self.errors())


class PreflightAndSelftestStaticTests(StaticCheckTestBase):
    def setUp(self):
        super().setUp()
        self.repo = self.tmp / "repo"
        self.plugin = self.repo / "plugins" / "embstack"
        ignore = shutil.ignore_patterns("__pycache__", "node_modules")
        shutil.copytree(PLUGIN_ROOT, self.plugin, ignore=ignore)
        shutil.copytree(REPO_ROOT / ".claude-plugin", self.repo / ".claude-plugin")

    def test_missing_preflight_script(self):
        (self.plugin / "scripts" / "preflight.py").unlink()
        errs = "\n".join(sc.check_plugin(self.repo).errors)
        self.assertIn("preflight.py", errs)

    def test_harness_doc_must_mention_selftest(self):
        for name, h in sc.HARNESSES.items():
            doc = self.plugin / h["doc"]
            original = doc.read_text(encoding="utf-8")
            doc.write_text(original.replace("embstack-guard-selftest", "something-else"), encoding="utf-8")
            errs = "\n".join(sc.check_harnesses(self.repo).errors)
            self.assertIn("embstack-guard-selftest", errs, name)
            doc.write_text(original, encoding="utf-8")

    def test_cli_dispatch_has_no_hardcoded_model(self):
        for rel in ("harness/antigravity/cli-dispatch/SKILL.md",
                    "harness/antigravity/cli-dispatch/scripts/run_cli.py"):
            f = self.plugin / rel
            original = f.read_text(encoding="utf-8")
            f.write_text(original + '\nMODEL = "gpt-6.3-astra"\n', encoding="utf-8")
            errs = "\n".join(sc.check_harnesses(self.repo).errors)
            self.assertIn("不应写死模型名", errs, rel)
            f.write_text(original, encoding="utf-8")

    def test_preflight_harness_names_must_match(self):
        pf = self.plugin / "scripts" / "preflight.py"
        original = pf.read_text(encoding="utf-8")
        pf.write_text(original.replace('"codex": "CODEX_SESSION_ID"', '"codex-cli": "CODEX_SESSION_ID"'), encoding="utf-8")
        errs = "\n".join(sc.check_harnesses(self.repo).errors)
        self.assertIn("preflight.py 的 harness 名", errs)
        pf.write_text(original, encoding="utf-8")


class CliTests(StaticCheckTestBase):
    def _run(self, args):
        import os
        import subprocess
        env = dict(os.environ, PYTHONUTF8="1")
        return subprocess.run([sys.executable, str(PLUGIN_ROOT / "scripts" / "static_check.py")] + args,
                              capture_output=True, text=True, encoding="utf-8", env=env)

    def test_cli_verify_ok_and_fail_exit_codes(self):
        vd = make_verify_dir(self.tmp)
        ok = self._run(["--verify", str(vd)])
        self.assertEqual(ok.returncode, 0, ok.stdout + ok.stderr)
        self.assertIn("PASS", ok.stdout)
        data = json.loads((vd / "verify.json").read_text(encoding="utf-8"))
        data["tool_sha256"] = "0" * 64
        (vd / "verify.json").write_text(json.dumps(data), encoding="utf-8")
        bad = self._run(["--verify", str(vd), "--json"])
        self.assertEqual(bad.returncode, 1)
        payload = json.loads(bad.stdout)
        self.assertFalse(payload["ok"])
        self.assertTrue(any("tool_sha256" in e for e in payload["errors"]))


if __name__ == "__main__":
    unittest.main()
