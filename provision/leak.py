"""Memory leak helper: runs INSIDE the web container, started by `simulate.py leak`.

    python3 leak.py [target_pct]

Fills memory up to target_pct of the container's limit (about 5 s for 512 MB),
then holds it there until killed. It stops short of 100 % on purpose: at the limit
the kernel would kill this process, and the leak would vanish before the watchdog
has seen it twice.
"""
import sys
import time

CHUNK_MB = 20
MAX_MB = 1024      # safety net if this is ever run outside the container


def used_pct(path="/proc/meminfo"):
    """Used memory in %, page cache included, which is how LXD counts it too.

    LXD shows the container's own limit and usage in /proc/meminfo (lxcfs).
    """
    with open(path) as f:
        info = {key: int(rest.split()[0]) for key, rest in (line.split(":", 1) for line in f)}
    return 100 * (1 - info["MemFree"] / info["MemTotal"])


def main():
    target = float(sys.argv[1]) if len(sys.argv) > 1 else 92.0
    leaked = []
    while True:
        if used_pct() < target and len(leaked) * CHUNK_MB < MAX_MB:
            leaked.append(b"x" * (CHUNK_MB * 1024 * 1024))   # non-zero bytes, so the RAM is really used
        time.sleep(0.2)


if __name__ == "__main__":
    main()
