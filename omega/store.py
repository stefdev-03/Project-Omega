"""SQLite event store: the contract between all Ωmega parts (PLAN.md §6).

Only this module runs SQL. Call init_db(path) once per process; every other
function opens its own short-lived connection, so it is safe to call from the
watchdog loop, the AI background thread and the dashboard at the same time.

All times are UNIX seconds (float). Rows are returned as plain dicts.
"""
from __future__ import annotations

import json
import sqlite3
import time
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  container     TEXT NOT NULL,
  failure_type  TEXT NOT NULL,
  status        TEXT NOT NULL,
  injected_at   REAL, last_good_at REAL, first_bad_at REAL,
  detected_at   REAL NOT NULL, recovered_at REAL,
  actions       TEXT,
  downtime_s    REAL, cost REAL,
  logs          TEXT
);
CREATE TABLE IF NOT EXISTS diagnoses (
  incident_id   INTEGER PRIMARY KEY REFERENCES incidents(id),
  what_happened TEXT, likely_cause TEXT, action_taken TEXT, prevention_tip TEXT,
  severity      TEXT,
  source        TEXT,
  created_at    REAL
);
CREATE TABLE IF NOT EXISTS injections (
  id INTEGER PRIMARY KEY AUTOINCREMENT, container TEXT, failure_type TEXT, injected_at REAL, consumed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS status (
  container TEXT PRIMARY KEY, state TEXT, detail TEXT, updated_at REAL
);
CREATE TABLE IF NOT EXISTS heartbeat (component TEXT PRIMARY KEY, ts REAL, started_at REAL);
CREATE TABLE IF NOT EXISTS backups (
  id INTEGER PRIMARY KEY AUTOINCREMENT, container TEXT, path TEXT, created_at REAL, size_bytes INTEGER
);
"""

FAILURE_TYPES = ("deleted", "stopped", "network", "memory", "crash", "freeze")
INCIDENT_STATUSES = ("open", "recovered", "needs_human")
CONTAINER_STATES = ("healthy", "failing", "recovering", "needs_human")
SEVERITIES = ("low", "medium", "high")
DIAGNOSIS_FIELDS = ("what_happened", "likely_cause", "action_taken", "prevention_tip", "severity")

_db_path: str | None = None


def init_db(path: str) -> None:
    """Create the tables if needed and remember the path for later calls."""
    global _db_path
    _db_path = str(path)
    with _conn() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)


@contextmanager
def _conn():
    if _db_path is None:
        raise RuntimeError("store.init_db(path) must be called first")
    c = sqlite3.connect(_db_path, timeout=10)
    c.row_factory = sqlite3.Row
    try:
        with c:  # commits on success, rolls back on error
            yield c
    finally:
        c.close()


def _now(at: float | None) -> float:
    return time.time() if at is None else at


def _incident_dict(row) -> dict:
    d = dict(row)
    d["actions"] = json.loads(d["actions"] or "[]")
    return d


# ---------------------------------------------------------------- incidents

def open_incident(container: str, failure_type: str, detected_at: float | None = None, *,
                  first_bad_at: float | None = None, last_good_at: float | None = None,
                  injected_at: float | None = None, logs: str | None = None) -> int:
    """Start a new incident with status 'open'. Returns its id."""
    if failure_type not in FAILURE_TYPES:
        raise ValueError(f"unknown failure_type {failure_type!r}")
    with _conn() as c:
        cur = c.execute(
            "INSERT INTO incidents (container, failure_type, status, injected_at, last_good_at,"
            " first_bad_at, detected_at, actions, logs) VALUES (?,?,?,?,?,?,?,?,?)",
            (container, failure_type, "open", injected_at, last_good_at, first_bad_at,
             _now(detected_at), "[]", logs))
        return cur.lastrowid


def add_action(incident_id: int, action: str, ok: bool, at: float | None = None,
               detail: str | None = None) -> None:
    """Append one repair step to the incident's action list."""
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")  # take the write lock before reading: no lost updates
        row = c.execute("SELECT actions FROM incidents WHERE id=?", (incident_id,)).fetchone()
        if row is None:
            raise KeyError(incident_id)
        actions = json.loads(row["actions"] or "[]")
        entry = {"action": action, "ok": bool(ok), "at": _now(at)}
        if detail:
            entry["detail"] = detail
        actions.append(entry)
        c.execute("UPDATE incidents SET actions=? WHERE id=?", (json.dumps(actions), incident_id))


def set_logs(incident_id: int, logs: str) -> None:
    with _conn() as c:
        c.execute("UPDATE incidents SET logs=? WHERE id=?", (logs, incident_id))


def close_incident(incident_id: int, recovered_at: float, downtime_s: float, cost: float) -> None:
    with _conn() as c:
        c.execute("UPDATE incidents SET status='recovered', recovered_at=?, downtime_s=?, cost=?"
                  " WHERE id=?", (recovered_at, downtime_s, cost, incident_id))


def mark_needs_human(incident_id: int) -> None:
    with _conn() as c:
        c.execute("UPDATE incidents SET status='needs_human' WHERE id=?", (incident_id,))


def get_incident(incident_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM incidents WHERE id=?", (incident_id,)).fetchone()
    return _incident_dict(row) if row else None


def open_incidents(container: str | None = None) -> list[dict]:
    """Incidents that are not recovered yet (status open or needs_human)."""
    sql = "SELECT * FROM incidents WHERE status != 'recovered'"
    args: tuple = ()
    if container:
        sql += " AND container=?"
        args = (container,)
    with _conn() as c:
        return [_incident_dict(r) for r in c.execute(sql + " ORDER BY id", args)]


def list_incidents(limit: int = 20) -> list[dict]:
    """Newest first, each with its 'diagnosis' dict (or None)."""
    with _conn() as c:
        rows = c.execute("SELECT * FROM incidents ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        diags = {r["incident_id"]: dict(r) for r in c.execute(
            "SELECT * FROM diagnoses WHERE incident_id IN (%s)" % ",".join("?" * len(rows)),
            [r["id"] for r in rows])} if rows else {}
    out = []
    for r in rows:
        d = _incident_dict(r)
        d["diagnosis"] = diags.get(d["id"])
        out.append(d)
    return out


# ---------------------------------------------------------------- diagnoses

def save_diagnosis(incident_id: int, diagnosis: dict, source: str, at: float | None = None) -> None:
    """Store the AI (source='ai') or template (source='template') explanation.

    `diagnosis` must have the 5 keys from PLAN.md §8. Saving twice overwrites.
    """
    missing = [k for k in DIAGNOSIS_FIELDS if k not in diagnosis]
    if missing:
        raise ValueError(f"diagnosis is missing {missing}")
    with _conn() as c:
        c.execute(
            "INSERT OR REPLACE INTO diagnoses (incident_id, what_happened, likely_cause,"
            " action_taken, prevention_tip, severity, source, created_at) VALUES (?,?,?,?,?,?,?,?)",
            (incident_id, *(str(diagnosis[k]) for k in DIAGNOSIS_FIELDS), source, _now(at)))


def get_diagnosis(incident_id: int) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM diagnoses WHERE incident_id=?", (incident_id,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- injections

def record_injection(container: str, failure_type: str, at: float | None = None) -> int:
    """Called by simulate.py right before it breaks something."""
    with _conn() as c:
        cur = c.execute("INSERT INTO injections (container, failure_type, injected_at) VALUES (?,?,?)",
                        (container, failure_type, _now(at)))
        return cur.lastrowid


def take_injection(container: str, failure_type: str | None = None,
                   since: float = 0.0) -> dict | None:
    """Return and consume the newest unconsumed injection for this container.

    failure_type=None matches any type (useful when the detected type differs
    from the simulated one). Only injections at or after `since` count.
    """
    sql = ("SELECT * FROM injections WHERE consumed=0 AND container=? AND injected_at>=?")
    args: list = [container, since]
    if failure_type:
        sql += " AND failure_type=?"
        args.append(failure_type)
    with _conn() as c:
        c.execute("BEGIN IMMEDIATE")  # so two callers can't take the same injection
        row = c.execute(sql + " ORDER BY injected_at DESC LIMIT 1", args).fetchone()
        if row is None:
            return None
        c.execute("UPDATE injections SET consumed=1 WHERE id=?", (row["id"],))
    return dict(row)


# ---------------------------------------------------------------- status + heartbeat

def set_status(container: str, state: str, detail: str = "", at: float | None = None) -> None:
    if state not in CONTAINER_STATES:
        raise ValueError(f"unknown state {state!r}")
    with _conn() as c:
        c.execute("INSERT OR REPLACE INTO status (container, state, detail, updated_at) VALUES (?,?,?,?)",
                  (container, state, detail, _now(at)))


def get_status() -> dict:
    """{container: {"state", "detail", "updated_at"}}"""
    with _conn() as c:
        return {r["container"]: {"state": r["state"], "detail": r["detail"], "updated_at": r["updated_at"]}
                for r in c.execute("SELECT * FROM status")}


def beat(component: str = "watchdog", at: float | None = None) -> None:
    """Heartbeat. started_at is set on the first beat and kept afterwards."""
    t = _now(at)
    with _conn() as c:
        c.execute("INSERT INTO heartbeat (component, ts, started_at) VALUES (?,?,?)"
                  " ON CONFLICT(component) DO UPDATE SET ts=excluded.ts", (component, t, t))


def reset_heartbeat(component: str = "watchdog") -> None:
    """Forget the old start time (call once when the watchdog starts)."""
    with _conn() as c:
        c.execute("DELETE FROM heartbeat WHERE component=?", (component,))


def get_heartbeat(component: str = "watchdog") -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM heartbeat WHERE component=?", (component,)).fetchone()
    return dict(row) if row else None


# ---------------------------------------------------------------- backups

def add_backup(container: str, path: str, size_bytes: int, at: float | None = None) -> int:
    with _conn() as c:
        cur = c.execute("INSERT INTO backups (container, path, created_at, size_bytes) VALUES (?,?,?,?)",
                        (container, str(path), _now(at), size_bytes))
        return cur.lastrowid


def latest_backup(container: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM backups WHERE container=? ORDER BY created_at DESC, id DESC LIMIT 1",
                        (container,)).fetchone()
    return dict(row) if row else None


def list_backups(container: str) -> list[dict]:
    """Newest first."""
    with _conn() as c:
        return [dict(r) for r in c.execute(
            "SELECT * FROM backups WHERE container=? ORDER BY created_at DESC, id DESC", (container,))]


def delete_backup(backup_id: int) -> None:
    """Remove the row only; deleting the file is backup.py's job."""
    with _conn() as c:
        c.execute("DELETE FROM backups WHERE id=?", (backup_id,))


# ---------------------------------------------------------------- summary

def downtime_since(since: float) -> float:
    """Seconds of downtime after `since` (recovered incidents only).

    An outage that began before `since` counts only for the part after it.
    """
    with _conn() as c:
        row = c.execute("SELECT COALESCE(SUM(recovered_at - MAX(recovered_at - downtime_s, ?)), 0) AS down"
                        " FROM incidents WHERE status='recovered' AND recovered_at > ?",
                        (since, since)).fetchone()
    return row["down"]


def summary() -> dict:
    """Raw totals for the dashboard. metrics.py (T11) adds availability etc.

    Only recovered incidents count towards downtime, cost and averages.
    """
    with _conn() as c:
        total = c.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(downtime_s),0) AS down, COALESCE(SUM(cost),0) AS cost"
            " FROM incidents").fetchone()
        by_type = {}
        for r in c.execute(
                "SELECT failure_type, COUNT(*) AS count,"
                " AVG(CASE WHEN recovered_at IS NOT NULL THEN recovered_at - detected_at END) AS avg_recover_s,"
                " AVG(detected_at - COALESCE(injected_at, first_bad_at, detected_at)) AS avg_detect_s"
                " FROM incidents GROUP BY failure_type"):
            by_type[r["failure_type"]] = {"count": r["count"], "avg_recover_s": r["avg_recover_s"],
                                          "avg_detect_s": r["avg_detect_s"]}
    return {"incidents": total["n"], "total_downtime_s": total["down"],
            "total_cost": total["cost"], "by_type": by_type}
