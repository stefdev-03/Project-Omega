"""T09: failure injection + chaos run, with FakeLXD, the real Watchdog and a fake clock."""
import runpy

import pytest

from omega import simulate, store
from omega.checks import FakeProbes, check
from omega.lxd import FakeLXD
from omega.simulate import SimulateError, format_table, inject, run_all
from omega.watchdog import Watchdog

T0 = 1_000_000.0


class ShopLXD(FakeLXD):
    """FakeLXD that also understands the commands simulate.py runs in the container."""

    def exec(self, name, cmd, timeout=10):
        code, out = super().exec(name, cmd, timeout)
        if code == 0 and cmd[:2] == ["pkill", "-9"]:
            self.crash_app(name)
        elif code == 0 and cmd[:2] == ["pkill", "-STOP"]:
            self.freeze_app(name)
        elif code == 0 and cmd[0] == "systemd-run":
            self.fill_memory(name, float(cmd[-1]))
        return code, out


class World:
    """Fake time in which the watchdog runs whenever simulate.py sleeps."""

    def __init__(self, cfg, lxd):
        self.t = T0
        self.watchdog_on = True
        self.wd = Watchdog(cfg, lxd, probes=FakeProbes(lxd, cfg), clock=self.clock,
                           sleep=self.advance, diagnose=self.diagnose, spawn=lambda fn: fn())
        self.wd.start()

    def clock(self):
        return self.t

    def advance(self, s):
        self.t += s

    def sleep(self, s):
        self.advance(s)
        if self.watchdog_on:
            self.wd.tick()

    @staticmethod
    def diagnose(incident_id):
        store.save_diagnosis(incident_id, dict.fromkeys(store.DIAGNOSIS_FIELDS, "x"), "template")


@pytest.fixture
def lxd():
    return ShopLXD()


@pytest.fixture
def world(db, cfg, lxd):
    return World(cfg, lxd)


def run(world, cfg, lxd, **kw):
    return run_all(cfg, lxd, clock=world.clock, sleep=world.sleep, **kw)


# ---------------------------------------------------------------- single failures

@pytest.mark.parametrize("command", list(simulate.FAILURES))
def test_each_failure_is_detected_as_the_expected_type(command, world, cfg, lxd):
    name, expected, _ = simulate.FAILURES[command]
    at = inject(command, cfg, lxd, world.clock)
    assert check(name, cfg, lxd, probes=FakeProbes(lxd, cfg)).failure_type == expected
    row = store.take_injection(name, expected)
    assert row["injected_at"] == at == T0


def test_leak_copies_the_script_and_aims_above_the_threshold(world, cfg, lxd):
    inject("leak", cfg, lxd, world.clock)
    copy, start = [c for c in lxd.calls if c[0] == "exec"][-2:]
    assert copy[-1] == simulate.LEAK_SCRIPT.read_text(encoding="utf-8")
    assert start[2] == "systemd-run" and start[-1] == "92"


def test_failed_injection_is_taken_back(world, cfg, lxd):
    lxd.exec_results[("web", "pkill", "-9", "-f", "shop/app.py")] = (1, "")
    with pytest.raises(SimulateError, match="is it running"):
        inject("crash", cfg, lxd, world.clock)
    assert store.take_injection("web") is None


def test_delete_refuses_without_a_backup(db, cfg, lxd):
    with pytest.raises(SimulateError, match="no backup"):
        inject("delete", cfg, lxd)
    assert lxd.exists("db")
    assert store.take_injection("db") is None


def test_delete_refuses_if_the_backup_file_is_gone(db, cfg, lxd, tmp_path):
    store.add_backup("db", str(tmp_path / "gone.tar.gz"), 1)
    with pytest.raises(SimulateError, match="no backup"):
        inject("delete", cfg, lxd)
    assert lxd.exists("db")


# ---------------------------------------------------------------- chaos run

def test_all_heals_every_failure(world, cfg, lxd):
    rows = run(world, cfg, lxd)
    assert [r["failure"] for r in rows] == ["crash", "leak", "freeze", "network", "delete"]
    assert [r["result"] for r in rows] == ["ok"] * 5
    assert [r["ai_source"] for r in rows] == ["template"] * 5
    for r in rows:
        assert r["incident"]["failure_type"] == simulate.FAILURES[r["failure"]][1]
        assert r["incident"]["injected_at"] is not None
    assert len({r["incident"]["id"] for r in rows}) == 5
    assert lxd.healthy("web") and lxd.healthy("db")
    assert "seen as" not in format_table(rows)


