"""Tests for check_contract.py (方案批准前校验，只读)."""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "plugins" / "embstack" / "scripts" / "check_contract.py"


def canonical_json(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def plan_text(safety, *, unresolved="无", hard_gate_lines=None, target_kind="hardware", extra=""):
    hg = hard_gate_lines if hard_gate_lines is not None else [
        "- 串口打印启动日志 [硬门禁] 出处：src/main.c:42",
        "- 启动时间 [观测] 目测",
    ]
    safety_block = "```embstack-safety\n" + json.dumps(safety, ensure_ascii=False, indent=2) + "\n```\n" \
        if safety is not None else ""
    return (
        "# 方案\n\n## 1. 目标与范围\ntarget_kind: " + target_kind + "\n\n"
        "## 2. 安全包络与高危动作\n" + safety_block + "\n依据：示例\n\n"
        "## 3. 方案\n略\n\n"
        "## 4. 验收标准\n" + "\n".join(hg) + "\n\n"
        "## 5. 验证计划\n略\n\n"
        "## 6. 方案比较与自检\n略\n\n"
        "## 7. 未决问题\n" + unresolved + "\n\n"
        "## 8. 已否决的选项及理由\n- 方案 B：太复杂\n" + extra
    )


def base_safety(**over):
    s = {
        "target": {"block_device": "/dev/sdb", "uid_quality": "unique"},
        "limits": {"flash": {"addr": {"min": 0, "max": 1048576}}},
        "high_risk_whitelist": ["flash", "reset", "read_uid"],
        "forbidden": ["erase_chip"],
        "safe_stop": "safe_stop",
        "authorization_scope": {
            "actions": ["flash", "reset", "read_uid", "safe_stop"],
            "irreversible": [],
        },
    }
    s.update(over)
    return s


def base_verify(safety, **over):
    v = {
        "schema_version": 1,
        "target": "dev",
        "target_kind": "hardware",
        "safety": safety,
        "read_uid_evidence": ["idcode", "chip_model"],
        "actions": {
            "read_uid": {"script": "scripts/read_uid.py", "sha256": "0" * 64, "hazard": "high",
                         "touches": "probe", "effects": ["read"]},
            "flash": {"script": "scripts/flash.py", "sha256": "1" * 64, "hazard": "high",
                      "touches": "target", "effects": ["flash"]},
            "reset": {"script": "scripts/reset.py", "sha256": "2" * 64, "hazard": "high",
                      "touches": "target", "effects": ["reset"]},
            "safe_stop": {"script": "scripts/safe_stop.py", "sha256": "3" * 64, "hazard": "high",
                          "touches": "target", "effects": ["actuate"], "link_mode": "direct"},
        },
    }
    v.update(over)
    return v


class ContractBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.slug = "demo"
        self.plan_dir = self.root / ".agents" / "plans" / self.slug
        self.plan_dir.mkdir(parents=True)
        self.verify_dir = self.root / ".agents" / "skills" / "verify-dev"
        (self.verify_dir / "scripts").mkdir(parents=True)
        self.safety = base_safety()
        self.verify = base_verify(self.safety)
        self.state = {
            "slug": self.slug, "target": "dev", "target_kind": "hardware", "mode": "assisted",
            "size": "small", "status": "awaiting-user", "updated_at": "2026-12-24T00:00:00Z",
        }

    def tearDown(self):
        self._tmp.cleanup()

    def write(self, safety=None, verify=None, state=None, plan=None):
        if safety is None:
            safety = self.safety
        if verify is None:
            verify = base_verify(safety)
        if state is None:
            state = self.state
        (self.plan_dir / "plan.md").write_text(plan if plan is not None else plan_text(safety),
                                               encoding="utf-8")
        (self.plan_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        (self.verify_dir / "verify.json").write_text(json.dumps(verify, ensure_ascii=False, indent=2),
                                                     encoding="utf-8")

    def run_check(self, *extra):
        proc = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.plan_dir / "plan.md")] + list(extra),
            capture_output=True, text=True, encoding="utf-8",
        )
        data = None
        if proc.stdout.strip().startswith("{"):
            try:
                data = json.loads(proc.stdout)
            except ValueError:
                pass
        return proc.returncode, proc.stdout, proc.stderr, data

    def codes(self, data, kind="errors"):
        return [e["code"] for e in data[kind]]


