"""Measure reported turn output per wall-clock second, including waits and tools."""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from storage import connect, rollout

MAX_READ = 2 * 1024 * 1024
MAX_LINE = 128 * 1024
TOOLS = {
    "exec": "Running tools",
    "exec_command": "Running a command",
    "apply_patch": "Editing files",
    "wait": "Waiting for tools",
    "wait_agent": "Waiting for agents",
    "spawn_agent": "Starting an agent",
    "send_message": "Messaging an agent",
    "update_plan": "Updating the plan",
    "web_search": "Searching the web",
}


def _number(value):
    return type(value) in (int, float) and 0 <= value < 1e18


@dataclass
class _Turn:
    turn_id: str = ""
    started: float | None = None
    duration: float | None = None
    output: int | None = None
    progress: tuple[int, int] | None = None
    pending: dict = field(default_factory=dict)

    def accept(self, kind, data):
        event = data.get("type")
        if self.started is None or data.get("turn_id", self.turn_id) != self.turn_id:
            return
        if kind == "token_usage_record":
            # token_count repeats usage. The turn total already includes reasoning.
            usage = data.get("turn_token_usage")
            if isinstance(usage, dict) and _number(usage.get("output_tokens")):
                self.output = usage["output_tokens"]
        elif kind == "event_msg" and event in ("task_complete", "turn_aborted"):
            ms, end = data.get("duration_ms"), data.get("completed_at")
            self.duration = (
                ms / 1000
                if _number(ms)
                else max(0, (end if _number(end) else self.started) - self.started)
            )
            self.pending.clear()
        elif kind == "response_item":
            call_id, name = data.get("call_id"), data.get("name")
            if event in ("function_call", "custom_tool_call"):
                self.pending[call_id] = TOOLS.get(name, "Running tools")
                if name == "update_plan":
                    args = data.get("arguments", data.get("input"))
                    self.plan(json.loads(args) if isinstance(args, str) else args)
            elif event in ("function_call_output", "custom_tool_call_output"):
                self.pending.pop(call_id, None)
        elif kind == "event_msg" and event in ("plan_update", "plan_updated"):
            self.plan(data)

    def plan(self, data):
        steps = data.get("plan") if isinstance(data, dict) else None
        if isinstance(steps, list) and steps and all(isinstance(s, dict) for s in steps):
            self.progress = sum(s.get("status") == "completed" for s in steps), len(steps)

    def report(self):
        duration = self.duration
        active = self.started is not None and duration is None
        if self.started is not None and duration is None:
            duration = max(0, time.time() - self.started)
        speed = (
            self.output / duration
            if self.output and duration is not None and duration >= 1
            else None
        )
        return {
            "active": active,
            "started_at": self.started,
            "elapsed": int(duration) if duration is not None else None,
            "speed": speed,
            "progress": self.progress,
            "activity": next(reversed(self.pending.values()), "") if active else "",
        }


def _long_turn(home, thread_id):
    """Recover the start time when a long turn begins before the read window."""
    try:
        with closing(connect(home, "thread_history_1.sqlite")) as conn:
            row = conn.execute(
                "SELECT turn_id, started_at, completed_at, status FROM thread_turns "
                "WHERE thread_id = ? ORDER BY rollout_ordinal DESC LIMIT 1",
                (thread_id,),
            ).fetchone()
        if row and _number(row[1]):
            if row[3] == "inProgress":
                return _Turn(row[0], row[1])
            if _number(row[2]):
                return _Turn(row[0], row[1], max(0, row[2] - row[1]))
    except sqlite3.Error:
        pass
    return _Turn()


class TurnTracker:
    """Follow the displayed thread only. Retain counters, never message bodies."""

    def __init__(self, home: Path):
        self.home = home
        self.key: tuple[str, Path, int] | None = None
        self.offset = 0
        self.turn = _Turn()

    def snapshot(self, thread_id: str) -> dict:
        try:
            path = rollout(self.home, thread_id)
            if path is None:
                return _Turn().report()
            stat = path.stat()
            key = thread_id, path, stat.st_ino
            if key != self.key or stat.st_size < self.offset:
                self.key, self.offset, self.turn = key, 0, _Turn()
            if stat.st_size > self.offset:
                self._read(path, thread_id, stat.st_size)
            return self.turn.report()
        except (OSError, sqlite3.Error, ValueError):
            return _Turn().report()

    def _read(self, path, thread_id, size):
        start = max(self.offset, size - MAX_READ)
        with path.open("rb") as stream:
            if start > self.offset:
                stream.seek(start - 1)
                partial = stream.read(1) != b"\n"
            else:
                stream.seek(start)
                partial = False
            block = stream.read(size - start)
        # Only consume complete records. A later read finishes a partial write.
        next_offset = start + block.rfind(b"\n") + 1
        if start > self.offset:
            self.turn = _long_turn(self.home, thread_id)
        if partial:
            block = block.partition(b"\n")[2]
        for line in block.split(b"\n")[:-1]:
            if len(line) > MAX_LINE:
                # A skipped response may have completed a pending tool.
                self.turn.pending.clear()
                continue
            try:
                row = json.loads(line)
                data = row.get("payload") if isinstance(row, dict) else None
                if not isinstance(data, dict) or data.get("thread_id", thread_id) != thread_id:
                    continue
                if row.get("type") == "event_msg" and data.get("type") == "task_started":
                    timestamp = data.get("started_at")
                    self.turn = _Turn(
                        data.get("turn_id", ""), timestamp if _number(timestamp) else None
                    )
                else:
                    self.turn.accept(row.get("type"), data)
            except (TypeError, ValueError, RecursionError):
                self.turn.pending.clear()
                continue
        if next_offset > start:
            self.offset = next_offset
