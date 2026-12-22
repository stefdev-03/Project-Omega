# Ωmega: Build Plan

Self-healing LXC containers for a small web shop. This file is the **single source of truth** for the design.
The task list lives in [TASKS.md](TASKS.md). How agents pick up work is in [CLAUDE.md](CLAUDE.md).

> This is a **school project**. Goal: a working, reliable **classroom demo**, not production software.
> When in doubt, choose the simpler option and write it down in "Decisions" at the bottom.

---

## 1. What we are building (one paragraph)

Two LXD containers run on one Ubuntu host: `web` (a small Flask shop) and `db` (PostgreSQL).
A Python **watchdog** on the host checks both containers every 3 seconds. When a check fails, it repairs the
container, records an **incident** in a SQLite file, and asks an **AI model** (in the background) to explain
what happened. A **dashboard** (Flask, port 5000) reads the same SQLite file and shows status, recovery times,
downtime cost and the AI explanations. A **simulate.py** script breaks things on purpose (5 failures).

```
 host (Ubuntu 24.04 VM)
 ├── watchdog.py  ──checks/repairs──▶  LXD: web (Flask shop :8080)  ◀──▶  LXD: db (PostgreSQL :5432)
 │      │  writes
 │      ▼
 ├── omega.db (SQLite)  ◀── reads ── dashboard.py (:5000)
 │      ▲
 ├── simulate.py (writes injection time)
 └── backups/ (lxc export tarballs, outside the LXD storage pool)
```

## 2. Simplified design decisions (all accepted suggestions, in their "simple" form)

| # | Topic | What we do (simple version) |
|---|-------|-----------------------------|
| 1, 2 | Backups and data | `lxc export db backups/db-<time>.tar.gz` when the watchdog starts and every 10 min (config). Keep the newest 3. The export runs in a background thread. The dashboard shows **backup age** = "orders newer than this would be lost". No separate volume, no WAL. |
| 3 | Layered checks | One function checks in a fixed order and returns the **first** failure only (see §4). Web has `/health` (process alive) and `/ready` (app + db). The watchdog uses `/health` for web, so a db problem never restarts web. |
| 4 | AI off the critical path | Repair first, then start a **background thread** for the AI call (timeout 20 s). On error or no API key, use a **template** explanation. Recovery time never includes AI time. |
| 5 | Freeze | `simulate.py freeze` = `kill -STOP <shop pid>`. Repair = `systemctl kill -s KILL shop` then `systemctl restart shop`. |
| 6 | Memory | `limits.memory=512MB` on each container. Read usage from `lxc query /1.0/instances/<name>/state`. Threshold 85 %. |
| 7 | systemd | The shop's systemd unit uses `Restart=no` so the **watchdog** does the healing (otherwise systemd hides the crash). |
| 8 | LXD | LXD from snap on Ubuntu 24.04. We call the `lxc` CLI with `--format json` / `lxc query` through **one adapter file** (`omega/lxd.py`). No pylxd. |
| 9 | Escalation | Ladder per incident: app restart → container restart → restore from backup. Max 3 attempts total, then status `needs_human` (shown in red, watchdog stops touching that container until it is healthy again). |
| 10 | False alarms | A failure must be seen **2 checks in a row**. After a repair, a **grace period** of 10 s before checking again. |
| 11 | Metrics | See §5. `simulate.py` writes the injection time so we can show "time to detect". |
| 12 | Watchdog of the watchdog | systemd unit with `Restart=always` + heartbeat row in SQLite every loop. Dashboard shows "watchdog STALE" if heartbeat > 10 s old. |
| 13 | Two failures at once | The watchdog has **one main loop**: it repairs one container at a time, **db before web**. Only backup exports run in a thread. No locks needed. |
| 14 | Event store | SQLite file `omega.db` with the schema in §6. This is the contract between all parts. |
| 15 | Config | One `config.yaml` (§7). |
| 16 | AI output | JSON with 5 fields (§8). Anthropic Python SDK, model from config. Logs are trimmed to 100 lines and obvious secrets are masked before sending. |
| 17 | Fake LXD | `FakeLXD` class with the same methods as the real adapter, used by all unit tests. Unit tests run on Windows/Mac. |
| 18 | One-command setup | `provision/provision.sh` builds everything on a fresh Ubuntu VM (Multipass on Windows/Mac). |
| 19 | Chaos run | `simulate.py all` runs the 5 failures one after another and prints a table (failure, detect s, recover s, downtime s, cost). |
| 20 | Dashboard | Plain HTML + JS polling `/api/*` every 2 s, Chart.js from CDN. Buttons to trigger failures. Binds to `127.0.0.1` only (open via SSH tunnel / Multipass port forward if needed). |

