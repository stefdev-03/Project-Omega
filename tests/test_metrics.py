"""T11: metrics, with hand-calculated examples (PLAN.md §5)."""
import pytest

from omega import metrics

INC = {"injected_at": 100.0, "last_good_at": 99.0, "first_bad_at": 103.0,
       "detected_at": 106.0, "recovered_at": 128.0}


def test_simulated_failure():
    assert metrics.detect_time(INC) == 6.0         # 106 - 100
    assert metrics.recover_time(INC) == 22.0       # 128 - 106
    assert metrics.downtime(INC) == 28.0           # 128 - 100
    assert metrics.cost(28.0, 0.73) == 20.44


def test_real_failure_without_injection():
    inc = {**INC, "injected_at": None}
    assert metrics.detect_time(inc) == 3.0         # 106 - 103
    assert metrics.downtime(inc) == 29.0           # 128 - 99


def test_broken_since_the_watchdog_started():
    inc = {**INC, "injected_at": None, "last_good_at": None}
    assert metrics.downtime(inc) == 25.0           # 128 - 103


def test_time_zero_is_a_valid_time():
    assert metrics.downtime({**INC, "injected_at": 0.0}) == 128.0


def test_not_recovered_yet():
    inc = {**INC, "recovered_at": None}
    assert metrics.recover_time(inc) is None
    assert metrics.downtime(inc) is None
    assert metrics.downtime(inc, recovered_at=110.0) == 10.0
    assert metrics.recover_time(inc, recovered_at=110.0) == 4.0


@pytest.mark.parametrize("down, elapsed, expected", [
    (0, 100, 100.0),
    (28, 1000, 97.2),
    (150, 100, 0.0),       # both containers down at once can add up to more than the session
    (0, 0, None),
])
def test_availability(down, elapsed, expected):
    assert metrics.availability(down, elapsed) == (None if expected is None else pytest.approx(expected))


def recovered(db, start, end):
    i = db.open_incident("web", "crash", start + 6, injected_at=start)
    db.close_incident(i, end, end - start, metrics.cost(end - start, 0.73))


def test_summary(db):
    db.beat("watchdog", at=1000.0)
    recovered(db, 1100.0, 1128.0)
    recovered(db, 1200.0, 1222.0)
    s = metrics.summary(now=2000.0)
    assert s["incidents"] == 2
    assert s["total_downtime_s"] == 50.0
    assert s["total_cost"] == pytest.approx(36.5)              # 50 x 0.73
    assert s["availability_pct"] == 95.0                       # 1 - 50/1000
    assert s["by_type"]["crash"] == {"count": 2, "avg_detect_s": 6.0, "avg_recover_s": 19.0}


def test_availability_ignores_downtime_before_this_session(db):
    recovered(db, 500.0, 600.0)                                # an earlier session
    recovered(db, 990.0, 1010.0)                               # half of it before the start
    db.beat("watchdog", at=1000.0)
    s = metrics.summary(now=1100.0)
    assert s["total_downtime_s"] == 120.0
    assert s["availability_pct"] == 90.0                       # 1 - 10/100


def test_summary_without_watchdog(db):
    s = metrics.summary()
    assert s["incidents"] == 0 and s["availability_pct"] is None
