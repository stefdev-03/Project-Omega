"""Layered health checks.

Owned by task T05 in TASKS.md. Contract: PLAN.md §4.

    from omega.checks import check, FailureTracker
    r = check("web", cfg, lxd)            # Result(ok, failure_type, detail)
    tracker = FailureTracker(cfg["fail_threshold"])
    if tracker.update("web", r):          # True once the failure is seen N checks in a row
        info = tracker.info("web")        # first_bad_at, last_good_at, detected_at, ...

Checks run in a fixed order and stop at the FIRST failure:
    1 exists -> "deleted"   2 Running -> "stopped"   3 ping -> "network"
    4 memory -> "memory"    5 TCP port -> "crash"    6 web /health -> "freeze"

Ping, TCP and HTTP run on the host, not through the LXD adapter. They live in a
`probes` object: `HostProbes` (real network, the default) or `FakeProbes`
(answers from FakeLXD state, for tests on any OS).

LXDError from `exists`/`state` is not caught: if LXD itself is broken we cannot
tell what is wrong with the container, so the caller (watchdog) should log it and
skip this round instead of starting a repair.
"""
from __future__ import annotations

import socket
import subprocess
import time
from dataclasses import dataclass
from urllib.parse import urlparse

import requests

from omega.lxd import LXDError

FAILURE_TYPES = ("deleted", "stopped", "network", "memory", "crash", "freeze")

PING_TIMEOUT_S = 1
TCP_TIMEOUT_S = 2
HTTP_TIMEOUT_S = 2


@dataclass(frozen=True)
class Result:
    ok: bool
    failure_type: str | None = None   # one of FAILURE_TYPES, None when ok
    detail: str = ""


OK = Result(True, None, "all checks passed")


# ---------------------------------------------------------------- probes

class HostProbes:
    """Real network probes, run from the host (Linux)."""

    def ping(self, ip: str) -> bool:
        try:
            proc = subprocess.run(["ping", "-c1", f"-W{PING_TIMEOUT_S}", ip],
                                  capture_output=True, timeout=PING_TIMEOUT_S + 2)
        except (OSError, subprocess.TimeoutExpired):
            return False
        return proc.returncode == 0

    def port_open(self, ip: str, port: int) -> bool:
        try:
            with socket.create_connection((ip, port), timeout=TCP_TIMEOUT_S):
                return True
        except OSError:
            return False

    def http_ok(self, url: str) -> bool:
        try:
            return requests.get(url, timeout=HTTP_TIMEOUT_S).status_code == 200
        except requests.RequestException:
            return False


class FakeProbes:
    """Probes that read FakeLXD state, so check() can be tested without a network.

    ping     : container Running and eth0 up
    port_open: ping ok and the app is running (a frozen app still accepts TCP)
    http_ok  : port open and the app is not frozen
    """

    def __init__(self, lxd, cfg: dict):
        self.lxd = lxd
        self.by_ip = {c["ip"]: name for name, c in cfg["containers"].items()}

    def _inst(self, ip):
        return self.lxd.instances.get(self.by_ip.get(ip))

    def ping(self, ip):
        i = self._inst(ip)
        return bool(i and i.status == "Running" and i.net_up)

    def port_open(self, ip, port):
        i = self._inst(ip)
        return self.ping(ip) and i.app_running

    def http_ok(self, url):
        ip = urlparse(url).hostname
        return self.port_open(ip, None) and not self._inst(ip).app_frozen


# ---------------------------------------------------------------- the check

def check(container: str, cfg: dict, lxd, probes=None) -> Result:
    """Run the PLAN §4 checks for one container and return the first failure."""
    probes = probes or HostProbes()
    c = cfg["containers"][container]
    ip, port = c["ip"], c["port"]

    if not lxd.exists(container):
        return Result(False, "deleted", f"{container} container not found")

    status = lxd.state(container)
    if status != "Running":
        return Result(False, "stopped", f"{container} is {status or 'missing'}")

    if not probes.ping(ip):
        return Result(False, "network", f"{container} ({ip}) does not answer ping")

    try:
        usage, limit = lxd.memory(container)
    except LXDError:
        usage, limit = 0, 0           # cannot read memory: skip this step, don't guess
    threshold = cfg.get("memory_threshold_pct", 85)
    if limit > 0 and usage * 100 >= limit * threshold:
        pct = usage * 100 / limit
        return Result(False, "memory", f"{container} memory at {pct:.0f}% (limit {threshold}%)")

    if not probes.port_open(ip, port):
        return Result(False, "crash", f"{container} port {port} closed ({c.get('app_service')} down)")

    url = c.get("health_url")
    if url and not probes.http_ok(url):
        return Result(False, "freeze", f"{container} {url} did not answer 200 in {HTTP_TIMEOUT_S}s")

    return OK


# ---------------------------------------------------------------- 2-in-a-row rule

@dataclass
class TrackInfo:
    streak: int = 0                    # failed checks in a row
    failure_type: str | None = None    # type seen in the latest failed check
    detail: str = ""
    first_bad_at: float | None = None  # first failed check of this streak
    detected_at: float | None = None   # when streak reached the threshold
    last_good_at: float | None = None  # last passing check (before first_bad_at while failing)


class FailureTracker:
    """Confirms a failure only after `threshold` failed checks in a row (PLAN §2 #10)."""

    def __init__(self, threshold: int = 2):
        self.threshold = max(1, int(threshold))
        self._info: dict[str, TrackInfo] = {}

    def info(self, container: str) -> TrackInfo:
        return self._info.setdefault(container, TrackInfo())

    def update(self, container: str, result: Result, now: float | None = None) -> bool:
        """Record one check result. Returns True while the failure is confirmed."""
        now = time.time() if now is None else now
        t = self.info(container)
        if result.ok:
            t.streak, t.failure_type, t.detail = 0, None, ""
            t.first_bad_at = t.detected_at = None
            t.last_good_at = now
            return False
        if t.streak == 0:
            t.first_bad_at = now
        t.streak += 1
        t.failure_type, t.detail = result.failure_type, result.detail
        if t.streak >= self.threshold and t.detected_at is None:
            t.detected_at = now
        return t.streak >= self.threshold

    def reset(self, container: str) -> None:
        """Forget the current streak (e.g. after a repair), keeping last_good_at."""
        t = self.info(container)
        self._info[container] = TrackInfo(last_good_at=t.last_good_at)