### Out of scope (to finish faster)
- No CI pipeline (optional stretch task), no login on the dashboard, no HTTPS.
- No high availability, no multiple hosts, no Kubernetes, no Prometheus.
- No local LLM (Ollama) unless someone picks the stretch task.
- No WebSockets / SSE: polling is enough.

---

## 3. Repository layout

```
Project-Omega/
├── PLAN.md  TASKS.md  CLAUDE.md  README.md
├── config.yaml                 # shared settings (§7)
├── requirements.txt            # host side: flask, pyyaml, anthropic, requests, pytest
├── watchdog.py                 # entry point → omega.watchdog.main()
├── simulate.py                 # entry point → omega.simulate.main()
├── dashboard.py                # entry point → dashboard.app
├── omega/                      # host-side Python package
│   ├── config.py               # load config.yaml → dict
│   ├── store.py                # SQLite schema + read/write helpers (§6)
│   ├── lxd.py                  # LXD adapter (real) + FakeLXD (tests)   (§9)
│   ├── checks.py               # layered health checks (§4)
│   ├── recovery.py             # repair actions + escalation ladder
│   ├── backup.py               # export / prune / restore
│   ├── ai.py                   # AI diagnosis + template fallback (§8)
│   ├── metrics.py              # downtime, cost, MTTD, MTTR, availability (§5)
│   ├── watchdog.py             # main loop
│   └── simulate.py             # failure injection + chaos run
├── dashboard/
│   ├── app.py                  # Flask API + page (§10)
│   ├── templates/index.html
│   └── static/app.js, style.css, fonts/, sample/*.json   # sample = fake API answers for /?sample
├── shop/                       # runs INSIDE the web container
│   ├── app.py                  # Flask shop: products, cart, orders, /health, /ready
│   ├── templates/…
│   ├── shop.service            # systemd unit, Restart=no
│   └── requirements.txt        # flask, psycopg[binary]
├── db/
│   ├── schema.sql              # products, carts, cart_items, orders
│   ├── seed.sql                # ~10 products
│   └── setup.sh                # run inside db: user, tables, network access
├── provision/
│   ├── provision.sh            # build containers from zero
│   ├── teardown.sh             # delete everything
│   ├── leak.py                 # memory-leak helper copied into web
│   └── omega-watchdog.service  # host systemd unit for the watchdog
└── tests/                      # pytest, uses FakeLXD, no real LXD needed
```

---

## 4. Health checks (order matters)

For each container, run these in order and stop at the **first** failure:

| Step | Check | Failure type | Repair ladder |
|------|-------|--------------|---------------|
| 1 | Container exists (`lxc list` json) | `deleted` | restore from backup |
| 2 | Container state is `Running` | `stopped` | container start → restore |
| 3 | Ping container's static IP (1 packet, 1 s) | `network` | `lxc exec <c> -- ip link set eth0 up` → container restart |
| 4 | Memory usage < 85 % of limit | `memory` | container restart → restore |
| 5 | TCP port open (web 8080, db 5432) | `crash` | app restart (`systemctl restart shop` / `postgresql`) → container restart → restore |
| 6 | **web only**: `GET /health` answers in 2 s | `freeze` | app kill + restart → container restart → restore |

Note: a frozen (SIGSTOP) process still accepts TCP connections (the kernel does the handshake), so step 5
passes and step 6 catches it. That is why the order is port → HTTP.

