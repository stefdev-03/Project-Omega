"""T08: watchdog loop, end to end with FakeLXD + FakeProbes and a fake clock."""
import threading
import time
from pathlib import Path

import pytest

from omega import store, watchdog
from omega.checks import FakeProbes
from omega.lxd import FakeInstance, FakeLXD
from omega.watchdog import Watchdog, downtime_cost

T0 = 1_000_000.0


class Clock:
    """Fake time: sleep() just moves the clock forward."""

    def __init__(self, t=T0):
        self.t = t

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.t += s


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def diagnosed():
    return []


@pytest.fixture
def wd(db, cfg, lxd, clock, diagnosed):
    def diagnose(incident_id):
        diagnosed.append(incident_id)
        store.save_diagnosis(incident_id, {"what_happened": "x", "likely_cause": "y", "action_taken": "z",
                                           "prevention_tip": "t", "severity": "low"}, "template")

    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=diagnose, spawn=inline)
    w.start()
    return w


def inline(fn):
    """Run a backup export at once instead of in a thread."""
    fn()


def tick(w, clock, n=1):
    for _ in range(n):
        w.tick()
        clock.sleep(w.cfg["check_interval_s"])


def only_incident():
    incidents = store.list_incidents(10)
    assert len(incidents) == 1
    return incidents[0]


# ---------------------------------------------------------------- end to end

def test_crash_is_detected_healed_closed_and_diagnosed(wd, lxd, clock, cfg, diagnosed):
    tick(wd, clock)                                   # all healthy
    assert store.get_status()["web"]["state"] == "healthy"

    lxd.crash_app("web")
    lxd.exec_results[("web", "journalctl", "-n", "100", "--no-pager")] = (0, "shop.service: Main process exited")
    tick(wd, clock)                                   # 1st failed check: not an incident yet
    assert store.get_status()["web"]["state"] == "failing"
    assert store.list_incidents(10) == []

    tick(wd, clock)                                   # 2nd in a row: incident, repair, re-check
    inc = only_incident()
    assert inc["container"] == "web" and inc["failure_type"] == "crash"
    assert inc["status"] == "recovered"
    assert [a["action"] for a in inc["actions"]] == ["app_restart"]
    assert lxd.healthy("web")
    assert inc["recovered_at"] - inc["detected_at"] == pytest.approx(cfg["grace_period_s"])
    # no injection: downtime counts from the last good check
    assert inc["downtime_s"] == pytest.approx(inc["recovered_at"] - inc["last_good_at"])
    assert inc["cost"] == pytest.approx(inc["downtime_s"] * cfg["cost_per_second"], abs=0.01)
    assert inc["logs"] == "shop.service: Main process exited"
    assert diagnosed == [inc["id"]] and inc["diagnosis"]["source"] == "template"
    assert store.get_status()["web"]["state"] == "healthy"
    assert store.get_status()["db"]["state"] == "healthy"


def test_injection_is_linked_and_used_for_downtime(wd, lxd, clock, cfg):
    tick(wd, clock)
    store.record_injection("web", "freeze", at=clock())
    lxd.freeze_app("web")
    tick(wd, clock, 2)
    inc = only_incident()
    assert inc["failure_type"] == "freeze"
    assert inc["injected_at"] == pytest.approx(T0 + cfg["check_interval_s"])
    assert inc["downtime_s"] == pytest.approx(inc["recovered_at"] - inc["injected_at"])
    assert store.take_injection("web") is None        # consumed


def test_deleted_db_is_restored_from_the_start_backup(wd, lxd, clock):
    assert store.latest_backup("db") is not None      # taken in start()
    lxd.delete("db")
    tick(wd, clock, 2)
    inc = only_incident()
    assert (inc["container"], inc["failure_type"], inc["status"]) == ("db", "deleted", "recovered")
    assert [a["action"] for a in inc["actions"]] == ["restore_from_backup"]
    assert inc["logs"] is None                        # nothing to read from a deleted container
    assert lxd.healthy("db")


def test_network_down_on_web_uses_net_up(wd, lxd, clock):
    lxd.break_network("web")
    tick(wd, clock, 2)
    inc = only_incident()
    assert inc["failure_type"] == "network" and inc["status"] == "recovered"
    assert [a["action"] for a in inc["actions"]] == ["net_up"]


