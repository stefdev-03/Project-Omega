# Ωmega

**A small web shop that repairs itself.** We break it in five ways, and it is back online in about 20 seconds without anyone
typing a command. School project.

![The Ωmega dashboard: status, downtime cost, repair times and an explained incident](docs/images/dashboard.png)

## How it works

- Two LXD containers run on one Ubuntu machine: `web` (the shop) and `db` (its database).
- A **watchdog** checks both every 3 seconds. When something breaks, it tries the smallest repair first, then stronger ones.
- A **dashboard** shows what happened, how long it took, what the downtime cost, and an explanation in plain English.

| Failure | How it is noticed | First repair | Average downtime |
|---------|-------------------|--------------|-----------------:|
| App crash | the port is closed | restart the app | 16 s |
| Memory leak | memory is at 85 % or more | restart the container | 20 s |
| App freeze | the health page does not answer | kill and restart the app | 18 s |
| Network cut | ping gets no answer | turn the network back on | 16 s |
| Deleted database | the container is gone | restore from the newest backup | 25 s |

Measured on a real VM: 15 of 15 failures repaired ([all results](docs/results.md)).

## Quick start

**Using an AI agent?** Open it in this repository and say: *"Read docs/vm-setup.md and set up the VM."*

**By hand**, on Windows or Mac (on Ubuntu 24.04, start at step 2):

**1. Create the VM.** Install [Multipass](https://canonical.com/multipass), then:

```
multipass launch 24.04 --name omega --cpus 2 --memory 4G --disk 20G
multipass shell omega
```

**2. Build everything** (inside the VM, about 5 minutes). It installs packages into the system Python, so use a machine that
is only for this project:

```
git clone https://github.com/stefdev-03/Project-Omega.git
cd Project-Omega
sudo bash provision/provision.sh
```

Follow the log until it says `backup of db saved` **and** `backup of web saved`, then press Ctrl+C:

```
journalctl -u omega-watchdog -f
```

**3. Start the dashboard** (inside the VM) and leave this terminal open:

```
cd /opt/omega && sudo python3 dashboard.py
```

**4. Open it in your browser.** The dashboard is only reachable from inside the VM, so make a tunnel. Run this in a second
terminal **on your computer**, in your home folder:

```
ssh-keygen -t ed25519 -f omega_key
multipass transfer omega_key.pub omega:/home/ubuntu/omega_key.pub
multipass exec omega -- sh -c "cat /home/ubuntu/omega_key.pub >> /home/ubuntu/.ssh/authorized_keys"
multipass info omega
ssh -i omega_key -L 5000:127.0.0.1:5000 -L 8080:10.10.10.10:8080 ubuntu@<VM address>
```

`<VM address>` is the IPv4 address from `multipass info` that is not `10.10.10.1`. `omega_key` is a private key: never commit it.

Now open the dashboard at <http://127.0.0.1:5000> and the shop at <http://127.0.0.1:8080>.

**5. Break something** with the buttons on the dashboard, or run all five failures in a VM terminal:

```
cd /opt/omega && sudo python3 simulate.py all
```

![The web shop that Ωmega protects](docs/images/shop.png)

## More

| | |
|---|---|
| [Usage and troubleshooting](docs/usage.md) | everyday commands, settings, the optional AI key, fixes for problems |
| [VM setup for AI agents](docs/vm-setup.md) | step by step, with a check after each step |
| [Demo script](docs/demo.md) | the live demo and the slides |
| [Project documentation](docs/documentation.md) | requirements, analysis, results |
| [Design and contracts](PLAN.md) | how the parts fit together |
| [Task board](TASKS.md) and [rules](CLAUDE.md) | read these before you change code |

**Work on the code** (any system, Python 3.12, no VM needed):

```
python -m pip install -r requirements.txt
python -m pytest
```
