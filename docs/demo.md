# Demo and presentation

A live demo of 5 to 7 minutes, a plan B, and the slide outline. Setup: [README](../README.md). Problems: [usage and troubleshooting](usage.md).

> **Before you use this:** the team must rehearse this once. The failures were measured on a real VM (T14): from breaking to
> healthy takes 16 to 20 seconds, and about 25 seconds for the deleted database ([results.md](results.md)).
> The start times in the table below are estimates. Write down the real ones in the rehearsal.

## Who does what

A suggestion, based on the roles in the project document. Swap freely, but keep one person on the keyboard.

| Person | In the demo |
|--------|-------------|
| Marko | Opening, then the explanations and the cost |
| Stefan | The two containers and the shop |
| Leon | The keyboard: breaks things |
| Martin | Explains what the dashboard shows |
| Blagoja | The repairs and the backup restore |

## The day before

- [ ] Run `sudo python3 simulate.py all` in `/opt/omega`. All five rows must say `ok`.
- [ ] Rehearse this page once with a timer.
- [ ] Record the plan B video (below) and put it on the laptop **and** on a USB stick.
- [ ] Decide what to say about AI: without an API key, the explanations are prepared texts. Say so openly.

## 20 minutes before

1. Start the VM (`multipass start omega`) and open a shell in it (`multipass shell omega`).
2. Make sure no backup starts during the demo. Backups run in the background, but if `db` is deleted while it is being
   backed up, the restore first waits for that backup, up to 60 seconds. Set the interval to one hour:
   ```
   sudo sed -i 's/interval_s: 600/interval_s: 3600/' /opt/omega/config.yaml
   grep interval_s /opt/omega/config.yaml
   ```
   The second command must show `interval_s: 3600`. The next `provision.sh` run sets it back.
3. Start with an empty history. This **deletes all recorded incidents**, so save the results table first if you still need it:
   ```
   sudo systemctl stop omega-watchdog
   sudo sh -c 'rm -f /opt/omega/omega.db /opt/omega/omega.db-*'
   sudo systemctl start omega-watchdog
   ```
4. Follow the log. Wait for **both** `backup of db saved` and `backup of web saved`. You now have almost an hour:
   ```
   journalctl -u omega-watchdog -f
   ```
5. In a second VM terminal, start the dashboard:
   ```
   cd /opt/omega && sudo python3 dashboard.py
   ```