class TestValid(ContractBase):
    def test_valid_plan_passes(self):
        self.write()
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertTrue(data["ok"])
        self.assertEqual(data["errors"], [])

    def test_unresolved_none_variants_pass(self):
        for marker in ("无", "（无）", "- 无", "暂无", "(无)", "无。"):
            self.write(plan=plan_text(self.safety, unresolved=marker))
            rc, out, err, data = self.run_check("--json")
            self.assertEqual(rc, 0, f"marker={marker!r}: {out}")

    def test_unresolved_questions_non_empty_refused(self):
        self.write(plan=plan_text(self.safety, unresolved="- 采样频率待定？\n- 要不要加看门狗？"))
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out)
        self.assertIn("unresolved-questions", self.codes(data))
        # --draft 跳过此项
        rc2, out2, _, data2 = self.run_check("--json", "--draft")
        self.assertEqual(rc2, 0, out2)
        self.assertNotIn("unresolved-questions", self.codes(data2))

    def test_hard_gate_with_page_number_passes(self):
        self.write(plan=plan_text(self.safety, hard_gate_lines=[
            "- 寄存器默认值 [硬门禁] 依据手册 p.123",
            "- 中断优先级 [硬门禁] 第 45 页",
            "- 功耗 [观测]",
        ]))
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)

    def test_hard_gate_without_source_is_error(self):
        self.write(plan=plan_text(self.safety, hard_gate_lines=[
            "- 启动时间 [硬门禁] 应该小于 100ms",
        ]))
        rc, out, _, data = self.run_check("--json")
        self.assertEqual(rc, 1)
        self.assertIn("hard-gate-no-source", self.codes(data))

    def test_observed_without_source_is_fine(self):
        self.write(plan=plan_text(self.safety, hard_gate_lines=["- 现象 [观测] 看起来正常"]))
        rc, _, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, err)

    def test_irreversible_action_not_preauthorized_is_legal_diff_and_file_untouched(self):
        # otp 动作登记了但未预授权、未进白名单：合法差集，不报错，不删除
        verify = base_verify(self.safety)
        verify["actions"]["otp_write"] = {
            "script": "scripts/otp.py", "sha256": "a" * 64, "hazard": "high",
            "touches": "target", "effects": ["program"], "irreversible": True,
            "irreversible_kind": "otp",
        }
        self.write(verify=verify)
        vpath = self.verify_dir / "verify.json"
        before = vpath.read_bytes()
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertNotIn("otp_write", json.dumps(data["errors"]))
        self.assertNotIn("otp_write", json.dumps(data["warnings"]))
        self.assertEqual(vpath.read_bytes(), before)
        # 同时方案里也登记了该不可逆动作（但不预授权）
        self.assertIn("otp_write", verify["actions"])
        rc2, _, _, _ = self.run_check()
        self.assertEqual(rc2, 0)
        self.assertEqual(vpath.read_bytes(), before)

    def test_preauthorized_irreversible_entry_ok(self):
        safety = base_safety()
        safety["authorization_scope"]["irreversible"] = [
            {"action_id": "otp_write", "params": {"offset": 4, "value": 1}, "reason": "序列号"}]
        verify = base_verify(safety)
        verify["actions"]["otp_write"] = {
            "script": "scripts/otp.py", "sha256": "a" * 64, "hazard": "high",
            "touches": "target", "effects": ["program"], "irreversible": True,
            "irreversible_kind": "otp",
        }
        self.write(safety=safety, verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)


