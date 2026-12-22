"""LXD adapter (contract: PLAN.md §9).

`LXD` talks to the real LXD through the `lxc` CLI. `FakeLXD` has the same
methods with in-memory state, so every other module can be unit tested on any
OS. Nothing outside this file may call `lxc`.
"""
from __future__ import annotations

import json
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path


class LXDError(RuntimeError):
    """An `lxc` command failed (or a FakeLXD operation was told to fail)."""


_UNITS = {"": 1, "B": 1,
          "KB": 1000, "MB": 1000**2, "GB": 1000**3, "TB": 1000**4,
          "KIB": 1024, "MIB": 1024**2, "GIB": 1024**3, "TIB": 1024**4}


def parse_size(text: str) -> int:
    """'512MB' -> 512000000, '1GiB' -> 1073741824, '2048' -> 2048."""
    m = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]*)\s*", text or "")
    if not m or m.group(2).upper() not in _UNITS:
        raise ValueError(f"cannot parse size {text!r}")
    return int(float(m.group(1)) * _UNITS[m.group(2).upper()])


# ---------------------------------------------------------------- real LXD

# "Error: Instance not found" or "Error: not found", but not "Storage pool not found"
# or "lxc: command not found": those say nothing about the container.
_NOT_FOUND = re.compile(r"(?:^|:\s*)(?:instance\s+)?not found\.?$", re.IGNORECASE)


