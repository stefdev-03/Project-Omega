"""Watchdog main loop.

Owned by task T08 in TASKS.md. Contract: PLAN.md §2, §4, §5.

    python3 watchdog.py               # run forever (systemd: provision/omega-watchdog.service)
    python3 watchdog.py --once        # one round of checks, then exit
    python3 watchdog.py --config x.yaml

Every `check_interval_s`: heartbeat, then for each container in `repair_order`
(db before web): check -> on a confirmed failure open an incident, collect logs,
repair, wait the grace period, re-check, escalate if still broken, close the
incident with downtime + cost, then hand it to the AI (in the background).

One main loop on purpose (PLAN §2 #13): one container is repaired at a time.
The heartbeat keeps beating during a repair and its grace period, so the dashboard
does not report the watchdog as STALE meanwhile. Only the slow part of a
backup, the export, runs in a background thread; checks and repairs go on meanwhile.
"""
from __future__ import annotations

import argparse
import contextlib
import functools
import sys
import threading
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

from omega import ai, backup, config, metrics, recovery, store
from omega.checks import FailureTracker, HostProbes, Result, check
from omega.lxd import LXD, LXDError

# simulate.py may record the injection a little before the first failed check
# (e.g. a memory leak needs time to fill up). Older injections are ignored.
INJECTION_WINDOW_S = 120

# failures where the container is gone or not running, so `lxc exec` cannot read logs
NO_LOG_TYPES = ("deleted", "stopped")

# what a container that is still booting looks like; `deleted` and `memory` are never that
BOOT_TYPES = ("stopped", "network", "crash", "freeze")

REPAIR_BEAT_S = 2     # heartbeat interval while a repair command runs
BACKUP_RETRY_S = 60   # after a failed backup, wait this long before trying again
EXPORT_WAIT_S = 60    # a restore waits at most this long for a running export of the same container


@dataclass
class BackupJob:
    """One export running in the background."""
    name: str
    started_at: float
    done: threading.Event = field(default_factory=threading.Event)
    path: str | None = None
    error: Exception | None = None
    spoiled: bool = False    # the container failed a check while it was being exported


def in_thread(fn) -> None:
    threading.Thread(target=fn, name="backup-export", daemon=True).start()


def log(tag: str, msg: str, at: float | None = None) -> None:
    """Console line in the project doc's style: `14:09:03 [FAIL] db container not found`.

    ASCII only, so it prints on any console (journald, Windows cp1252).
    """
    stamp = time.strftime("%H:%M:%S", time.localtime(time.time() if at is None else at))
    print(f"{stamp} [{tag}] {msg}", flush=True)


def downtime_cost(incident: dict, recovered_at: float, cost_per_second: float) -> tuple[float, float]:
    """Downtime and cost of an incident per PLAN §5 (see metrics.py), rounded for storage."""
    down = metrics.downtime(incident, recovered_at)
    return round(down, 2), metrics.cost(down, cost_per_second)