def test_escalates_then_needs_human_and_stops_touching(wd, lxd, clock, cfg, diagnosed):
    lxd.break_network("web")
    lxd.exec_results[("web", "ip", "link", "set", "eth0", "up")] = (1, "RTNETLINK answers: nope")
    lxd.fail_ops.add("restart")
    tick(wd, clock, 2)

    inc = only_incident()
    assert inc["status"] == "needs_human"
    assert [(a["action"], a["ok"]) for a in inc["actions"]] == [
        ("net_up", False), ("container_restart", False), ("container_restart", False)]
    assert len(inc["actions"]) == cfg["max_attempts"]
    assert store.get_status()["web"]["state"] == "needs_human"
    assert diagnosed == [inc["id"]]

    n_calls = len(lxd.calls)
    tick(wd, clock, 3)                                # still broken: no more repairs
    assert not any(c[0] in ("exec", "restart") for c in lxd.calls[n_calls:])
    assert store.get_status()["web"]["state"] == "needs_human"
    assert len(store.list_incidents(10)) == 1

    lxd.instances["web"].net_up = True                # a human fixed it
    tick(wd, clock)
    assert store.get_status()["web"]["state"] == "healthy"

    lxd.crash_app("web")                              # and the watchdog heals it again
    lxd.fail_ops.clear()
    tick(wd, clock, 2)
    assert store.list_incidents(1)[0]["status"] == "recovered"


def test_escalation_second_step_heals(wd, lxd, clock):
    lxd.break_network("web")
    lxd.exec_results[("web", "ip", "link", "set", "eth0", "up")] = (1, "nope")
    tick(wd, clock, 2)
    inc = only_incident()
    assert inc["status"] == "recovered"
    assert [(a["action"], a["ok"]) for a in inc["actions"]] == [("net_up", False), ("container_restart", True)]


def test_db_is_repaired_before_web(wd, lxd, clock):
    lxd.crash_app("web")
    lxd.crash_app("db")
    tick(wd, clock, 2)
    incidents = store.list_incidents(10)              # newest first
    assert [i["container"] for i in reversed(incidents)] == ["db", "web"]
    assert all(i["status"] == "recovered" for i in incidents)


# ---------------------------------------------------------------- robustness

def test_lxd_error_skips_the_round(wd, lxd, clock):
    lxd.fail_ops.add("exists")
    tick(wd, clock, 3)
    assert store.list_incidents(10) == []
    assert not any(c[0] in ("exec", "restart", "start", "delete") for c in lxd.calls)


def test_ai_errors_never_break_the_loop(db, cfg, lxd, clock):
    def boom(_):
        raise RuntimeError("no network")

    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=boom, spawn=inline)
    w.start()
    lxd.crash_app("web")
    tick(w, clock, 3)
    assert only_incident()["status"] == "recovered"


def test_no_ai_module_logs_and_continues(db, cfg, lxd, clock, monkeypatch, capsys):
    monkeypatch.delattr(watchdog.ai, "diagnose_async", raising=False)
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, spawn=inline)
    w.start()
    lxd.crash_app("web")
    tick(w, clock, 2)
    assert only_incident()["status"] == "recovered"
    assert "[AI]" in capsys.readouterr().out


def test_heartbeat_keeps_beating_during_the_grace_period(wd, lxd, clock):
    lxd.crash_app("web")
    tick(wd, clock)
    wd.tick()                                         # includes a 10 s grace wait
    hb = store.get_heartbeat()
    assert hb["ts"] == pytest.approx(clock())
    assert hb["started_at"] == pytest.approx(T0)


def test_heartbeat_keeps_beating_during_a_slow_restore(wd, lxd, clock, monkeypatch):
    monkeypatch.setattr(watchdog, "REPAIR_BEAT_S", 0.01)
    real_import, beaten = lxd.import_, []

    def slow_import(path):
        clock.sleep(30)                               # as long as a real import can take
        deadline = time.monotonic() + 5
        while store.get_heartbeat()["ts"] < clock() and time.monotonic() < deadline:
            time.sleep(0.01)
        beaten.append(store.get_heartbeat()["ts"] == clock())
        real_import(path)

    monkeypatch.setattr(lxd, "import_", slow_import)
    lxd.delete("db")
    tick(wd, clock, 2)
    assert beaten == [True]
    assert only_incident()["status"] == "recovered"
    assert not any(t.name == "repair-heartbeat" for t in threading.enumerate())


def test_log_line_format(capsys):
    watchdog.log("FAIL", "db container not found")
    out = capsys.readouterr().out
    assert out.endswith(" [FAIL] db container not found\n") and out[2] == ":" and out[5] == ":"


