"""SQLite storage for the Emergency module (local database, never shared with other teams)."""
from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS incidents (
    incident_id TEXT PRIMARY KEY,
    correlation_id TEXT NOT NULL,
    scenario_id TEXT,
    category TEXT,
    severity TEXT,
    priority TEXT,
    state TEXT,                 -- received, verified, responding, closed
    lat REAL, lon REAL,
    facility_id TEXT,
    summary TEXT,
    report_count INTEGER DEFAULT 1,
    patient_count INTEGER DEFAULT 0,
    critical_count INTEGER DEFAULT 0,
    care_needs TEXT DEFAULT '[]',
    needs TEXT DEFAULT '{}',
    risks TEXT DEFAULT '{}',
    plan TEXT DEFAULT '{}',
    medical TEXT DEFAULT '{}',
    decided_by TEXT,
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS reports (
    report_id TEXT PRIMARY KEY,
    incident_id TEXT,
    source TEXT,                -- citizen, waste, water, ...
    text TEXT,
    category_hint TEXT,
    lat REAL, lon REAL,
    reliability REAL,
    report_state TEXT,          -- received, verified, rejected, resolved
    received_at TEXT
);

CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY,
    resource_type TEXT,         -- ambulance, response_crew
    name TEXT,
    status TEXT,                -- available, reserved, dispatched, offline
    lat REAL, lon REAL,
    base_lat REAL, base_lon REAL
);

CREATE TABLE IF NOT EXISTS reservations (
    reservation_id TEXT PRIMARY KEY,
    resource_id TEXT,
    plan_id TEXT, plan_version INTEGER,
    incident_id TEXT,
    task_id TEXT,
    status TEXT,                -- active, dispatched, released, expired
    expires_at TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    plan_id TEXT, plan_version INTEGER,
    incident_id TEXT,
    payload TEXT,
    valid INTEGER DEFAULT 1,
    received_at TEXT,
    PRIMARY KEY (plan_id, plan_version)
);

CREATE TABLE IF NOT EXISTS dispatches (
    dispatch_id TEXT PRIMARY KEY,
    reservation_id TEXT UNIQUE,
    resource_id TEXT,
    plan_id TEXT, plan_version INTEGER,
    incident_id TEXT,
    task_id TEXT,
    route_id TEXT,
    status TEXT,                -- en_route, arrived, completed
    dispatched_at TEXT
);