class LXD:
    def __init__(self, binary: str = "lxc"):
        self.binary = binary

    def _run(self, args: list[str], timeout: float = 30, check: bool = True) -> subprocess.CompletedProcess:
        try:
            proc = subprocess.run([self.binary, *args], capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired as e:
            raise LXDError(f"lxc {' '.join(args)} timed out after {timeout}s") from e
        except FileNotFoundError as e:
            raise LXDError(f"'{self.binary}' not found: is LXD installed?") from e
        if check and proc.returncode != 0:
            raise LXDError(f"lxc {' '.join(args)} failed: {(proc.stderr or proc.stdout).strip()}")
        return proc

    def _query(self, path: str) -> dict | None:
        """GET a path from the LXD API. None only if LXD says the instance is not there."""
        proc = self._run(["query", path], check=False)
        if proc.returncode != 0:
            message = (proc.stderr or proc.stdout or "").strip()
            if _NOT_FOUND.search(message):
                return None
            raise LXDError(f"lxc query {path} failed: {message or f'exit {proc.returncode}'}")
        try:
            data = json.loads(proc.stdout)
        except ValueError as e:
            raise LXDError(f"lxc query {path} returned invalid JSON: {proc.stdout[:200]!r}") from e
        if not isinstance(data, dict):
            raise LXDError(f"lxc query {path} returned no data")
        return data

    def exists(self, name: str) -> bool:
        return self.state(name) is not None

    def state(self, name: str) -> str | None:
        """"Running", "Stopped", ... or None if the instance does not exist.

        Raises LXDError if LXD itself does not answer: then we do not know.
        """
        data = self._query(f"/1.0/instances/{name}/state")
        if data is None:
            return None
        if not data.get("status"):
            raise LXDError(f"LXD reported no status for {name}")
        return data["status"]

    def start(self, name: str) -> None:
        self._run(["start", name], timeout=60)

    def stop(self, name: str, force: bool = True) -> None:
        self._run(["stop", name, *(["--force"] if force else [])], timeout=60)

    def restart(self, name: str, force: bool = True) -> None:
        self._run(["restart", name, *(["--force"] if force else [])], timeout=90)

    def exec(self, name: str, cmd: list[str], timeout: float = 10) -> tuple[int, str]:
        """Run a command inside the container. Never raises for a non-zero exit."""
        try:
            proc = self._run(["exec", name, "--", *cmd], timeout=timeout, check=False)
        except LXDError as e:
            return 124, str(e)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    def memory(self, name: str) -> tuple[int, int]:
        """(usage bytes, limit bytes). Limit falls back to what LXD reports as total."""
        data = self._query(f"/1.0/instances/{name}/state")
        if data is None:
            raise LXDError(f"instance {name} not found")
        mem = data.get("memory") or {}
        usage = int(mem.get("usage") or 0)
        limit_text = self._run(["config", "get", name, "limits.memory"], check=False).stdout.strip()
        if limit_text and not limit_text.endswith("%"):
            limit = parse_size(limit_text)
        else:
            limit = int(mem.get("total") or 0)
        return usage, limit

    def export(self, name: str, path: str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # gzip -1: much less CPU than the default level, for a somewhat bigger file
        self._run(["export", name, str(path), "--instance-only", "--compression", "gzip -1"], timeout=600)

    def import_(self, path: str) -> None:
        self._run(["import", str(path)], timeout=600)

    def delete(self, name: str) -> None:
        self._run(["delete", name, "--force"], timeout=60)


# ---------------------------------------------------------------- fake LXD for tests

@dataclass
class FakeInstance:
    status: str = "Running"            # "Running" | "Stopped"
    app_running: bool = True           # the service inside (shop / postgresql)
    app_frozen: bool = False           # SIGSTOP'ed
    net_up: bool = True                # eth0 up
    mem_usage: int = 100 * 1024**2
    mem_limit: int = 512 * 1000**2
    extra: dict = field(default_factory=dict)

    def snapshot(self) -> dict:
        return {"app_running": self.app_running, "net_up": self.net_up,
                "mem_limit": self.mem_limit, "extra": self.extra}


class FakeLXD:
    """In-memory stand-in for LXD.

    Break things with the helpers (crash_app, freeze_app, break_network,
    fill_memory, delete), then check that your code repairs them.
    Every call is recorded in `calls` as (method, args...).
    Put a method name in `fail_ops` to make it raise LXDError.
    """

    def __init__(self, names=("db", "web")):
        self.instances: dict[str, FakeInstance] = {n: FakeInstance() for n in names}
        self.calls: list[tuple] = []
        self.fail_ops: set[str] = set()
        self.exec_results: dict[tuple, tuple[int, str]] = {}  # (name, *cmd) -> forced result

    # -- helpers for tests
    def crash_app(self, name): self._get(name).app_running = False
    def freeze_app(self, name): self._get(name).app_frozen = True
    def break_network(self, name): self._get(name).net_up = False
    def fill_memory(self, name, pct=95): i = self._get(name); i.mem_usage = int(i.mem_limit * pct / 100)

    def healthy(self, name) -> bool:
        i = self.instances.get(name)
        return bool(i and i.status == "Running" and i.app_running and not i.app_frozen and i.net_up
                    and i.mem_usage < i.mem_limit * 0.85)

    # -- internals
    def _record(self, op, *args):
        self.calls.append((op, *args))
        if op in self.fail_ops:
            raise LXDError(f"fake failure in {op}")

    def _get(self, name) -> FakeInstance:
        if name not in self.instances:
            raise LXDError(f"instance {name} not found")
        return self.instances[name]

    @staticmethod
    def _boot(i: FakeInstance):
        i.status = "Running"
        i.app_running, i.app_frozen, i.net_up = True, False, True
        i.mem_usage = 100 * 1024**2

    # -- the LXD interface
    def exists(self, name):
        self._record("exists", name)
        return name in self.instances

    def state(self, name):
        self._record("state", name)
        i = self.instances.get(name)
        return i.status if i else None

    def start(self, name):
        self._record("start", name)
        i = self._get(name)
        if i.status != "Running":
            self._boot(i)

    def stop(self, name, force=True):
        self._record("stop", name)
        i = self._get(name)
        i.status, i.app_running = "Stopped", False

    def restart(self, name, force=True):
        self._record("restart", name)
        self._boot(self._get(name))

    def exec(self, name, cmd, timeout=10):
        self._record("exec", name, *cmd)
        if (name, *cmd) in self.exec_results:
            return self.exec_results[(name, *cmd)]
        i = self.instances.get(name)
        if not i or i.status != "Running":
            return 1, f"Error: instance {name} is not running"
        line = " ".join(cmd)
        if re.search(r"systemctl (re)?start", line):
            i.app_running, i.app_frozen = True, False
        elif re.search(r"systemctl (stop|kill)", line):
            i.app_running, i.app_frozen = False, False
        elif re.search(r"ip link set \S+ up", line):
            i.net_up = True
        elif re.search(r"ip link set \S+ down", line):
            i.net_up = False
        return 0, ""

    def memory(self, name):
        self._record("memory", name)
        i = self._get(name)
        if i.status != "Running":
            return 0, i.mem_limit
        return i.mem_usage, i.mem_limit

    def export(self, name, path):
        self._record("export", name, str(path))
        i = self._get(name)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        Path(path).write_text(json.dumps({"name": name, **i.snapshot()}), encoding="utf-8")

    def import_(self, path):
        self._record("import_", str(path))
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        name = data["name"]
        if name in self.instances:
            raise LXDError(f"instance {name} already exists")
        self.instances[name] = FakeInstance(status="Stopped", app_running=False,
                                            mem_limit=data["mem_limit"], extra=data["extra"])

    def delete(self, name):
        self._record("delete", name)
        self._get(name)
        del self.instances[name]
