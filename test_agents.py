"""Synthetic activity index tests. No user session is opened."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from agents import AgentTracker


class AgentTrackerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name)
        self.tracker = AgentTracker(home)
        self.state = sqlite3.connect(home / "state_5.sqlite", isolation_level=None)
        self.history = sqlite3.connect(home / "thread_history_1.sqlite", isolation_level=None)
        self.addCleanup(self.state.close)
        self.addCleanup(self.history.close)
        self.state.executescript("""
            CREATE TABLE threads(id PRIMARY KEY, agent_path, agent_nickname,
                                 agent_role, updated_at, archived DEFAULT 0, model, reasoning_effort);
            CREATE TABLE thread_spawn_edges(parent_thread_id, child_thread_id PRIMARY KEY, status);
        """)
        self.history.executescript("""
            CREATE TABLE thread_turns(thread_id, turn_id, root_turn_id, status,
                                      started_at, completed_at, rollout_ordinal);
            CREATE TABLE thread_items(thread_id, turn_id, item_type, created_at_ms,
                                      completed_at_ms, updated_at_ordinal);
            INSERT INTO thread_turns VALUES('root','turn','turn','inProgress',1000,NULL,1);
        """)
        clock = patch("agents.time.time", return_value=1100)
        clock.start()
        self.addCleanup(clock.stop)

    def child(self, name, status="inProgress", end=None, root="turn", parent="root"):
        self.state.execute(
            "INSERT INTO threads VALUES(?,?,NULL,'executor',1020,0,'Example','high')",
            (name, "/root/" + name),
        )
        self.state.execute("INSERT INTO thread_spawn_edges VALUES(?,?,'open')", (parent, name))
        self.history.execute(
            "INSERT INTO thread_turns VALUES(?, 'job', ?, ?, 1020, ?, 1)", (name, root, status, end)
        )

    def test_current_children_only_and_latest_activity(self):
        self.child("worker")
        self.child("other", parent="another")
        self.child("old", root="old-turn")
        self.child("nested", parent="worker")
        self.history.executescript("""
            INSERT INTO thread_turns VALUES('worker','previous','turn','completed',1010,1019,0);
            INSERT INTO thread_items VALUES('worker','job','agentMessage',1010000,1010001,1);
            INSERT INTO thread_items VALUES('worker','job','commandExecution',1021000,1022000,2);
        """)
        self.assertEqual(
            self.tracker.snapshot("root"),
            [
                {
                    "name": "worker",
                    "state": "running",
                    "activity": "Last: command",
                    "elapsed": 80,
                    "id": "worker",
                    "role": "executor",
                    "model": "Example",
                    "effort": "high",
                    "root_turn": "turn",
                    "started_at": 1020,
                }
            ],
        )
        self.assertEqual(self.tracker.snapshot("worker")[0]["name"], "nested")
        self.assertEqual(self.tracker.snapshot("another-id"), [])

    def test_completed_failed_waiting_and_stale(self):
        self.child("done", "completed", 1032)
        self.child("error", "failed", 1023)
        self.child("stopped", "interrupted", 1028)
        self.child("blocked", "waiting")
        self.child("open")
        self.child("closed")
        self.state.execute(
            "UPDATE thread_spawn_edges SET status='closed' WHERE child_thread_id='closed'"
        )
        rows = {r["name"]: r for r in self.tracker.snapshot("root")}
        self.assertEqual(rows["done"]["elapsed"], 12)
        self.assertEqual(rows["done"]["state"], "completed")
        self.assertEqual(rows["error"]["state"], "failed")
        self.assertEqual(rows["stopped"]["state"], "stopped")
        self.assertEqual(rows["blocked"]["state"], "waiting")
        self.assertEqual(rows["open"]["state"], "running")
        self.assertEqual(rows["closed"]["state"], "unknown")
        with patch("agents.time.time", return_value=3000):
            self.assertFalse(any(r["state"] == "running" for r in self.tracker.snapshot("root")))

    def test_unknown_metadata_cannot_escape_to_the_terminal(self):
        self.child("test\njob")
        self.history.execute(
            "INSERT INTO thread_items VALUES(?, 'job', ?, 1050000, NULL, 2)",
            ("test\njob", "PRIVATE COMMAND"),
        )
        (row,) = self.tracker.snapshot("root")
        self.assertEqual(row["name"], "testjob")
        self.assertEqual(row["activity"], "Working")
        self.assertNotIn("PRIVATE", str(row))

    def test_incomplete_metadata_and_interrupted_parent(self):
        self.child("agent")
        self.history.execute("UPDATE thread_turns SET status='interrupted' WHERE thread_id='root'")
        self.assertEqual(self.tracker.snapshot("root")[0]["state"], "unknown")
        self.history.execute("DROP TABLE thread_turns")
        self.assertEqual(self.tracker.snapshot("root"), [])
        empty = self.tracker.home / "empty"
        empty.mkdir()
        self.assertEqual(AgentTracker(empty).snapshot("root"), [])
        self.assertEqual(list(empty.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