class TestSafetyRequired(ContractBase):
    def assert_error(self, code):
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn(code, self.codes(data), f"got {data['errors']}")

    def test_missing_uid_quality(self):
        s = base_safety()
        s["target"] = {"block_device": None}
        self.write(safety=s)
        self.assert_error("safety-t")

    def test_invalid_uid_quality(self):
        s = base_safety()
        s["target"]["uid_quality"] = "strong"
        self.write(safety=s)
        self.assert_error("safety-uid-quality")

    def test_missing_safe_stop(self):
        s = base_safety()
        del s["safe_stop"]
        self.write(safety=s)
        self.assert_error("safety-safe-stop")

    def test_t_in_safe_stop(self):
        s = base_safety(safe_stop={"value": None, "status": "T", "source": "待定", "blocks": ["flash"]})
        self.write(safety=s)
        self.assert_error("safety-safe-stop")

    def test_missing_limits(self):
        s = base_safety()
        del s["limits"]
        self.write(safety=s)
        self.assert_error("safety-limits")

    def test_t_in_limits(self):
        s = base_safety()
        s["limits"] = {"flash": {"addr": {"max": {"value": None, "status": "T", "source": "sheet",
                                                   "blocks": ["flash"]}}}}
        self.write(safety=s)
        self.assert_error("safety-t")

    def test_missing_whitelist(self):
        s = base_safety()
        del s["high_risk_whitelist"]
        self.write(safety=s)
        self.assert_error("safety-whitelist")

    def test_t_in_whitelist(self):
        s = base_safety(high_risk_whitelist=["flash", {"value": None, "status": "T", "source": "x"}])
        self.write(safety=s)
        self.assert_error("safety-t")

    def test_t_in_preauthorized_irreversible_params(self):
        s = base_safety()
        s["authorization_scope"]["irreversible"] = [
            {"action_id": "otp_write",
             "params": {"offset": 4, "value": {"value": None, "status": "T", "source": "待定"}},
             "reason": "x"}]
        self.write(safety=s)
        self.assert_error("safety-t")

    def test_t_record_with_blocks_allowed_for_measurement_but_warns_if_dep(self):
        s = base_safety()
        s["T"] = {"T1": {"value": None, "status": "T", "source": "实测", "blocks": ["flash"]}}
        verify = base_verify(s)
        verify["actions"]["flash"]["depends_on"] = ["T1"]
        self.write(safety=s, verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("ref-depends-on", self.codes(data, "warnings"))

    def test_missing_safety_block_hardware_is_error(self):
        self.write(safety={}, plan=plan_text(None))
        rc, out, _, data = self.run_check("--json")
        self.assertEqual(rc, 1)
        self.assertIn("safety-missing", self.codes(data))

    def test_missing_state_and_bad_status(self):
        self.write()
        (self.plan_dir / "state.json").unlink()
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 1)
        self.assertIn("state-missing", self.codes(data))
        state = dict(self.state, status="weird")
        self.write(state=state)
        rc, _, _, data = self.run_check("--json")
        self.assertIn("state-status", self.codes(data))


class TestSoftwareTarget(ContractBase):
    def test_software_no_safety_block_passes(self):
        state = dict(self.state, target="host", target_kind="software")
        verify = {"schema_version": 1, "target": "host", "target_kind": "software",
                  "safety": {}, "actions": {"self_test": {
                      "script": "scripts/t.py", "sha256": "0" * 64, "hazard": "none",
                      "touches": "none", "effects": ["read"]}}}
        hdir = self.root / ".agents" / "skills" / "verify-host"
        (hdir / "scripts").mkdir(parents=True)
        (hdir / "verify.json").write_text(json.dumps(verify), encoding="utf-8")
        (self.plan_dir / "plan.md").write_text(plan_text(None, target_kind="software"), encoding="utf-8")
        (self.plan_dir / "state.json").write_text(json.dumps(state), encoding="utf-8")
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(data["target_kind"], "software")


class TestReferences(ContractBase):
    def test_safety_drift_warning(self):
        verify = base_verify(self.safety)
        verify["safety"] = dict(self.safety, high_risk_whitelist=["flash"])
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)  # 漂移只是警告
        self.assertIn("safety-drift", self.codes(data, "warnings"))

    def test_whitelist_id_missing_warning(self):
        s = base_safety(high_risk_whitelist=["flash", "reset", "read_uid", "ghost"])
        self.write(safety=s)
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 0)
        self.assertIn("ref-whitelist", self.codes(data, "warnings"))

    def test_high_not_whitelisted_non_irreversible_warning(self):
        verify = base_verify(self.safety)
        verify["actions"]["drive"] = {"script": "scripts/d.py", "sha256": "b" * 64,
                                      "hazard": "high", "touches": "target", "effects": ["actuate"]}
        self.write(verify=verify)
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 0)
        self.assertIn("ref-high-not-whitelisted", self.codes(data, "warnings"))

    def test_irreversible_without_kind_is_error(self):
        verify = base_verify(self.safety)
        verify["actions"]["otp_bad"] = {"script": "scripts/o.py", "sha256": "c" * 64,
                                        "hazard": "high", "touches": "target",
                                        "effects": ["program"], "irreversible": True}
        self.write(verify=verify)
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 1)
        self.assertIn("verify-irreversible-kind", self.codes(data))

    def test_target_kind_mismatch_is_error(self):
        verify = base_verify(self.safety, target_kind="software")
        self.write(verify=verify)
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 1)
        self.assertIn("verify-target-kind", self.codes(data))

    def test_missing_verify_is_only_warning(self):
        self.write()
        (self.verify_dir / "verify.json").unlink()
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertIn("verify-missing", self.codes(data, "warnings"))

    def test_verify_high_with_explicit_missing_safe_stop_warning(self):
        verify = base_verify(self.safety)
        verify["actions"].pop("safe_stop")
        self.write(verify=verify)
        rc, _, _, data = self.run_check("--json")
        self.assertEqual(rc, 0)
        self.assertIn("ref-safe-stop", self.codes(data, "warnings"))

    def test_strict_fails_on_warnings(self):
        self.write()
        (self.verify_dir / "verify.json").unlink()
        rc, _, _, _ = self.run_check("--strict")
        self.assertEqual(rc, 1)

    def test_missing_plan_file_exit_2(self):
        proc = subprocess.run([sys.executable, str(SCRIPT), str(self.root / "nope.md")],
                              capture_output=True, text=True, encoding="utf-8")
        self.assertEqual(proc.returncode, 2)


