"""Backups: lxc export, prune, restore.

Owned by task T07 in TASKS.md. Contract: PLAN.md §2 rows 1-2.

    from omega import backup
    backup.backup_now(lxd, "db", cfg)          # export + record + prune to backup.keep
    if backup.due("db", cfg["backup"]["interval_s"]): ...
    backup.restore_latest(lxd, "db")           # import newest file + start (container must be gone)

Files: <backup.dir>/<name>-YYYYmmdd-HHMMSS-mmm.tar.gz. The `backups` table is the
index: a file not in the table is ignored, a row whose file is missing is skipped.
"""
from __future__ import annotations

import time
from pathlib import Path

from omega import config, store
from omega.lxd import LXDError


def _filename(name: str, now: float) -> str:
    stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime(now))
    return f"{name}-{stamp}-{int(now * 1000) % 1000:03d}.tar.gz"


def backup_now(lxd, name: str, cfg: dict | None = None, now: float | None = None) -> dict:
    """Export `name` into backup.dir, record it, prune old ones. Returns the new row.

    Raises LXDError if the export fails (a half-written file is removed first).
    The caller (watchdog) should log it and carry on.
    """
    cfg = cfg or config.load()
    now = time.time() if now is None else now
    path = Path(cfg["backup"]["dir"]) / _filename(name, now)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        lxd.export(name, str(path))
    except Exception:
        path.unlink(missing_ok=True)
        raise
    if not path.exists():
        raise LXDError(f"export of {name} produced no file at {path}")
    backup_id = store.add_backup(name, str(path), path.stat().st_size, at=now)
    prune(name, cfg["backup"].get("keep", 3))
    return next(b for b in store.list_backups(name) if b["id"] == backup_id)


def prune(name: str, keep: int) -> list[str]:
    """Keep the newest `keep` backups (at least 1); delete older files and rows. Returns deleted paths."""
    keep = max(1, int(keep))
    removed = []
    for row in store.list_backups(name)[keep:]:
        Path(row["path"]).unlink(missing_ok=True)
        store.delete_backup(row["id"])
        removed.append(row["path"])
    return removed


def restore_latest(lxd, name: str) -> str:
    """Import the newest backup whose file still exists, then start it. Returns its path.

    The container must not exist (recovery.restore_from_backup deletes it first):
    we never delete anything here. Raises LXDError if there is nothing to restore.
    """
    if lxd.exists(name):
        raise LXDError(f"{name} still exists: delete it before restoring")
    for row in store.list_backups(name):
        if Path(row["path"]).exists():
            lxd.import_(row["path"])
            lxd.start(name)
            return row["path"]
    raise LXDError(f"no backup file found for {name}")


def due(name: str, interval_s: float, now: float | None = None) -> bool:
    """True if `name` has no backup yet or the newest is at least interval_s old."""
    now = time.time() if now is None else now
    row = store.latest_backup(name)
    return row is None or now - row["created_at"] >= interval_s


def age_s(name: str, now: float | None = None) -> float | None:
    """Seconds since the newest backup (for the dashboard), or None if there is none."""
    now = time.time() if now is None else now
    row = store.latest_backup(name)
    return None if row is None else now - row["created_at"]
