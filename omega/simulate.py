"""Failure injection and chaos run.

Owned by task T09 in TASKS.md. Contract: PLAN.md §11.

    sudo python3 simulate.py crash      # also: leak, freeze, network, delete
    sudo python3 simulate.py all        # all five, one after another, then a results table

A single failure only breaks something and returns; the watchdog must be running to
repair it. sudo is needed because the watchdog runs as root and owns omega.db.
Exit code: 0 ok, 1 something failed, 2 wrong arguments.
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

from omega import config, store
from omega.lxd import LXD, LXDError

LEAK_SCRIPT = config.ROOT / "provision" / "leak.py"
LEAK_PATH = "/tmp/omega-leak.py"      # inside the container
LEAK_UNIT = "omega-leak"

POLL_S = 1.0
TIMEOUT_S = 120.0


class SimulateError(RuntimeError):
    """The failure could not be injected."""


# ---------------------------------------------------------------- injections

def _exec(lxd, name: str, cmd: list[str], hint: str = "") -> None:
    code, out = lxd.exec(name, cmd)
    if code != 0:
        raise SimulateError(f"command in {name} failed (exit {code}): {out.strip() or hint or 'no output'}")


def crash(lxd, name, cfg):
    _exec(lxd, name, ["pkill", "-9", "-f", "shop/app.py"], hint="no shop process, is it running?")


def freeze(lxd, name, cfg):
    _exec(lxd, name, ["pkill", "-STOP", "-f", "shop/app.py"], hint="no shop process, is it running?")


def network(lxd, name, cfg):
    _exec(lxd, name, ["ip", "link", "set", "eth0", "down"])


def leak(lxd, name, cfg):
    """Copy leak.py into the container and start it in the background."""
    target = min(95, cfg.get("memory_threshold_pct", 85) + 7)   # above the threshold, below the OOM killer
    source = LEAK_SCRIPT.read_text(encoding="utf-8")
    _exec(lxd, name, ["sh", "-c", f'printf %s "$1" > {LEAK_PATH}', "sh", source])
    # systemd-run returns at once and keeps the leak alive after `lxc exec` ends
    _exec(lxd, name, ["systemd-run", f"--unit={LEAK_UNIT}", "--collect", "python3", LEAK_PATH, str(target)])


def delete(lxd, name, cfg):
    row = store.latest_backup(name)
    if not row or not Path(row["path"]).exists():
        raise SimulateError(f"{name} has no backup, so it could not be restored: not deleting it. "
                            "Start the watchdog first, it makes a backup")
    lxd.delete(name)


# command -> (container, failure type the watchdog should detect, function); order = order of `all`
FAILURES = {
    "crash":   ("web", "crash", crash),
    "leak":    ("web", "memory", leak),
    "freeze":  ("web", "freeze", freeze),
    "network": ("web", "network", network),
    "delete":  ("db", "deleted", delete),
}


def inject(command: str, cfg: dict, lxd, clock=time.time) -> float:
    """Record the injection, then break the container. Returns the injection time."""
    name, failure_type, action = FAILURES[command]
    at = clock()
    store.record_injection(name, failure_type, at=at)
    try:
        action(lxd, name, cfg)
    except (SimulateError, LXDError) as e:
        # nothing broke: take the record back, or a later real failure would be linked to it
        store.take_injection(name, failure_type, since=at)
        raise SimulateError(str(e)) from e
    return at


# ---------------------------------------------------------------- chaos run

def wait_healthy(cfg: dict, timeout: float, clock=time.time, sleep=time.sleep) -> bool:
    """Wait until the watchdog reports every container healthy.

    Only reports made after this call count, so an old 'healthy' row from a
    stopped watchdog is not trusted.
    """
    since = clock()
    while True:
        status = store.get_status()
        if all(name in status and status[name]["state"] == "healthy" and status[name]["updated_at"] >= since
               for name in cfg["containers"]):
            return True
        if clock() - since >= timeout:
            return False
        sleep(POLL_S)


def find_incident(container: str, injected_at: float) -> dict | None:
    """The first incident of this container detected after the injection."""
    matches = [i for i in store.list_incidents(50)
               if i["container"] == container and i["detected_at"] >= injected_at]
    return matches[-1] if matches else None      # list_incidents is newest first


def wait_recovered(container: str, injected_at: float, timeout: float,
                   clock=time.time, sleep=time.sleep) -> tuple[dict | None, str]:
    """Poll until the incident ends. Returns (incident or None, result text)."""
    while True:
        incident = find_incident(container, injected_at)
        if incident and incident["status"] == "recovered":
            return incident, "ok"
        if incident and incident["status"] == "needs_human":
            return incident, "needs human"
        if clock() - injected_at >= timeout:
            return incident, "timeout" if incident else "not detected"
        sleep(POLL_S)


def _wait_diagnoses(rows: list[dict], timeout: float, clock, sleep) -> None:
    """The AI answers in the background: give it a moment, then fill in ai_source."""
    end = clock() + timeout
    while True:
        missing = False
        for row in rows:
            if row["incident"] and not row["ai_source"]:
                diagnosis = store.get_diagnosis(row["incident"]["id"])
                row["ai_source"] = diagnosis["source"] if diagnosis else None
                missing = missing or not diagnosis
        if not missing or clock() >= end:
            return
        sleep(POLL_S)


def run_all(cfg: dict, lxd, timeout: float = TIMEOUT_S, clock=time.time, sleep=time.sleep) -> list[dict]:
    """Inject every failure in turn. Returns one row per failure for format_table()."""
    rows: list[dict] = []
    for command, (name, _, _) in FAILURES.items():
        row = {"failure": command, "incident": None, "ai_source": None, "result": ""}
        rows.append(row)
        if not wait_healthy(cfg, timeout, clock, sleep):
            row["result"] = "skipped: not healthy"
            print("Containers are not healthy, stopping here. Is the watchdog running?", flush=True)
            break
        print(f"{command}: breaking {name} ...", flush=True)
        try:
            at = inject(command, cfg, lxd, clock)
        except SimulateError as e:
            row["result"] = "not injected"
            print(f"{command}: {e}", flush=True)
            continue
        row["incident"], row["result"] = wait_recovered(name, at, timeout, clock, sleep)
        print(f"{command}: {row['result']} after {clock() - at:.0f}s", flush=True)
    # finish on a healthy system, so another run can follow directly
    if rows[-1]["result"] == "ok" and not wait_healthy(cfg, timeout, clock, sleep):
        rows[-1]["result"] = "not healthy after"
    _wait_diagnoses(rows, cfg["ai"]["timeout_s"] + 5, clock, sleep)
    return rows


# ---------------------------------------------------------------- results table

HEADERS = ("failure", "detect s", "recover s", "downtime s", "cost", "AI source", "result")


def _cells(row: dict) -> list[str]:
    def num(value, digits=1):
        return "-" if value is None else f"{value:.{digits}f}"

    inc = row["incident"] or {}
    detect = recover = None
    failure = row["failure"]
    if inc:
        start = inc["injected_at"] if inc["injected_at"] is not None else inc["first_bad_at"]
        detect = inc["detected_at"] - start if start is not None else None
        if inc["recovered_at"] is not None:
            recover = inc["recovered_at"] - inc["detected_at"]
        if inc["failure_type"] != FAILURES[failure][1]:
            failure += f" (seen as {inc['failure_type']})"
    return [failure, num(detect), num(recover), num(inc.get("downtime_s")), num(inc.get("cost"), 2),
            row["ai_source"] or "-", row["result"]]


def format_table(rows: list[dict]) -> str:
    """Plain ASCII table that is also valid Markdown (for docs/results.md)."""
    lines = [list(HEADERS), *(_cells(r) for r in rows)]
    widths = [max(len(line[i]) for line in lines) for i in range(len(HEADERS))]
    text = ["| " + " | ".join(c.ljust(w) for c, w in zip(line, widths)) + " |" for line in lines]
    text.insert(1, "|" + "|".join("-" * (w + 2) for w in widths) + "|")
    return "\n".join(text)


# ---------------------------------------------------------------- entry point

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="simulate.py", description="Break the shop on purpose")
    p.add_argument("failure", choices=[*FAILURES, "all"], help="what to break ('all' = one after another)")
    p.add_argument("--timeout", type=float, default=TIMEOUT_S, metavar="S",
                   help="only for 'all': max seconds per failure (default %(default)g)")
    p.add_argument("--config", help="path to config.yaml (default: repo config.yaml or $OMEGA_CONFIG)")
    args = p.parse_args(argv)

    cfg = config.load(args.config)
    lxd = LXD()
    try:
        store.init_db(cfg["db_path"])
        if args.failure == "all":
            rows = run_all(cfg, lxd, timeout=args.timeout)
            print("\n" + format_table(rows))
            return 0 if len(rows) == len(FAILURES) and all(r["result"] == "ok" for r in rows) else 1
        inject(args.failure, cfg, lxd)
    except SimulateError as e:
        print(f"{args.failure}: {e}", file=sys.stderr)
        return 1
    except sqlite3.OperationalError as e:
        print(f"cannot use {cfg['db_path']}: {e} (try sudo)", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("stopped", file=sys.stderr)
        return 1
    print(f"{args.failure}: injected into {FAILURES[args.failure][0]}, the watchdog should notice it soon")
    return 0


if __name__ == "__main__":
    sys.exit(main())