CREATE TABLE IF NOT EXISTS routes (
    route_id TEXT PRIMARY KEY,
    incident_id TEXT,
    resource_id TEXT,
    task_id TEXT,
    geometry TEXT,
    eta_s INTEGER,
    road_state_version INTEGER,
    valid_until TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    task_id TEXT PRIMARY KEY,
    direction TEXT,             -- out (we requested) / in (we provide)
    relationship_id TEXT,
    task_type TEXT,
    counterpart_module TEXT,
    agent_id TEXT,
    incident_id TEXT,
    correlation_id TEXT,
    status TEXT,                -- requested, accepted, rejected, in_progress, waiting, completed, failed, cancelled
    reason_code TEXT,
    request TEXT,
    result TEXT,
    meta TEXT DEFAULT '{}',
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS messages (
    message_id TEXT PRIMARY KEY,
    direction TEXT,             -- in / out
    message_type TEXT,
    name TEXT,                  -- event_type or task_type
    source_agent_id TEXT,
    target_module TEXT,
    relationship_id TEXT,
    incident_id TEXT,
    correlation_id TEXT,
    status TEXT,
    envelope TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_id TEXT,
    status TEXT,
    action TEXT,
    summary TEXT,
    counterpart_agent_id TEXT,
    task_id TEXT,
    incident_id TEXT,
    correlation_id TEXT,
    decided_by TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS approvals (
    approval_ref TEXT PRIMARY KEY,
    incident_id TEXT,
    action TEXT,                -- energy_isolation, crew_dispatch, public_warning, teaching_summary
    action_version INTEGER,
    title TEXT,
    details TEXT,
    status TEXT,                -- pending, approved, rejected
    requested_by TEXT,
    decided_by TEXT,            -- auto-policy or operator
    created_at TEXT, decided_at TEXT
);

CREATE TABLE IF NOT EXISTS warnings (
    warning_id TEXT PRIMARY KEY,
    incident_id TEXT,
    title TEXT,
    message TEXT,
    radius_m INTEGER,
    status TEXT,                -- draft, approved, released, all_clear
    approval_ref TEXT,
    decided_by TEXT,
    created_at TEXT,
    released_at TEXT,
    cleared_at TEXT
);

CREATE TABLE IF NOT EXISTS positions (
    object_id TEXT PRIMARY KEY,
    sequence INTEGER,
    lat REAL, lon REAL,
    status TEXT,
    route_id TEXT,
    incident_id TEXT,
    observed_at TEXT
);

CREATE TABLE IF NOT EXISTS external_state (
    key TEXT PRIMARY KEY,       -- e.g. energy:FAC-DEMO-02, hydrants:INC-...
    payload TEXT,
    updated_at TEXT
);
"""

JSON_COLUMNS = {"care_needs", "needs", "risks", "plan", "medical", "payload", "geometry", "request", "result", "meta", "envelope", "details"}


class Database:
    """Small thread-safe wrapper around sqlite3 with JSON column decoding."""

    def __init__(self, path: str):
        self.path = path
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._lock:
            self._conn.executescript(SCHEMA)
            for migration in ("ALTER TABLE approvals ADD COLUMN decided_by TEXT",
                              "ALTER TABLE warnings ADD COLUMN released_at TEXT",
                              "ALTER TABLE warnings ADD COLUMN cleared_at TEXT"):
                try:  # databases created by an older version
                    self._conn.execute(migration)
                except sqlite3.OperationalError:
                    pass
            self._conn.commit()

    @staticmethod
    def _encode(value: Any) -> Any:
        if isinstance(value, (dict, list)):
            return json.dumps(value, ensure_ascii=False)
        if isinstance(value, bool):
            return int(value)
        return value

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        out = dict(row)
        for key, value in out.items():
            if key in JSON_COLUMNS and isinstance(value, str):
                try:
                    out[key] = json.loads(value)
                except json.JSONDecodeError:
                    pass
        return out

    def execute(self, sql: str, params: Iterable[Any] = ()) -> int:
        with self._lock:
            cur = self._conn.execute(sql, [self._encode(p) for p in params])
            self._conn.commit()
            return cur.rowcount

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(sql, [self._encode(p) for p in params]).fetchall()
        return [self._decode(r) for r in rows]

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            row = self._conn.execute(sql, [self._encode(p) for p in params]).fetchone()
        return self._decode(row)

    def insert(self, table: str, data: dict, replace: bool = False) -> None:
        cols = ", ".join(data)
        marks = ", ".join("?" for _ in data)
        verb = "INSERT OR REPLACE" if replace else "INSERT"
        self.execute(f"{verb} INTO {table} ({cols}) VALUES ({marks})", list(data.values()))

    def update(self, table: str, key: str, key_value: Any, data: dict) -> None:
        sets = ", ".join(f"{c} = ?" for c in data)
        self.execute(f"UPDATE {table} SET {sets} WHERE {key} = ?", [*data.values(), key_value])

    def get_kv(self, key: str, default: str | None = None) -> str | None:
        row = self.one("SELECT value FROM kv WHERE key = ?", [key])
        return row["value"] if row else default

    def set_kv(self, key: str, value: Any) -> None:
        self.execute("INSERT OR REPLACE INTO kv (key, value) VALUES (?, ?)", [key, str(value)])

    def reset(self) -> None:
        with self._lock:
            tables = [r[0] for r in self._conn.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'")]
            for t in tables:
                self._conn.execute(f"DELETE FROM {t}")
            self._conn.commit()
