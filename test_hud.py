"""Validate the footer protocol, thread boundaries and reversible configuration."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import tomllib
import unittest
from contextlib import closing
from pathlib import Path

from configure import PROVIDER, configure, updated
from panel import render
from storage import connect, rollout, safe_rollout


def flatten(node):
    if isinstance(node, str):
        return node
    return " ".join(flatten(child) for child in node["children"])


class PanelTests(unittest.TestCase):
    def test_rate_windows_and_active_agents(self):
        state = {
            "thread": {
                "model": {"display_name": "Astra", "reasoning_level": "high"},
                "workspace": {"cwd": "/tmp/example"},
                "agent": {"state": "working"},
                "usage": {
                    "context": {"used_percentage": 81},
                    "total": {
                        "total_input_tokens": 8000,
                        "output_tokens": 12,
                        "cache_read_input_tokens": 5000,
                    },
                },
            },
            "account": {
                "rate_limits": [
                    {"limit_id": "other", "primary_limit": {"used_percent": 1}},
                    {
                        "limit_id": "codex",
                        "primary_limit": {"window_minutes": 300, "used_percent": 20},
                        "secondary_limit": {"window_minutes": 10080, "used_percent": 110},
                    },
                ]
            },
        }
        agents = [
            {"name": f"review_{i}", "activity": "Editing", "elapsed": i, "state": "running"}
            for i in range(8)
        ]
        agents.append({"state": "completed", "name": "done"})
        tree = render(state, {"speed": 14.26, "progress": (2, 4), "elapsed": 100}, agents)
        output = flatten(tree)
        for label in (
            "Astra high",
            "Working",
            "example",
            "81% used",
            "5h 80% left",
            "Week 0% left",
            "In 8.0k",
            "Cached 5.0k",
            "Out 12",
            "14.3 tok/s",
            "Plan 2/4",
            "01:40",
            "8 running",
            "1 completed",
            "+5 more",
            "review_2",
        ):
            self.assertIn(label, output)
        self.assertNotIn("review_3", output)
        self.assertNotIn("99% left", output)
        self.assertLess(len(json.dumps(tree)), 65536)
        self.assertEqual(len(tree["children"]), 3)
        self.assertTrue(all(line["props"]["wrap"] == "nowrap" for line in tree["children"]))

    def test_narrow_terminal_and_private_title(self):
        state = {
            "thread": {
                "name": "private opening prompt",
                "model": {"display_name": "Astra"},
                "workspace": {"cwd": "/work/Example"},
                "agent": {"state": "working"},
            }
        }
        agent = {"name": "review", "state": "running", "elapsed": 9, "activity": "Last: command"}
        tree = render(state, {"speed": 23.89}, [agent])
        self.assertNotIn("private", flatten(tree))
        self.assertIn("23.9 tok/s", flatten(tree["children"][1])[:70])
        self.assertIn("review", flatten(tree["children"][2])[:70])
        self.assertIn("command", flatten(tree["children"][2])[:70])

    def test_missing_optional_data_and_control_characters(self):
        output = flatten(render({"thread": {"model": {"display_name": "A\x1b[31m\nB"}}}, {}, []))
        self.assertNotIn("\x1b", output)
        self.assertNotIn("\n", output)
        self.assertNotIn("0% left", output)
        self.assertIn("— tok/s", output)

    def test_distinguish_specialized_limits(self):
        state = {
            "account": {
                "rate_limits": [
                    {
                        "limit_id": "reviews",
                        "primary_limit": {"used_percent": 11, "window_minutes": 300},
                    }
                ]
            }
        }
        self.assertIn("reviews 5h 89% left", flatten(render(state, {}, [])))

    def test_stdio_lifecycle_and_switching(self):
        uri = "ui://local-hud/footer"

        def read(name):
            return {
                "uri": uri,
                "_meta": {
                    "com.openai/codex-statusline-state": {
                        "thread": {"id": name, "model": {"display_name": name}}
                    }
                },
            }

        requests = [
            ("initialize", {}),
            ("tools/list", {}),
            ("resources/read", read("one")),
            ("resources/read", read("two")),
            ("resources/read", {"uri": "file:///x"}),
            ("ping", {}),
            ("tools/call", {"name": "render_hud"}),
        ]
        payload = '{"jsonrpc":"2.0","method":"notifications/initialized"}' + "\n"
        for index, (method, params) in enumerate(requests):
            payload += (
                json.dumps({"jsonrpc": "2.0", "id": index, "method": method, "params": params})
                + "\n"
            )
        with tempfile.TemporaryDirectory() as root:
            path = Path(__file__).resolve().with_name("statusline.py")
            proc = subprocess.run(
                [sys.executable, "-I", "-B", "-S", "-u", str(path)],
                env={**os.environ, "CODEX_HOME": root},
                cwd=root,
                input=payload,
                capture_output=True,
                text=True,
                check=True,
                timeout=5,
            )
            self.assertEqual(list(Path(root).iterdir()), [])
        self.assertEqual(proc.stderr, "")
        replies = list(map(json.loads, proc.stdout.splitlines()))
        self.assertEqual(len(replies), len(requests))
        tool = replies[1]["result"]["tools"][0]
        self.assertEqual(tool["name"], PROVIDER["tool"])
        self.assertEqual(
            tool["_meta"]["openai/ui"]["entrypoints"], [{"type": "statusline", "resourceUri": uri}]
        )
        for n, name in ((2, "one"), (3, "two")):
            content = replies[n]["result"]["contents"][0]
            self.assertEqual(content["mimeType"], "application/json")
            self.assertIn(name, flatten(json.loads(content["text"])))
        self.assertNotIn("one", flatten(json.loads(replies[3]["result"]["contents"][0]["text"])))
        self.assertEqual(replies[4]["error"]["code"], -32602)
        self.assertEqual(replies[5]["result"], {})
        self.assertNotIn("two", str(replies[6]))


class LocalFilesTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)

    def test_read_only_and_rollout_boundaries(self):
        path = self.home / "sessions" / "rollout-date-one.jsonl"
        path.parent.mkdir()
        path.touch()
        remote = self.home / "rollout-date-two.jsonl"
        remote.touch()
        link = path.with_name(remote.name)
        link.symlink_to(remote)
        with closing(sqlite3.connect(self.home / "state_5.sqlite")) as db:
            db.execute("CREATE TABLE threads(id, rollout_path)")
            db.execute("INSERT INTO threads VALUES (?, ?)", ("one", str(path)))
            db.commit()
        with closing(connect(self.home)) as db, self.assertRaises(sqlite3.OperationalError):
            db.execute("DELETE FROM threads")
        self.assertEqual(rollout(self.home, "one"), path.resolve())
        self.assertIsNone(safe_rollout(self.home, str(path), "two"))
        self.assertIsNone(safe_rollout(self.home, str(link), "two"))
        self.assertIsNone(rollout(self.home, "two"))

    def test_preserve_existing_config(self):
        path = self.home / "config.toml"
        original = (
            '[tui]\nstatus_line = ["model"]\n# Keep this note\n'
            '[mcp_servers.example]\ncommand = "tool"\n'
        )
        path.write_text(original)
        backup = configure(path, "enable")
        self.assertEqual(backup.read_text(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        self.assertIsNone(configure(path, "enable"))
        self.assertIn("# Keep this note", path.read_text())
        self.assertEqual(tomllib.loads(path.read_text())["tui"]["status_line_provider"], PROVIDER)
        configure(path, "remove")
        self.assertEqual(path.read_text(), original)
        self.assertIsNone(configure(path, "remove"))
        with self.assertRaises(ValueError):
            updated('[mcp_servers.local_hud]\ncommand = "keep"\n', "enable")


if __name__ == "__main__":
    unittest.main()
