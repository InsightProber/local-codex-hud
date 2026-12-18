"""Read Codex metadata for a single thread without opening arbitrary files."""

import sqlite3
from contextlib import closing
from pathlib import Path


def connect(home: Path, name: str = "state_5.sqlite") -> sqlite3.Connection:
    """Use the local Codex index. Never create a database or wait on a writer."""
    if name not in ("state_5.sqlite", "thread_history_1.sqlite"):
        raise ValueError("Unsupported Codex index")
    database = home / name
    if database.is_symlink():
        raise sqlite3.OperationalError("Expected a local index")
    db = sqlite3.connect(database.as_uri() + "?mode=ro", uri=True, timeout=0.035)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    db.execute("PRAGMA trusted_schema=OFF")
    return db


def safe_rollout(home: Path, path: str, thread_id: str) -> Path | None:
    """Accept only a regular rollout for this thread inside the sessions tree."""
    if not path or not thread_id or not isinstance(path, str):
        return None
    try:
        sessions = home / "sessions"
        if sessions.is_symlink():
            return None
        candidate = Path(path).resolve()
        if (
            candidate.is_relative_to(sessions.resolve())
            and candidate.name.startswith("rollout-")
            and candidate.name.endswith(f"-{thread_id}.jsonl")
            and candidate.is_file()
        ):
            return candidate
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def rollout(home: Path, thread_id: str) -> Path | None:
    if not thread_id:
        return None
    try:
        with closing(connect(home)) as db:
            row = db.execute(
                "SELECT rollout_path FROM threads WHERE id = ?", (thread_id,)
            ).fetchone()
        if row:
            return safe_rollout(home, row[0], thread_id)
    except (OSError, sqlite3.Error, ValueError):
        pass
    return None


def session_branch(home: Path, thread_id: str) -> str:
    """Use Codex's recorded branch without invoking Git or entering the workspace."""
    try:
        with closing(connect(home)) as db:
            row = db.execute("SELECT git_branch FROM threads WHERE id = ?", (thread_id,)).fetchone()
        return (row[0] or "") if row else ""
    except (OSError, sqlite3.Error, ValueError):
        return ""