Static IPs (set in provision.sh, so ping still knows the IP when eth0 is down): `web = 10.10.10.10`,
`db = 10.10.10.20` on bridge `omegabr0` (`10.10.10.1/24`).

## 5. Metrics (exact definitions)

- `injected_at`: written by `simulate.py` (only for simulated failures; may be null).
- `first_bad_at`: time of the first failed check of this incident.
- `detected_at`: time of the 2nd failed check in a row (incident is opened here).
- `recovered_at`: time of the first passing full check after the repair.
- **Time to detect** = `detected_at − (injected_at or first_bad_at)`
- **Time to recover** = `recovered_at − detected_at`
- **Downtime** = `recovered_at − (injected_at or last_good_at)`, where `last_good_at` = last passing check before `first_bad_at`.
- **Cost** = downtime × `cost_per_second` (config, default 0.73).
- **Availability %** (this session) = 1 − total downtime / time since watchdog start.

## 6. Event store contract: `omega.db` (SQLite)

All times are UNIX seconds (float, UTC). Only `omega/store.py` runs SQL; everyone else calls its functions.

```sql
CREATE TABLE IF NOT EXISTS incidents (
  id            INTEGER PRIMARY KEY AUTOINCREMENT,
  container     TEXT NOT NULL,            -- 'web' | 'db'
  failure_type  TEXT NOT NULL,            -- deleted|stopped|network|memory|crash|freeze
  status        TEXT NOT NULL,            -- open|recovered|needs_human
  injected_at   REAL, last_good_at REAL, first_bad_at REAL,
  detected_at   REAL NOT NULL, recovered_at REAL,
  actions       TEXT,                     -- JSON list: [{"action":"app_restart","ok":false,"at":...}, ...]
  downtime_s    REAL, cost REAL,
  logs          TEXT                      -- last ~100 log lines collected after detection
);
CREATE TABLE IF NOT EXISTS diagnoses (
  incident_id   INTEGER PRIMARY KEY REFERENCES incidents(id),
  what_happened TEXT, likely_cause TEXT, action_taken TEXT, prevention_tip TEXT,
  severity      TEXT,                     -- low|medium|high
  source        TEXT,                     -- ai|template
  created_at    REAL
);
CREATE TABLE IF NOT EXISTS injections (   -- written by simulate.py
  id INTEGER PRIMARY KEY AUTOINCREMENT, container TEXT, failure_type TEXT, injected_at REAL, consumed INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS status (       -- current state, one row per container
  container TEXT PRIMARY KEY, state TEXT, detail TEXT, updated_at REAL   -- state: healthy|failing|recovering|needs_human
);
CREATE TABLE IF NOT EXISTS heartbeat (component TEXT PRIMARY KEY, ts REAL, started_at REAL);
CREATE TABLE IF NOT EXISTS backups (id INTEGER PRIMARY KEY AUTOINCREMENT, container TEXT, path TEXT, created_at REAL, size_bytes INTEGER);
```

Required `store.py` functions (names are the contract; T01 creates them, others may add more):
`init_db(path)`, `open_incident(...) -> id`, `add_action(id, action, ok)`, `close_incident(id, recovered_at, downtime_s, cost)`,
`mark_needs_human(id)`, `save_diagnosis(id, dict, source)`, `record_injection(container, type) -> id`,
`take_injection(container, type, since) -> row|None`, `set_status(container, state, detail)`, `beat(component)`,
`add_backup(container, path, size)`, `latest_backup(container) -> row|None`, `list_incidents(limit)`, `summary()`.

SQLite is opened with `journal_mode=WAL` so the watchdog and dashboard can read and write at the same time.

## 6b. Shop database contract: PostgreSQL in `db` (`db/schema.sql`)

Database `omega`, user `omega`, password from `DB_PASSWORD` (default `omega`, demo only).

| Table | Columns |
|-------|---------|
| `products` | `id`, `name` (unique), `description`, `price` |
| `carts` | `id`, `created_at` |
| `cart_items` | `cart_id`, `product_id`, `quantity`; primary key (`cart_id`, `product_id`) |
| `orders` | `id`, `cart_id` (unique), `customer_name`, `total`, `created_at` |