class TestUidNoneAndLinkMode(ContractBase):
    def test_uid_quality_none_passes_without_read_uid(self):
        s = base_safety()
        s["target"]["uid_quality"] = "none"
        s["high_risk_whitelist"] = ["flash", "reset"]
        verify = base_verify(s)
        verify["actions"].pop("read_uid")
        verify.pop("read_uid_evidence", None)
        self.write(safety=s, verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)
        self.assertEqual(data["errors"], [])

    def test_uid_quality_none_with_read_uid_action_rejected(self):
        s = base_safety()
        s["target"]["uid_quality"] = "none"
        s["high_risk_whitelist"] = ["flash", "reset"]
        verify = base_verify(s)
        verify.pop("read_uid_evidence", None)
        self.write(safety=s, verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("verify-read-uid-none", self.codes(data))

    def test_unique_requires_nonempty_read_uid_evidence(self):
        verify = base_verify(self.safety)
        verify.pop("read_uid_evidence")
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("verify-read-uid-evidence", self.codes(data))
        # 空列表同样报错
        verify["read_uid_evidence"] = []
        self.write(verify=verify)
        rc2, out2, _, data2 = self.run_check("--json")
        self.assertEqual(rc2, 1, out2)
        self.assertIn("verify-read-uid-evidence", self.codes(data2))

    def test_application_layer_read_uid_evidence_passes(self):
        verify = base_verify(self.safety)
        verify["read_uid_evidence"] = ["can_ack", "fw_version"]
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)

    def test_link_kind_valid_invalid_and_t(self):
        for kind in ("debug_probe", "adapter", "endpoint", "none"):
            s = base_safety()
            s["target"]["link_kind"] = kind
            self.write(safety=s)
            rc, out, err, data = self.run_check("--json")
            self.assertEqual(rc, 0, f"{kind}: {out + err}")
        s = base_safety()
        s["target"]["link_kind"] = "serial"
        self.write(safety=s)
        rc, out, _, data = self.run_check("--json")
        self.assertEqual(rc, 1, out)
        self.assertIn("safety-link-kind", self.codes(data))
        s = base_safety()
        s["target"]["link_kind"] = {"value": None, "status": "T", "source": "待查"}
        self.write(safety=s)
        rc, out, _, data = self.run_check("--json")
        self.assertEqual(rc, 1, out)
        self.assertIn("safety-t", self.codes(data))
        # 其它未知 target 键仍然允许
        s = base_safety()
        s["target"]["link_kind"] = "adapter"
        s["target"]["custom_note"] = "ok"
        self.write(safety=s)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 0, out + err)

    def test_safe_stop_missing_link_mode_rejected(self):
        verify = base_verify(self.safety)
        verify["actions"]["safe_stop"].pop("link_mode")
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("verify-safe-stop-link-mode", self.codes(data))

    def test_invalid_link_mode_rejected(self):
        verify = base_verify(self.safety)
        verify["actions"]["flash"]["link_mode"] = "serial"
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("verify-link-mode", self.codes(data))

    def test_probe_without_probe_enum_rejected_unless_supports_probe_sn(self):
        verify = base_verify(self.safety)
        verify["actions"]["flash"]["link_mode"] = "probe"
        self.write(verify=verify)
        rc, out, err, data = self.run_check("--json")
        self.assertEqual(rc, 1, out + err)
        self.assertIn("verify-probe-enum", self.codes(data))
        # supports_probe_sn=true 时允许（直接传 link_id，不枚举）
        verify["actions"]["flash"]["supports_probe_sn"] = True
        self.write(verify=verify)
        rc2, out2, err2, data2 = self.run_check("--json")
        self.assertEqual(rc2, 0, out2 + err2)
        # 顶层配置 probe_enum 时默认 probe 也合法
        verify3 = base_verify(self.safety)
        verify3["probe_enum"] = {"cmd": "pyocd list --json"}
        self.write(verify=verify3)
        rc3, out3, err3, data3 = self.run_check("--json")
        self.assertEqual(rc3, 0, out3 + err3)


if __name__ == "__main__":
    unittest.main()
