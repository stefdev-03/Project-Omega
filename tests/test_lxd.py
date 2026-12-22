import json
import subprocess

import pytest

from omega.checks import check
from omega.lxd import LXD, FakeLXD, LXDError, parse_size


@pytest.mark.parametrize("text,expected", [
    ("512MB", 512_000_000), ("512MiB", 512 * 1024**2), ("1GB", 10**9), ("2048", 2048), ("1.5GiB", int(1.5 * 1024**3)),
])
def test_parse_size(text, expected):
    assert parse_size(text) == expected


def test_parse_size_rejects_garbage():
    with pytest.raises(ValueError):
        parse_size("lots")


# ---------------------------------------------------------------- FakeLXD

def test_fake_starts_healthy(lxd):
    assert lxd.exists("web") and lxd.state("db") == "Running"
    assert lxd.healthy("web") and lxd.healthy("db")


def test_fake_crash_and_app_restart(lxd):
    lxd.crash_app("web")
    assert not lxd.healthy("web")
    assert lxd.exec("web", ["systemctl", "restart", "shop"]) == (0, "")
    assert lxd.healthy("web")


def test_fake_freeze_needs_kill_then_restart(lxd):
    lxd.freeze_app("web")
    lxd.exec("web", ["systemctl", "kill", "-s", "KILL", "shop"])
    assert not lxd.healthy("web")
    lxd.exec("web", ["systemctl", "restart", "shop"])
    assert lxd.healthy("web")


def test_fake_network(lxd):
    lxd.break_network("web")
    assert not lxd.healthy("web")
    lxd.exec("web", ["ip", "link", "set", "eth0", "up"])
    assert lxd.healthy("web")


def test_fake_memory_and_restart(lxd):
    lxd.fill_memory("web", 95)
    used, limit = lxd.memory("web")
    assert used / limit >= 0.95 and not lxd.healthy("web")
    lxd.restart("web")
    assert lxd.healthy("web")


def test_fake_stop_start(lxd):
    lxd.stop("db")
    assert lxd.state("db") == "Stopped"
    assert lxd.exec("db", ["true"])[0] == 1
    lxd.start("db")
    assert lxd.healthy("db")


def test_fake_export_delete_import(lxd, tmp_path):
    path = tmp_path / "bk" / "db.tar.gz"
    lxd.export("db", path)
    assert path.exists()
    lxd.delete("db")
    assert not lxd.exists("db") and lxd.state("db") is None
    with pytest.raises(LXDError):
        lxd.memory("db")
    lxd.import_(path)
    assert lxd.state("db") == "Stopped"
    lxd.start("db")
    assert lxd.healthy("db")
    with pytest.raises(LXDError):
        lxd.import_(path)            # already exists


def test_fake_fail_ops_and_calls(lxd):
    lxd.fail_ops.add("restart")
    with pytest.raises(LXDError):
        lxd.restart("web")
    assert ("restart", "web") in lxd.calls


def test_fake_forced_exec_result(lxd):
    lxd.exec_results[("web", "journalctl", "-n", "100")] = (0, "log line")
    assert lxd.exec("web", ["journalctl", "-n", "100"]) == (0, "log line")


# ---------------------------------------------------------------- real LXD (subprocess mocked)

class FakeRun:
    """Replaces subprocess.run: maps argument tuples to (returncode, stdout[, stderr])."""

    def __init__(self, table):
        self.table = table
        self.seen = []

    def __call__(self, args, **kw):
        self.seen.append(args)
        rc, out, *err = self.table.get(tuple(args[1:]), (1, ""))
        stderr = err[0] if err else ("" if rc == 0 else "error")
        return subprocess.CompletedProcess(args, rc, stdout=out, stderr=stderr)