An order is a checked-out cart: its lines stay in `cart_items`, and a cart can be ordered only once.
Prices are `NUMERIC(10,2)` (Python `Decimal`).

## 7. `config.yaml` contract

```yaml
db_path: omega.db
check_interval_s: 3
fail_threshold: 2          # consecutive failed checks before an incident
grace_period_s: 10
boot_wait_s: 60            # after the watchdog starts, containers get this long to finish booting
max_attempts: 3
memory_threshold_pct: 85
cost_per_second: 0.73
containers:
  db:  { ip: 10.10.10.20, port: 5432, app_service: postgresql, health_url: null }
  web: { ip: 10.10.10.10, port: 8080, app_service: shop, health_url: "http://10.10.10.10:8080/health" }
repair_order: [db, web]
backup:
  dir: backups
  interval_s: 600
  keep: 3
  containers: [db, web]
ai:
  enabled: true
  model: claude-opus-5-5   # change to claude-haiku-5-5 if you want it cheaper/faster
  timeout_s: 20
  max_log_lines: 100
dashboard: { host: 127.0.0.1, port: 5000 }
```

## 8. AI diagnosis contract

Input (built by `ai.py`): failure type, container, actions taken (with ok/fail), the timing metrics and up to 100 log lines.
Output: exactly this JSON, stored in `diagnoses`:

```json
{ "what_happened": "...", "likely_cause": "...", "action_taken": "...", "prevention_tip": "...", "severity": "low|medium|high" }
```

- Use the official `anthropic` Python SDK with structured output (JSON schema), not raw HTTP.
  The agent doing this task should load the **claude-api** skill first.
- Credentials: `ANTHROPIC_API_KEY` in the environment on the VM (never committed), or `ant auth login` on the VM.
- If the key is missing, the call fails, or it takes too long: write a **template** diagnosis (`source = template`).
  The template text is filled in for each failure type in `ai.py`, so the demo works offline.
- Mask anything that looks like `password=…`, `key=…`, `token=…` in logs before sending.

## 9. LXD adapter contract (`omega/lxd.py`)

```python
class LXD:   # real one: calls the `lxc` CLI; FakeLXD has the same methods with in-memory state
    def exists(self, name) -> bool
    def state(self, name) -> str | None            # "Running", "Stopped", or None if missing;
                                                   # exists/state raise LXDError if LXD itself fails
    def start(self, name); def stop(self, name, force=True); def restart(self, name)
    def exec(self, name, cmd: list[str], timeout=10) -> tuple[int, str]   # (exit code, output)
    def memory(self, name) -> tuple[int, int]      # (usage bytes, limit bytes)
    def export(self, name, path); def import_(self, path); def delete(self, name)
```

Everything outside `lxd.py` must use this class (no `subprocess` calls to `lxc` elsewhere), so tests can swap in `FakeLXD`.
Ping and HTTP checks run on the host and do not use the adapter.

## 10. Dashboard API contract (`dashboard/app.py`)

| Method | Path | Returns |
|--------|------|---------|
| GET | `/` | the page |
| GET | `/api/status` | `{"containers": {"web": {"state","detail","updated_at"}, "db": {...}}, "watchdog": {"alive": bool, "last_beat": ts}, "last_failure": {...}\|null, "backup_age_s": n\|null}` |
| GET | `/api/incidents?limit=20` | list of incidents, each with its `diagnosis` object (or null) |
| GET | `/api/summary` | `{"incidents": n, "total_downtime_s", "total_cost", "availability_pct", "by_type": {"crash": {"count","avg_recover_s","avg_detect_s"}, ...}}` |
| POST | `/api/simulate/<type>` | runs `simulate.py <type>` in the background → `{"ok": true}` (localhost only) |

The frontend (T13) can be built against a fake JSON file before the backend (T12) is done, because this table is the contract.

## 11. Failure simulation (`simulate.py`)

