# Ωmega

Self-healing LXC containers for a small web shop (school project).

Two LXD containers run on one Ubuntu machine: `web` (a Flask shop) and `db` (PostgreSQL). A Python **watchdog** checks both
every 3 seconds. When something breaks, it repairs it, records what happened, and saves an explanation written by an AI model
or, without an API key, a prepared text. A **dashboard** shows status, recovery times and what the downtime cost.
**`simulate.py`** breaks things on purpose.

| Failure | Break it with | Noticed because | First repair |
|---------|---------------|-----------------|--------------|
| App crash | `simulate.py crash` | port 8080 is closed | restart the app |
| Memory leak | `simulate.py leak` | memory is at 85 % of the limit or more | restart the container |
| App freeze | `simulate.py freeze` | `/health` does not answer in 2 s | kill and restart the app |
| Network cut | `simulate.py network` | ping gets no answer | turn `eth0` back on |
| Deleted container | `simulate.py delete` | the container is gone | restore from the newest backup |

More: [project documentation](docs/documentation.md) · [design and contracts](PLAN.md) · [task board](TASKS.md) ·
[rules for contributors](CLAUDE.md)

## Quick start

**Using an AI agent?** Tell it: "Read docs/vm-setup.md and set up the VM." ([the instructions](docs/vm-setup.md))

You need **Ubuntu 24.04** with at least 4 GB RAM, 2 CPUs and 20 GB disk, used only for this project: the setup script
installs packages into the system Python. On Windows or Mac, make a virtual machine first (step 1). On Ubuntu, start at step 2.

### 1. Windows/Mac: create the VM with Multipass

Install Multipass, then open a **new** terminal:

- Windows: `winget install --id Canonical.Multipass -e`
- Mac: `brew install --cask multipass`

Create the VM and open a shell in it:

```
multipass launch 24.04 --name omega --cpus 2 --memory 4G --disk 20G
multipass shell omega
```

### 2. Build everything (inside the VM)

```
git clone https://github.com/stefdev-03/Project-Omega.git
cd Project-Omega
sudo bash provision/provision.sh
```

This installs LXD, builds both containers, copies the project to `/opt/omega` and starts the watchdog. Check the shop:

```
curl 10.10.10.10:8080/ready
```

Then follow the watchdog's log (Ctrl+C stops following, not the watchdog):

```
journalctl -u omega-watchdog -f
```

**Wait for `backup of db saved` and `backup of web saved`** before you break anything. The first backups can take
a few minutes. They run in the background, so the containers are checked meanwhile.

### 3. Start the dashboard (inside the VM)

```
cd /opt/omega
sudo python3 dashboard.py
```

It needs `sudo` because its buttons start `simulate.py`, which writes to the watchdog's database. Leave this terminal open.

On an Ubuntu desktop, open <http://127.0.0.1:5000>. The shop is at <http://10.10.10.10:8080>.

### 4. Windows/Mac: open it in your own browser

The dashboard only accepts connections from its own machine, so use an SSH tunnel. In a second terminal **on your computer**,
make a key once (press Enter at the questions) and give it to the VM:

```
ssh-keygen -t ed25519 -f omega_key
multipass transfer omega_key.pub omega:/home/ubuntu/omega_key.pub
multipass exec omega -- sh -c "cat /home/ubuntu/omega_key.pub >> /home/ubuntu/.ssh/authorized_keys"
```

Look up the VM's IPv4 address (use the one that is not `10.10.10.1`), then open the tunnel with it and leave it open:

```
multipass info omega
ssh -i omega_key -L 5000:127.0.0.1:5000 -L 8080:10.10.10.10:8080 ubuntu@<VM address>
```

Now <http://127.0.0.1:5000> is the dashboard and <http://127.0.0.1:8080> is the shop. `omega_key` is a private key: do not
commit it.

### 5. Break something

Use the buttons on the dashboard, or in another VM terminal:

```
cd /opt/omega
sudo python3 simulate.py crash      # or leak, freeze, network, delete
sudo python3 simulate.py all        # all five in turn, then a results table
```

`delete` removes the real `db` container. Shop orders made after its newest backup are lost.

## Everyday use

| What | How (inside the VM) |
|------|---------------------|
| Is the watchdog running? | `systemctl status omega-watchdog` |
| Stop or start it | `sudo systemctl stop omega-watchdog` / `start` |
| See the containers | `sudo lxc list` |
| Update after `git pull` | run `sudo bash provision/provision.sh` in your clone again: containers and shop data are kept |
| Delete containers, shop data, incidents, backups | `sudo bash provision/teardown.sh` (asks first) |

On your computer: `multipass stop omega` and `multipass start omega` turn the VM off and on (stopping can take a minute or
more). `multipass delete --purge omega` deletes the whole VM.

**Settings** are in [config.yaml](config.yaml). Change them in your clone and run `provision.sh` again, because it overwrites
`/opt/omega/config.yaml`. For a quick test, edit `/opt/omega/config.yaml` and run `sudo systemctl restart omega-watchdog`.

## AI explanations (optional)

Without an API key everything works and the explanations are prepared texts. The dashboard then says "Standard explanation, not
written by AI". To use the AI, create the key file inside the VM:

```
sudo mkdir -p /etc/omega
sudo touch /etc/omega/omega.env
sudo chmod 600 /etc/omega/omega.env
sudo nano /etc/omega/omega.env
```

Put this line in it, with your own key, and never commit it:

```
ANTHROPIC_API_KEY=...
```

Restart the watchdog and try one sample call. The last line should say `source: ai`:

```
sudo systemctl restart omega-watchdog
sudo sh -c 'set -a; . /etc/omega/omega.env; cd /opt/omega; python3 -m omega.ai'
```

With a key, the failure details and up to 100 log lines are sent to Anthropic. Text that looks like a password or key is
masked first. The call to the real API has not been tested yet (see T10 on the task board).

## Work on the code (any system, no LXD needed)

With Python 3.12:

```
python -m pip install -r requirements.txt
python -m pytest
```

To see the dashboard page with sample data, run `python dashboard.py` and open <http://127.0.0.1:5000/?sample>.

## Troubleshooting

| Problem | What to do |
|---------|------------|
| Dashboard says the watchdog is **STALE** | It stopped or hangs. Look at `journalctl -u omega-watchdog -n 50`, then run `sudo systemctl restart omega-watchdog` |
| The failure buttons are grey | The watchdog is not running, or that container is not healthy yet. The page shows the reason |
| A container **needs a human** | Three repairs failed, so the watchdog leaves it alone. Look at `sudo lxc list` and `sudo lxc exec web -- journalctl -u shop -n 50`, and fix it by hand. The watchdog takes over again when it is healthy |
| `delete` says there is no backup | Wait until the log says `backup of db saved` |
| `cannot use ... omega.db ... (try sudo)` | Run `simulate.py` and `dashboard.py` with `sudo` |
| A container is "still booting" after the VM starts | Normal: containers get up to 60 seconds (`boot_wait_s`) before failures count |
| The shop says it is unavailable | The app works but the database does not answer. Look at the `db` container |
| `multipass shell` fails after a restart | The VM is still starting or stopping. Wait and try again |
| `multipass info` shows no address to connect to | This can happen when Multipass uses VirtualBox. The tunnel in step 4 needs an address: use Hyper-V (Windows Pro) instead |
| `provision.sh` stopped with an error | Read the last messages and run it again: it is safe to repeat |
