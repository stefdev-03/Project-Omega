"""Dashboard Flask app: the JSON API (T12) and the page (T13).

Contract: PLAN.md §10. Reads only through omega/store.py (plus metrics.py and
backup.py, which also read through the store). Runs on the host next to the
watchdog:

    python3 dashboard.py          # binds to dashboard.host:dashboard.port from config.yaml
"""
from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

from flask import Flask, jsonify, render_template, request

from omega import backup, config, metrics, store
from omega.simulate import FAILURES

ROOT = Path(__file__).resolve().parent.parent
SIMULATE_SCRIPT = ROOT / "simulate.py"

# The watchdog beats about every second. Older than this means it is STALE (PLAN §2, item 12).
STALE_AFTER_S = 10
DEFAULT_LIMIT = 20
MAX_LIMIT = 200
LOCAL_ADDRS = ("127.0.0.1", "::1")


def create_app(cfg: dict | None = None, clock=time.time) -> Flask:
    """Build the app. Tests pass their own cfg (temp DB) and a fixed clock."""
    if cfg is None:
        cfg = config.load()
    store.init_db(cfg["db_path"])
    app = Flask(__name__)
    app.config["OMEGA"] = cfg

    @app.get("/")
    def index():
        # The page itself is task T13. Until its template exists, show a short note.
        if (Path(app.template_folder) / "index.html").exists():
            return render_template("index.html")
        return "Omega dashboard: the page is task T13. The API is under /api/."

    @app.get("/api/status")
    def api_status():
        now = clock()
        return jsonify({
            "containers": _containers(cfg),
            "watchdog": _watchdog(now),
            "last_failure": _last_failure(),
            "backup_age_s": _backup_age(cfg, now),
        })

    @app.get("/api/incidents")
    def api_incidents():
        limit = request.args.get("limit", DEFAULT_LIMIT, type=int)
        limit = min(max(limit, 1), MAX_LIMIT)
        return jsonify(store.list_incidents(limit))

    @app.get("/api/summary")
    def api_summary():
        return jsonify(metrics.summary(now=clock()))

    @app.post("/api/simulate/<failure>")
    def api_simulate(failure: str):
        if request.remote_addr not in LOCAL_ADDRS:
            return jsonify({"ok": False, "error": "simulate is only allowed from localhost"}), 403
        if failure not in FAILURES:
            allowed = ", ".join(FAILURES)
            return jsonify({"ok": False, "error": f"unknown failure {failure!r}, use one of: {allowed}"}), 400
        # Start it and return at once: the page sees the result through /api/status.
        # The child inherits our environment (OMEGA_CONFIG) and prints to our console.
        subprocess.Popen([sys.executable, str(SIMULATE_SCRIPT), failure], cwd=ROOT)
        return jsonify({"ok": True})

    return app


def _containers(cfg: dict) -> dict:
    """Every container from config.yaml, even before the watchdog wrote a status row."""
    rows = store.get_status()
    out = {}
    for name in cfg["containers"]:
        empty = {"state": None, "detail": None, "updated_at": None}
        out[name] = rows.get(name, empty)
    return out


def _watchdog(now: float) -> dict:
    hb = store.get_heartbeat("watchdog")
    if hb is None:
        return {"alive": False, "last_beat": None}
    alive = now - hb["ts"] <= STALE_AFTER_S
    return {"alive": alive, "last_beat": hb["ts"]}


def _last_failure() -> dict | None:
    newest = store.list_incidents(1)
    if not newest:
        return None
    return newest[0]


def _backup_age(cfg: dict, now: float) -> float | None:
    """Age of the oldest 'newest backup' across backup.containers.

    So the number means "every container has a backup at most this old".
    None if any of them has no backup yet.
    """
    ages = []
    for name in cfg["backup"]["containers"]:
        age = backup.age_s(name, now=now)
        if age is None:
            return None
        ages.append(age)
    if not ages:
        return None
    return max(ages)