| Command | What it does | Expected detection |
|---------|--------------|--------------------|
| `crash` | `lxc exec web -- pkill -9 -f shop/app.py` | `crash` |
| `leak` | copies and runs `leak.py` in web (allocates RAM until stopped) | `memory` |
| `freeze` | `lxc exec web -- pkill -STOP -f shop/app.py` | `freeze` |
| `network` | `lxc exec web -- ip link set eth0 down` | `network` |
| `delete` | `lxc delete db --force` | `deleted` |
| `all` | runs the five above, waits for each to recover (timeout 120 s each), prints a results table | |

Each command first calls `store.record_injection(...)`.

## 12. Milestones

| Milestone | Meaning | Tasks |
|-----------|---------|-------|
| **M1 Foundation** | Repo skeleton, contracts in code, containers can be built | T01–T04 |
| **M2 First heal** | `simulate.py crash` gets detected and fixed end to end (no AI, no dashboard yet) | T05, T06, T08, T09 |
| **M3 All five** | All 5 failures heal, backups work | T07 + fixes |
| **M4 Visible** | AI cards + dashboard show everything | T10–T13 |
| **M5 Demo ready** | Chaos run passes 3 times in a row on a fresh VM, docs and demo script done | T14–T16 |

## 13. Decisions log

Add a line when you change or decide something that affects other tasks (and update the contract sections above).

- 2026-12-21: plan created. LXD (snap) on Ubuntu 24.04, SQLite event store, Flask everywhere, polling dashboard.
- 2026-12-21 (T01): `store.py` adds helpers beyond §6: `get_incident`, `open_incidents`, `set_logs`, `get_diagnosis`,
  `get_status`, `get_heartbeat`, `reset_heartbeat`, `list_backups`, `delete_backup`. `add_action` takes optional
  `detail`. `take_injection(container, failure_type=None, since=0)`: `None` matches any type. `summary()` returns raw
  totals and per-type averages; availability % is left to `metrics.py` (T11). `LXD.exec` never raises: it returns
  `(124, msg)` on timeout. `FakeLXD` test helpers: `crash_app`, `freeze_app`, `break_network`, `fill_memory`,
  `healthy`, plus `calls`, `fail_ops` and `exec_results`. `config.load()` makes `db_path` and `backup.dir` absolute.
