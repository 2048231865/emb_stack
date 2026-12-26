"""Tests for emb_stack PreToolUse guard (guard.sh + guard_debug_tools.py)."""
from __future__ import annotations

import hashlib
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
GUARD_PY = HOOKS_DIR / "guard_debug_tools.py"

sys.path.insert(0, str(HOOKS_DIR))
import guard_antigravity as ga  # noqa: E402
import guard_codex as gc  # noqa: E402
import guard_debug_tools as gdt  # noqa: E402

BASH = shutil.which("bash")


class GuardTestBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.root = self.dir / "proj"
        self.root.mkdir()
        self.cwd = self.root
        self.env = {}

    def tearDown(self):
        self._tmp.cleanup()

    # ---- fixtures -------------------------------------------------------
    def add_plan_marker(self, root: Path | None = None):
        root = root or self.root
        d = root / ".agents" / "plans"
        d.mkdir(parents=True, exist_ok=True)

    def add_session(self, session_id: str, slug: str = "demo", root: Path | None = None):
        root = root or self.root
        self.add_plan_marker(root)
        sd = root / ".agents" / "local" / "sessions"
        sd.mkdir(parents=True, exist_ok=True)
        (sd / f"{session_id}.json").write_text(
            json.dumps({"session_id": session_id, "project_root": str(root), "slug": slug}),
            encoding="utf-8",
        )

    def add_verify(self, target: str = "board", data: dict | None = None, run_tool_content: bytes | None = None):
        vdir = self.root / ".agents" / "skills" / f"verify-{target}"
        (vdir / "scripts").mkdir(parents=True, exist_ok=True)
        if run_tool_content is None:
            run_tool_content = f"# fake run_tool for {target}\n".encode()
        rt = vdir / "scripts" / "run_tool.py"
        rt.write_bytes(run_tool_content)
        payload = dict(data or {})
        payload.setdefault("tool_sha256", hashlib.sha256(run_tool_content).hexdigest())
        (vdir / "verify.json").write_text(json.dumps(payload), encoding="utf-8")
        return rt

    def bash_payload(self, command: str, session_id="s1", cwd=None):
        return {
            "session_id": session_id,
            "tool_name": "Bash",
            "tool_input": {"command": command},
            "cwd": str(cwd or self.cwd),
        }

    def mcp_payload(self, tool_name: str, session_id="s1", cwd=None):
        return {
            "session_id": session_id,
            "tool_name": tool_name,
            "tool_input": {},
            "cwd": str(cwd or self.cwd),
        }

    def decide_bash(self, command: str, session_id="s1"):
        return gdt.evaluate_payload(self.bash_payload(command, session_id), env=self.env)

    def decide_mcp(self, tool_name: str, session_id="s1"):
        return gdt.evaluate_payload(self.mcp_payload(tool_name, session_id), env=self.env)

    def assertDenied(self, decision, msg_contains: str | None = None):
        self.assertEqual(decision.code, 2, f"expected deny, got {decision!r}")
        if msg_contains:
            self.assertIn(msg_contains, decision.message)

    def assertAllowed(self, decision):
        self.assertEqual(decision.code, 0, f"expected allow, got {decision!r}")


class ScopeTests(GuardTestBase):
    def test_non_embstack_project_allowed(self):
        # no project marker at all
        self.assertAllowed(self.decide_bash("openocd -f board.cfg"))

    def test_marker_without_session_is_allowed(self):
        self.add_plan_marker()
        # session s1 has no marker
        self.assertAllowed(self.decide_bash("openocd -f board.cfg", session_id="s1"))

    def test_marker_with_matching_session_denied(self):
        self.add_session("s1")
        self.assertDenied(self.decide_bash("openocd -f board.cfg", session_id="s1"))

    def test_no_session_id_falls_back_to_project_marker(self):
        self.add_plan_marker()
        payload = self.bash_payload("openocd -f board.cfg", session_id=None)
        self.assertDenied(gdt.evaluate_payload(payload, env={}))

    def test_project_marker_contracts_only(self):
        (self.root / ".agents" / "contracts").mkdir(parents=True)
        sd = self.root / ".agents" / "local" / "sessions"
        sd.mkdir(parents=True)
        (sd / "s1.json").write_text(json.dumps({"session_id": "s1", "slug": "demo"}), encoding="utf-8")
        self.assertDenied(self.decide_bash("JLinkExe -CommanderScript x.jlink"))

    def test_project_marker_verify_skill_only(self):
        (self.root / ".agents" / "skills" / "verify-linux").mkdir(parents=True)
        sd = self.root / ".agents" / "local" / "sessions"
        sd.mkdir(parents=True)
        (sd / "s1.json").write_text(json.dumps({"session_id": "s1", "slug": "demo"}), encoding="utf-8")
        self.assertDenied(self.decide_bash("fastboot flash boot boot.img"))

    def test_child_session_is_covered(self):
        self.add_session("s1")
        self.env = {"CLAUDE_CODE_CHILD_SESSION": "s1"}
        p = self.bash_payload("openocd -f x", session_id="child-123")
        self.assertDenied(gdt.evaluate_payload(p, env=self.env))

    def test_child_session_listed_in_marker(self):
        self.add_plan_marker()
        sd = self.root / ".agents" / "local" / "sessions"
        sd.mkdir(parents=True)
        (sd / "s1.json").write_text(
            json.dumps({"session_id": "s1", "project_root": str(self.root), "slug": "d", "child_sessions": ["kid-9"]}),
            encoding="utf-8",
        )
        self.assertDenied(self.decide_bash("openocd -f x", session_id="kid-9"))

    def test_second_session_does_not_overwrite_first(self):
        self.add_session("s1")
        self.assertDenied(self.decide_bash("openocd -f x", session_id="s1"))
        # second session enters the same project
        self.add_session("s2", slug="other")
        sd = self.root / ".agents" / "local" / "sessions"
        self.assertTrue((sd / "s1.json").is_file())
        self.assertTrue((sd / "s2.json").is_file())
        # first session is still blocked, second too
        self.assertDenied(self.decide_bash("openocd -f x", session_id="s1"))
        self.assertDenied(self.decide_bash("openocd -f x", session_id="s2"))
        # a third unrelated session is not intercepted
        self.assertAllowed(self.decide_bash("openocd -f x", session_id="s3"))

    def test_cwd_subdirectory_still_finds_project_root(self):
        self.add_session("s1")
        sub = self.root / "src" / "drv"
        sub.mkdir(parents=True)
        d = gdt.evaluate_payload(self.bash_payload("openocd -f x", cwd=sub), env={})
        self.assertDenied(d)

    def test_mcp_scope_non_embstack_allowed(self):
        self.assertAllowed(self.decide_mcp("mcp__srv__rom_erase_chip"))


