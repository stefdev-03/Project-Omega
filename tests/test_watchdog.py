"""T08: watchdog loop, end to end with FakeLXD + FakeProbes and a fake clock."""
import pytest

from omega import store, watchdog
from omega.checks import FakeProbes
from omega.lxd import FakeLXD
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

    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=diagnose)
    w.start()
    return w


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

    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=boom)
    w.start()
    lxd.crash_app("web")
    tick(w, clock, 3)
    assert only_incident()["status"] == "recovered"


def test_no_ai_module_logs_and_continues(db, cfg, lxd, clock, monkeypatch, capsys):
    monkeypatch.delattr(watchdog.ai, "diagnose_async", raising=False)
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep)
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
    w = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=clock, sleep=clock.sleep, diagnose=lambda i: None)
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
