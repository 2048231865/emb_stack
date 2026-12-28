"""Tests for harness/antigravity/cli-dispatch (no built-in default model)."""
from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = REPO_ROOT / "plugins" / "embstack" / "harness" / "antigravity" / "cli-dispatch" / "scripts" / "run_cli.py"

spec = importlib.util.spec_from_file_location("run_cli_under_test", SCRIPT)
rc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rc)


class CliDispatchNoDefaultModelTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.cwd = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    def run_script(self, *args):
        r = subprocess.run([sys.executable, str(SCRIPT), *args, "--cwd", str(self.cwd), "--prompt", "hi", "--json"],
                           capture_output=True, timeout=60)
        return r.returncode, json.loads(r.stdout.decode("utf-8"))

    def test_missing_model_or_effort_rejected_for_each_backend(self):
        for backend in ("codex", "claude"):
            with self.subTest(backend=backend):
                code, out = self.run_script("--backend", backend, "--effort", "high")
                self.assertEqual(code, 2)
                self.assertFalse(out["ok"])
                self.assertIn("--model", out["error"])
                code, out = self.run_script("--backend", backend, "--model", "some-model")
                self.assertEqual(code, 2)
                self.assertIn("--effort", out["error"])
        code, out = self.run_script("--backend", "agy")
        self.assertEqual(code, 2)
        self.assertIn("--model", out["error"])
        code, out = self.run_script("--backend", "agy", "--model", "some-model")
        self.assertEqual(code, 2)
        self.assertIn("--effort", out["error"])

    def test_helpers_have_no_fallback(self):
        with self.assertRaises(ValueError):
            rc.require_model_effort("", "high")
        with self.assertRaises(ValueError):
            rc.require_model_effort("m", "")
        self.assertEqual(rc.require_model_effort("m", "high"), ("m", "high"))
        with self.assertRaises(ValueError):
            rc.normalize_agy_model_effort("", "high")
        with self.assertRaises(ValueError):
            rc.normalize_agy_model_effort("some-model", "")
        self.assertEqual(rc.normalize_agy_model_effort("some-model", "high")[1:], ("high", "some-model", "high"))
        self.assertEqual(rc.normalize_agy_model_effort("some-model-high", "")[1:], ("", "some-model", "high"))


if __name__ == "__main__":
    unittest.main()
