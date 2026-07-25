"""SQLite persistence: known bulbs, saved scenes and recent activity.

The bulbs themselves keep no state we can query when they are offline, so the
database remembers which devices exist, what the user called them, and what was
done to them. Everything else is read live over the control connection.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Generator

from .discovery import DeviceInfo

DEFAULT_DB = Path(__file__).resolve().parent.parent / "yeelight.db"
DB_PATH = Path(os.environ.get("YEELIGHT_DB") or DEFAULT_DB)

SCHEMA = """
CREATE TABLE IF NOT EXISTS bulbs (
    device_id   TEXT PRIMARY KEY,
    ip          TEXT NOT NULL,
    port        INTEGER NOT NULL DEFAULT 55443,
    model       TEXT NOT NULL DEFAULT '',
    fw_ver      TEXT NOT NULL DEFAULT '',
    support     TEXT NOT NULL DEFAULT '',
    label       TEXT NOT NULL DEFAULT '',
    first_seen  TEXT NOT NULL,
    last_seen   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS scenes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    name        TEXT NOT NULL UNIQUE,
    mode        TEXT NOT NULL,
    brightness  INTEGER NOT NULL DEFAULT 100,
    rgb         INTEGER,
    ct          INTEGER,
    hue         INTEGER,
    sat         INTEGER,
    created_at  TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    device_id   TEXT NOT NULL DEFAULT '',
    action      TEXT NOT NULL,
    detail      TEXT NOT NULL DEFAULT '',
    ok          INTEGER NOT NULL DEFAULT 1,
    at          TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS events_at ON events (id DESC);
"""

# One connection per thread: FastAPI runs sync endpoints in a worker pool and
# sqlite3 connections may not be shared across threads.
_local = threading.local()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _connection() -> sqlite3.Connection:
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(DB_PATH, timeout=10.0)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode = WAL")  # concurrent readers
        conn.execute("PRAGMA busy_timeout = 5000")
        _local.conn = conn
    return conn


@contextmanager
def transaction() -> Generator[sqlite3.Connection]:
    conn = _connection()
    with conn:  # commits, or rolls back if the block raises
        yield conn


def init() -> None:
    with transaction() as conn:
        conn.executescript(SCHEMA)


def close() -> None:
    """Release this thread's connection (used on shutdown and in tests)."""
    conn: sqlite3.Connection | None = getattr(_local, "conn", None)
    if conn is not None:
        conn.close()
        _local.conn = None


# -- bulbs --------------------------------------------------------------------


def upsert_device(device: DeviceInfo) -> str:
    """Record a discovered bulb, keeping the label a user may have given it.

    The key is the device id, so a bulb that got a new DHCP address is updated
    rather than duplicated.
    """
    device_id = device.device_id or f"{device.ip}:{device.port}"
    now = _now()
    with transaction() as conn:
        conn.execute(
            """
            INSERT INTO bulbs (device_id, ip, port, model, fw_ver, support,
                               label, first_seen, last_seen)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(device_id) DO UPDATE SET
                     ip = excluded.ip,
                     port = excluded.port,
                     model = excluded.model,
                     fw_ver = excluded.fw_ver,
                     support = excluded.support,
                     last_seen = excluded.last_seen
            """,
            (device_id, device.ip, device.port, device.model, device.fw_ver,
             " ".join(device.support), device.name, now, now),
        )
    return device_id


def list_devices() -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute("SELECT * FROM bulbs ORDER BY label, ip").fetchall()
    return [dict(row) for row in rows]


def get_device(device_id: str) -> dict[str, Any] | None:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM bulbs WHERE device_id = ?", (device_id,)).fetchone()
    return dict(row) if row else None


def set_label(device_id: str, label: str) -> None:
    with transaction() as conn:
        conn.execute("UPDATE bulbs SET label = ? WHERE device_id = ?", (label, device_id))


def mark_seen(device_id: str) -> None:
    with transaction() as conn:
        conn.execute("UPDATE bulbs SET last_seen = ? WHERE device_id = ?", (_now(), device_id))


def delete_device(device_id: str) -> bool:
    with transaction() as conn:
        deleted = conn.execute("DELETE FROM bulbs WHERE device_id = ?", (device_id,)).rowcount
    return bool(deleted)


# -- scenes -------------------------------------------------------------------


def list_scenes() -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute("SELECT * FROM scenes ORDER BY name").fetchall()
    return [dict(row) for row in rows]


def get_scene(scene_id: int) -> dict[str, Any] | None:
    with transaction() as conn:
        row = conn.execute("SELECT * FROM scenes WHERE id = ?", (scene_id,)).fetchone()
    return dict(row) if row else None


def create_scene(
    name: str,
    mode: str,
    brightness: int,
    *,
    rgb: int | None = None,
    ct: int | None = None,
    hue: int | None = None,
    sat: int | None = None,
) -> dict[str, Any]:
    """Insert a scene, replacing one of the same name."""
    with transaction() as conn:
        cursor = conn.execute(
            """
            INSERT INTO scenes (name, mode, brightness, rgb, ct, hue, sat, created_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(name) DO UPDATE SET
                     mode = excluded.mode,
                     brightness = excluded.brightness,
                     rgb = excluded.rgb,
                     ct = excluded.ct,
                     hue = excluded.hue,
                     sat = excluded.sat,
                     created_at = excluded.created_at
            """,
            (name, mode, brightness, rgb, ct, hue, sat, _now()),
        )
        row = conn.execute(
            "SELECT * FROM scenes WHERE id = ?",
            (cursor.lastrowid,),
        ).fetchone()
        if row is None:  # ON CONFLICT update: lastrowid is not the scene's id
            row = conn.execute("SELECT * FROM scenes WHERE name = ?", (name,)).fetchone()
    return dict(row)


def delete_scene(scene_id: int) -> bool:
    with transaction() as conn:
        deleted = conn.execute("DELETE FROM scenes WHERE id = ?", (scene_id,)).rowcount
    return bool(deleted)


# -- activity -----------------------------------------------------------------


def log_event(device_id: str, action: str, detail: str = "", ok: bool = True) -> None:
    with transaction() as conn:
        conn.execute(
            "INSERT INTO events (device_id, action, detail, ok, at) VALUES (?, ?, ?, ?, ?)",
            (device_id, action, detail, int(ok), _now()),
        )
        # Keep the log from growing without bound.
        conn.execute(
            "DELETE FROM events WHERE id <= (SELECT MAX(id) - 500 FROM events)"
        )


def recent_events(limit: int = 50) -> list[dict[str, Any]]:
    with transaction() as conn:
        rows = conn.execute(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)
        ).fetchall()
    return [dict(row) for row in rows]