def test_real_state_and_exists(monkeypatch):
    run = FakeRun({("query", "/1.0/instances/web/state"): (0, json.dumps({"status": "Running"})),
                   ("query", "/1.0/instances/db/state"): (1, "", "Error: Instance not found\n")})
    monkeypatch.setattr(subprocess, "run", run)
    lxd = LXD()
    assert lxd.state("web") == "Running" and lxd.exists("web")
    assert lxd.state("db") is None and not lxd.exists("db")
    with pytest.raises(LXDError, match="not found"):
        lxd.memory("db")


@pytest.mark.parametrize("stderr,missing", [
    ("Error: not found", True),
    ('Error: Failed fetching instance "db": Instance not found', True),
    ("Error: Get \"http://unix.socket/1.0\": dial unix /var/snap/lxd/common/lxd/unix.socket: connect: connection refused", False),
    ("Error: LXD unix socket not accessible: permission denied", False),
    ("Error: Storage pool not found", False),
    ("lxc: command not found", False),
    ("", False),
])
def test_real_only_not_found_means_missing(monkeypatch, stderr, missing):
    monkeypatch.setattr(subprocess, "run", FakeRun({("query", "/1.0/instances/db/state"): (1, "", stderr)}))
    if missing:
        assert LXD().state("db") is None and not LXD().exists("db")
    else:
        for call in (LXD().state, LXD().exists, LXD().memory):
            with pytest.raises(LXDError):
                call("db")


@pytest.mark.parametrize("stdout", ["", "not json", "null", "{}"])
def test_real_unusable_answer_is_an_error_not_missing(monkeypatch, stdout):
    monkeypatch.setattr(subprocess, "run", FakeRun({("query", "/1.0/instances/db/state"): (0, stdout)}))
    with pytest.raises(LXDError):
        LXD().exists("db")


def test_lxd_outage_is_not_a_deleted_container(monkeypatch, cfg):
    """T20: the health check must raise (watchdog skips the round), not report `deleted`."""
    monkeypatch.setattr(subprocess, "run", FakeRun({}))      # every lxc command fails
    with pytest.raises(LXDError):
        check("db", cfg, LXD())


def test_real_memory_uses_limit(monkeypatch):
    run = FakeRun({
        ("query", "/1.0/instances/web/state"): (0, json.dumps({"status": "Running", "memory": {"usage": 1000}})),
        ("config", "get", "web", "limits.memory"): (0, "512MB\n"),
    })
    monkeypatch.setattr(subprocess, "run", run)
    assert LXD().memory("web") == (1000, 512_000_000)


def test_real_exec_returns_code_and_output(monkeypatch):
    run = FakeRun({("exec", "web", "--", "false"): (1, "")})
    monkeypatch.setattr(subprocess, "run", run)
    rc, out = LXD().exec("web", ["false"])
    assert rc == 1 and "error" in out


def test_real_exec_timeout(monkeypatch):
    def boom(args, **kw):
        raise subprocess.TimeoutExpired(args, kw.get("timeout"))
    monkeypatch.setattr(subprocess, "run", boom)
    rc, out = LXD().exec("web", ["sleep", "99"], timeout=1)
    assert rc == 124 and "timed out" in out


def test_real_command_failure_raises(monkeypatch):
    monkeypatch.setattr(subprocess, "run", FakeRun({}))
    with pytest.raises(LXDError):
        LXD().start("web")


def test_real_commands_built_correctly(monkeypatch, tmp_path):
    ok = (0, "")
    path = str(tmp_path / "db.tar.gz")
    run = FakeRun({("restart", "web", "--force"): ok, ("export", "db", path, "--instance-only", "--compression", "gzip -1"): ok,
                   ("import", path): ok, ("delete", "db", "--force"): ok, ("stop", "web", "--force"): ok})
    monkeypatch.setattr(subprocess, "run", run)
    lxd = LXD()
    lxd.restart("web"); lxd.export("db", path); lxd.import_(path); lxd.delete("db"); lxd.stop("web")
    assert len(run.seen) == 5


def test_missing_lxc_binary():
    with pytest.raises(LXDError, match="not found"):
        LXD(binary="definitely-not-lxc-xyz").start("web")
