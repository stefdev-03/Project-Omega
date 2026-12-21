import threading

import pytest


def test_incident_lifecycle(db):
    iid = db.open_incident("db", "deleted", 100.0, first_bad_at=97.0, last_good_at=94.0)
    db.add_action(iid, "restore_from_backup", True, at=101.0)
    db.close_incident(iid, recovered_at=128.0, downtime_s=34.0, cost=24.82)
    inc = db.get_incident(iid)
    assert inc["status"] == "recovered"
    assert inc["actions"] == [{"action": "restore_from_backup", "ok": True, "at": 101.0}]
    assert inc["downtime_s"] == 34.0
    assert db.open_incidents() == []


def test_open_incident_rejects_unknown_type(db):
    with pytest.raises(ValueError):
        db.open_incident("web", "aliens")


def test_needs_human_stays_open(db):
    iid = db.open_incident("web", "crash")
    db.mark_needs_human(iid)
    assert [i["id"] for i in db.open_incidents("web")] == [iid]
    assert db.open_incidents("db") == []


def test_add_action_to_missing_incident(db):
    with pytest.raises(KeyError):
        db.add_action(999, "x", True)


def test_list_incidents_newest_first_with_diagnosis(db):
    a = db.open_incident("web", "crash", 1.0)
    b = db.open_incident("web", "freeze", 2.0)
    diag = {"what_happened": "w", "likely_cause": "c", "action_taken": "a",
            "prevention_tip": "p", "severity": "high"}
    db.save_diagnosis(b, diag, "template")
    rows = db.list_incidents(10)
    assert [r["id"] for r in rows] == [b, a]
    assert rows[0]["diagnosis"]["source"] == "template"
    assert rows[0]["diagnosis"]["severity"] == "high"
    assert rows[1]["diagnosis"] is None
    assert db.list_incidents(1)[0]["id"] == b


def test_list_incidents_empty(db):
    assert db.list_incidents() == []


def test_save_diagnosis_validates_and_overwrites(db):
    iid = db.open_incident("web", "crash")
    with pytest.raises(ValueError):
        db.save_diagnosis(iid, {"what_happened": "x"}, "ai")
    d = {"what_happened": "1", "likely_cause": "2", "action_taken": "3", "prevention_tip": "4", "severity": "low"}
    db.save_diagnosis(iid, d, "template")
    db.save_diagnosis(iid, {**d, "what_happened": "new"}, "ai")
    got = db.get_diagnosis(iid)
    assert got["what_happened"] == "new" and got["source"] == "ai"


def test_injections_are_consumed_once(db):
    db.record_injection("web", "crash", at=10.0)
    db.record_injection("web", "crash", at=20.0)
    assert db.take_injection("web", "crash", since=15.0)["injected_at"] == 20.0
    assert db.take_injection("web", "crash", since=15.0) is None
    assert db.take_injection("web", None, since=0)["injected_at"] == 10.0
    assert db.take_injection("db", None) is None


def test_status_and_heartbeat(db):
    db.set_status("web", "healthy", "ok", at=5.0)
    db.set_status("web", "failing", "port closed", at=6.0)
    assert db.get_status() == {"web": {"state": "failing", "detail": "port closed", "updated_at": 6.0}}
    with pytest.raises(ValueError):
        db.set_status("web", "on fire")
    db.beat(at=100.0)
    db.beat(at=103.0)
    assert db.get_heartbeat() == {"component": "watchdog", "ts": 103.0, "started_at": 100.0}
    db.reset_heartbeat()
    assert db.get_heartbeat() is None


def test_backups(db):
    assert db.latest_backup("db") is None
    db.add_backup("db", "/b/1.tar.gz", 10, at=1.0)
    newest = db.add_backup("db", "/b/2.tar.gz", 20, at=2.0)
    db.add_backup("web", "/b/w.tar.gz", 5, at=3.0)
    assert db.latest_backup("db")["path"] == "/b/2.tar.gz"
    assert [b["path"] for b in db.list_backups("db")] == ["/b/2.tar.gz", "/b/1.tar.gz"]
    db.delete_backup(newest)
    assert db.latest_backup("db")["path"] == "/b/1.tar.gz"


def test_summary(db):
    a = db.open_incident("db", "deleted", 110.0, injected_at=100.0)
    db.close_incident(a, recovered_at=128.0, downtime_s=28.0, cost=20.44)
    b = db.open_incident("web", "crash", 204.0, first_bad_at=201.0)
    db.close_incident(b, recovered_at=208.0, downtime_s=7.0, cost=5.11)
    db.open_incident("web", "crash", 300.0)            # still open: no downtime yet
    s = db.summary()
    assert s["incidents"] == 3
    assert s["total_downtime_s"] == pytest.approx(35.0)
    assert s["total_cost"] == pytest.approx(25.55)
    assert s["by_type"]["deleted"] == {"count": 1, "avg_recover_s": 18.0, "avg_detect_s": 10.0}
    assert s["by_type"]["crash"]["count"] == 2
    assert s["by_type"]["crash"]["avg_recover_s"] == pytest.approx(4.0)


def test_store_usable_from_other_threads(db):
    errors = []

    def worker(n):
        try:
            for _ in range(20):
                db.add_action(iid, f"t{n}", True)
        except Exception as e:  # pragma: no cover
            errors.append(e)

    iid = db.open_incident("web", "crash")
    threads = [threading.Thread(target=worker, args=(n,)) for n in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert len(db.get_incident(iid)["actions"]) == 60


def test_calls_before_init_fail(monkeypatch):
    from omega import store
    monkeypatch.setattr(store, "_db_path", None)
    with pytest.raises(RuntimeError):
        store.get_status()
