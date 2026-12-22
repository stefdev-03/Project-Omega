"""Load config.yaml (contract: PLAN.md §7).

Usage:
    from omega.config import load
    cfg = load()                 # repo-root config.yaml, or $OMEGA_CONFIG
    cfg["containers"]["web"]["port"]
"""
from __future__ import annotations

import copy
import os
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_PATH = ROOT / "config.yaml"

# Used for any key missing from the file, so older config files keep working.
DEFAULTS: dict = {
    "db_path": "omega.db",
    "check_interval_s": 3,
    "fail_threshold": 2,
    "grace_period_s": 10,
    "boot_wait_s": 60,
    "max_attempts": 3,
    "memory_threshold_pct": 85,
    "cost_per_second": 0.73,
    "containers": {
        "db": {"ip": "10.10.10.20", "port": 5432, "app_service": "postgresql", "health_url": None},
        "web": {"ip": "10.10.10.10", "port": 8080, "app_service": "shop",
                "health_url": "http://10.10.10.10:8080/health"},
    },
    "repair_order": ["db", "web"],
    "backup": {"dir": "backups", "interval_s": 600, "keep": 3, "containers": ["db", "web"]},
    "ai": {"enabled": True, "model": "claude-opus-5-5", "timeout_s": 20, "max_log_lines": 100},
    "dashboard": {"host": "127.0.0.1", "port": 5000},
}


def _merge(base: dict, override: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load(path: str | os.PathLike | None = None) -> dict:
    """Return the config as a plain dict, with DEFAULTS filled in.

    Relative paths in the config (db_path, backup.dir) are resolved against the
    config file's folder, so scripts work from any working directory.
    """
    path = Path(path or os.environ.get("OMEGA_CONFIG") or DEFAULT_PATH)
    data = {}
    if path.exists():
        with open(path, encoding="utf-8") as f:
            data = yaml.safe_load(f) or {}
    cfg = _merge(DEFAULTS, data)

    base = path.resolve().parent
    cfg["db_path"] = str((base / cfg["db_path"]).resolve())
    cfg["backup"]["dir"] = str((base / cfg["backup"]["dir"]).resolve())
    return cfg