def test_downtime_cost_example():
    inc = {"injected_at": 100.0, "last_good_at": 90.0, "first_bad_at": 102.0, "detected_at": 105.0}
    assert downtime_cost(inc, 128.0, 0.73) == (28.0, 20.44)
    inc["injected_at"] = None
    assert downtime_cost(inc, 128.0, 0.73) == (38.0, 27.74)


# ---------------------------------------------------------------- backups

def test_start_backs_up_only_healthy_containers(db, cfg, clock):
    lxd = FakeLXD()
    lxd.crash_app("web")
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=lambda i: None,
                 spawn=inline)
    w.start()
    assert store.latest_backup("db") is not None
    assert store.latest_backup("web") is None


def test_periodic_backup_when_due(wd, lxd, clock, cfg):
    assert len(store.list_backups("db")) == 1
    tick(wd, clock)
    assert len(store.list_backups("db")) == 1         # not due yet
    clock.sleep(cfg["backup"]["interval_s"])
    tick(wd, clock)
    assert len(store.list_backups("db")) == 2


def test_no_backup_while_broken(wd, lxd, clock, cfg):
    clock.sleep(cfg["backup"]["interval_s"])          # both backups are due now
    lxd.crash_app("web")
    wd.tick()                                         # web's 1st failed check: no repair yet
    assert store.get_status()["web"]["state"] == "failing"
    assert len(store.list_backups("web")) == 1        # a broken web is not backed up
    assert len(store.list_backups("db")) == 2         # db is healthy and due


# ---------------------------------------------------------------- backups in the background (T21)

@pytest.fixture
def slow(wd, clock, cfg):
    """The watchdog with both start backups made, and a db export now running that has not ended.

    `slow[0]()` ends it.
    """
    pending = []
    wd.spawn = pending.append
    clock.sleep(cfg["backup"]["interval_s"])
    wd.tick()
    assert wd.backup_job.name == "db" and len(pending) == 1
    return pending


def test_checks_repairs_and_heartbeat_go_on_during_an_export(wd, lxd, clock, slow):
    lxd.crash_app("web")
    tick(wd, clock, 2)
    assert only_incident()["status"] == "recovered"
    assert store.get_heartbeat()["ts"] >= clock() - wd.cfg["check_interval_s"]
    assert len(slow) == 1                             # one export at a time: web has to wait
    assert len(store.list_backups("db")) == 1         # not recorded before it is complete


def test_export_is_recorded_when_done_with_its_start_time(wd, clock, slow):
    started = clock()
    tick(wd, clock, 5)
    slow[0]()
    tick(wd, clock)
    assert store.latest_backup("db")["created_at"] == pytest.approx(started)
    assert wd.backup_job.name == "web" and len(slow) == 2


def test_backup_is_thrown_away_if_the_container_broke_meanwhile(wd, lxd, clock, slow, cfg):
    lxd.crash_app("db")
    tick(wd, clock, 2)                                # detected and healed while exporting
    good = store.latest_backup("db")
    slow[0]()
    tick(wd, clock)
    assert store.latest_backup("db") == good
    assert len(list(Path(cfg["backup"]["dir"]).glob("db-*"))) == 1
    assert wd.backup_job.name == "db"                 # healthy again, so it tries again


def test_a_doubtful_backup_is_kept_if_it_is_the_only_one(db, cfg, lxd, clock):
    pending = []
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep,
                 diagnose=lambda i: None, spawn=pending.append)
    w.start()
    lxd.crash_app("db")
    w.tick()
    pending[0]()
    w.tick()
    assert store.latest_backup("db") is not None


def test_restore_waits_for_the_running_export(wd, lxd, clock, slow):
    ended_at = []

    def sleep(s):                                     # the export ends 5 s into the wait
        clock.sleep(s)
        if lxd.exists("db") is False and not ended_at and clock() >= deleted_at + 5:
            slow[0]()
            ended_at.append(len(lxd.calls))

    lxd.delete("db")
    deleted_at = clock()
    wd.sleep = sleep
    tick(wd, clock, 2)
    assert only_incident()["status"] == "recovered"
    assert ended_at and [c[0] for c in lxd.calls].index("import_") >= ended_at[0]
    assert lxd.healthy("db")


def test_restore_does_not_wait_forever(wd, lxd, clock, slow):
    lxd.delete("db")
    t = clock()
    tick(wd, clock, 2)
    assert only_incident()["status"] == "recovered"
    assert store.get_heartbeat()["ts"] == pytest.approx(clock(), abs=wd.cfg["check_interval_s"])
    assert clock() - t < watchdog.EXPORT_WAIT_S + 30


