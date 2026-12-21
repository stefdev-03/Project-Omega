"""T05: layered health checks (PLAN §4) and the 2-in-a-row rule."""
import socket

import pytest
import requests

from omega import checks
from omega.checks import FailureTracker, FakeProbes, HostProbes, Result, check
from omega.lxd import LXDError


@pytest.fixture
def probes(lxd, cfg):
    return FakeProbes(lxd, cfg)


def run(name, cfg, lxd, probes):
    return check(name, cfg, lxd, probes=probes)


# ---------------------------------------------------------------- each failure type

@pytest.mark.parametrize("name", ["db", "web"])
def test_healthy_container_passes(name, cfg, lxd, probes):
    r = run(name, cfg, lxd, probes)
    assert r.ok and r.failure_type is None


def test_deleted(cfg, lxd, probes):
    lxd.delete("db")
    r = run("db", cfg, lxd, probes)
    assert (r.ok, r.failure_type) == (False, "deleted")
    assert "not found" in r.detail


def test_stopped(cfg, lxd, probes):
    lxd.stop("web")
    assert run("web", cfg, lxd, probes).failure_type == "stopped"


def test_network(cfg, lxd, probes):
    lxd.break_network("web")
    assert run("web", cfg, lxd, probes).failure_type == "network"


def test_memory(cfg, lxd, probes):
    lxd.fill_memory("web", pct=90)
    r = run("web", cfg, lxd, probes)
    assert r.failure_type == "memory"
    assert "90%" in r.detail


def test_memory_just_below_threshold_passes(cfg, lxd, probes):
    lxd.fill_memory("web", pct=84)
    assert run("web", cfg, lxd, probes).ok


def test_memory_threshold_comes_from_config(cfg, lxd, probes):
    cfg["memory_threshold_pct"] = 50
    lxd.fill_memory("web", pct=60)
    assert run("web", cfg, lxd, probes).failure_type == "memory"


def test_memory_read_error_is_skipped(cfg, lxd, probes):
    lxd.fail_ops.add("memory")
    assert run("web", cfg, lxd, probes).ok


@pytest.mark.parametrize("name", ["db", "web"])
def test_crash(name, cfg, lxd, probes):
    lxd.crash_app(name)
    r = run(name, cfg, lxd, probes)
    assert r.failure_type == "crash"
    assert str(cfg["containers"][name]["port"]) in r.detail


def test_freeze_web(cfg, lxd, probes):
    lxd.freeze_app("web")
    assert run("web", cfg, lxd, probes).failure_type == "freeze"


def test_db_has_no_http_check(cfg, lxd, probes):
    """db has health_url: null, so a frozen postgres is not detected as freeze."""
    lxd.freeze_app("db")
    assert run("db", cfg, lxd, probes).ok


def test_after_repair_check_passes_again(cfg, lxd, probes):
    lxd.crash_app("web")
    assert not run("web", cfg, lxd, probes).ok
    lxd.exec("web", ["systemctl", "restart", "shop"])
    assert run("web", cfg, lxd, probes).ok


# ---------------------------------------------------------------- order rules

def test_network_down_reports_network_not_crash(cfg, lxd, probes):
    lxd.break_network("web")
    lxd.crash_app("web")
    assert run("web", cfg, lxd, probes).failure_type == "network"


def test_stopped_wins_over_everything_after_it(cfg, lxd, probes):
    lxd.fill_memory("web")
    lxd.freeze_app("web")
    lxd.stop("web")
    assert run("web", cfg, lxd, probes).failure_type == "stopped"


def test_memory_reported_before_crash(cfg, lxd, probes):
    lxd.fill_memory("web")
    lxd.crash_app("web")
    assert run("web", cfg, lxd, probes).failure_type == "memory"


def test_frozen_app_passes_port_check_and_fails_http(cfg, lxd, probes):
    lxd.freeze_app("web")
    ip, port = cfg["containers"]["web"]["ip"], cfg["containers"]["web"]["port"]
    assert probes.port_open(ip, port)
    assert not probes.http_ok(cfg["containers"]["web"]["health_url"])


def test_deleted_stops_before_other_lxd_calls(cfg, lxd, probes):
    lxd.delete("db")
    lxd.calls.clear()
    run("db", cfg, lxd, probes)
    assert lxd.calls == [("exists", "db")]


def test_one_container_failing_does_not_affect_the_other(cfg, lxd, probes):
    lxd.crash_app("db")
    assert run("web", cfg, lxd, probes).ok


def test_lxd_error_propagates(cfg, lxd, probes):
    lxd.fail_ops.add("exists")
    with pytest.raises(LXDError):
        run("web", cfg, lxd, probes)