6. On Windows/Mac, open the SSH tunnel (README, step 4).
7. Open three windows: the dashboard (<http://127.0.0.1:5000>), the shop (<http://127.0.0.1:8080> through the tunnel, or
   <http://10.10.10.10:8080> on Ubuntu) and the log with large text.
8. Place one order in the shop. It is made after the backup, so it will be lost in the last step. That is part of the story.

**Ready when** the headline says "Everything is healthy" and all five buttons can be used.

## The live demo (about 6 and a half minutes)

A repair takes at least 10 seconds, because the watchdog waits that long before it checks again. Use this time to explain.
**Wait for "Everything is healthy" before the next failure.**

| Time | Do | Show | Say |
|------|----|------|-----|
| 0:00 | Open the shop, then the dashboard | Products, then four healthy cards | **Stefan:** "This is a small shop. The website and its database run in two separate containers. A program called the watchdog checks both every 3 seconds." |
| 0:45 | Press **Crash the app** | The web card changes, then the incident appears | **Leon:** "I just killed the shop." **Martin:** "The watchdog saw a closed port twice in a row, so it is sure. It restarts only the app, the smallest repair." |
| 1:30 | Press **Freeze the app** | The incident "App frozen" | **Leon:** "Now the app is paused, not dead. Its port still accepts connections, so a simple port check would say it is fine. The health page finds it." |
| 2:15 | Press **Cut the network** | The incident "Network down" | **Blagoja:** "The container runs, but nobody can reach it. The watchdog turns the network back on without a restart." |
| 3:00 | Press **Leak memory** | The incident "Memory nearly full" | **Blagoja:** "A program fills the memory. At 85 percent the watchdog restarts the container, before Linux starts killing programs." |
| 4:00 | Press **Delete the container** and confirm | The database card, then the log | **Leon:** "The worst case: the whole database is gone." **Blagoja:** "It is rebuilt from the newest backup. Orders made after that backup are lost, and the dashboard warns about it." |
| 5:00 | Reload the shop | The products are back | **Stefan:** "Nobody typed a repair command." |
| 5:20 | Click two incidents | Diagnosis, repair steps, log lines | **Marko:** "Each failure gets an explanation in plain English. It is written after the repair, so it never slows it down. Today you see our prepared texts. With an API key, an AI model writes them from the logs." |
| 6:00 | Point to the cost and the chart | Total cost, detect and recover times | **Marko:** "Downtime times 73 cents per second, an example rate. Now you can see which failure is the most expensive." |

**Short of time?** Skip the network step, then the memory step. Never skip the delete step.

## If something goes wrong

| What you see | What to do |
|--------------|------------|
| The buttons are off | Read the line under them. Usually the container is still recovering: wait a few seconds |
| "The watchdog is STALE" | Run `sudo systemctl restart omega-watchdog` and wait for "Everything is healthy" |
| "Nothing was detected in 60 s" | Look for an error in the terminal where `dashboard.py` runs |
| "Needs a human" | Say: "This is the safety stop: after three attempts it asks a person instead of making it worse." Then go to plan B |
| The page does not load | Is `dashboard.py` running? Is the SSH tunnel open? |
| The chart is missing | There is no internet. The page shows a table instead: continue |

**The rule:** if something is not fixed after 60 seconds, switch to the video and continue talking.

## Plan B: the recording

- Record the screen during one good run of the table above, with the dashboard and the log visible.
- On Windows 11 press Win+Shift+R (Snipping Tool), on a Mac press Cmd+Shift+5.
- Do not cut out the waiting: the real times are the proof. Say openly that it is a recording.
- If there is no video either, run `python dashboard.py` on the laptop and open <http://127.0.0.1:5000/?sample>. It shows
  **sample data**, so say that too.

## Slide outline

| # | Slide | Content |
|---|-------|---------|
| 1 | Ωmega: containers that repair themselves | Names, one sentence: "We break a web shop in five ways and it fixes itself." |
| 2 | The problem | A small shop has nobody awake at 3 a.m. Every second offline costs money. Error messages are hard to read |
| 3 | How it is built | Picture: `web` and `db`, the watchdog, the event store, the dashboard, the optional AI |
| 4 | Five failures, five repairs | The table from the README. One line about the freeze: the port is open, but the app is not working |
| 5 | How it decides | Two failed checks in a row → smallest repair → wait 10 s → check → stronger repair → after 3 attempts, a human |
| 6 | **Live demo** | Only the title |
| 7 | Results | The table of averages from [results.md](results.md): 15 of 15 failures repaired |
| 8 | What we learned | See below |
| 9 | Limits and next steps | One repair at a time. Orders after the last backup are lost. Everything is on one machine. Next: alerts (T18) |
| 10 | Questions | The link to the repository |

**What we learned** (all from this project):

- A port check is not enough: a paused app still accepts connections.
- `systemd` can restart a crashed app by itself. We had to turn that off, or it would hide the failure from the watchdog.
- Keep the AI out of the repair: if it is slow or offline, the shop is still fixed.
- File cache counts as used memory. Automatic updates could look like a memory leak, so they are off in the containers.
- Slow work must not block the watchdog. Our first backups took about 2 minutes and stopped all checks, so now they run in the
  background.

## Questions the teacher may ask

- **Why not only `systemd` or Docker restarts?** They restart a process that stopped. They do not notice a paused app without an
  extra health check, and they do not bring back a deleted database.
- **Who watches the watchdog?** `systemd` restarts it if it stops. It also writes a heartbeat, and the dashboard shows STALE when
  that is more than 10 seconds old.
- **Can the AI break something?** No. It only writes text after the repair. It cannot run commands.
- **Is customer data sent to the AI?** Only with an API key: the failure details and up to 100 log lines. Text that looks like
  a password or key is masked first.
- **Where does $0.73 per second come from?** It is an example. A real shop would use its own sales per second (`config.yaml`).
- **What if two things break at once?** They are repaired one after the other, the database first.
