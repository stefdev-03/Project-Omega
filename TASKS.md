# Ωmega: Task Board

Read [CLAUDE.md](CLAUDE.md) **before** claiming anything. Design and contracts: [PLAN.md](PLAN.md).

**Status values:** `todo` → `claimed` → `review` → `done` (or `blocked`, with the reason in the Notes column)
**Size:** S ≈ a few hours, M ≈ half a day to a day, L ≈ more than a day
**Depends on:** a task can be claimed when every listed task is `done`. A `(soft)` dependency means you may start
anyway and code against the contract in PLAN.md, using a stub until that task is merged.

## Board

> One line per task. When claiming or updating, change **only your task's line**.
> New tasks go at the **bottom** of the table with the next free number.

| ID  | Task | Area | Depends on | Size | Status | Owner | Branch | Updated | Notes |
|-----|------|------|------------|------|--------|-------|--------|---------|-------|
| T01 | Foundation: package skeleton, config, store, LXD adapter + FakeLXD | core | none | M | done | claude-stefan | task/T01-foundation | 2026-12-21 11:55 | Do this first: it unblocks most tasks |
| T02 | Provisioning: build host bridge + both containers from zero | containers | T03 (soft), T04 (soft) | L | done | claude-stefan | task/T02-provisioning | 2026-12-22 16:55 | |
| T03 | Web shop app with /health and /ready | containers | none | M | done | claude-stefan | task/T03-web-shop | 2026-12-22 15:34 | |
| T04 | Database schema, seed data, Postgres network config | containers | none | S | done | claude-stefan | task/T04-database | 2026-12-22 15:25 | |
| T05 | Layered health checks | monitoring | T01 | M | done | claude-stefan | task/T05-health-checks | 2026-12-21 12:22 | |
| T06 | Recovery actions + escalation ladder | recovery | T01, T07 (soft) | M | done | claude-stefan | task/T06-recovery | 2026-12-21 12:06 | |
| T07 | Backups: export, prune, restore | recovery | T01 | S | done | claude-stefan | task/T07-backups | 2026-12-21 12:14 | |
| T08 | Watchdog main loop + host systemd unit | monitoring | T05, T06, T07 (soft), T10 (soft) | M | done | claude-leon | task/T08-watchdog | 2026-12-21 22:21 | |
| T09 | Failure simulation + chaos run (`simulate.py`) | testing | T01 | M | done | claude-leon | task/T09-simulation | 2026-12-22 16:16 | |
| T10 | AI diagnosis + template fallback | ai | T01 | M | done | claude-stefan | task/T10-ai-diagnosis | 2026-12-22 22:37 | Team decision: no API key, so the demo uses the template texts. The real API call was never tested; to try it, set a key and run `python3 -m omega.ai` |
| T11 | Metrics and cost calculations | ai | T01 | S | done | claude-leon | task/T11-metrics | 2026-12-22 16:16 | |
| T12 | Dashboard backend API | dashboard | T01, T11 | S | done | martin | task/T12-dashboard-api | 2026-12-22 22:42 | |
| T13 | Dashboard frontend page | dashboard | none (fake JSON) | M | done | marko | task/T13-dashboard-frontend | 2026-12-22 23:25 | |
| T14 | Integration on a real VM: run all 5, fix, tune | testing | T02–T12 | L | review | claude-stefan | task/T14-integration | 2026-12-23 00:23 | Passed 3 times in a row, 15 of 15 repaired: docs/results.md on the branch |
| T15 | README + update the project documentation | docs | T14 (soft) | S | done | marko | task/T15-docs | 2026-12-22 23:37 | Measured times still missing: add them after T14 |
| T16 | Demo script + presentation material | docs | T14 | S | review | marko | task/T16-demo | 2026-12-22 23:37 | Merged, not done yet: needs one full team rehearsal, and the results slide needs T14 |
| T17 | (stretch) GitHub Actions running pytest | testing | T01 | S | todo | | | | Only if repo is on GitHub |
| T18 | (stretch) Alert on `needs_human` (Discord/email webhook) | monitoring | T08 | S | todo | | | | |
| T19 | (stretch) Local LLM provider (Ollama) | ai | T10 | S | todo | | | | |
| T20 | Bug: `LXD.state`/`exists` report a container as missing when LXD itself fails; raise `LXDError` unless it is really "not found" | core | T01 | S | done | claude-stefan | task/T20-lxd-errors | 2026-12-22 23:36 | Watchdog would open false `deleted` incidents; see `_query` in omega/lxd.py |
| T21 | Backups block the watchdog: exporting db + web takes about 2 min (50-60 s each) with no health checks and no heartbeat (dashboard shows STALE). Make it faster or run it in the background | recovery | T07, T08 | S | done | claude-stefan | task/T21-background-backups | 2026-12-22 23:36 | Measured on the VM in T02. Idea: lighter compression in `LXD.export`; do it before T14 |
| T22 | False `network` incident at every VM start: the watchdog starts before the containers have finished booting. Wait for them (with a time limit) before the first checks count | monitoring | T08 | S | done | claude-stefan | task/T22-boot-wait | 2026-12-22 23:36 | Seen on the VM in T02; it heals itself, but adds a fake incident, downtime and cost |
| T23 | Dashboard shows STALE during a restore: importing a backup blocks the watchdog, so the heartbeat stops (18 s old, limit 10 s). Keep beating during repairs | monitoring | T08 | S | done | claude-stefan | task/T23-heartbeat-repair | 2026-12-23 00:00 | Measured on a VM after T21; visible in the `delete` demo |
| T24 | `provision.sh` hangs forever at "Container db" when run without a terminal: `lxc init` waits for settings on stdin | containers | T02 | S | done | claude-stefan | task/T24-provision-stdin | 2026-12-23 00:00 | Normal runs from a terminal are not affected |
| T25 | VM setup guide that an AI agent can follow (`docs/vm-setup.md`) | docs | T14 (soft) | S | claimed | claude-stefan | task/T25-vm-setup | 2026-12-23 00:29 | |