# ---------------------------------------------------------------- FailureTracker

BAD = Result(False, "crash", "port closed")
GOOD = Result(True)


def test_tracker_needs_two_in_a_row():
    t = FailureTracker(2)
    assert t.update("web", GOOD, now=100) is False
    assert t.update("web", BAD, now=103) is False
    assert t.update("web", BAD, now=106) is True
    info = t.info("web")
    assert (info.streak, info.failure_type) == (2, "crash")
    assert (info.last_good_at, info.first_bad_at, info.detected_at) == (100, 103, 106)


def test_tracker_single_blip_is_ignored():
    t = FailureTracker(2)
    t.update("web", GOOD, now=100)
    assert t.update("web", BAD, now=103) is False
    assert t.update("web", GOOD, now=106) is False
    assert t.update("web", BAD, now=109) is False
    info = t.info("web")
    assert (info.streak, info.last_good_at, info.first_bad_at) == (1, 106, 109)


def test_tracker_detected_at_is_not_moved_by_later_failures():
    t = FailureTracker(2)
    for now in (1, 2, 3, 4):
        t.update("db", BAD, now=now)
    info = t.info("db")
    assert (info.streak, info.first_bad_at, info.detected_at) == (4, 1, 2)


def test_tracker_keeps_latest_failure_type():
    t = FailureTracker(2)
    t.update("web", Result(False, "network", "x"), now=1)
    assert t.update("web", Result(False, "crash", "y"), now=2) is True
    assert t.info("web").failure_type == "crash"


def test_tracker_recovery_clears_streak():
    t = FailureTracker(2)
    t.update("web", BAD, now=1)
    t.update("web", BAD, now=2)
    t.update("web", GOOD, now=20)
    info = t.info("web")
    assert (info.streak, info.first_bad_at, info.detected_at, info.last_good_at) == (0, None, None, 20)


def test_tracker_containers_are_independent():
    t = FailureTracker(2)
    t.update("db", BAD, now=1)
    t.update("web", BAD, now=2)
    assert t.update("db", BAD, now=3) is True
    assert t.info("web").streak == 1


def test_tracker_threshold_one():
    assert FailureTracker(1).update("web", BAD, now=1) is True


def test_tracker_reset_keeps_last_good():
    t = FailureTracker(2)
    t.update("web", GOOD, now=5)
    t.update("web", BAD, now=6)
    t.update("web", BAD, now=7)
    t.reset("web")
    info = t.info("web")
    assert (info.streak, info.detected_at, info.last_good_at) == (0, None, 5)


def test_tracker_default_time_is_now():
    t = FailureTracker(2)
    t.update("web", BAD)
    assert t.info("web").first_bad_at > 1_600_000_000


# ---------------------------------------------------------------- HostProbes (real code, local only)

def test_host_port_open_and_closed():
    srv = socket.socket()
    srv.bind(("127.0.0.1", 0))
    srv.listen(1)
    port = srv.getsockname()[1]
    try:
        assert HostProbes().port_open("127.0.0.1", port)
    finally:
        srv.close()
    assert not HostProbes().port_open("127.0.0.1", port)


def test_host_http_ok(monkeypatch):
    class Resp:
        def __init__(self, code): self.status_code = code

    monkeypatch.setattr(checks.requests, "get", lambda url, timeout: Resp(200))
    assert HostProbes().http_ok("http://x/health")
    monkeypatch.setattr(checks.requests, "get", lambda url, timeout: Resp(503))
    assert not HostProbes().http_ok("http://x/health")

    def boom(url, timeout):
        raise requests.Timeout("slow")
    monkeypatch.setattr(checks.requests, "get", boom)
    assert not HostProbes().http_ok("http://x/health")


def test_host_ping_uses_one_packet_one_second(monkeypatch):
    seen = {}

    class Proc:
        returncode = 0

    def fake_run(cmd, **kw):
        seen["cmd"] = cmd
        return Proc()

    monkeypatch.setattr(checks.subprocess, "run", fake_run)
    assert HostProbes().ping("10.10.10.10")
    assert seen["cmd"] == ["ping", "-c1", "-W1", "10.10.10.10"]

    def missing(cmd, **kw):
        raise FileNotFoundError("ping")
    monkeypatch.setattr(checks.subprocess, "run", missing)
    assert not HostProbes().ping("10.10.10.10")


def test_check_defaults_to_host_probes(cfg, lxd, monkeypatch):
    monkeypatch.setattr(HostProbes, "ping", lambda self, ip: False)
    assert check("web", cfg, lxd).failure_type == "network"
