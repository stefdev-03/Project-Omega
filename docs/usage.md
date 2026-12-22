# Usage and troubleshooting

How to install Ωmega: [README](../README.md).

## Everyday use

| What | How (inside the VM) |
|------|---------------------|
| Is the watchdog running? | `systemctl status omega-watchdog` |
| Stop or start it | `sudo systemctl stop omega-watchdog` / `start` |
| Break one thing | `cd /opt/omega && sudo python3 simulate.py crash` (or `leak`, `freeze`, `network`, `delete`) |
| See the containers | `sudo lxc list` |
| Update after `git pull` | run `sudo bash provision/provision.sh` in your clone again: containers and shop data are kept |
| Delete containers, shop data, incidents, backups | `sudo bash provision/teardown.sh` (asks first) |

On your computer: `multipass stop omega` and `multipass start omega` turn the VM off and on (stopping can take a minute or
more). `multipass delete --purge omega` deletes the whole VM.

**Settings** are in [config.yaml](../config.yaml). Change them in your clone and run `provision.sh` again, because it overwrites
`/opt/omega/config.yaml`. For a quick test, edit `/opt/omega/config.yaml` and run `sudo systemctl restart omega-watchdog`.

`delete` removes the real `db` container. Shop orders made after its newest backup are lost.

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
masked first. The call to the real API has not been tested yet (see T10 on the [task board](../TASKS.md)).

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
| `multipass info` shows no address to connect to | This can happen when Multipass uses VirtualBox. The tunnel (README, step 4) needs an address: use Hyper-V (Windows Pro) instead |
| `provision.sh` stopped with an error | Read the last messages and run it again: it is safe to repeat |

## See the dashboard without a VM

On any computer with Python, run `python -m pip install -r requirements.txt` once, then `python dashboard.py`, and open
<http://127.0.0.1:5000/?sample>. It shows sample data.