Suggested parallel start (no waiting): **T01, T02, T03, T04, T13**. After T01 merges: T05, T06, T07, T09, T10, T11, T12.

---

## Task details

Each task lists **what to build** and **done when**. Every code task includes its own unit tests (pytest + `FakeLXD`)
unless it can only run on a real VM. Contracts (file names, function names, schema, API) are in PLAN.md §3–§11.

### T01 Foundation  (core, M)
Build: the folder layout from PLAN §3 with empty modules where needed; `requirements.txt`; `config.yaml` (PLAN §7);
`omega/config.py`; `omega/store.py` with the full schema and every function listed in PLAN §6;
`omega/lxd.py` with `LXD` (real, `lxc` CLI + `--format json` / `lxc query`) and `FakeLXD` (in-memory, with helpers
like `fake.break_network("web")` so tests can simulate failures); thin entry points `watchdog.py`, `simulate.py`,
`dashboard.py`; `tests/` with a `conftest.py` that gives a temp SQLite DB and a `FakeLXD`; `.gitignore`
(`omega.db`, `backups/`, `.env`, `__pycache__`).
Done when: `pytest` passes on Windows and Linux; store functions are tested; FakeLXD is tested.

### T02 Provisioning  (containers, L)
Build: `provision/provision.sh` (idempotent where easy) that on a fresh Ubuntu 24.04 VM: installs LXD (snap) and runs
`lxd init --auto`; creates bridge `omegabr0` 10.10.10.1/24; launches `db` and `web` (ubuntu:24.04) with static IPs
10.10.10.20 / 10.10.10.10 and `limits.memory=512MB`; in `db` installs PostgreSQL and applies `db/` files (from T04);
in `web` installs Python, copies `shop/`, installs `shop.service` (from T03) and enables it; on the host installs
`requirements.txt` and `provision/omega-watchdog.service`. Also `provision/teardown.sh`.
Add a README section: "Windows/Mac: create the VM with Multipass" (exact commands, ≥ 4 GB RAM, 2 CPU, 20 GB disk).
Done when: on a fresh VM, `provision.sh` followed by `curl 10.10.10.10:8080/ready` returns OK.

### T03 Web shop app  (containers, M)
Build: `shop/app.py` (Flask): product list, add to cart, view cart, place order. Simple HTML templates.
DB connection settings from environment variables (default host 10.10.10.20). Open a **new DB connection per request**
(or reconnect on error) so the shop recovers by itself after the db is restored.
`GET /health` → 200 `{"ok":true}` without touching the DB. `GET /ready` → 200 if `SELECT 1` works, else 503.
Run with Flask's threaded server on 0.0.0.0:8080. `shop/shop.service` with `Restart=no`, `KillSignal=SIGKILL`,
`TimeoutStopSec=2`. `shop/requirements.txt`.
Done when: runs locally against any Postgres; /health and /ready behave as described; unit tests for routes (DB mocked).

### T04 Database  (containers, S)
Build: `db/schema.sql` (products, carts, cart_items, orders), `db/seed.sql` (~10 products), and a short
`db/setup.sh` used by provision.sh to set `listen_addresses='*'`, allow `10.10.10.0/24` in `pg_hba.conf`,
create user/db `omega` (password from env, default `omega` for the demo only).
Done when: the scripts run cleanly on a fresh Postgres 16 and the shop (T03) can read the products.

### T05 Layered health checks  (monitoring, M)
Build: `omega/checks.py`: `check(container, cfg, lxd) -> Result(ok, failure_type, detail)` following PLAN §4 exactly,
plus a small `FailureTracker` that only reports a failure after `fail_threshold` checks in a row and remembers
`last_good_at` / `first_bad_at`. Ping via `ping -c1 -W1`, HTTP via `requests` with 2 s timeout.
Done when: unit tests with FakeLXD cover each failure type, the order rules (e.g. network down → `network`, not `crash`),
and the 2-in-a-row rule.

### T06 Recovery + escalation  (recovery, M)
Build: `omega/recovery.py`: one function per action (`app_restart`, `app_kill_restart`, `net_up`, `container_start`,
`container_restart`, `restore_from_backup`), and `repair(container, failure_type, attempt, ...)` that picks the
ladder step from PLAN §4. Every action is recorded with `store.add_action`. After `max_attempts`, `needs_human`.
`restore_from_backup` calls `backup.restore_latest(lxd, name)` (T07; stub it until merged).
Done when: unit tests with FakeLXD show each ladder and the `needs_human` stop.