- 2026-12-21 (T05): `check(container, cfg, lxd, probes=None)`: ping/TCP/HTTP run on the host through a `probes`
  object, `HostProbes` by default; tests pass `FakeProbes(fake_lxd, cfg)`, which answers from FakeLXD state (use it
  in T08's end-to-end test too). `LXDError` from `exists`/`state` is raised to the caller (watchdog: log and skip the
  round, don't repair); a failed memory read skips step 4. `FailureTracker(threshold).update(name, result, now=None)`
  returns True while confirmed; `info(name)` gives `streak`, `failure_type`, `detail`, `first_bad_at`, `detected_at`,
  `last_good_at`; `reset(name)` after a repair keeps `last_good_at`.
- 2026-12-21 (T06): `repair(container, failure_type, attempt, *, incident_id, cfg, lxd) -> RepairResult(action, ok,
  needs_human, detail)`. `attempt` is 1-based; attempt N runs ladder step N (last step repeats); attempt >
  `max_attempts` marks the incident and status `needs_human` and runs nothing. `ok` = the command worked, not "healthy":
  the watchdog re-checks after the grace period. Actions never raise. **For T07:** `restore_from_backup` first checks
  `store.latest_backup(name)` and that its file exists, deletes the container if it still exists, then calls
  `backup.restore_latest(lxd, name)`, so `restore_latest` can assume the container is gone and must import + start it.
- 2026-12-21 (T07): `backup_now(lxd, name, cfg=None, now=None) -> row` exports to
  `<backup.dir>/<name>-YYYYmmdd-HHMMSS-mmm.tar.gz`, records it, then prunes to `backup.keep`; raises `LXDError` if the
  export fails (watchdog: log and carry on). `prune(name, keep)` keeps at least 1. `due(name, interval_s, now=None)`.
  `restore_latest(lxd, name)` refuses if the container exists (never deletes), imports the newest backup whose file
  exists, starts it, returns its path. Extra: `age_s(name)` for the dashboard's backup age. **For T02:** the static IP
  must be set on the instance (e.g. `lxc config device override <c> eth0 ipv4.address=...`) so it survives export/import.
- 2026-12-22 (T09): `simulate.py <failure>` injects and returns at once (exit 0 ok, 1 failed, 2 bad arguments); `all`
  takes `--timeout S` and needs a running watchdog. The `all` table has an extra `result` column. If an injection fails,
  its row in `injections` is consumed again. `delete` refuses to run when db has no backup file. `leak.py` fills memory
  to 7 points above `memory_threshold_pct` (max 95 %) and holds it there, so the OOM killer does not end the leak before
  it is detected. **For T12/T15:** run `simulate.py` as the same user as the watchdog (root), which owns `omega.db`.
- 2026-12-21 (T08): `Watchdog(cfg, lxd, probes=None, clock=time.time, sleep=time.sleep, diagnose=None)` with
  `start()` and `tick()`; `watchdog.py --once` runs one round, `--config PATH` picks a config. Repairs are blocking:
  repair → wait `grace_period_s` (heartbeat keeps beating) → one re-check → next ladder step until `needs_human`.
  Downtime/cost are computed by `watchdog.downtime_cost()` per §5 until T11 lands (**T11** may replace it with
  `metrics.py`). Injections are linked with `take_injection(name, None, since=first_bad_at-120)`. **For T10:** the
  watchdog calls `ai.diagnose_async(incident_id)` after closing (or giving up on) an incident and expects it to return
  at once; until it exists the AI step is skipped with a log line. Backups (at start and every `interval_s`) are taken
  only of containers whose latest check passed. **For T02:** `provision/omega-watchdog.service` expects the repo at
  `/opt/omega` and runs as root; secrets go in `/etc/omega/omega.env`.
- 2026-12-22 (T04): shop tables and columns are now a contract (§6b). **For T03:** start a new cart after an order,
  because `orders.cart_id` is unique; add to a cart with `ON CONFLICT (cart_id, product_id) DO UPDATE`. **For T02:**
  install `postgresql` in `db`, copy the whole `db/` folder in, then run `bash setup.sh` as root (optional env:
  `DB_PASSWORD`, `DB_ALLOW`, default `10.10.10.0/24`). It can be run again safely.
- 2026-12-22 (T03): the shop reads `DB_HOST`, `DB_PORT`, `DB_NAME`, `DB_USER`, `DB_PASSWORD` and `SHOP_SECRET` (signs the
  cart cookie) from the environment; the defaults work for the demo. **For T02:** copy `shop/` to `/opt/shop`, install the
  Ubuntu packages `python3-flask python3-psycopg` in `web` (`shop.service` uses `/usr/bin/python3`), and put optional
  settings in `/etc/omega-shop.env`. While the db is down, pages and `/ready` answer 503 after at most about 2 s and
  `/health` stays 200. The root `requirements.txt` now has `psycopg`, only for `tests/test_shop.py`.
- 2026-12-22 (T11): `metrics.detect_time(incident)`, `recover_time(incident, recovered_at=None)`,
  `downtime(incident, recovered_at=None)`, `cost(downtime_s, cost_per_second)`, `availability(total_downtime_s,
  elapsed_s)`. **For T12:** `metrics.summary(now=None)` returns the whole `/api/summary` body; `availability_pct` is
  `null` if the watchdog never ran. Totals cover the whole database, availability only the time since the watchdog
  started (new helper `store.downtime_since(ts)`). Incidents that are still `open` or `needs_human` have no downtime
  yet, so they do not lower the availability. The watchdog now uses `metrics.py` for downtime and cost.
- 2026-12-22 (T02): `sudo bash provision/provision.sh` builds everything and is also how to update: it keeps the containers
  and shop data, copies the repo to `/opt/omega` (never touching `omega.db`, `backups/`, `.env`) and restarts the watchdog.
  Static IPs are an `eth0` device on each container, so they are part of a backup. Host Python packages go into the system
  Python (the VM is only for this project). Automatic apt updates are off in both containers, because file cache counts as
  used memory and could look like a leak. `teardown.sh [--yes]` also deletes `omega.db` and the backups.
- 2026-12-22 (T10): `ai.diagnose(incident, cfg=None) -> (dict, "ai" | "template")` never raises for AI problems;
  `ai.diagnose_async(incident_id, cfg=None)` returns its daemon thread at once and saves the result. The watchdog passes
  its own config. One request, no retries (they would multiply `ai.timeout_s`), effort `low`, server-side `fallbacks`
  on, so a declined request is tried on another model. Injection times are never named in the prompt, so the AI explains
  the failure from the evidence. `python3 -m omega.ai` tries it once with a sample incident and prints the source.
  `requirements.txt` now needs `anthropic>=2.23`. **For T15:** put `ANTHROPIC_API_KEY=...` in `/etc/omega/omega.env`.
- 2026-12-22 (T12): `create_app(cfg=None, clock=time.time)`. **For T13:** `/api/status` always has every container from
  `config.yaml`; one with no status row yet has `state`, `detail` and `updated_at` all `null`. `watchdog.alive` is false
  if the heartbeat is older than 10 s or missing (`last_beat` is then `null`). `last_failure` is the newest incident,
  the same shape as one item of `/api/incidents` (with `diagnosis`). `backup_age_s` is the age of the oldest "newest
  backup" over `backup.containers`, so every container has a backup at most that old; `null` while any of them has
  none. `/api/incidents?limit=` is kept between 1 and 200; a non-number means 20. `POST /api/simulate/<type>` accepts
  `crash`, `leak`, `freeze`, `network`, `delete` (not `all`), answers 400 `{"ok": false, "error"}` for anything else
  and 403 unless the request comes from 127.0.0.1 or ::1. It starts `simulate.py` with the dashboard's own Python and
  environment (`OMEGA_CONFIG`), and its output goes to the dashboard's console. **For T14:** run the dashboard as root,
  like the watchdog, so the `simulate.py` it starts can write `omega.db`.
- 2026-12-22 (T13): the page polls the three GET endpoints every 2 s (`/api/incidents?limit=50`). `/?sample` shows the fake
  answers in `dashboard/static/sample/` instead, and its trigger buttons break nothing; when the API JSON changes, update
  those files too (`tests/test_dashboard_page.py` compares their keys). Chart.js 4.6.3 comes from the CDN with an integrity
  hash; without internet the page shows a table instead of the charts. The font (Archivo, OFL) is in the repo. The trigger
  buttons are off while the watchdog is STALE or their container is not healthy, so failures are shown one at a time.
- 2026-12-22 (T20): `LXD.exists`/`state` say "missing" only when LXD answers "not found". Any other failure (LXD down,
  socket refused, bad answer) raises `LXDError`, so the watchdog skips the round instead of opening a `deleted` incident.
- 2026-12-22 (T21): backup exports run in a background thread, one at a time, so checks, repairs and the heartbeat go on.
  `backup_now()` = `export()` (slow, no store access) + `record()` (index and prune, always in the main loop). A backup is
  thrown away if its container failed a check during the export, unless it is the only one. Before
  `restore_from_backup` the watchdog waits up to 60 s for a running export of that container. A failed backup is retried
  after 60 s. Exports use `gzip -1`. `Watchdog(..., spawn=in_thread)`: tests pass `spawn=lambda fn: fn()`.
- 2026-12-22 (T22): new config key `boot_wait_s` (60). After the watchdog starts, a container that has not passed a check
  yet gets that long to boot: `stopped`, `network`, `crash` and `freeze` do not count and its status is `recovering`
  ("still booting: ..."). The wait ends at its first passing check. `deleted` and `memory` always count at once. So a
  real failure that is already there when the watchdog starts is repaired up to 60 s later, and that wait is not in its downtime.
- 2026-12-22 (T23): while a repair command runs, a helper thread writes the heartbeat every 2 s, so restoring a backup
  (about 17 s on the VM) no longer shows the watchdog as STALE. Repairs themselves still run in the main loop.
