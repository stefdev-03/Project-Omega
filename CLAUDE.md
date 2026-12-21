# Ωmega: rules for every agent and developer

Several agents (on different accounts) and five students work on this repo at the same time.
Nobody assigns work: **you choose a task yourself** from [TASKS.md](TASKS.md). These rules make sure two agents
never work on the same task without knowing it.

Design and contracts: [PLAN.md](PLAN.md). This is a school project: keep it simple, make the demo work.

## 1. Claiming a task (the lock is a git push to `main`)

1. Get the latest board:
   ```
   git checkout main
   git pull --rebase
   ```
2. In `TASKS.md`, pick a task whose **Status is `todo`** and whose dependencies are `done` (or only `(soft)`).
   Prefer tasks that unblock others (see "Suggested parallel start"). **Only one active claim per agent.**
3. Edit **only that task's line**: Status `claimed`, Owner `<your name or agent id>`, Branch `task/<ID>-<short-name>`,
   Updated `<YYYY-MM-DD HH:MM>`.
4. Commit and push the claim **by itself, straight to `main`, before writing any code**:
   ```
   git add TASKS.md
   git commit -m "claim: T05 health checks"
   git push
   ```
5. **If the push is rejected**, someone pushed first:
   ```
   git pull --rebase
   ```
   - If **the other side also changed your task's line** (it now shows `claimed` with another owner):
     **you lost the claim.** Run `git rebase --abort` if a rebase is in progress, then
     `git reset --hard origin/main`, and go back to step 2 to pick another task.
   - If the conflict is only because someone changed a **neighbouring line** (git flags lines next to each other as
     a conflict): keep their lines as they are and your one line as you wrote it, then
     `git add TASKS.md`, `git rebase --continue`, `git push`.
   - If it rebases cleanly and the line is still yours, run `git push` again.
6. Your claim is valid only once it is on `origin/main`. Then create your branch and start:
   ```
   git checkout -b task/T05-health-checks
   git push -u origin task/T05-health-checks
   ```
   If the repo is on GitHub, open a **draft PR** right away, titled `T05: health checks`, so everyone can see progress.

## 2. While working

- Work only on your branch. Commit and push at least once a day: commits are your "still alive" signal.
- Stay inside the files your task owns (PLAN.md §3). If you must touch a shared file (`store.py`, `config.yaml`,
  `lxd.py`, `requirements.txt`), keep the change small and **add** things rather than renaming or removing them.
- Need to change a **contract** (DB schema, function names, config keys, API JSON, LXD adapter)? Update the matching
  PLAN.md section **and** add a line to PLAN.md §13 "Decisions log" in the same PR, and mention it in the PR description.
  Never change a contract silently.
- Found extra work? Add a new row at the **bottom** of the board (next free ID, status `todo`) in a small commit to `main`.
  Don't grow your own task.
- Blocked? Set your line to `blocked`, write why in the Notes column, and push it to `main`.

## 3. Finishing

1. `git pull --rebase origin main` into your branch (or merge main) and make sure `pytest` passes.
2. Set your line to `review` and push that to `main` (one-line commit `status: T05 review`).
3. Merge your branch into `main` (on GitHub, by merging the PR) when:
   - tests pass, and
   - someone else (another agent or a student) left an OK, **or** 24 h passed with no objection. School project: don't wait forever.
4. In the same push as the merge (or right after), set your line to `done`. You may now claim a new task.

## 4. Stale claims and takeovers

A claim is **stale** if its branch has had no new commit for **24 hours** and the board line wasn't updated.
To take it over: write `taken over from <old owner>` in Notes, set yourself as Owner, push to `main` the same way as a
claim, and continue on the **same branch** (don't throw away their work). If the old owner comes back, they talk to
you first, in a PR comment or the Notes column.

## 5. Commit and branch conventions

- Branch: `task/<ID>-<short-name>`, e.g. `task/T10-ai-diagnosis`.
- Commit message starts with the task ID: `T10: add template fallback`.
- Board-only commits: `claim: T10 …`, `status: T10 review`, `status: T10 done`, `task: add T20 …`.
- Never force-push `main`. Never commit `omega.db`, `backups/`, `.env` or API keys.

## 6. Technical ground rules

- Python 3.12, Flask, pytest. Host code lives in `omega/`; the shop in `shop/`.
- Only `omega/lxd.py` may call the `lxc` CLI. Only `omega/store.py` may run SQL. Tests use `FakeLXD` and a temp DB.
- Unit tests must run on Windows/Mac without LXD. Real LXD testing happens in the Ubuntu VM (see README).
- The watchdog must never wait on the AI. AI code must always have a template fallback.
- Before writing code that calls the Claude API, load the **claude-api** skill.