### T07 Backups  (recovery, S)
Build: `omega/backup.py`: `backup_now(lxd, name)` (`lxc export` into `backup.dir`, then `store.add_backup`),
`prune(name, keep)`, `restore_latest(lxd, name)` (`lxc import` newest file, then start), `due(name)` using `interval_s`.
Done when: unit tests with FakeLXD; on a VM, delete `db` and `restore_latest` brings it back with the shop working.

### T08 Watchdog loop  (monitoring, M)
Build: `omega/watchdog.py`: on start, `init_db`, set heartbeat, take initial backups. Loop every `check_interval_s`:
heartbeat → for each container in `repair_order`: check → on failure open incident (link the newest unconsumed
injection via `take_injection`), collect logs (`journalctl -n 100` via `lxd.exec`, ignore errors), repair, wait grace
period, re-check → close incident with metrics (T11) → start AI thread (T10) → `set_status`. Also periodic backups.
Console log lines in the style of the project doc's figure: `14:09:03 [FAIL] db container not found`
(tags OK / FAIL / ACT / AI / COST). `provision/omega-watchdog.service` with `Restart=always`.
Done when: an end-to-end test with FakeLXD (break → healed → incident closed → diagnosis saved) passes.

### T09 Simulation + chaos run  (testing, M)
Build: `omega/simulate.py` + `provision/leak.py` per PLAN §11. `simulate.py all` injects each failure, polls
`incidents` until the matching one is `recovered` (or 120 s timeout), waits until both containers are healthy again,
then prints a table: failure | detect s | recover s | downtime s | cost | AI source.
Done when: argument handling and the table code have unit tests; commands verified on the VM (can be finished during T14).

### T10 AI diagnosis  (ai, M)
Build: `omega/ai.py`: `diagnose(incident) -> (dict, source)` that builds the prompt (PLAN §8), masks secrets, trims logs,
calls the model via the `anthropic` SDK with a JSON-schema structured output and the config timeout; on any error or
missing key returns the template for that failure type. `diagnose_async(incident_id)` runs it in a daemon thread and
saves the result with `store.save_diagnosis`. Load the **claude-api** skill before writing the API code.
Done when: unit tests for the template path, secret masking and JSON validation (API mocked); one real call verified manually.

### T11 Metrics  (ai, S)
Build: `omega/metrics.py`: `detect_time`, `recover_time`, `downtime`, `cost`, `availability` per PLAN §5, and
`store.summary()` data for the dashboard (per-type averages).
Done when: unit tests with hand-calculated examples (e.g. 28 s × 0.73 = 20.44).

### T12 Dashboard backend  (dashboard, S)
Build: `dashboard/app.py` with the endpoints in PLAN §10, reading only via `store.py`. `POST /api/simulate/<type>`
validates the type and starts `simulate.py` with `subprocess.Popen`. Bind to `dashboard.host`.
Done when: Flask test-client tests for every endpoint using a temp DB filled with sample incidents.

### T13 Dashboard frontend  (dashboard, M)
Build: `dashboard/templates/index.html`, `static/app.js`, `static/style.css` that look like the concept image in the
project doc: 4 status cards (web, db, watchdog, last failure), recovery-time bar chart (Chart.js CDN), total cost
card, recent events list, AI diagnosis cards (click an event to open its card), 5 "trigger failure" buttons, a
backup-age line, and a red banner for `needs_human` / watchdog STALE. Polls every 2 s.
Start with `static/sample/*.json` fake responses matching PLAN §10; switch to the real API when T12 is merged.
Done when: works against the sample JSON and the real API; no console errors.

### T14 Integration on a real VM  (testing, L)
Run `provision.sh` on a fresh VM, start the watchdog and dashboard, run every failure by hand, then `simulate.py all`.
Fix small bugs directly; for bigger ones add new tasks to the board (and tell the owner of the original task in its PR
or the Notes column). Tune `check_interval_s`, thresholds and timeouts.
Done when: `simulate.py all` passes **3 times in a row** on a fresh VM and the results table is saved in `docs/results.md`.

### T15 Docs  (docs, S)
Build: `README.md` (what it is, quick start for Linux and for Windows/Mac via Multipass, how to run each part, how to set the
API key, troubleshooting). Update the project documentation text: the five-failure table with the real detection and repair
methods, real measured numbers from `docs/results.md`, fix the concept-figure mismatches (e.g. freeze says "restarted the
web container" but the repair restarts the app).
Done when: a teammate who never saw the project can follow the README to a working demo.

### T16 Demo + presentation  (docs, S)
Build: `docs/demo.md`: a 5–7 minute live demo order (dashboard open → crash → freeze → network → leak → delete db →
show cost and AI cards), who says what, and a **plan B** (a screen recording of a good run, made in advance).
Slide outline: problem, architecture, 5 failures, live demo, results table, lessons learned.
Done when: the team has done one full rehearsal using it.
