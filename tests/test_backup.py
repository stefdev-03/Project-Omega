"""T07: backups (export, prune, restore, due)."""
from pathlib import Path

import pytest

from omega import backup, recovery
from omega.checks import FakeProbes, check
from omega.lxd import LXDError

T0 = 1_766_300_000.0


def test_backup_now_writes_file_and_row(db, cfg, lxd):
    row = backup.backup_now(lxd, "db", cfg, now=T0)
    path = Path(row["path"])
    assert path.exists() and path.parent == Path(cfg["backup"]["dir"])
    assert path.name.startswith("db-") and path.name.endswith(".tar.gz")
    assert row["container"] == "db" and row["created_at"] == T0
    assert row["size_bytes"] == path.stat().st_size > 0
    assert db.latest_backup("db")["id"] == row["id"]
    assert ("export", "db", str(path)) in lxd.calls


def test_backup_names_do_not_collide_within_a_second(db, cfg, lxd):
    a = backup.backup_now(lxd, "web", cfg, now=T0)
    b = backup.backup_now(lxd, "web", cfg, now=T0 + 0.5)
    assert a["path"] != b["path"]


def test_backup_now_prunes_to_keep(db, cfg, lxd):
    cfg["backup"]["keep"] = 3
    rows = [backup.backup_now(lxd, "db", cfg, now=T0 + i) for i in range(5)]
    kept = db.list_backups("db")
    assert [r["id"] for r in kept] == [r["id"] for r in rows[:1:-1]]  # newest 3, newest first
    for old in rows[:2]:
        assert not Path(old["path"]).exists()
    for new in rows[2:]:
        assert Path(new["path"]).exists()


def test_prune_is_per_container(db, cfg, lxd):
    cfg["backup"]["keep"] = 1
    backup.backup_now(lxd, "db", cfg, now=T0)
    backup.backup_now(lxd, "web", cfg, now=T0 + 1)
    backup.backup_now(lxd, "db", cfg, now=T0 + 2)
    assert len(db.list_backups("db")) == 1
    assert len(db.list_backups("web")) == 1


def test_prune_never_deletes_the_newest(db, cfg, lxd):
    backup.backup_now(lxd, "db", cfg, now=T0)
    assert backup.prune("db", 0) == []
    assert len(db.list_backups("db")) == 1


def test_prune_handles_missing_files(db, cfg, lxd):
    cfg["backup"]["keep"] = 5
    old = backup.backup_now(lxd, "db", cfg, now=T0)
    backup.backup_now(lxd, "db", cfg, now=T0 + 1)
    Path(old["path"]).unlink()
    assert backup.prune("db", 1) == [old["path"]]
    assert len(db.list_backups("db")) == 1


def test_failed_export_leaves_no_file_or_row(db, cfg, lxd):
    lxd.fail_ops.add("export")
    with pytest.raises(LXDError):
        backup.backup_now(lxd, "db", cfg, now=T0)
    assert db.latest_backup("db") is None
    backup_dir = Path(cfg["backup"]["dir"])
    assert not backup_dir.exists() or not any(backup_dir.iterdir())


def test_export_of_missing_container_raises(db, cfg, lxd):
    lxd.delete("db")
    with pytest.raises(LXDError):
        backup.backup_now(lxd, "db", cfg)
    assert db.latest_backup("db") is None


# ---------------------------------------------------------------- restore

def test_restore_latest_imports_and_starts(db, cfg, lxd):
    row = backup.backup_now(lxd, "db", cfg, now=T0)
    lxd.delete("db")
    assert backup.restore_latest(lxd, "db") == row["path"]
    assert lxd.state("db") == "Running"
    assert lxd.healthy("db")
    ops = [c[0] for c in lxd.calls]
    assert ops.index("import_") < ops.index("start")


def test_restore_uses_newest(db, cfg, lxd):
    backup.backup_now(lxd, "db", cfg, now=T0)
    newest = backup.backup_now(lxd, "db", cfg, now=T0 + 60)
    lxd.delete("db")
    assert backup.restore_latest(lxd, "db") == newest["path"]


def test_restore_skips_missing_newest_file(db, cfg, lxd):
    older = backup.backup_now(lxd, "db", cfg, now=T0)
    newest = backup.backup_now(lxd, "db", cfg, now=T0 + 60)
    Path(newest["path"]).unlink()
    lxd.delete("db")
    assert backup.restore_latest(lxd, "db") == older["path"]


def test_restore_refuses_if_container_exists(db, cfg, lxd):
    backup.backup_now(lxd, "db", cfg, now=T0)
    with pytest.raises(LXDError, match="still exists"):
        backup.restore_latest(lxd, "db")
    assert not any(c[0] in ("delete", "import_") for c in lxd.calls)


def test_restore_without_backups_raises(db, lxd):
    lxd.delete("db")
    with pytest.raises(LXDError, match="no backup"):
        backup.restore_latest(lxd, "db")


# ---------------------------------------------------------------- due / age

def test_due(db, cfg, lxd):
    assert backup.due("db", 600, now=T0)
    backup.backup_now(lxd, "db", cfg, now=T0)
    assert not backup.due("db", 600, now=T0 + 599)
    assert backup.due("db", 600, now=T0 + 600)
    assert backup.due("web", 600, now=T0 + 1)


def test_age(db, cfg, lxd):
    assert backup.age_s("db") is None
    backup.backup_now(lxd, "db", cfg, now=T0)
    assert backup.age_s("db", now=T0 + 42) == 42


def test_backup_now_loads_config_when_none_given(db, cfg, lxd, monkeypatch):
    monkeypatch.setattr(backup.config, "load", lambda: cfg)
    row = backup.backup_now(lxd, "db")
    assert Path(row["path"]).parent == Path(cfg["backup"]["dir"])


# ---------------------------------------------------------------- with T06

def test_recovery_heals_deleted_db_with_real_backup_module(db, cfg, lxd):
    """T06 + T07 together: db deleted -> restore_from_backup -> healthy again."""
    backup.backup_now(lxd, "db", cfg, now=T0)
    lxd.delete("db")
    probes = FakeProbes(lxd, cfg)
    assert check("db", cfg, lxd, probes=probes).failure_type == "deleted"
    iid = db.open_incident("db", "deleted")
    r = recovery.repair("db", "deleted", 1, incident_id=iid, cfg=cfg, lxd=lxd)
    assert r.ok, r.detail
    assert check("db", cfg, lxd, probes=probes).ok


def test_recovery_replaces_leaking_web_from_backup(db, cfg, lxd):
    """Memory ladder step 2 on a container that still exists."""
    backup.backup_now(lxd, "web", cfg, now=T0)
    lxd.fill_memory("web")
    iid = db.open_incident("web", "memory")
    r = recovery.repair("web", "memory", 2, incident_id=iid, cfg=cfg, lxd=lxd)
    assert r.ok, r.detail
    assert check("web", cfg, lxd, probes=FakeProbes(lxd, cfg)).ok
