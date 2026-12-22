# Measured results (T14)

`simulate.py all` passed **3 times in a row** on a fresh VM: 15 failures, 15 repaired, each by the first repair step.

- **Date:** 2026-12-23
- **Machine:** new Multipass VM on Windows 11 (2 CPUs, 4 GB RAM, 20 GB disk), Ubuntu 24.04.5, Python 3.12.3, LXD 6.10.3
- **Code:** commit `772af84`, built with `provision.sh`, no settings changed
- **AI:** no API key, so the explanations are the prepared texts (`template`)

## Average of the three runs

| Failure | Detect (s) | Recover (s) | Downtime (s) | Cost ($) | Repair used |
|---------|-----------:|------------:|-------------:|---------:|-------------|
| App crash | 5.5 | 10.6 | 16.1 | 11.77 | restart the app |
| Memory leak | 8.7 | 11.5 | 20.1 | 14.70 | restart the container |
| App freeze | 6.9 | 10.8 | 17.7 | 12.94 | kill and restart the app |
| Network cut | 5.5 | 10.8 | 16.3 | 11.88 | turn `eth0` back on |
| Deleted container | 5.3 | 19.9 | 25.1 | 18.36 | restore from the newest backup |

Recovery always includes the 10 seconds that the watchdog waits before it checks again. Cost uses the example rate of $0.73
per second.

## All runs

### Run 1

| failure | detect s | recover s | downtime s | cost  | AI source | result |
|---------|----------|-----------|------------|-------|-----------|--------|
| crash   | 5.9      | 10.6      | 16.5       | 12.02 | template  | ok     |
| leak    | 9.0      | 11.5      | 20.4       | 14.93 | template  | ok     |
| freeze  | 7.9      | 10.8      | 18.7       | 13.66 | template  | ok     |
| network | 4.1      | 10.8      | 14.9       | 10.89 | template  | ok     |
| delete  | 4.9      | 20.0      | 24.8       | 18.13 | template  | ok     |

### Run 2

| failure | detect s | recover s | downtime s | cost  | AI source | result |
|---------|----------|-----------|------------|-------|-----------|--------|
| crash   | 5.4      | 10.6      | 16.0       | 11.70 | template  | ok     |
| leak    | 8.6      | 11.5      | 20.1       | 14.68 | template  | ok     |
| freeze  | 7.5      | 10.8      | 18.4       | 13.42 | template  | ok     |
| network | 5.8      | 10.8      | 16.7       | 12.17 | template  | ok     |
| delete  | 5.7      | 20.1      | 25.8       | 18.83 | template  | ok     |

### Run 3

| failure | detect s | recover s | downtime s | cost  | AI source | result |
|---------|----------|-----------|------------|-------|-----------|--------|
| crash   | 5.3      | 10.6      | 15.9       | 11.59 | template  | ok     |
| leak    | 8.4      | 11.5      | 19.9       | 14.50 | template  | ok     |
| freeze  | 5.3      | 10.8      | 16.1       | 11.73 | template  | ok     |
| network | 6.5      | 10.7      | 17.2       | 12.58 | template  | ok     |
| delete  | 5.2      | 19.6      | 24.8       | 18.12 | template  | ok     |

## Also checked

- `provision.sh` built two fresh VMs without errors. On the first one it took about 3 minutes.
- Each failure was also triggered by hand, one at a time. After every repair the shop's `/ready` page answered OK.
- The dashboard was opened through the SSH tunnel and its **Crash the app** button was used. No errors in the browser console.
- `check_interval_s`, the thresholds and the timeouts did not need tuning.

**Not tested here:** the AI with a real API key, and deleting `db` while its backup is being written.