class Watchdog:
    def __init__(self, cfg: dict, lxd, probes=None, clock=time.time, sleep=time.sleep, diagnose=None,
                 spawn=in_thread):
        self.cfg = cfg
        self.lxd = lxd
        self.probes = probes or HostProbes()
        self.clock = clock
        self.sleep = sleep
        if diagnose is None and hasattr(ai, "diagnose_async"):
            diagnose = functools.partial(ai.diagnose_async, cfg=cfg)   # same config, also with --config
        self.diagnose = diagnose
        self.tracker = FailureTracker(cfg.get("fail_threshold", 2))
        self.needs_human: set[str] = set()   # containers we stopped touching
        self.last_ok: dict[str, bool] = {}   # result of the latest check, for backups
        self.started_at: float | None = None
        self.booting: set[str] = set()       # not healthy yet since the watchdog started
        self.spawn = spawn                   # runs a backup export; tests pass their own
        self.backup_job: BackupJob | None = None
        self.backup_retry_at: dict[str, float] = {}

    # ------------------------------------------------------------ helpers

    def _log(self, tag, msg):
        log(tag, msg, at=self.clock())

    def _beat(self):
        store.beat("watchdog", at=self.clock())

    def _check(self, name: str) -> Result | None:
        """check(), or None if LXD itself failed (log it, skip, don't repair)."""
        try:
            r = check(name, self.cfg, self.lxd, probes=self.probes)
        except LXDError as e:
            self._log("FAIL", f"cannot check {name}: {e} (skipping this round)")
            self.last_ok[name] = False
            return None
        self.last_ok[name] = r.ok
        if r.ok:
            self.booting.discard(name)
        if not r.ok and self.backup_job and self.backup_job.name == name:
            self.backup_job.spoiled = True
        return r

    def _wait(self, seconds: float) -> None:
        """Sleep in 1 s steps, beating the heartbeat so the dashboard sees us alive."""
        end = self.clock() + seconds
        while (left := end - self.clock()) > 0:
            self.sleep(min(1.0, left))
            self._beat()

    @contextlib.contextmanager
    def _keep_beating(self):
        """Beat from a helper thread while the block runs: restoring a backup takes longer
        than the 10 s after which the dashboard says STALE. Every `lxc` call has a timeout,
        so a stuck repair cannot keep us looking alive forever."""
        stop = threading.Event()

        def beat():
            while not stop.wait(REPAIR_BEAT_S):
                try:
                    self._beat()
                except Exception as e:   # e.g. database locked: try again next time
                    self._log("FAIL", f"heartbeat failed: {e}")

        thread = threading.Thread(target=beat, name="repair-heartbeat", daemon=True)
        thread.start()
        try:
            yield
        finally:
            stop.set()
            thread.join()

    def _start_ai(self, incident_id: int) -> None:
        if self.diagnose is None:
            self._log("AI", f"incident {incident_id}: AI diagnosis skipped (omega.ai not ready, T10)")
            return
        try:
            self.diagnose(incident_id)   # T10's diagnose_async starts its own daemon thread
            self._log("AI", f"incident {incident_id}: diagnosis requested")
        except Exception as e:           # the AI must never break the watchdog
            self._log("AI", f"incident {incident_id}: diagnosis failed to start: {e}")

    def _collect_logs(self, name: str, failure_type: str) -> str | None:
        if failure_type in NO_LOG_TYPES:
            return None
        n = str(self.cfg.get("ai", {}).get("max_log_lines", 100))
        try:
            code, out = self.lxd.exec(name, ["journalctl", "-n", n, "--no-pager"], timeout=5)
        except Exception as e:
            return f"(could not collect logs: {e})"
        return out if code == 0 else f"(journalctl exit {code}) {out}"

    # ------------------------------------------------------------ backups

    def _backups(self) -> None:
        """Finish the running backup if it is done, then start the next one that is due.

        Only the export runs in the background, one at a time. Recording and pruning
        happen here in the main loop, so they never overlap with a restore.
        """
        self._collect_backup()
        for name in self.cfg["backup"].get("containers", []):
            if self.backup_job:
                return
            if self._backup_wanted(name):
                self._start_backup(name)
                self._collect_backup()

    def _backup_wanted(self, name: str) -> bool:
        """Due, and its latest check passed: a broken container must never push
        good backups out of the `keep` window."""
        return bool(self.last_ok.get(name)
                    and self.clock() >= self.backup_retry_at.get(name, 0.0)
                    and backup.due(name, self.cfg["backup"]["interval_s"], now=self.clock()))

    def _start_backup(self, name: str) -> None:
        job = self.backup_job = BackupJob(name, self.clock())

        def export():
            try:
                job.path = backup.export(self.lxd, name, self.cfg, job.started_at)
            except Exception as e:
                job.error = e
            finally:
                job.done.set()

        self.spawn(export)

    def _collect_backup(self) -> None:
        job = self.backup_job
        if job is None or not job.done.is_set():
            return
        self.backup_job = None
        try:
            if job.error:
                raise job.error
            # It broke during the export, so the file may be broken too. Keep it only if it is all we have.
            if job.spoiled and store.latest_backup(job.name):
                Path(job.path).unlink(missing_ok=True)
                self._log("FAIL", f"backup of {job.name} thrown away: it failed a check during the export")
                return
            row = backup.record(job.name, job.path, self.cfg, job.started_at)
        except Exception as e:
            self.backup_retry_at[job.name] = self.clock() + BACKUP_RETRY_S
            self._log("FAIL", f"backup of {job.name} failed: {e}")
            return
        self._log("OK", f"backup of {job.name} saved ({row['size_bytes'] / 1e6:.1f} MB)")

    def _wait_for_export(self, name: str) -> None:
        """Before `name` is deleted and restored: let its running export end (with a limit)."""
        job = self.backup_job
        if job is None or job.name != name:
            return
        end = self.clock() + EXPORT_WAIT_S
        while not job.done.is_set() and self.clock() < end:
            self._wait(1)
        self._collect_backup()

    def finish_backups(self) -> None:
        """Block until every backup that is due has been made (for --once)."""
        while self.backup_job:
            self.backup_job.done.wait()
            self._backups()

    # ------------------------------------------------------------ main steps

    def start(self) -> None:
        store.init_db(self.cfg["db_path"])
        store.reset_heartbeat("watchdog")
        self.started_at = self.clock()
        self.booting = set(self.cfg["repair_order"])
        self._beat()
        self._log("OK", f"watchdog started, checking {', '.join(self.cfg['repair_order'])} "
                        f"every {self.cfg['check_interval_s']}s")
        for name in self.cfg["backup"].get("containers", []):
            self._check(name)
        self._backups()

    def tick(self) -> None:
        self._beat()
        for name in self.cfg["repair_order"]:
            self._handle(name)
        self._backups()

    def _handle(self, name: str) -> None:
        r = self._check(name)
        if r is None:
            return

        if name in self.needs_human:
            if r.ok:   # someone fixed it: start watching it again
                self.needs_human.discard(name)
                self.tracker.update(name, r, now=self.clock())
                store.set_status(name, "healthy", r.detail, at=self.clock())
                self._log("OK", f"{name} is healthy again, watching it again")
            return

        if self._still_booting(name, r):
            store.set_status(name, "recovering", f"still booting: {r.detail}", at=self.clock())
            return

        confirmed = self.tracker.update(name, r, now=self.clock())
        if r.ok:
            store.set_status(name, "healthy", r.detail, at=self.clock())
            return
        if not confirmed:
            store.set_status(name, "failing", r.detail, at=self.clock())
            return
        self._incident(name)

    def _still_booting(self, name: str, r: Result) -> bool:
        """After a VM start the watchdog is up before the containers are: give each one
        `boot_wait_s` to pass its first check before its failures count."""
        if name not in self.booting:
            return False
        if r.failure_type in BOOT_TYPES and self.clock() - self.started_at < self.cfg.get("boot_wait_s", 60):
            return True
        self.booting.discard(name)
        return False

    def _incident(self, name: str) -> None:
        info = self.tracker.info(name)
        ftype = info.failure_type
        since = max(self.started_at or 0.0, (info.first_bad_at or self.clock()) - INJECTION_WINDOW_S)
        inj = store.take_injection(name, None, since=since)
        incident_id = store.open_incident(
            name, ftype, info.detected_at, first_bad_at=info.first_bad_at,
            last_good_at=info.last_good_at, injected_at=inj["injected_at"] if inj else None)
        store.set_status(name, "failing", info.detail, at=self.clock())
        self._log("FAIL", f"{info.detail} (incident {incident_id}, {ftype})")

        logs = self._collect_logs(name, ftype)
        if logs:
            store.set_logs(incident_id, logs)

        attempt = 1
        while True:
            if (attempt <= self.cfg.get("max_attempts", 3)
                    and recovery.ladder_step(ftype, attempt) == "restore_from_backup"):
                self._wait_for_export(name)
            with self._keep_beating():
                res = recovery.repair(name, ftype, attempt, incident_id=incident_id, cfg=self.cfg, lxd=self.lxd)
            if res.needs_human:
                self.needs_human.add(name)
                self._log("FAIL", f"{name}: {res.detail}, needs a human")
                self._start_ai(incident_id)
                return
            self._log("ACT", f"{name}: {res.action} ({'ok' if res.ok else 'failed'}) {res.detail}")
            store.set_status(name, "recovering", f"{res.action} (attempt {attempt})", at=self.clock())

            self._wait(self.cfg.get("grace_period_s", 10))
            after = self._check(name)
            if after is not None and after.ok:
                self._close(name, incident_id, after)
                return
            why = after.detail if after else "check failed"
            self._log("FAIL", f"{name} still broken after {res.action}: {why}")
            attempt += 1

    def _close(self, name: str, incident_id: int, result: Result) -> None:
        recovered_at = self.clock()
        incident = store.get_incident(incident_id)
        down, cost = downtime_cost(incident, recovered_at, self.cfg.get("cost_per_second", 0.73))
        store.close_incident(incident_id, recovered_at, down, cost)
        self.tracker.update(name, result, now=recovered_at)
        store.set_status(name, "healthy", result.detail, at=recovered_at)
        self._log("OK", f"{name} recovered in {recovered_at - incident['detected_at']:.1f}s "
                        f"(incident {incident_id})")
        self._log("COST", f"{name} downtime {down:.1f}s x {self.cfg.get('cost_per_second', 0.73)} = {cost:.2f}")
        self._start_ai(incident_id)


# ---------------------------------------------------------------- entry point

def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="watchdog.py", description="Omega self-healing watchdog")
    p.add_argument("--config", help="path to config.yaml (default: repo config.yaml or $OMEGA_CONFIG)")
    p.add_argument("--once", action="store_true", help="run one round of checks and exit")
    args = p.parse_args(argv)

    cfg = config.load(args.config)
    wd = Watchdog(cfg, LXD())
    try:
        wd.start()
        if args.once:
            wd.tick()
            wd.finish_backups()
            return 0
        interval = cfg["check_interval_s"]
        while True:
            t0 = time.time()
            try:
                wd.tick()
            except Exception:   # keep going; systemd would restart us anyway
                log("FAIL", "unexpected error in the watchdog loop:\n" + traceback.format_exc())
            time.sleep(max(0.0, interval - (time.time() - t0)))
    except KeyboardInterrupt:
        log("OK", "watchdog stopped")
        return 0


if __name__ == "__main__":
    sys.exit(main())
