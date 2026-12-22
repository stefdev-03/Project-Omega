# Ωmega: project documentation

AI-assisted self-healing LXC containers. This is the text of the project document, updated to match what was built.
How to install and run it: [README](../README.md). Design details: [PLAN.md](../PLAN.md).

> The times under "Measured results" were measured in three full runs on a fresh VM ([results.md](results.md)).
> The other examples with times and costs are illustrations.

## 1. Requirements and tools

| Requirement | Details |
|-------------|---------|
| Host machine | Ubuntu 24.04 (a virtual machine on Windows/Mac) with at least 4 GB RAM, 2 CPU cores and 20 GB of disk |
| Containers | Two LXD containers: `web` (shop) and `db` (database), each limited to 512 MB of memory |
| Network | Internet access for the installation. The AI model also needs it, but the system works without the AI |
| Permissions | Root on the host |

| Tool | Purpose |
|------|---------|
| Ubuntu and LXD (`lxc` command) | Runs the host and the isolated containers |
| Python 3.12 and Flask | The watchdog, the web shop and the dashboard |
| PostgreSQL 16 | Stores products, carts and orders |
| SQLite | Stores incidents, explanations and status. The watchdog writes it, the dashboard reads it |
| `lxc export` / `lxc import` | Backup files, used to restore a deleted container |
| Claude (Anthropic API) | Optional: explains each failure in plain English |

## 2. Project analysis

**What.** Ωmega watches the two containers of a small web shop, repairs them when they fail, and reports what happened, how
long it took and what the downtime cost.

**Why.** Failures are fixed without waiting for a person, the explanations are readable for non-experts, and the dashboard
turns downtime into an estimated cost.

**How.** The watchdog runs on the host and checks both containers every 3 seconds. A failure must be seen in 2 checks in a
row, so one lost packet is not an incident. Then the watchdog repairs, waits 10 seconds and checks again. If it is still
broken, it tries the next, stronger repair. After 3 failed attempts it stops and asks for a human.

### The five failures

| Failure | How we simulate it | How it is detected | Repair steps, in order |
|---------|--------------------|--------------------|------------------------|
| App crash | Kill the shop process (`pkill -9`) | TCP port 8080 is closed | Restart the app → restart the container → restore from backup |
| Memory leak | A script fills the container's memory to 92 % | Memory is at 85 % of the limit or more | Restart the container → restore from backup |
| App freeze | Pause the shop process (`pkill -STOP`) | The port is open, but `/health` does not answer in 2 s | Kill and restart the app → restart the container → restore from backup |
| Network cut | Turn off `eth0` in the web container | Ping gets no answer | Turn `eth0` back on → restart the container |
| Deleted container | Delete the `db` container | The container does not exist | Restore from the newest backup |

A paused app still accepts connections, because the Linux kernel answers for it. That is why a port check alone cannot find
a freeze and the health page is needed.

### AI diagnosis

The explanation is made **after** the repair, in the background, so it never makes a repair slower. The model gets the failure
type, the repair steps, the times and up to 100 log lines, with passwords and keys masked. It returns what happened, the likely
cause, the action taken, a prevention tip and a severity. If there is no API key or no answer within 20 seconds, a prepared text
for that failure type is used, and the dashboard says so. **The demo uses the prepared texts.**

### Cost estimate

Downtime cost = downtime in seconds × cost per second. The rate of $0.73 per second is an example. A downtime of 28 seconds
would cost 28 × 0.73 = $20.44.

- **Time to detect:** from the moment it broke until the second failed check.
- **Time to recover:** from detection until the first good check after the repair. It is always at least 10 seconds, because the
  watchdog waits that long before it checks again.
- **Downtime:** from the moment it broke until the first good check.

### Measured results

Averages of three full runs in a row on a fresh VM. All 15 failures were repaired by the first repair step.
Every run is in [results.md](results.md).

| Failure | Detect (s) | Recover (s) | Downtime (s) | Cost ($) | Repair used |
|---------|-----------:|------------:|-------------:|---------:|-------------|
| App crash | 5.5 | 10.6 | 16.1 | 11.77 | restart the app |
| Memory leak | 8.7 | 11.5 | 20.1 | 14.70 | restart the container |
| App freeze | 6.9 | 10.8 | 17.7 | 12.94 | kill and restart the app |
| Network cut | 5.5 | 10.8 | 16.3 | 11.88 | turn `eth0` back on |
| Deleted container | 5.3 | 19.9 | 25.1 | 18.36 | restore from the newest backup |

### Limits

- Backups are made every 10 minutes, so restoring `db` loses the orders placed after the newest one.
- Only one container is repaired at a time. If its backup is still being written, a restore first waits for it, up to 60 seconds.
- Everything runs on one machine. If that machine fails, nothing repairs it.

## 3. Usage

1. **Build and start:** `sudo bash provision/provision.sh` creates both containers and starts the watchdog as a service.
2. **Watch the log:** `journalctl -u omega-watchdog -f`. Wait until both backups are saved.
3. **Open the dashboard:** `cd /opt/omega && sudo python3 dashboard.py`, then <http://127.0.0.1:5000>.
4. **Trigger a failure:** use a button on the dashboard, or `sudo python3 simulate.py crash` (or `leak`, `freeze`, `network`, `delete`).
5. **Watch the recovery** in the log and on the dashboard.

An example log for a deleted database (the times are made up):

```
14:09:05 [FAIL] db container not found (incident 5, deleted)
14:09:19 [ACT] db: restore_from_backup (ok) restored db from db-20261222-140002-114.tar.gz
14:09:29 [OK] db recovered in 24.0s (incident 5)
14:09:29 [COST] db downtime 28.0s x 0.73 = 20.44
14:09:29 [AI] incident 5: diagnosis requested
```

## What changed from the first version of the document

| First version | Now |
|---------------|-----|
| Figure 2 (freeze): "restarted the web container" | The watchdog kills and restarts the **app**. Restarting the container is only the second step |
| Freeze simulated with a long task | The process is paused with a STOP signal |
| `psutil` reads the health data | Memory comes from LXD. Ping, port and `/health` are checked from the host |
| LXC snapshots and tar | `lxc export` files, stored outside LXD |
| AI returns four parts | Five: the severity is new |
| Figure 4: the AI is called before the container is restored | The AI is called after the recovery |
| Figure 3: a concept with 4 to 9 second recoveries | The real dashboard. Recoveries take at least 10 seconds because of the waiting time |
| Start by hand with `lxc start` and `python3 watchdog.py` | `provision.sh` builds everything and runs the watchdog as a service |