def test_failed_backup_is_retried_later_not_every_round(wd, lxd, clock, cfg):
    def exports():
        return [c for c in lxd.calls if c[:2] == ("export", "db")]

    lxd.fail_ops.add("export")
    clock.sleep(cfg["backup"]["interval_s"])
    before = len(exports())
    tick(wd, clock, 3)
    assert len(exports()) == before + 1
    lxd.fail_ops.clear()
    clock.sleep(watchdog.BACKUP_RETRY_S)
    tick(wd, clock)
    assert len(store.list_backups("db")) == 2


def test_default_export_runs_in_a_real_thread(db, cfg, lxd):
    release, threads = threading.Event(), []
    real_export = lxd.export

    def blocking_export(name, path):
        threads.append(threading.current_thread())
        assert release.wait(10)
        real_export(name, path)

    lxd.export = blocking_export
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), diagnose=lambda i: None)
    try:
        w.start()                                     # returns although the export is stuck
        w.tick()
        assert store.get_status()["web"]["state"] == "healthy"
        assert store.latest_backup("db") is None
    finally:
        release.set()
    w.finish_backups()
    assert store.latest_backup("db") and store.latest_backup("web")
    assert threading.current_thread() not in threads


# ---------------------------------------------------------------- VM start (T22)

@pytest.fixture
def boot(db, cfg, lxd, clock):
    """Starts a watchdog while web is in the given state, like right after a VM start."""
    def start(**web):
        for key, value in web.items():
            setattr(lxd.instances["web"], key, value)
        w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep,
                     diagnose=lambda i: None, spawn=inline)
        w.start()
        return w
    return start


@pytest.mark.parametrize("web", [{"status": "Stopped"}, {"net_up": False}, {"app_running": False},
                                 {"app_frozen": True}])
def test_no_incident_while_a_container_boots(boot, lxd, clock, web):
    w = boot(**web)
    tick(w, clock, 5)
    assert store.list_incidents(10) == []
    assert not any(c[0] in ("exec", "start", "restart") for c in lxd.calls)
    status = store.get_status()["web"]
    assert status["state"] == "recovering" and "booting" in status["detail"]

    lxd.instances["web"] = FakeInstance()             # done booting
    tick(w, clock)
    assert store.get_status()["web"]["state"] == "healthy"
    assert store.list_incidents(10) == []
    assert store.latest_backup("web") is not None     # the start backup is made once it is up


def test_after_the_first_good_check_failures_count_at_once(boot, lxd, clock):
    w = boot(net_up=False)
    tick(w, clock)
    lxd.instances["web"].net_up = True
    tick(w, clock)
    lxd.crash_app("web")                              # well within boot_wait_s
    tick(w, clock, 2)
    assert only_incident()["failure_type"] == "crash"


def test_boot_wait_has_a_limit(boot, lxd, clock, cfg):
    w = boot(net_up=False)
    clock.sleep(cfg["boot_wait_s"])
    tick(w, clock, 2)
    inc = only_incident()
    assert inc["failure_type"] == "network" and inc["status"] == "recovered"


def test_booting_web_does_not_delay_db(boot, lxd, clock):
    w = boot(net_up=False)
    lxd.crash_app("db")
    tick(w, clock, 2)
    assert only_incident()["container"] == "db"


def test_deleted_container_counts_even_during_boot(boot, lxd, clock):
    lxd.delete("db")
    w = boot()
    tick(w, clock, 2)
    assert only_incident()["failure_type"] == "deleted"


# ---------------------------------------------------------------- entry point

def test_main_once(tmp_path, monkeypatch, capsys):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("db_path: omega.db\nbackup: {dir: backups}\n", encoding="utf-8")
    fake = FakeLXD()
    monkeypatch.setattr(watchdog, "LXD", lambda: fake)
    monkeypatch.setattr(watchdog, "HostProbes", lambda: FakeProbes(fake, watchdog.config.load(cfg_file)))
    assert watchdog.main(["--config", str(cfg_file), "--once"]) == 0
    assert "[OK] watchdog started" in capsys.readouterr().out
    assert store.get_status()["web"]["state"] == "healthy"
    assert (tmp_path / "omega.db").exists()
    assert store.latest_backup("db") and store.latest_backup("web")   # --once waits for its backups
