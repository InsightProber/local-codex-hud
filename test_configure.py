"""Installation tests run in synthetic Codex homes only."""

import os
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

import configure


class SetupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.config = self.home / "config.toml"

    def run_cli(self, action):
        return subprocess.run(
            [sys.executable, "-I", "-B", "-S", configure.__file__, action],
            check=False,
            cwd=self.home,
            env={**os.environ, "CODEX_HOME": str(self.home)},
            capture_output=True,
            text=True,
            timeout=10,
        )

    def test_blank_home_and_read_only_check(self):
        self.assertNotEqual(self.run_cli("check").returncode, 0)
        self.assertFalse(self.config.exists())
        result = self.run_cli("enable")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.config.stat().st_mode & 0o777, 0o600)
        before = self.config.read_bytes()
        for action in ("enable", "check"):
            result = self.run_cli(action)
            self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(before, self.config.read_bytes())
        self.assertEqual(list(self.home.iterdir()), [self.config])
        self.assertEqual(self.run_cli("remove").returncode, 0)
        self.assertEqual(tomllib.loads(self.config.read_text()), {})

    def test_restore_explicit_default(self):
        original = (
            '[tui] # Display\nstatus_line_provider = "default" # Keep\nstatus_line = ["model"]\n'
        )
        enabled = configure.updated(original, "enable")
        self.assertEqual(configure.updated(enabled, "remove"), original)

    def test_safe_across_interpreters(self):
        python = self.home / "python3"
        python.symlink_to(sys.executable)
        with patch.object(sys, "executable", str(python)):
            configure.configure(self.config, "enable")
        before = self.config.read_bytes()
        configure.check(self.config)
        self.assertIsNone(configure.configure(self.config, "enable"))
        self.assertEqual(self.config.read_bytes(), before)
        configure.configure(self.config, "remove")

    def test_conflicts_do_not_write(self):
        for original in (
            '[tui]\nstatus_line_provider = { server = "other", tool = "foo" }\n',
            '[mcp_servers.local_hud]\ncommand = "existing"\n',
            "[features]\ntui_extensions_statusline = false\n",
        ):
            self.config.write_text(original)
            with self.assertRaises(ValueError):
                configure.configure(self.config, "enable")
            self.assertEqual(self.config.read_text(), original)
            self.assertEqual(list(self.home.iterdir()), [self.config])

    def test_check_never_executes_an_unrelated_registration(self):
        self.config.write_text(configure.updated("", "enable").replace("statusline.py", "other.py"))
        with patch("configure.subprocess.run") as run, self.assertRaises(ValueError):
            configure.check(self.config)
        run.assert_not_called()

    def test_check_rejects_broken_protocol(self):
        configure.configure(self.config, "enable")
        with (
            patch(
                "configure.subprocess.run", return_value=subprocess.CompletedProcess([], 0, "{}\n")
            ),
            self.assertRaises(ValueError),
        ):
            configure.check(self.config)

    def test_config_symlink_is_not_replaced(self):
        self.config.symlink_to(self.home / "missing")
        with self.assertRaises(ValueError):
            configure.configure(self.config, "enable")
        self.assertTrue(self.config.is_symlink())


if __name__ == "__main__":
    unittest.main()