def test_all_stops_when_the_watchdog_is_not_running(world, cfg, lxd):
    world.wd.tick()                       # leaves 'healthy' rows behind
    world.advance(1)
    world.watchdog_on = False
    rows = run(world, cfg, lxd, timeout=20)
    assert [r["result"] for r in rows] == ["skipped: not healthy"]
    assert lxd.healthy("web")             # nothing was broken


def test_all_reports_needs_human_and_stops(world, cfg, lxd):
    lxd.exec_results[("web", "systemctl", "restart", "shop")] = (1, "nope")
    lxd.fail_ops |= {"restart", "import_"}
    rows = run(world, cfg, lxd, timeout=60)
    assert [r["result"] for r in rows] == ["needs human", "skipped: not healthy"]


def test_all_reports_an_undetected_failure(world, cfg, lxd, monkeypatch):
    monkeypatch.setitem(simulate.FAILURES, "crash", ("web", "crash", lambda *a: None))
    rows = run(world, cfg, lxd, timeout=10)
    assert rows[0]["result"] == "not detected"
    assert [r["result"] for r in rows[1:]] == ["ok"] * 4      # the rest still runs


# ---------------------------------------------------------------- table

def test_table():
    inc = {"failure_type": "crash", "injected_at": 100.0, "first_bad_at": 103.0, "detected_at": 106.0,
           "recovered_at": 128.0, "downtime_s": 28.0, "cost": 20.44}
    rows = [{"failure": "crash", "incident": inc, "ai_source": "ai", "result": "ok"},
            {"failure": "leak", "incident": {**inc, "recovered_at": None, "downtime_s": None, "cost": None},
             "ai_source": None, "result": "timeout"},
            {"failure": "delete", "incident": None, "ai_source": None, "result": "not detected"}]
    lines = [[c.strip() for c in line.strip("|").split("|")] for line in format_table(rows).splitlines()]
    assert lines[0] == list(simulate.HEADERS)
    assert lines[2] == ["crash", "6.0", "22.0", "28.0", "20.44", "ai", "ok"]
    assert lines[3] == ["leak (seen as crash)", "6.0", "-", "-", "-", "-", "timeout"]
    assert lines[4] == ["delete", "-", "-", "-", "-", "-", "not detected"]


# ---------------------------------------------------------------- entry point

@pytest.fixture
def cli(tmp_path, monkeypatch, lxd):
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("db_path: omega.db\n", encoding="utf-8")
    monkeypatch.setattr(simulate, "LXD", lambda: lxd)
    return lambda *args: simulate.main([*args, "--config", str(cfg_file)])


@pytest.mark.parametrize("args", [[], ["explode"], ["all", "--timeout", "soon"]])
def test_wrong_arguments(args):
    with pytest.raises(SystemExit) as e:
        simulate.main(args)
    assert e.value.code == 2


def test_main_single_failure(cli, lxd, capsys):
    assert cli("crash") == 0
    assert not lxd.healthy("web")
    assert store.take_injection("web", "crash") is not None
    assert "crash: injected into web" in capsys.readouterr().out


def test_main_reports_errors(cli, capsys):
    assert cli("delete") == 1
    assert "no backup" in capsys.readouterr().err


@pytest.mark.parametrize("results, code", [(["ok"] * 5, 0), (["ok"] * 4 + ["timeout"], 1), (["skipped"], 1)])
def test_main_all_exit_code(cli, monkeypatch, capsys, results, code):
    rows = [{"failure": f, "incident": None, "ai_source": None, "result": r}
            for f, r in zip(simulate.FAILURES, results)]
    monkeypatch.setattr(simulate, "run_all", lambda *a, **k: rows)
    assert cli("all") == code
    assert "| failure" in capsys.readouterr().out


# ---------------------------------------------------------------- leak.py

def test_leak_reads_used_memory(tmp_path):
    meminfo = tmp_path / "meminfo"
    meminfo.write_text("MemTotal:  500000 kB\nMemFree:  100000 kB\nHugePages_Total:  0\n")
    leak = runpy.run_path(str(simulate.LEAK_SCRIPT))
    assert leak["used_pct"](str(meminfo)) == pytest.approx(80.0)
