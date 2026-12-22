"""T12: dashboard API (PLAN.md §10), with a temp DB filled with sample incidents."""
import pytest

from dashboard import app as dashboard_app
from dashboard.app import create_app

NOW = 10_000.0


def fill_sample_data(store):
    """Three incidents (two recovered, one needing a human), status, heartbeat, backups."""
    store.beat("watchdog", at=NOW - 1000)  # watchdog started 1000 s ago
    store.beat("watchdog", at=NOW - 2)     # and beat 2 s ago

    crash = store.open_incident("web", "crash", 9_106.0, injected_at=9_100.0,
                                first_bad_at=9_103.0, last_good_at=9_099.0)
    store.add_action(crash, "app_restart", True, at=9_107.0)
    store.close_incident(crash, 9_128.0, 28.0, 20.44)
    store.save_diagnosis(crash, {"what_happened": "shop process died", "likely_cause": "killed",
                                 "action_taken": "restarted the app", "prevention_tip": "watch memory",
                                 "severity": "medium"}, "template", at=9_130.0)

    deleted = store.open_incident("db", "deleted", 9_500.0, injected_at=9_490.0)
    store.close_incident(deleted, 9_560.0, 70.0, 51.1)

    frozen = store.open_incident("web", "freeze", 9_900.0, first_bad_at=9_897.0)
    store.mark_needs_human(frozen)

    store.set_status("web", "needs_human", "app frozen", at=NOW - 3)
    store.set_status("db", "healthy", "", at=NOW - 3)
    store.add_backup("db", "backups/db-1.tar.gz", 100, at=NOW - 300)
    store.add_backup("web", "backups/web-1.tar.gz", 100, at=NOW - 60)


@pytest.fixture
def client(cfg, db):
    fill_sample_data(db)
    app = create_app(cfg, clock=lambda: NOW)
    return app.test_client()


@pytest.fixture
def empty_client(cfg, db):
    return create_app(cfg, clock=lambda: NOW).test_client()


# ---------------------------------------------------------------- GET /

def test_index_serves_something(client):
    assert client.get("/").status_code == 200


# ---------------------------------------------------------------- GET /api/status

def test_status(client):
    body = client.get("/api/status").get_json()
    assert body["containers"]["web"] == {"state": "needs_human", "detail": "app frozen", "updated_at": NOW - 3}
    assert body["containers"]["db"]["state"] == "healthy"
    assert body["watchdog"] == {"alive": True, "last_beat": NOW - 2}
    assert body["last_failure"]["id"] == 3
    assert body["last_failure"]["failure_type"] == "freeze"
    assert body["last_failure"]["diagnosis"] is None
    assert body["backup_age_s"] == 300.0  # the oldest of the newest backups (db)


def test_status_watchdog_stale(cfg, db):
    db.beat("watchdog", at=NOW - 11)
    body = create_app(cfg, clock=lambda: NOW).test_client().get("/api/status").get_json()
    assert body["watchdog"] == {"alive": False, "last_beat": NOW - 11}


def test_status_on_an_empty_database(empty_client):
    body = empty_client.get("/api/status").get_json()
    assert set(body["containers"]) == {"web", "db"}
    assert body["containers"]["web"] == {"state": None, "detail": None, "updated_at": None}
    assert body["watchdog"] == {"alive": False, "last_beat": None}
    assert body["last_failure"] is None
    assert body["backup_age_s"] is None


def test_backup_age_is_null_while_a_container_has_no_backup(cfg, db):
    db.add_backup("web", "backups/web-1.tar.gz", 100, at=NOW - 60)
    body = create_app(cfg, clock=lambda: NOW).test_client().get("/api/status").get_json()
    assert body["backup_age_s"] is None


# ---------------------------------------------------------------- GET /api/incidents

def test_incidents_newest_first_with_diagnosis(client):
    body = client.get("/api/incidents").get_json()
    assert [i["id"] for i in body] == [3, 2, 1]
    assert [i["status"] for i in body] == ["needs_human", "recovered", "recovered"]
    assert body[2]["diagnosis"]["source"] == "template"
    assert body[2]["diagnosis"]["severity"] == "medium"
    assert body[2]["actions"][0]["action"] == "app_restart"
    assert body[1]["diagnosis"] is None


def test_incidents_limit(client):
    assert len(client.get("/api/incidents?limit=2").get_json()) == 2


@pytest.mark.parametrize("query, expected", [("limit=0", 1), ("limit=-5", 1), ("limit=abc", 3)])
def test_incidents_bad_limit_is_clamped_or_ignored(client, query, expected):
    resp = client.get("/api/incidents?" + query)
    assert resp.status_code == 200
    assert len(resp.get_json()) == expected


def test_incidents_empty(empty_client):
    assert empty_client.get("/api/incidents").get_json() == []


# ---------------------------------------------------------------- GET /api/summary

def test_summary(client):
    body = client.get("/api/summary").get_json()
    assert body["incidents"] == 3
    assert body["total_downtime_s"] == pytest.approx(98.0)  # 28 + 70
    assert body["total_cost"] == pytest.approx(71.54)       # 20.44 + 51.1
    assert body["availability_pct"] == pytest.approx(90.2)  # 1 - 98 / 1000
    assert body["by_type"]["crash"] == {"count": 1, "avg_recover_s": 22.0, "avg_detect_s": 6.0}
    assert body["by_type"]["deleted"]["avg_recover_s"] == 60.0
    assert body["by_type"]["freeze"]["avg_recover_s"] is None


def test_summary_empty(empty_client):
    body = empty_client.get("/api/summary").get_json()
    assert body["incidents"] == 0
    assert body["availability_pct"] is None
    assert body["by_type"] == {}


# ---------------------------------------------------------------- POST /api/simulate/<type>

@pytest.fixture
def popen_calls(monkeypatch):
    """Record subprocess.Popen calls instead of breaking anything."""
    calls = []
    monkeypatch.setattr(dashboard_app.subprocess, "Popen", lambda args, **kw: calls.append((args, kw)))
    return calls


@pytest.mark.parametrize("failure", ["crash", "leak", "freeze", "network", "delete"])
def test_simulate_starts_simulate_py(client, popen_calls, failure):
    resp = client.post(f"/api/simulate/{failure}")
    assert resp.status_code == 200
    assert resp.get_json() == {"ok": True}
    args, kw = popen_calls[0]
    assert args[1].endswith("simulate.py")
    assert args[2] == failure
    assert kw["cwd"] == dashboard_app.ROOT


@pytest.mark.parametrize("failure", ["all", "explode", "crash;rm"])
def test_simulate_rejects_unknown_types(client, popen_calls, failure):
    resp = client.post(f"/api/simulate/{failure}")
    assert resp.status_code == 400
    assert resp.get_json()["ok"] is False
    assert popen_calls == []


def test_simulate_only_from_localhost(client, popen_calls):
    resp = client.post("/api/simulate/crash", environ_base={"REMOTE_ADDR": "10.0.0.5"})
    assert resp.status_code == 403
    assert popen_calls == []


def test_simulate_needs_post(client, popen_calls):
    assert client.get("/api/simulate/crash").status_code == 405
    assert popen_calls == []
