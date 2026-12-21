"""Repair actions and the escalation ladder.

Owned by task T06 in TASKS.md. Contract: PLAN.md §4 and §2 row 9.

    from omega import recovery
    r = recovery.repair("web", "crash", attempt=1, incident_id=7, cfg=cfg, lxd=lxd)
    # r.action == "app_restart", r.ok == True; the watchdog waits grace_period_s and re-checks.

`attempt` counts repairs in this incident, starting at 1. Attempt N uses step N of
the ladder (the last step repeats if the ladder is shorter). After `max_attempts`
the incident becomes `needs_human` and nothing more is tried.

Every action returns (ok, detail) and never raises: `ok` means the command worked,
not that the container is healthy again. Only the re-check says that.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from omega import backup, store
from omega.lxd import LXDError

NET_IFACE = "eth0"


# ---------------------------------------------------------------- actions

def _exec_ok(lxd, name, cmd) -> tuple[bool, str]:
    code, out = lxd.exec(name, cmd, timeout=30)
    text = f"{' '.join(cmd)} -> exit {code}"
    if out.strip():
        text += f": {out.strip()[-200:]}"
    return code == 0, text


def app_restart(lxd, name, cfg) -> tuple[bool, str]:
    service = cfg["containers"][name]["app_service"]
    return _exec_ok(lxd, name, ["systemctl", "restart", service])


def app_kill_restart(lxd, name, cfg) -> tuple[bool, str]:
    """For a frozen (SIGSTOP) app: SIGKILL it, then start it again."""
    service = cfg["containers"][name]["app_service"]
    _, kill_text = _exec_ok(lxd, name, ["systemctl", "kill", "-s", "KILL", service])
    ok, restart_text = _exec_ok(lxd, name, ["systemctl", "restart", service])
    return ok, f"{kill_text}; {restart_text}"


def net_up(lxd, name, cfg) -> tuple[bool, str]:
    return _exec_ok(lxd, name, ["ip", "link", "set", NET_IFACE, "up"])


def container_start(lxd, name, cfg) -> tuple[bool, str]:
    try:
        lxd.start(name)
    except LXDError as e:
        return False, str(e)
    return True, f"started {name}"


def container_restart(lxd, name, cfg) -> tuple[bool, str]:
    try:
        lxd.restart(name)
    except LXDError as e:
        return False, str(e)
    return True, f"restarted {name}"


def restore_from_backup(lxd, name, cfg) -> tuple[bool, str]:
    """Replace the container with its newest backup.

    Checks that a backup file exists BEFORE deleting anything, then deletes the
    broken container if it is still there, then calls backup.restore_latest (T07),
    which imports the newest file and starts it.
    """
    restore_latest = getattr(backup, "restore_latest", None)
    if restore_latest is None:
        return False, "backup.restore_latest is not available yet (T07)"
    row = store.latest_backup(name)
    if not row or not Path(row["path"]).exists():
        return False, f"no backup file for {name}: not deleting anything"
    try:
        if lxd.exists(name):
            lxd.delete(name)
        restore_latest(lxd, name)
    except Exception as e:  # LXDError, missing file, T07 bugs: never crash the watchdog
        return False, f"restore failed: {e}"
    return True, f"restored {name} from {Path(row['path']).name}"


ACTIONS = {f.__name__: f for f in (app_restart, app_kill_restart, net_up, container_start,
                                   container_restart, restore_from_backup)}

# PLAN §4: failure type -> repair ladder
LADDERS: dict[str, list[str]] = {
    "deleted": ["restore_from_backup"],
    "stopped": ["container_start", "restore_from_backup"],
    "network": ["net_up", "container_restart"],
    "memory":  ["container_restart", "restore_from_backup"],
    "crash":   ["app_restart", "container_restart", "restore_from_backup"],
    "freeze":  ["app_kill_restart", "container_restart", "restore_from_backup"],
}


# ---------------------------------------------------------------- ladder

@dataclass(frozen=True)
class RepairResult:
    action: str | None       # action tried, None when we gave up
    ok: bool                 # the action's command worked
    needs_human: bool = False
    detail: str = ""


def ladder_step(failure_type: str, attempt: int) -> str:
    """Action for this attempt (1-based). The last step repeats."""
    ladder = LADDERS[failure_type]
    return ladder[min(max(attempt, 1), len(ladder)) - 1]


def repair(container: str, failure_type: str, attempt: int, *, incident_id: int,
           cfg: dict, lxd) -> RepairResult:
    """Run one ladder step for an open incident and record it with store.add_action."""
    max_attempts = int(cfg.get("max_attempts", 3))
    if attempt > max_attempts:
        detail = f"{max_attempts} repair attempts failed for {failure_type}"
        store.mark_needs_human(incident_id)
        store.set_status(container, "needs_human", detail)
        return RepairResult(None, False, needs_human=True, detail=detail)

    action = ladder_step(failure_type, attempt)
    ok, detail = ACTIONS[action](lxd, container, cfg)
    store.add_action(incident_id, action, ok, detail=detail)
    return RepairResult(action, ok, detail=detail)
