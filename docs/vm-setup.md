# Set up the VM (instructions for an AI agent)

**For people:** open your agent in this repository and say: *"Read docs/vm-setup.md and set up the VM."*
To do it by hand, the [README](../README.md) is easier to follow.

**For the agent:** follow the steps in order. Run the commands on the user's computer. Each step ends with a check: do not
continue until it passes. Setup takes about 10 minutes, mostly waiting, so run the long commands in the background if you can.

## The result

One Ubuntu 24.04 VM called `omega` with everything inside it:

| What | Value |
|------|-------|
| VM size | 2 CPUs, 4 GB RAM, 20 GB disk |
| Container `web` | the shop, `10.10.10.10:8080` |
| Container `db` | PostgreSQL, `10.10.10.20:5432` |
| Installed project | `/opt/omega` (the clone is in `/home/ubuntu/Project-Omega`) |
| Watchdog | systemd service `omega-watchdog`, starts with the VM |
| Dashboard | port 5000 inside the VM, reached through an SSH tunnel |

## Rules

- **Never delete, purge or rebuild a VM that already exists** without asking the user. If `omega` is taken, ask whether to use
  it or to create one with another name, and then use that name in every command below.
- Ask before you install Multipass. The user may have to approve a Windows prompt or restart the computer.
- Use `multipass exec`, not `multipass shell`: the shell is interactive and will hang an agent.
- Run only one `simulate.py` at a time. Two at once break things on top of each other and give misleading results.
- An API key is optional. Never ask the user to paste one in the chat, and never commit one.

## 1. Check the computer

The user needs about 4 GB of free memory, 20 GB of free disk and internet access.

```
multipass version
multipass list
```

If `multipass` is not found, ask the user, then install it and open a **new** terminal:

- Windows: `winget install --id Canonical.Multipass -e`
- Mac: `brew install --cask multipass`

**On a computer that already runs Ubuntu 24.04** no VM is needed, but ask first: the setup installs packages into the system
Python. Then skip step 2 and run the part between the quotes in steps 3 to 5 directly.

**Check:** `multipass list` works and shows no VM called `omega`.

## 2. Create the VM

```
multipass launch 24.04 --name omega --cpus 2 --memory 4G --disk 20G --timeout 900
```

**Check:** `multipass list` shows `omega` as `Running` with an IPv4 address.

## 3. Build the project

```
multipass exec omega -- git clone https://github.com/stefdev-03/Project-Omega.git
multipass exec omega -- sudo bash Project-Omega/provision/provision.sh
```

The second command takes 3 minutes or more. It is safe to run again if it fails.

**Check:** it ends with `==> Done` and a table with `db` and `web`, both `RUNNING`.

## 4. Wait for the first backups

Nothing may be broken before both backups exist, because a deleted container is restored from its backup. This takes about
a minute. Repeat the command until it shows **both** `backup of db saved` and `backup of web saved`:

```
multipass exec omega -- sudo journalctl -u omega-watchdog -o cat --no-pager -n 20
```

**Check:** both lines are there, and the shop answers `{"ok":true}`:

```
multipass exec omega -- curl -s 10.10.10.10:8080/ready
```

## 5. Start the dashboard

This starts it in the background, so no terminal has to stay open. It stops when the VM stops: run it again after a restart.

```
multipass exec omega -- sudo systemd-run --unit=omega-dashboard --collect --working-directory=/opt/omega python3 dashboard.py
```

**Check:** this prints JSON with `"alive":true`:

```
multipass exec omega -- curl -s http://127.0.0.1:5000/api/status
```

## 6. Open it in the user's browser

The dashboard only accepts connections from inside the VM, so make an SSH tunnel. Run this in the user's home folder, **not**
in the repository, because `omega_key` is a private key. If `omega_key` already exists there, use it and skip `ssh-keygen`.

Make the key. In PowerShell:

```
ssh-keygen -q -t ed25519 -N '""' -f omega_key
```

In bash or zsh:

```
ssh-keygen -q -t ed25519 -N "" -f omega_key
```

Give it to the VM and look up the address:

```
multipass transfer omega_key.pub omega:/home/ubuntu/omega_key.pub
multipass exec omega -- sh -c "cat /home/ubuntu/omega_key.pub >> /home/ubuntu/.ssh/authorized_keys"
multipass exec omega -- hostname -I
```

Use the **first** address that is not `10.10.10.1`. The tunnel must stay open, so run it in the background or give the user the
command for their own terminal:

```
ssh -i omega_key -o StrictHostKeyChecking=accept-new -N -L 5000:127.0.0.1:5000 -L 8080:10.10.10.10:8080 ubuntu@<address>
```

**Check:** <http://127.0.0.1:5000> shows "Everything is healthy" and <http://127.0.0.1:8080> shows the shop.

## 7. Prove that it repairs itself

Tell the user first: this breaks the demo shop on purpose and takes about 2 minutes. It also deletes and restores the `db`
container, so orders made after the last backup are lost.

```
multipass exec omega --working-directory /opt/omega -- sudo python3 simulate.py all
```

**Check:** all five rows say `ok`. Compare with the measured times in [results.md](results.md), if that file exists.

## Tell the user when you are done

- The name of the VM, and the results table from step 7.
- The two addresses, and that they only work while the tunnel is open.
- How to turn the VM off and on: `multipass stop omega` and `multipass start omega`. After a start, wait a minute, then repeat
  step 5 and the tunnel command from step 6. The VM's address may have changed.
- Anything that failed or that you skipped.
- For the demo itself: [demo.md](demo.md).

## If something goes wrong

| Problem | What to do |
|---------|------------|
| Git Bash on Windows turns `/opt/omega` into `C:/Program Files/Git/...` | Use PowerShell, or put `MSYS_NO_PATHCONV=1` before the command |
| `multipass transfer` says "Cannot specify an instance name for both source and destination" | It reads `C:` as a VM name. Go to the file's folder and use only the file name |
| `multipass launch` times out | Look at `multipass list`. If the VM is `Running`, continue with step 3 |
| `git clone` says the folder already exists | Update it: `multipass exec omega -- git -C Project-Omega pull` |
| `provision.sh` fails | Read its last messages and run it again |
| `/ready` does not answer `{"ok":true}` | `multipass exec omega -- sudo lxc list`, then `multipass exec omega -- sudo lxc exec web -- journalctl -u shop -n 50 --no-pager` |
| "Unit omega-dashboard was already loaded" | The dashboard is already running |
| Port 5000 or 8080 is in use on the computer | Change the first number, for example `-L 5001:127.0.0.1:5000`, and open that port |
| The VM's state is `Unknown` | Do not delete it. Tell the user. Restarting the computer may help |

More problems and solutions: [usage and troubleshooting](usage.md#troubleshooting).
