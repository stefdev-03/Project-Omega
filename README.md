# Ωmega

Self-healing LXC containers for a small web shop. Design: [PLAN.md](PLAN.md). Tasks: [TASKS.md](TASKS.md).

> This README covers setup so far. The full guide is task T15.

## Setup

Everything runs on **Ubuntu 24.04** with at least 4 GB RAM, 2 CPUs and 20 GB disk.

### Windows/Mac: create the VM with Multipass

1. Install Multipass, then open a **new** terminal:
   - Windows: `winget install --id Canonical.Multipass -e`
   - Mac: `brew install --cask multipass`
2. Create the VM and open a shell in it:
   ```
   multipass launch 24.04 --name omega --cpus 2 --memory 4G --disk 20G
   multipass shell omega
   ```
3. Continue below, inside the VM.

### Build everything (inside the VM, or on an Ubuntu 24.04 machine used only for this)

```
git clone https://github.com/stefdev-03/Project-Omega.git
cd Project-Omega
sudo bash provision/provision.sh
```

This installs LXD, builds the `db` and `web` containers, copies the project to `/opt/omega` and starts the watchdog.
Check it:

```
curl 10.10.10.10:8080/ready
journalctl -u omega-watchdog -f
```

To update after a `git pull`, run `provision.sh` again: it keeps the containers and the shop data.

### Break something

```
cd /opt/omega
sudo python3 simulate.py crash      # or leak, freeze, network, delete, all
```

### Start over or remove

- `sudo bash provision/teardown.sh` deletes the containers, all shop data, incidents and backups (it asks first).
- `multipass stop omega` shuts the VM down, `multipass start omega` brings everything back. Shutting down takes a minute
  or more, because LXD stops the containers first. If `multipass restart` is followed by `ssh connection failed`, wait
  and try again.
- `multipass delete --purge omega` deletes the whole VM.