class BashFamilyTests(GuardTestBase):
    def setUp(self):
        super().setUp()
        self.add_session("s1")

    def test_intercept_families(self):
        cmds = [
            "openocd -f interface/jlink.cfg -c 'program x.elf'",
            "pyocd flash -t hpm6750 x.bin",
            "probe-rs download x.elf",
            "JLinkExe -Device HPM6750 -CommanderScript prog.jlink",
            "nrfjprog --program x.hex",
            "STM32_Programmer_CLI -c port=SWD -w x.bin 0x8000000",
            "st-flash write x.bin 0x8000000",
            "esptool.py write_flash 0x0 x.bin",
            "avrdude -c usbasp -p m328p -U flash:w:x.hex",
            "dfu-util -D x.dfu",
            "gdb build/firmware.elf",
            "arm-none-eabi-gdb build/firmware.elf",
            "west flash",
            "idf.py flash",
            "make flash",
            "hpm_mfg_tool --download x.bin",
        ]
        for c in cmds:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_full_paths(self):
        for c in [
            "/usr/bin/openocd -f x",
            "C:/Tools/JLink/JLink.exe -CommanderScript p.jlink",
            r"C:\Tools\openocd\openocd.exe -f x",
            "./tools/openocd -f x",
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_readonly_allow(self):
        cmds = [
            "openocd --version",
            "openocd --help",
            "pyocd list",
            "pyocd --version",
            "probe-rs list",
            "nrfjprog --ids",
            "st-flash --version",
            "esptool.py --help",
            "gdb --version",
            "idf.py build",
            "west build",
            "make all",
            "ls -la",
            "git status",
            "echo openocd --version",
            "grep -rn foo src/",
        ]
        for c in cmds:
            with self.subTest(cmd=c):
                self.assertAllowed(self.decide_bash(c))

    def test_separators(self):
        for c in [
            "cd build && openocd -f x",
            "true; openocd -f x",
            "echo hi || pyocd flash x",
            "cat x | openocd -f x",
            "echo a\nopenocd -f x",
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_subshell_and_backticks(self):
        for c in [
            "echo $(openocd -f x)",
            "echo `openocd -f x`",
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_nested_shell(self):
        for c in [
            'bash -c "openocd -f x"',
            "sh -c 'pyocd flash x'",
            'bash -lc "cd x && openocd -f y"',
            'zsh -c "nrfjprog --program x"',
            "eval openocd -f x",
            'sudo bash -c "openocd -f x"',
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_safe_nested_shell_allowed(self):
        self.assertAllowed(self.decide_bash('bash -c "echo hello && ls"'))

    def test_xargs(self):
        self.assertDenied(self.decide_bash("find . -name '*.cfg' | xargs openocd -f"))
        self.assertDenied(self.decide_bash("echo x.bin | xargs -I{} pyocd flash {}"))
        self.assertAllowed(self.decide_bash("find . -name '*.c' | xargs grep foo"))

    def test_powershell(self):
        for c in [
            'powershell -Command "openocd -f x"',
            'powershell.exe -Command "& C:\\Tools\\JLink.exe -CommanderScript p.jlink"',
            'pwsh -Command "pyocd flash x"',
            'powershell -Command "Start-Process openocd -ArgumentList \'-f x\'"',
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))
        self.assertAllowed(self.decide_bash('powershell -Command "Get-ChildItem"'))

    def test_powershell_encoded_command(self):
        import base64

        script = "openocd -f x"
        enc = base64.b64encode(script.encode("utf-16-le")).decode()
        self.assertDenied(self.decide_bash(f"powershell -EncodedCommand {enc}"))

    def test_cmd_c(self):
        for c in [
            'cmd /c "openocd -f x"',
            "cmd /C pyocd flash x",
            'cmd.exe /c "C:\\Tools\\JLink.exe -CommanderScript p.jlink"',
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))
        self.assertAllowed(self.decide_bash('cmd /c "dir"'))

    def test_bat_cmd_file_scan(self):
        bat = self.root / "tools" / "prog.cmd"
        bat.parent.mkdir(parents=True)
        bat.write_text("@echo off\r\nopenocd -f board.cfg -c program\r\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("tools\\prog.cmd"))
        self.assertDenied(self.decide_bash('cmd /c "tools\\prog.cmd"'))
        safe = self.root / "tools" / "hello.bat"
        safe.write_text("@echo off\r\necho hello\r\n", encoding="utf-8")
        self.assertAllowed(self.decide_bash("tools\\hello.bat"))

    def test_python_m_and_c(self):
        self.assertDenied(self.decide_bash("python -m esptool write_flash 0x0 x.bin"))
        self.assertDenied(self.decide_bash("python -c \"import subprocess; subprocess.run(['openocd','-f','x'])\""))
        self.assertAllowed(self.decide_bash("python -c \"print('hello')\""))
        self.assertAllowed(self.decide_bash("python -m pip install foo"))
        self.assertAllowed(self.decide_bash("python -m esptool --version"))

    def test_script_shallow_scan(self):
        scripts = self.root / "scripts"
        scripts.mkdir()
        (scripts / "build_all.sh").write_text("#!/bin/sh\nopenocd -f board.cfg -c 'program x.elf'\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("bash scripts/build_all.sh"))
        self.assertDenied(self.decide_bash("sh scripts/build_all.sh"))
        self.assertAllowed(self.decide_bash("bash scripts/missing_build.sh"))
        (scripts / "flash.sh").write_text("#!/bin/sh\n# named like a flash script\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("bash scripts/flash.sh"))
        py = scripts / "helpers.py"
        py.write_text("print('hi')\n", encoding="utf-8")
        self.assertAllowed(self.decide_bash("python scripts/helpers.py"))
        (scripts / "flash_fw.py").write_text("print('no tool mentioned')\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("python scripts/flash_fw.py"))

    def test_makefile_shallow_scan(self):
        (self.root / "Makefile").write_text("flash:\n\topenocd -f board.cfg -c program\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("make flash"))
        (self.root / "Makefile").write_text("all:\n\tgcc main.c\n", encoding="utf-8")
        self.assertAllowed(self.decide_bash("make all"))


class RunToolTests(GuardTestBase):
    def setUp(self):
        super().setUp()
        self.add_session("s1")

    def test_hash_matched_project_run_tool_allowed(self):
        self.add_verify("board")
        self.assertAllowed(
            self.decide_bash("python .agents/skills/verify-board/scripts/run_tool.py --run flash --action flash_app")
        )

    def test_hash_mismatch_denied(self):
        rt = self.add_verify("board")
        rt.write_bytes(b"# tampered\n")
        self.assertDenied(
            self.decide_bash("python .agents/skills/verify-board/scripts/run_tool.py --run flash"),
            "tool_sha256",
        )

    def test_missing_verify_json_denied(self):
        rt = self.add_verify("board")
        (rt.parent.parent / "verify.json").unlink()
        self.assertDenied(self.decide_bash("python .agents/skills/verify-board/scripts/run_tool.py --run x"))

    def test_missing_tool_sha_denied(self):
        self.add_verify("board", data={"tool_sha256": ""})
        self.assertDenied(self.decide_bash("python .agents/skills/verify-board/scripts/run_tool.py --run x"))

    def test_run_tool_outside_allowed_location_denied(self):
        tools = self.root / "tools"
        tools.mkdir()
        (tools / "run_tool.py").write_text("print(1)\n", encoding="utf-8")
        self.assertDenied(self.decide_bash("python tools/run_tool.py --run x"))

    def test_plugin_run_tool_contract_subcommands_allowed(self):
        plugin_rt = PLUGIN_ROOT / "scripts" / "run_tool.py"
        for sub in [
            "--create",
            "--confirm-probe",
            "--confirm-link",
            "--set-bench",
            "--revoke",
            "--archive",
        ]:
            with self.subTest(sub=sub):
                self.assertAllowed(self.decide_bash(f'python "{plugin_rt}" {sub} --slug demo'))
        # Canonical confirm-link with link-id, and compatibility aliases.
        self.assertAllowed(
            self.decide_bash(f'python "{plugin_rt}" --confirm-link --link-id SN12345 --slug demo')
        )
        self.assertAllowed(
            self.decide_bash(f'python "{plugin_rt}" --confirm-probe --probe-sn SN12345 --slug demo')
        )
        self.assertAllowed(
            self.decide_bash(f'python "{plugin_rt}" --confirm-link --slug demo')
        )
        self.assertAllowed(
            self.decide_bash(f'python "{plugin_rt}" --slug demo --confirm-link --link-id SN12345')
        )

    def test_plugin_run_tool_board_action_denied(self):
        plugin_rt = PLUGIN_ROOT / "scripts" / "run_tool.py"
        for cmd in [
            f'python "{plugin_rt}" --run flash',
            f'python "{plugin_rt}" --bind-identity --slug demo',
            f'python "{plugin_rt}" --rebind --slug demo',
            f'python "{plugin_rt}" --log-low-hazard --slug demo',
            f'python "{plugin_rt}" --authorize-irreversible --action otp --slug demo',
            f'python "{plugin_rt}" --execute --action flash',
            f'python "{plugin_rt}" --irreversible --action otp',
            f'python "{plugin_rt}" run flash_app',
            f'python "{plugin_rt}" run flash_app --params {{}}',
            f'python "{plugin_rt}" --create --slug demo run flash_app',
            f'python "{plugin_rt}" --create --slug demo --bind-identity',
            # --link-id alone is not a contract subcommand.
            f'python "{plugin_rt}" --link-id SN12345 --slug demo',
        ]:
            with self.subTest(cmd=cmd):
                self.assertDenied(self.decide_bash(cmd))

    def test_relative_run_tool_with_dot_slash(self):
        self.add_verify("board")
        self.assertAllowed(self.decide_bash("./.agents/skills/verify-board/scripts/run_tool.py --run read_uid"))

    def test_direct_run_tool_basename_resolves_against_cwd(self):
        self.add_verify("board")
        sub = self.root / ".agents" / "skills" / "verify-board" / "scripts"
        d = gdt.evaluate_payload(self.bash_payload("python run_tool.py --run read_uid", cwd=sub), env={})
        self.assertAllowed(d)


class DdAdbFastbootTests(GuardTestBase):
    def setUp(self):
        super().setUp()
        self.add_session("s1")
        self.add_verify("linux", data={"safety": {"target": {"block_device": "/dev/sdb"}}, "tool_sha256": "x"})

    def test_dd_target_block_device_denied(self):
        d = self.decide_bash("dd if=fw.img of=/dev/sdb bs=4M conv=fsync")
        self.assertDenied(d, "/dev/sdb")
        self.assertIn("run_tool", d.message)

    def test_dd_other_block_device_denied_with_warning(self):
        d = self.decide_bash("dd if=fw.img of=/dev/sda bs=4M")
        self.assertDenied(d, "/dev/sda")
        self.assertIn("警告", d.message)

    def test_dd_regular_file_allowed(self):
        self.assertAllowed(self.decide_bash("dd if=/dev/zero of=./x.img bs=1M count=16"))
        self.assertAllowed(self.decide_bash("dd if=fw.bin of=new_dir/out.bin"))

    def test_dd_no_of_allowed(self):
        self.assertAllowed(self.decide_bash("dd if=fw.bin bs=512"))

    def test_dd_windows_device_denied(self):
        d = self.decide_bash(r"dd if=fw.img of=\\.\PhysicalDrive1 bs=1M")
        self.assertDenied(d, "PhysicalDrive1")

    def test_dd_quoted_of(self):
        self.assertDenied(self.decide_bash('dd if=fw.img "of=/dev/sdb"'))

    def test_adb(self):
        for c in ["adb devices", "adb logcat", "adb get-state", "adb -s ABC123 get-state", "adb version"]:
            with self.subTest(cmd=c):
                self.assertAllowed(self.decide_bash(c))
        for c in [
            "adb shell reboot",
            "adb sideload update.zip",
            "adb push fw.bin /data/",
            "adb reboot",
            "adb -s ABC install app.apk",
            "adb -s ABC123 shell",
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))

    def test_fastboot(self):
        for c in ["fastboot devices", "fastboot getvar all", "fastboot -s ABC getvar product", "fastboot --version"]:
            with self.subTest(cmd=c):
                self.assertAllowed(self.decide_bash(c))
        for c in [
            "fastboot flash boot boot.img",
            "fastboot erase misc",
            "fastboot reboot",
            "fastboot -s ABC flashall",
            "fastboot oem unlock",
        ]:
            with self.subTest(cmd=c):
                self.assertDenied(self.decide_bash(c))


class McpTests(GuardTestBase):
    def setUp(self):
        super().setUp()
        self.add_session("s1")

    def test_change_tools_denied_without_verify(self):
        names = [
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_erase_chip",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_erase_region",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_write_memory",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_write_memory_from_file",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_load_image",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_load_bootloader_firmware",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_reset",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__mfg_clear",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__mfg_set",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__device_create",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__device_delete",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__rom_config_memory",
            "mcp__plugin_hpm-mfgtool-helper_hpm-mfg-tool-ctl__otp_program_word",
            "mcp__plugin_hpm-sdk-helper_hpm-sdk-ctl__openocd_flash",
            "mcp__plugin_hpm-sdk-helper_hpm-sdk-ctl__openocd_start_gdb_server",
            "mcp__plugin_hpm-sdk-helper_hpm-sdk-ctl__config_set",
            "mcp__plugin_hpm-sdk-helper_hpm-sdk-ctl__build_compile",
            "mcp__some__flash_tool",
        ]
        for n in names:
            with self.subTest(tool=n):
                self.assertDenied(self.decide_mcp(n))

    def test_fixed_readonly_list_without_verify(self):
        for n in [
            "device_list",
            "device_discover",
            "mfg_doctor",
            "mfg_get",
            "rom_query_rte",
            "rom_verify_checksum",
        ]:
            with self.subTest(tool=n):
                self.assertAllowed(self.decide_mcp(f"mcp__srv__{n}"))

    def test_verify_whitelist(self):
        self.add_verify("board", data={"mcp_readonly": ["device_list", "mfg_get"]})
        self.assertAllowed(self.decide_mcp("mcp__srv__device_list"))
        self.assertAllowed(self.decide_mcp("mcp__srv__mfg_get"))
        # known readonly but not on whitelist -> denied
        self.assertDenied(self.decide_mcp("mcp__srv__device_discover"))
        self.assertDenied(self.decide_mcp("mcp__srv__rom_query_rte"))
        # unknown benign name -> allowed
        self.assertAllowed(self.decide_mcp("mcp__srv__some_custom_query"))
        # change name -> denied even if whitelisted
        self.add_verify("board2", data={"mcp_readonly": ["rom_erase_chip", "device_list"]})
        self.assertDenied(self.decide_mcp("mcp__srv__rom_erase_chip"))

    def test_whitelist_change_priority_over_whitelist(self):
        self.add_verify("board", data={"mcp_readonly": [{"tool": "rom_write_memory"}, "openocd_flash", "device_list"]})
        self.assertDenied(self.decide_mcp("mcp__srv__rom_write_memory"))
        self.assertDenied(self.decide_mcp("mcp__srv__openocd_flash"))
        self.assertAllowed(self.decide_mcp("mcp__srv__device_list"))

    def test_whitelist_full_tool_name(self):
        self.add_verify("board", data={"mcp_readonly": ["mcp__srv__device_list"]})
        self.assertAllowed(self.decide_mcp("mcp__srv__device_list"))
        self.assertDenied(self.decide_mcp("mcp__srv__device_discover"))


class ShellHookTests(GuardTestBase):
    """End-to-end via guard.sh (needs bash)."""

    @unittest.skipUnless(BASH, "bash not available")
    def setUp(self):
        super().setUp()
        self.add_session("s1")

    def run_hook(self, payload_text: str, extra_env: dict | None = None):
        env = os.environ.copy()
        env.pop("EMBSTACK_GUARD_PYTHON", None)
        if extra_env:
            env.update(extra_env)
        return subprocess.run(
            [BASH, str(GUARD_SH)],
            input=payload_text.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(self.root),
            timeout=60,
        )

    def test_bash_deny_exit2(self):
        r = self.run_hook(json.dumps(self.bash_payload("openocd -f x")))
        self.assertEqual(r.returncode, 2, r.stderr.decode("utf-8", "replace"))
        self.assertIn("openocd", r.stderr.decode("utf-8", "replace"))

    def test_bash_allow_exit0(self):
        r = self.run_hook(json.dumps(self.bash_payload("ls -la")))
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_mcp_deny_exit2(self):
        r = self.run_hook(json.dumps(self.mcp_payload("mcp__srv__rom_erase_chip")))
        self.assertEqual(r.returncode, 2, r.stderr.decode("utf-8", "replace"))

    def test_mcp_allow_exit0(self):
        r = self.run_hook(json.dumps(self.mcp_payload("mcp__srv__device_list")))
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))

    def test_missing_interpreter_fail_closed_for_tool_family(self):
        r = self.run_hook(
            json.dumps(self.bash_payload("openocd -f board.cfg")),
            {"EMBSTACK_GUARD_PYTHON": str(self.dir / "no-such-python")},
        )
        self.assertEqual(r.returncode, 2, r.stderr.decode("utf-8", "replace"))
        self.assertIn("fail-closed", r.stderr.decode("utf-8", "replace"))

    def test_missing_interpreter_allows_other_with_warning(self):
        r = self.run_hook(
            json.dumps(self.bash_payload("ls -la")),
            {"EMBSTACK_GUARD_PYTHON": str(self.dir / "no-such-python")},
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertIn("warning", r.stderr.decode("utf-8", "replace"))

    def test_parse_error_tool_family_fail_closed(self):
        r = self.run_hook("this is not json openocd -f x")
        self.assertEqual(r.returncode, 2, r.stderr.decode("utf-8", "replace"))

    def test_parse_error_other_allows_with_warning(self):
        r = self.run_hook("this is not json at all")
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertIn("warning", r.stderr.decode("utf-8", "replace"))

    def _long_chinese_heredoc_command(self) -> str:
        lines = [
            "cat > .agents/plans/demo/plan.md <<'EOF'",
            "# 方案：烧录与探针确认",
            "",
        ]
        lines += [
            f'- 第{i}条：使用 probe 枚举探针，分析 flash 烧录流程，参数 "x" 与 \'y\'，包含引号与中文注释。'
            for i in range(80)
        ]
        lines += [
            "EOF",
            "python - <<'PY2'",
            "import pathlib",
            "p = pathlib.Path('.agents/plans/demo/plan.md')",
            "text = p.read_text(encoding='utf-8')",
            "print('已写入', len(text), '字符，检查 probe / flash 关键词')",
            "PY2",
        ]
        return "\n".join(lines)

    @unittest.skipUnless(BASH, "bash not available")
    def test_long_multiline_chinese_heredoc_parsed_and_allowed(self):
        cmd = self._long_chinese_heredoc_command()
        self.assertGreater(len(cmd.encode("utf-8")), 4096)
        # Direct evaluation.
        self.assertAllowed(self.decide_bash(cmd))
        # End-to-end via guard.sh with raw UTF-8 JSON (ensure_ascii=False).
        payload_text = json.dumps(self.bash_payload(cmd), ensure_ascii=False)
        self.assertGreater(len(payload_text.encode("utf-8")), 4096)
        r = self.run_hook(payload_text)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertNotIn("invalid hook JSON", r.stderr.decode("utf-8", "replace"))
        # Same payload through the Python entry point with a forced GBK stdio
        # encoding (simulates the old Chinese-Windows locale bug).
        env = os.environ.copy()
        env["PYTHONIOENCODING"] = "gbk"
        env.pop("PYTHONUTF8", None)
        r2 = subprocess.run(
            [sys.executable, str(GUARD_PY)],
            input=payload_text.encode("utf-8"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            cwd=str(self.root),
            timeout=60,
        )
        self.assertEqual(r2.returncode, 0, r2.stderr.decode("utf-8", "replace"))

    @unittest.skipUnless(BASH, "bash not available")
    def test_raw_fallback_not_triggered_by_bare_flash_word(self):
        # Broken JSON whose raw text contains ordinary prose words "flash"/"probe".
        r = self.run_hook(
            "this is not json 但文本里出现 flash 和 probe 两个普通英文词，还有 python heredoc"
        )
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        self.assertIn("warning", r.stderr.decode("utf-8", "replace"))
        # Real tool family in raw text is still fail-closed.
        r2 = self.run_hook("this is not json openocd -f x")
        self.assertEqual(r2.returncode, 2, r2.stderr.decode("utf-8", "replace"))

    def test_non_embstack_scope_allows(self):
        other = self.dir / "plain"
        other.mkdir()
        r = self.run_hook(json.dumps(self.bash_payload("openocd -f x", cwd=other)))
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))


class PowerShellTests(GuardTestBase):
    DENY = [
        "openocd -f board.cfg",
        '& "C:\\tools\\openocd.exe" -f board.cfg',
        "Start-Process openocd -ArgumentList '-f x'",
        "Start-Process -FilePath JLinkExe -Wait",
        'iex "openocd -f x"',
        "$out = openocd -f x",
        "if ($ok) { esptool.py write_flash 0 a.bin }",
        "cd build; west flash",
        "Get-Content a.txt | openocd -f x",
        "make flash",
    ]
    ALLOW = [
        "Get-Content openocd.log",
        "git commit -m 'fix openocd config'",
        "Select-String openocd README.md",
        "Write-Output 'openocd -f x'",
        "cmake --build build",
        "openocd --version",
        "$env:ANTIGRAVITY_ROOT_CONVERSATION_ID",
    ]

    def test_powershell_commands(self):
        self.add_session("s1")
        for cmd in self.DENY:
            with self.subTest(deny=cmd):
                self.assertDenied(gdt.evaluate_command(cmd, self.root, str(self.root), shell="powershell"))
        for cmd in self.ALLOW:
            with self.subTest(allow=cmd):
                self.assertAllowed(gdt.evaluate_command(cmd, self.root, str(self.root), shell="powershell"))

    def test_claude_code_powershell_tool_is_guarded(self):
        self.add_session("s1")
        p = self.bash_payload('& "openocd.exe" -f x')
        p["tool_name"] = "PowerShell"
        self.assertDenied(gdt.evaluate_payload(p, env={}))
        hooks = json.loads((HOOKS_DIR / "hooks.json").read_text(encoding="utf-8"))
        matchers = [h["matcher"] for h in hooks["hooks"]["PreToolUse"]]
        self.assertTrue(any("PowerShell" in m.split("|") for m in matchers), matchers)


class AntigravityTests(GuardTestBase):
    """The Antigravity entry must always exit 0 and answer on stdout."""

    def call(self, name, args, conversation="s1", root_conversation="s1"):
        return {
            "toolCall": {"name": name, "args": args},
            "conversationId": conversation, "rootConversationId": root_conversation,
            "cwd": str(self.root), "workspacePaths": [str(self.root)],
        }

    def run_cmd(self, command, **kw):
        return self.call("run_command", {"CommandLine": command}, **kw)

    def mcp(self, tool, server="hpm", **kw):
        return self.call("call_mcp_tool", {"ServerName": server, "ToolName": tool, "Arguments": {}}, **kw)

    def reason(self, payload, env=None):
        return ga.evaluate(payload, env=env or {}, shell="powershell")

    def hook(self, stdin: str, script: Path | None = None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY"))}
        r = subprocess.run([sys.executable, str(script or HOOKS_DIR / "guard_antigravity.py")],
                           input=stdin.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, cwd=str(PLUGIN_ROOT), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        return json.loads(r.stdout.decode("ascii"))

    def test_flash_denied_and_normal_command_allowed(self):
        self.add_session("s1")
        self.assertIn("run_tool", self.reason(self.run_cmd("openocd -f x")))
        self.assertIsNone(self.reason(self.run_cmd("cmake --build build")))
        out = self.hook(json.dumps(self.run_cmd("openocd -f x")))
        self.assertEqual(out["decision"], "deny")
        self.assertTrue(out["reason"])
        self.assertEqual(self.hook(json.dumps(self.run_cmd("git status"))), {})

    def test_mcp_names(self):
        self.add_session("s1")
        for tool in ("openocd_flash", "openocd.flash", "rom_erase_chip", "rom.write_memory"):
            with self.subTest(tool=tool):
                self.assertTrue(self.reason(self.mcp(tool)))
        for tool in ("device_list", "device.list", "search_docs"):
            with self.subTest(tool=tool):
                self.assertIsNone(self.reason(self.mcp(tool)))

    def test_mcp_readonly_matches_without_server_prefix(self):
        self.add_session("s1")
        self.add_verify(data={})
        self.assertTrue(self.reason(self.mcp("mfg_get")))
        self.add_verify(data={"mcp_readonly": [{"tool": "mcp__plugin_x__mfg_get", "reason": "只查询"}]})
        self.assertIsNone(self.reason(self.mcp("mfg_get")))
        self.assertIsNone(self.reason(self.mcp("mfg.get")))

    def test_subagent_is_covered_by_root_conversation(self):
        self.add_session("s1")
        self.assertTrue(self.reason(self.run_cmd("openocd -f x", conversation="child-9")))

    def test_scope(self):
        # 没有任何标记的项目
        self.assertIsNone(self.reason(self.run_cmd("openocd -f x")))
        # 有方案目录，但会话标记属于别的对话
        self.add_session("other")
        self.assertIsNone(self.reason(self.run_cmd("openocd -f x")))

    def test_other_tools_are_ignored(self):
        self.add_session("s1")
        self.assertIsNone(self.reason(self.call("write_file", {"content": "openocd -f x"})))

    def test_internal_error_still_answers(self):
        broken = self.dir / "hooks"
        broken.mkdir()
        shutil.copy(HOOKS_DIR / "guard_antigravity.py", broken)
        shutil.copy(HOOKS_DIR / "guard_fallback.py", broken)
        (broken / "guard_debug_tools.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        script = broken / "guard_antigravity.py"
        self.assertEqual(self.hook(json.dumps(self.run_cmd("openocd -f x")), script)["decision"], "deny")
        self.assertEqual(self.hook(json.dumps(self.run_cmd("git status")), script), {})

    def test_bad_stdin_still_answers(self):
        self.assertEqual(self.hook("not json openocd -f x")["decision"], "deny")
        self.assertEqual(self.hook("not json"), {})
        self.assertEqual(self.hook(""), {})

    def test_registration(self):
        hooks = json.loads((PLUGIN_ROOT / "hooks.json").read_text(encoding="utf-8"))
        entry = hooks["embstack-guard"]["PreToolUse"][0]
        for name in ("run_command", "call_mcp_tool"):
            self.assertIn(name, entry["matcher"].split("|"))
        self.assertIn("hooks/guard_antigravity.py", entry["hooks"][0]["command"])


class CodexTests(GuardTestBase):
    """Codex 把 PowerShell 命令也报成 Bash；入口总是退出码 0，用标准输出回答。"""

    def reason(self, payload, windows=True, env=None):
        return gc.evaluate(payload, env=env or {}, windows=windows)

    def hook(self, stdin: str, script: Path | None = None):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY", "CODEX"))}
        r = subprocess.run([sys.executable, str(script or HOOKS_DIR / "guard_codex.py")],
                           input=stdin.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, cwd=str(self.root), timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr.decode("utf-8", "replace"))
        out = r.stdout.decode("ascii")
        return json.loads(out)["hookSpecificOutput"] if out.strip() else None

    def pre(self, command, **kw):
        return json.dumps({**self.bash_payload(command, **kw), "hook_event_name": "PreToolUse"})

    def test_powershell_command_reported_as_bash(self):
        self.add_session("s1")
        for cmd in ("openocd -f x", '& "openocd" -f x', "Start-Process openocd -ArgumentList '-f x'"):
            with self.subTest(cmd=cmd):
                self.assertIn("run_tool", self.reason(self.bash_payload(cmd)))
        for cmd in ("Get-Content -Encoding utf8 openocd.log", "cmake --build build", "$env:CODEX_SESSION_ID"):
            with self.subTest(cmd=cmd):
                self.assertIsNone(self.reason(self.bash_payload(cmd)))
        self.assertTrue(self.reason(self.bash_payload("FOO=1 openocd -f x"), windows=False))

    def test_mcp(self):
        self.add_session("s1")
        self.assertTrue(self.reason(self.mcp_payload("mcp__hpm_sdk_ctl__openocd_flash")))
        self.assertTrue(self.reason(self.mcp_payload("mcp__hpm_sdk_ctl__openocd.flash")))
        self.assertIsNone(self.reason(self.mcp_payload("mcp__hpm_sdk_ctl__device_list")))
        # 白名单是在 Claude Code 里写的，服务名前缀不同
        self.add_verify(data={"mcp_readonly": [{"tool": "mcp__plugin_x__mfg_get", "reason": "只查询"}]})
        self.assertIsNone(self.reason(self.mcp_payload("mcp__hpm_mfg_tool_ctl__mfg_get")))
        self.assertTrue(self.reason(self.mcp_payload("mcp__hpm_mfg_tool_ctl__mfg_doctor")))

    def test_scope(self):
        self.assertIsNone(self.reason(self.bash_payload("openocd -f x")))
        self.add_session("other")
        self.assertIsNone(self.reason(self.bash_payload("openocd -f x")))

    def test_hook_protocol(self):
        self.add_session("s1")
        out = self.hook(self.pre("openocd -f x"))
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("run_tool", out["permissionDecisionReason"])
        self.assertIsNone(self.hook(self.pre("git status")))

    def test_compact_reminder(self):
        self.add_session("s1")
        payload = {"hook_event_name": "SessionStart", "source": "compact", "session_id": "s1", "cwd": str(self.root)}
        out = self.hook(json.dumps(payload))
        self.assertEqual(out["hookEventName"], "SessionStart")
        self.assertIn("plan.md", out["additionalContext"])
        self.assertIsNone(self.hook(json.dumps({**payload, "session_id": "other"})))

    def test_failures_still_answer(self):
        broken = self.dir / "hooks"
        broken.mkdir()
        for name in ("guard_codex.py", "guard_fallback.py"):
            shutil.copy(HOOKS_DIR / name, broken)
        (broken / "guard_debug_tools.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        script = broken / "guard_codex.py"
        self.assertEqual(self.hook(self.pre("openocd -f x"), script)["permissionDecision"], "deny")
        self.assertIsNone(self.hook(self.pre("git status"), script))
        self.assertEqual(self.hook("not json openocd -f x")["permissionDecision"], "deny")
        self.assertIsNone(self.hook("not json"))

    def test_registration(self):
        hooks = json.loads((PLUGIN_ROOT / "harness" / "codex" / "hooks.json").read_text(encoding="utf-8"))["hooks"]
        for event in ("PreToolUse", "SessionStart"):
            handler = hooks[event][0]["hooks"][0]
            # Windows 上由 PowerShell 5.1 执行，它不认 ||
            self.assertNotIn("||", handler["commandWindows"])
            for key in ("command", "commandWindows"):
                self.assertIn("${PLUGIN_ROOT}/hooks/guard_codex.py", handler[key])



class SelftestTests(GuardTestBase):
    """守卫自测命令：三端入口都拒绝并说明是否在保护范围内，内部出错时放行。"""

    CMD = "embstack-guard-selftest"

    def test_core_in_scope_and_out_of_scope(self):
        d = gdt.evaluate_payload(self.bash_payload(self.CMD, "s1"), env={})
        self.assertEqual(d.code, 2)
        self.assertIn("本会话不在保护范围内", d.message)
        self.assertIn("守卫已生效", d.message)
        self.add_session("s1")
        d = gdt.evaluate_payload(self.bash_payload(self.CMD, "s1"), env={})
        self.assertEqual(d.code, 2)
        self.assertIn("本会话在保护范围内", d.message)
        d = gdt.evaluate_payload(self.bash_payload(self.CMD, "other"), env={})
        self.assertEqual(d.code, 2)
        self.assertIn("本会话不在保护范围内", d.message)
        self.assertIn("preflight.py start", d.message)

    def test_similar_commands_not_treated_as_selftest(self):
        self.add_session("s1")
        for cmd in ("echo embstack-guard-selftest", "embstack-guard-selftest2",
                    "embstack-guard-selftest-x", "embstack-guard-selftest.py"):
            with self.subTest(cmd=cmd):
                d = gdt.evaluate_payload(self.bash_payload(cmd, "s1"), env={})
                self.assertEqual(d.code, 0, d)
        # 带参数或串联其它命令仍然是拒绝
        d = gdt.evaluate_payload(self.bash_payload(self.CMD + " && openocd -f x", "s1"), env={})
        self.assertEqual(d.code, 2)

    @unittest.skipUnless(BASH, "bash not available")
    def test_claude_code_hook(self):
        def run(sid):
            r = subprocess.run([BASH, str(GUARD_SH)], input=json.dumps(self.bash_payload(self.CMD, sid)).encode("utf-8"),
                               stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(self.root), timeout=60)
            return r.returncode, r.stderr.decode("utf-8", "replace")
        code, err = run("s1")
        self.assertEqual(code, 2)
        self.assertIn("本会话不在保护范围内", err)
        self.add_session("s1")
        code, err = run("s1")
        self.assertEqual(code, 2)
        self.assertIn("本会话在保护范围内", err)
        r = subprocess.run([BASH, str(GUARD_SH)], input=json.dumps(self.bash_payload("echo embstack-guard-selftest", "s1")).encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(self.root), timeout=60)
        self.assertEqual(r.returncode, 0)

    def test_antigravity_hook(self):
        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": self.CMD}},
                   "conversationId": "s1", "rootConversationId": "s1",
                   "cwd": str(self.root), "workspacePaths": [str(self.root)]}
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY"))}
        def hook(p):
            r = subprocess.run([sys.executable, str(HOOKS_DIR / "guard_antigravity.py")],
                               input=json.dumps(p).encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=env, cwd=str(self.root), timeout=60)
            self.assertEqual(r.returncode, 0)
            return json.loads(r.stdout.decode("ascii"))
        out = hook(payload)
        self.assertEqual(out["decision"], "deny")
        self.assertIn("本会话不在保护范围内", out["reason"])
        self.add_session("s1")
        out = hook(payload)
        self.assertEqual(out["decision"], "deny")
        self.assertIn("本会话在保护范围内", out["reason"])
        # 没有项目根时也照样回答
        out = hook({**payload, "cwd": str(self.dir / "nowhere"), "workspacePaths": []})
        self.assertEqual(out["decision"], "deny")
        self.assertIn("本会话不在保护范围内", out["reason"])

    def test_codex_hook(self):
        self.add_session("s1")
        pre = lambda cmd: json.dumps({**self.bash_payload(cmd, "s1"), "hook_event_name": "PreToolUse"})
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY", "CODEX"))}
        def hook(stdin):
            r = subprocess.run([sys.executable, str(HOOKS_DIR / "guard_codex.py")],
                               input=stdin.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                               env=env, cwd=str(self.root), timeout=60)
            self.assertEqual(r.returncode, 0)
            out = r.stdout.decode("ascii")
            return json.loads(out)["hookSpecificOutput"] if out.strip() else None
        out = hook(pre(self.CMD))
        self.assertEqual((out["hookEventName"], out["permissionDecision"]), ("PreToolUse", "deny"))
        self.assertIn("本会话在保护范围内", out["permissionDecisionReason"])
        out = hook(json.dumps({**self.bash_payload(self.CMD, "other"), "hook_event_name": "PreToolUse"}))
        self.assertEqual(out["permissionDecision"], "deny")
        self.assertIn("本会话不在保护范围内", out["permissionDecisionReason"])
        self.assertIsNone(hook(pre("echo embstack-guard-selftest")))

    def test_internal_error_lets_selftest_through(self):
        broken = self.dir / "hooks"
        broken.mkdir()
        for name in ("guard_codex.py", "guard_antigravity.py", "guard_fallback.py"):
            shutil.copy(HOOKS_DIR / name, broken)
        (broken / "guard_debug_tools.py").write_text("raise RuntimeError('boom')\n", encoding="utf-8")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("CLAUDE", "ANTIGRAVITY", "CODEX"))}
        # Codex：回退只拦像烧录的命令，自测命令放行
        r = subprocess.run([sys.executable, str(broken / "guard_codex.py")],
                           input=json.dumps({**self.bash_payload(self.CMD, "s1"), "hook_event_name": "PreToolUse"}).encode("utf-8"),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env, cwd=str(self.root), timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout.decode("ascii").strip(), "")
        # Antigravity：同样放行
        ag = {"toolCall": {"name": "run_command", "args": {"CommandLine": self.CMD}},
              "conversationId": "s1", "rootConversationId": "s1",
              "cwd": str(self.root), "workspacePaths": [str(self.root)]}
        r = subprocess.run([sys.executable, str(broken / "guard_antigravity.py")],
                           input=json.dumps(ag).encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                           env=env, cwd=str(self.dir), timeout=60)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(json.loads(r.stdout.decode("ascii")), {})


if __name__ == "__main__":
    unittest.main()
