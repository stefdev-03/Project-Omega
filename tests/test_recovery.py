"""T06: repair actions and the escalation ladder (PLAN §4)."""
import pytest

from omega import backup, recovery
from omega.checks import FakeProbes, check
from omega.recovery import LADDERS, ladder_step, repair


@pytest.fixture
def healthy(cfg, lxd):
    probes = FakeProbes(lxd, cfg)
    return lambda name: check(name, cfg, lxd, probes=probes).ok


@pytest.fixture
def with_backup(db, cfg, lxd, tmp_path, monkeypatch):
    """A db/web backup on disk plus a fake restore_latest (T07 is not merged yet)."""
    for name in ("db", "web"):
        path = tmp_path / "backups" / f"{name}-1.tar.gz"
        lxd.export(name, path)
        db.add_backup(name, str(path), path.stat().st_size)

    def restore_latest(lxd_, name):
        lxd_.import_(db.latest_backup(name)["path"])
        lxd_.start(name)

    monkeypatch.setattr(backup, "restore_latest", restore_latest, raising=False)


def fix(name, ftype, attempt, db, cfg, lxd, iid=None):
    iid = iid or db.open_incident(name, ftype)
    return iid, repair(name, ftype, attempt, incident_id=iid, cfg=cfg, lxd=lxd)


def actions(db, iid):
    return [(a["action"], a["ok"]) for a in db.get_incident(iid)["actions"]]


# ---------------------------------------------------------------- ladder table

def test_every_failure_type_has_a_ladder():
    from omega.checks import FAILURE_TYPES
    assert set(LADDERS) == set(FAILURE_TYPES)
    for steps in LADDERS.values():
        assert all(s in recovery.ACTIONS for s in steps)


@pytest.mark.parametrize("ftype, expected", [
    ("deleted", ["restore_from_backup"] * 3),
    ("stopped", ["container_start", "restore_from_backup", "restore_from_backup"]),
    ("network", ["net_up", "container_restart", "container_restart"]),
    ("memory", ["container_restart", "restore_from_backup", "restore_from_backup"]),
    ("crash", ["app_restart", "container_restart", "restore_from_backup"]),
    ("freeze", ["app_kill_restart", "container_restart", "restore_from_backup"]),
])
def test_ladder_steps(ftype, expected):
    assert [ladder_step(ftype, n) for n in (1, 2, 3)] == expected


# ---------------------------------------------------------------- first step heals each failure

def test_crash_app_restart(db, cfg, lxd, healthy):
    lxd.crash_app("web")
    iid, r = fix("web", "crash", 1, db, cfg, lxd)
    assert (r.action, r.ok, r.needs_human) == ("app_restart", True, False)
    assert ("exec", "web", "systemctl", "restart", "shop") in lxd.calls
    assert healthy("web")
    assert actions(db, iid) == [("app_restart", True)]


def test_crash_db_restarts_postgresql(db, cfg, lxd, healthy):
    lxd.crash_app("db")
    fix("db", "crash", 1, db, cfg, lxd)
    assert ("exec", "db", "systemctl", "restart", "postgresql") in lxd.calls
    assert healthy("db")


def test_freeze_kill_then_restart(db, cfg, lxd, healthy):
    lxd.freeze_app("web")
    _, r = fix("web", "freeze", 1, db, cfg, lxd)
    assert r.action == "app_kill_restart" and r.ok
    execs = [c for c in lxd.calls if c[0] == "exec"]
    assert execs == [("exec", "web", "systemctl", "kill", "-s", "KILL", "shop"),
                     ("exec", "web", "systemctl", "restart", "shop")]
    assert healthy("web")


def test_network_net_up(db, cfg, lxd, healthy):
    lxd.break_network("web")
    _, r = fix("web", "network", 1, db, cfg, lxd)
    assert r.action == "net_up" and r.ok
    assert healthy("web")


def test_stopped_container_start(db, cfg, lxd, healthy):
    lxd.stop("db")
    _, r = fix("db", "stopped", 1, db, cfg, lxd)
    assert r.action == "container_start" and r.ok
    assert healthy("db")


def test_memory_container_restart(db, cfg, lxd, healthy):
    lxd.fill_memory("web")
    _, r = fix("web", "memory", 1, db, cfg, lxd)
    assert r.action == "container_restart" and r.ok
    assert healthy("web")


def test_deleted_restore(db, cfg, lxd, healthy, with_backup):
    lxd.delete("db")
    iid, r = fix("db", "deleted", 1, db, cfg, lxd)
    assert r.action == "restore_from_backup" and r.ok
    assert healthy("db")
    assert actions(db, iid) == [("restore_from_backup", True)]


# ---------------------------------------------------------------- escalation

