"""Downtime, cost, time to detect / recover, availability.

Owned by task T11 in TASKS.md. Contract: PLAN.md §5.

The incident functions take an incident dict as returned by store.get_incident()
or store.list_incidents(). They return seconds, or None while the incident has
not recovered yet.

    from omega import metrics
    metrics.detect_time(incident)     # 6.0
    metrics.summary()                 # everything GET /api/summary returns (PLAN §10)
"""
from __future__ import annotations

import time

from omega import store


def _first(*values):
    """The first value that is not None (0.0 is a valid time, so no `or` here)."""
    return next((v for v in values if v is not None), None)


def detect_time(incident: dict) -> float:
    """detected_at - (injected_at or first_bad_at)."""
    detected = incident["detected_at"]
    start = _first(incident.get("injected_at"), incident.get("first_bad_at"), detected)
    return max(0.0, detected - start)


def recover_time(incident: dict, recovered_at: float | None = None) -> float | None:
    """recovered_at - detected_at. Pass recovered_at if it is not stored yet."""
    end = _first(recovered_at, incident.get("recovered_at"))
    return None if end is None else max(0.0, end - incident["detected_at"])


def downtime(incident: dict, recovered_at: float | None = None) -> float | None:
    """recovered_at - (injected_at or last_good_at).

    Without either (the container was already broken when the watchdog started)
    it counts from the first failed check.
    """
    end = _first(recovered_at, incident.get("recovered_at"))
    if end is None:
        return None
    start = _first(incident.get("injected_at"), incident.get("last_good_at"),
                   incident.get("first_bad_at"), incident["detected_at"])
    return max(0.0, end - start)


def cost(downtime_s: float, cost_per_second: float) -> float:
    """downtime x cost_per_second, rounded to cents."""
    return round(downtime_s * cost_per_second, 2)


def availability(total_downtime_s: float, elapsed_s: float) -> float | None:
    """Percent of `elapsed_s` without downtime, 0-100. None if no time has passed."""
    if elapsed_s <= 0:
        return None
    return min(100.0, max(0.0, 100.0 * (1 - total_downtime_s / elapsed_s)))


def summary(now: float | None = None) -> dict:
    """store.summary() plus availability_pct.

    Totals and averages cover the whole database. Availability covers only this
    session (since the watchdog started); it is None if the watchdog never ran.
    """
    now = time.time() if now is None else now
    out = store.summary()
    hb = store.get_heartbeat("watchdog")
    pct = None
    if hb:
        pct = availability(store.downtime_since(hb["started_at"]), now - hb["started_at"])
    out["availability_pct"] = None if pct is None else round(pct, 2)
    return out
