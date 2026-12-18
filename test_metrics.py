import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from metrics import TurnTracker


def record(kind, **payload):
    return json.dumps({"type": kind, "payload": payload}).encode() + b"\n"


def event(name, **fields):
    return record("event_msg", type=name, **fields)


def usage(output, turn="a", thread="root"):
    return record(
        "token_usage_record",
        thread_id=thread,
        turn_id=turn,
        turn_token_usage={"output_tokens": output, "reasoning_output_tokens": 10},
    )


class TurnTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.path = self.home / "rollout-root.jsonl"
        self.tracker = TurnTracker(self.home)
        location = patch("metrics.rollout", return_value=self.path)
        self.addCleanup(location.stop)
        self.location = location.start()
        clock = patch("metrics.time.time", return_value=120)
        self.addCleanup(clock.stop)
        self.clock = clock.start()
        self.start = event("task_started", turn_id="a", started_at=100)

    def append(self, data):
        with self.path.open("ab") as stream:
            stream.write(data)
        return self.tracker.snapshot("root")

    def test_cumulative_not_additive_and_frozen_after_completion(self):
        stats = self.append(
            self.start
            + usage(40)
            + usage(100)
            + event("token_count", info={"last_token_usage": {"output_tokens": 60}})
        )
        self.assertEqual(stats["speed"], 5)
        self.assertEqual(stats["elapsed"], 20)
        self.clock.return_value = 140
        self.assertEqual(self.tracker.snapshot("root")["speed"], 2.5)
        stats = self.append(event("task_complete", turn_id="a", duration_ms=25000))
        self.assertFalse(stats["active"])
        self.assertEqual(stats["speed"], 4)
        self.assertEqual(stats["elapsed"], 25)

    def test_turn_and_thread_isolation(self):
        stats = self.append(
            self.start
            + usage(200)
            + event("task_started", turn_id="b", started_at=110)
            + usage(450)
            + usage(900, "b", "other")
        )
        self.assertEqual(stats["elapsed"], 10)
        self.assertIsNone(stats["speed"])
        self.assertEqual(self.append(usage(40, "b"))["speed"], 4)
        self.location.return_value = None
        self.assertIsNone(self.tracker.snapshot("other")["speed"])

    def test_pending_and_plan_do_not_expose_text(self):
        plan = {
            "plan": [
                {"status": status, "step": "private step"}
                for status in ("completed", "in_progress", "pending")
            ]
        }
        stats = self.append(
            self.start
            + record(
                "response_item",
                type="function_call",
                name="update_plan",
                arguments=json.dumps(plan),
                call_id="p",
            )
        )
        self.assertEqual(stats["progress"], (1, 3))
        self.assertNotIn("private", str(stats))
        stats = self.append(
            record("response_item", type="function_call_output", call_id="p")
            + record(
                "response_item",
                type="custom_tool_call",
                call_id="q",
                name="private tool",
                input="private input",
            )
        )
        self.assertEqual(stats["activity"], "Running tools")
        self.assertNotIn("private", str(stats))
        self.assertEqual(self.append(event("turn_aborted", completed_at=115))["activity"], "")

    def test_missing_partial_invalid_and_truncated_records(self):
        self.assertIsNone(self.tracker.snapshot("root")["elapsed"])
        stats = self.append(self.start + b"invalid\n" + usage(40)[:-4])
        self.assertIsNone(stats["speed"])
        self.assertEqual(self.append(usage(40)[-4:])["speed"], 2)
        self.path.write_bytes(event("task_started", turn_id="new", started_at=115))
        self.assertIsNone(self.tracker.snapshot("root")["speed"])

    def test_large_completion_does_not_leave_pending_tool(self):
        stats = self.append(
            self.start
            + record("response_item", type="function_call", name="exec_command", call_id="one")
        )
        self.assertTrue(stats["activity"])
        stats = self.append(
            record("response_item", type="function_call_output", call_id="one", output="Z" * 150000)
        )
        self.assertFalse(stats["activity"])

    def test_bounded_read_for_long_turn(self):
        with closing(sqlite3.connect(self.home / "thread_history_1.sqlite")) as db:
            db.execute(
                "CREATE TABLE thread_turns (thread_id, turn_id, started_at, "
                "completed_at, status, rollout_ordinal)"
            )
            db.execute("INSERT INTO thread_turns VALUES ('root','a',100,NULL,'inProgress',0)")
            db.commit()
        with patch("metrics.MAX_READ", 512):
            stats = self.append(self.start + b"x" * 3000 + b"\n" + usage(40))
        self.assertEqual(stats["speed"], 2)
        self.assertEqual(stats["started_at"], 100)


if __name__ == "__main__":
    unittest.main()
