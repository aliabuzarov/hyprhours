"""SQLite storage (WAL). Raw intervals only; categories are applied at query time."""

import os
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS intervals (
  id INTEGER PRIMARY KEY,
  start_ts REAL NOT NULL,
  end_ts   REAL NOT NULL,
  app_class TEXT,
  title     TEXT,
  workspace INTEGER,
  is_idle   INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_start ON intervals(start_ts);
"""


def db_path() -> Path:
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    return data / "hyprhours" / "hyprhours.db"


def connect(path: Path | None = None) -> sqlite3.Connection:
    path = path or db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, isolation_level=None)  # autocommit: each write is durable
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")  # safe with WAL, far fewer fsyncs (battery)
    conn.execute("PRAGMA cache_size=-512")  # 512 KB page cache (default 2 MB): daemon RAM budget
    conn.executescript(SCHEMA)
    return conn


def open_interval(conn, start: float, app_class, title, workspace, is_idle: int = 0) -> int:
    cur = conn.execute(
        "INSERT INTO intervals (start_ts, end_ts, app_class, title, workspace, is_idle)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (start, start, app_class, title, workspace, is_idle),
    )
    return cur.lastrowid


def set_end(conn, interval_id: int, end: float) -> None:
    conn.execute("UPDATE intervals SET end_ts = ? WHERE id = ?", (end, interval_id))


def set_title(conn, interval_id: int, title) -> None:
    conn.execute("UPDATE intervals SET title = ? WHERE id = ?", (title, interval_id))


def truncate_after(conn, ts: float) -> None:
    """Backdated idle: drop everything after ts (delete intervals starting later, clip the rest);
    the caller then opens a single idle interval from ts."""
    conn.execute("DELETE FROM intervals WHERE start_ts >= ?", (ts,))
    conn.execute("UPDATE intervals SET end_ts = ? WHERE end_ts > ?", (ts, ts))


def usage(conn, since: float, until: float) -> list[tuple[str | None, str | None, float]]:
    """Non-idle (app_class, title, seconds) per interval, clipped to [since, until]."""
    return conn.execute(
        "SELECT app_class, title, MIN(end_ts, ?) - MAX(start_ts, ?) FROM intervals"
        " WHERE is_idle = 0 AND end_ts > ? AND start_ts < ?",
        (until, since, since, until),
    ).fetchall()


def intervals(conn, since: float, until: float) -> list[tuple[float, float, str | None, str | None]]:
    """Non-idle (start, end, app_class, title), clipped to [since, until], oldest first."""
    return conn.execute(
        "SELECT MAX(start_ts, ?), MIN(end_ts, ?), app_class, title FROM intervals"
        " WHERE is_idle = 0 AND end_ts > ? AND start_ts < ? ORDER BY start_ts",
        (since, until, since, until),
    ).fetchall()


def active_seconds(conn, since: float, until: float) -> float:
    """Non-idle seconds in [since, until], clipping intervals that straddle the edges."""
    (total,) = conn.execute(
        "SELECT COALESCE(SUM(MIN(end_ts, ?) - MAX(start_ts, ?)), 0) FROM intervals"
        " WHERE is_idle = 0 AND end_ts > ? AND start_ts < ?",
        (until, since, since, until),
    ).fetchone()
    return total