def test_network_escalates_to_container_restart(db, cfg, lxd, healthy):
    lxd.break_network("web")
    lxd.exec_results[("web", "ip", "link", "set", "eth0", "up")] = (1, "RTNETLINK: no")
    iid, r1 = fix("web", "network", 1, db, cfg, lxd)
    assert (r1.action, r1.ok) == ("net_up", False)
    assert not healthy("web")
    _, r2 = fix("web", "network", 2, db, cfg, lxd, iid)
    assert (r2.action, r2.ok) == ("container_restart", True)
    assert healthy("web")
    assert actions(db, iid) == [("net_up", False), ("container_restart", True)]


def test_crash_full_ladder_then_needs_human(db, cfg, lxd):
    """Nothing works (no backup, LXD refuses restart): 3 attempts, then needs_human."""
    lxd.crash_app("web")
    lxd.exec_results[("web", "systemctl", "restart", "shop")] = (1, "unit failed")
    lxd.fail_ops.add("restart")
    iid = db.open_incident("web", "crash")
    results = [repair("web", "crash", n, incident_id=iid, cfg=cfg, lxd=lxd) for n in (1, 2, 3, 4)]
    assert [(r.action, r.ok) for r in results[:3]] == [
        ("app_restart", False), ("container_restart", False), ("restore_from_backup", False)]
    assert results[3].needs_human and results[3].action is None
    inc = db.get_incident(iid)
    assert inc["status"] == "needs_human"
    assert len(inc["actions"]) == 3
    assert db.get_status()["web"]["state"] == "needs_human"


def test_max_attempts_from_config(db, cfg, lxd):
    cfg["max_attempts"] = 1
    iid, _ = fix("web", "crash", 1, db, cfg, lxd)
    _, r = fix("web", "crash", 2, db, cfg, lxd, iid)
    assert r.needs_human
    assert db.get_incident(iid)["status"] == "needs_human"


def test_restore_replaces_running_container(db, cfg, lxd, healthy, with_backup):
    """Memory ladder step 2: the container still exists, so it is deleted and re-imported."""
    lxd.fill_memory("web")
    _, r = fix("web", "memory", 2, db, cfg, lxd)
    assert r.action == "restore_from_backup" and r.ok
    names = [c[0] for c in lxd.calls]
    assert names.index("delete") < names.index("import_") < names.index("start")
    assert healthy("web")


# ---------------------------------------------------------------- restore safety

def test_restore_without_backup_never_deletes(db, cfg, lxd, monkeypatch):
    monkeypatch.setattr(backup, "restore_latest", lambda l, n: None, raising=False)
    _, r = fix("web", "memory", 2, db, cfg, lxd)
    assert not r.ok and "no backup" in r.detail
    assert lxd.exists("web")
    assert not any(c[0] == "delete" for c in lxd.calls)


def test_restore_with_missing_backup_file_never_deletes(db, cfg, lxd, tmp_path, monkeypatch):
    monkeypatch.setattr(backup, "restore_latest", lambda l, n: None, raising=False)
    db.add_backup("web", str(tmp_path / "gone.tar.gz"), 1)
    _, r = fix("web", "memory", 2, db, cfg, lxd)
    assert not r.ok
    assert lxd.exists("web")


def test_restore_before_t07_fails_cleanly(db, cfg, lxd, monkeypatch):
    monkeypatch.delattr(backup, "restore_latest", raising=False)
    lxd.delete("db")
    _, r = fix("db", "deleted", 1, db, cfg, lxd)
    assert not r.ok and "T07" in r.detail


def test_restore_error_is_caught(db, cfg, lxd, with_backup, monkeypatch):
    def broken(lxd_, name):
        raise RuntimeError("import exploded")
    monkeypatch.setattr(backup, "restore_latest", broken)
    lxd.delete("db")
    _, r = fix("db", "deleted", 1, db, cfg, lxd)
    assert not r.ok and "import exploded" in r.detail


# ---------------------------------------------------------------- actions never raise

@pytest.mark.parametrize("op, action", [("start", "container_start"), ("restart", "container_restart")])
def test_lxd_errors_become_failed_actions(db, cfg, lxd, op, action):
    lxd.fail_ops.add(op)
    ok, detail = recovery.ACTIONS[action](lxd, "web", cfg)
    assert not ok and "fake failure" in detail


def test_exec_detail_is_recorded(db, cfg, lxd):
    lxd.exec_results[("web", "systemctl", "restart", "shop")] = (5, "Job for shop.service failed")
    iid, r = fix("web", "crash", 1, db, cfg, lxd)
    assert "exit 5" in r.detail and "Job for shop.service failed" in r.detail
    assert "exit 5" in db.get_incident(iid)["actions"][0]["detail"]
