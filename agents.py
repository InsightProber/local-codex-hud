"""Read direct subagent activity from the local Codex thread indexes."""

import re
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from storage import connect

# Only display fixed labels. Never request item_json, prompts, or commands.
_ACTIVITIES = {
    "agentMessage": "message",
    "commandExecution": "command",
    "contextCompaction": "compaction",
    "fileChange": "file edit",
    "imageView": "image",
    "mcpToolCall": "MCP tool",
    "plan": "plan",
    "reasoning": "reasoning",
    "subAgentActivity": "coordination",
    "webSearch": "web search",
}
_TERMINAL = {"completed": "completed", "failed": "failed", "interrupted": "stopped"}
_STALE_SECONDS = 15 * 60
_LATEST_TURN = """
    SELECT turn_id, root_turn_id, status, started_at, completed_at
      FROM thread_turns WHERE thread_id = ?
     ORDER BY rollout_ordinal DESC LIMIT 1
"""


def _name(row: sqlite3.Row) -> str:
    for value in (row["agent_path"], row["agent_nickname"], row["agent_role"]):
        if value:
            label = re.sub(r"[^A-Za-z0-9_.-]", "", value.rstrip("/").split("/")[-1])
            if label:
                return label[:40]
    return "agent"


def _activity(history, child, turn, parent, now):
    status = turn["status"]
    if status in _TERMINAL:
        return _TERMINAL[status], "Stopped" if status == "interrupted" else status.title()
    # The spawn edge stays open long after completion. It never proves liveness.
    if (
        child["status"] != "open"
        or parent["status"] != "inProgress"
        or turn["completed_at"] is not None
    ):
        return "unknown", "Inactive"
    item = history.execute(
        """
        SELECT item_type, created_at_ms, completed_at_ms
          FROM thread_items WHERE thread_id = ? AND turn_id = ?
         ORDER BY updated_at_ordinal DESC LIMIT 1
    """,
        (child["id"], turn["turn_id"]),
    ).fetchone()
    updated = max(child["updated_at"] or 0, turn["started_at"] or 0)
    if item:
        updated = max(updated, (item["completed_at_ms"] or item["created_at_ms"] or 0) / 1000)
    if now - updated > _STALE_SECONDS:
        return "unknown", "No recent activity"
    if status == "waiting":
        return "waiting", "Waiting"
    if status != "inProgress":
        return "unknown", "Unavailable"
    if not item:
        return "running", "Starting"
    kind = item["item_type"]
    if kind == "userInput" and item["completed_at_ms"] is None:
        return "waiting", "Awaiting input"
    label = _ACTIVITIES.get(kind)
    if not label:
        return "running", "Working"
    prefix = "Last: " if item["completed_at_ms"] is not None else ""
    return "running", prefix + label


class AgentTracker:
    """Return direct children for the displayed thread's most recent turn."""

    def __init__(self, home: Path):
        self.home = home

    def snapshot(self, thread_id: str) -> list[dict]:
        if not thread_id:
            return []
        try:
            with closing(connect(self.home)) as db:
                children = db.execute(
                    """
                    SELECT t.id, t.agent_path, t.agent_nickname, t.agent_role,
                           t.updated_at, t.model, t.reasoning_effort, e.status
                      FROM thread_spawn_edges e JOIN threads t ON t.id = e.child_thread_id
                     WHERE e.parent_thread_id = ? AND t.archived = 0
                     ORDER BY t.updated_at DESC, t.id LIMIT 64
                """,
                    (thread_id,),
                ).fetchall()
            if not children:
                return []
            with closing(connect(self.home, "thread_history_1.sqlite")) as history:
                history.execute("BEGIN")
                parent = history.execute(_LATEST_TURN, (thread_id,)).fetchone()
                if not parent:
                    return []
                root = parent["root_turn_id"] or parent["turn_id"]
                now = int(time.time())
                result = []
                for child in children:
                    turn = history.execute(_LATEST_TURN, (child["id"],)).fetchone()
                    if not turn or turn["root_turn_id"] != root:
                        continue
                    start = turn["started_at"]
                    if start and parent["started_at"] and start < parent["started_at"]:
                        continue
                    state, activity = _activity(history, child, turn, parent, now)
                    end = turn["completed_at"] or (now if state in {"running", "waiting"} else None)
                    elapsed = max(0, end - start) if start and end else None
                    result.append(
                        {
                            "id": child["id"],
                            "root_turn": root,
                            "role": child["agent_role"],
                            "model": child["model"],
                            "effort": child["reasoning_effort"],
                            "started_at": start,
                            "name": _name(child),
                            "state": state,
                            "activity": activity,
                            "elapsed": elapsed,
                        }
                    )
                return result
        except (sqlite3.Error, OSError, ValueError, TypeError, AttributeError):
            # Empty, locked, or incompatible indexes must not disable the footer.
            return []
