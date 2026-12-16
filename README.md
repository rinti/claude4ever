# claude4ever

`claude4ever` works a folder of task files. It gives each task a fresh headless Claude Code session, runs the tasks in order, and stops when no task can run. It waits out usage limits on its own, and it collects in `QUESTIONS.md` only what needs you.

It is one Python file that uses only the standard library (Python 3.12 or later). It needs `claude` on `PATH`.

## Install

```
ln -s ~/dev/claude4ever/claude4ever ~/.local/bin/claude4ever
```

## Try it

```
cp -R ~/dev/claude4ever/example /tmp/c4e && cd /tmp/c4e
claude4ever run
```

Two sessions run: one writes `hello.txt`, the next writes `goodbye.txt`, and each sets its task's Status line to `built`.

## The queue folder

A task is a top-level `*.md` file in the folder that has a `- Status:` line. Files without a Status line, such as a README or a checklist, are not tasks. Files that end in `.todo.md` are not tasks either.

```
# Name change

- Status: not started.
- Depends on: 01, 03 (the upload field), 05 to 08.

What to build, and when it is done.
```

- **Id**: the file name before the first `-`, for example `07a` for `07a-card-cancellation.md`.
- **Order**: the natural order of the file names, so `2-x` comes before `10-x`.
- **Status**: starts with one of `not started`, `in progress`, `built`, `done` or `blocked`.
  - A session sets `built` when it has finished and verified the task.
  - You set `done` when you accept the task.
  - `built` and `done` both let dependent tasks start.
- **Depends on** (optional): ids and ranges (`05 to 08`) in queue order, separated by commas. `nothing` and `none` mean no dependencies. Text in parentheses, and everything after the first `. `, is ignored.

The next task is the first one that can run and whose dependencies are all `built` or `done`. A blocked task holds back every task that depends on it. The other tasks still run.

claude4ever writes these files in the folder:

- `logs/run.log`: one line for each session start and end.
- `logs/<id>-<n>.jsonl`: each session's stream. Open a finished session with `claude --resume <name>-<id>-<n>`.
- `QUESTIONS.md`: what needs you.
- `STOP`: written by `claude4ever stop`.

## Commands

`<queue>` is the current folder when you leave it out.

| Command | What it does |
|---|---|
| `claude4ever start [<queue>]` | Works the queue in the background. Output goes to `logs/nohup.out`. Prints the pid. |
| `claude4ever run [<queue>]` | Works the queue in the foreground. |
| `claude4ever list [<queue>]` | Shows each task's id, state, and the tasks it waits on. |
| `claude4ever stop [<queue>]` | Stops before the next session. The running session finishes first. |
| `claude4ever stop [<queue>] <id>` | Keeps going until task `<id>` can no longer run, then stops. |
| `claude4ever dashboard [<queue>] [--port N]` | Serves a read-only page for the queue on `127.0.0.1`. Prints the URL. |

A new start deletes a STOP file that would end it at once. Only one run works a queue at a time. When a run is killed, the next start takes over its lock. It also waits for the session the killed run left running, and logs how that session ended.

## Dashboard

`claude4ever dashboard` serves a web page for one queue until you press Ctrl-C. The default URL is `http://127.0.0.1:8484/`. `--port N` picks another port, and `--port 0` takes any free one. The page changes nothing in the queue.

- **Tasks.** Each task in queue order, with its id, its first heading, its state, its Status line and the tasks it waits on. The states are the ones `claude4ever list` shows. Above the tasks, the page shows the pid that holds the run lock, the current session and the number of open items in `QUESTIONS.md`. It reads them again every 2 seconds.
- **A task.** Click a task to read its file and its `.todo.md`, rendered as HTML. **Questions** renders `QUESTIONS.md`.
- **Live log.** The session that `logs/run.log` started last, or the newest `logs/*.jsonl` when `run.log` names none, in the form `> text` for what the assistant wrote and `  Name: description` for each tool use. The page shows the last 300 lines of the log, then each new line. When `run.log` starts a new session, the page follows the new log. The end of `run.log` shows under it.

The server answers only on 127.0.0.1. It serves the task files, their `.todo.md` files, `QUESTIONS.md` and the logs, and no other file. Raw HTML in a Markdown file shows as text.

## Settings

Put a `claude4ever.toml` in the queue folder. Every key is optional. `example/claude4ever.toml` lists them all with their defaults. The ones a project usually sets:

```toml
workspace = "/Users/me/dev/project"     # where sessions run; default: the git top level of the queue folder
playbook = ".agents/playbooks/task.md"  # project steps each session follows, beside UNATTENDED.md
preflight = "git diff --quiet"          # must exit 0 before the first session
skill = "/pstack:poteto-mode"           # the slash command each prompt starts with; "" means none
```

Each session's prompt names its task file, [`UNATTENDED.md`](UNATTENDED.md), the playbook and `QUESTIONS.md`. `UNATTENDED.md` holds the rules for every project: when to write to `QUESTIONS.md`, how to block a task, and how a later session continues from the task's `.todo.md`. Put a project's own steps, such as which branches to use and how to verify, in its playbook.

## When a session fails

- **It ends with the task unbuilt:** the next session continues from the task's `.todo.md`. After two such sessions (`sessions_per_task`), the task is blocked and gets an item in `QUESTIONS.md`.
- **It hits a usage limit:**
  - Usually the session waits for the reset itself (`CLAUDE_CODE_RETRY_WATCHDOG=1`).
  - When the session ends on the limit anyway, as it does on the spend limit, claude4ever sleeps until the reset time in the message. When the message has no time, it sleeps 30 minutes.
  - A limit counts as neither an error nor a session.
- **It ends in an error, such as an expired login, or in less than 10 minutes, with the task unbuilt:** claude4ever waits 20 minutes and tries again. After six errors in a row, it stops and writes an item.

## Unattended

- **Login:** the interactive login expires, and then every session fails. Run `claude setup-token`, then store the token with `security add-generic-password -a "$USER" -s claude-factory-oauth -w`, which asks for the token. claude4ever reads the token at start and never prints it. Set `keychain` to use another keychain item, or to `""` to use the interactive login.
- **Sleep:** claude4ever keeps the Mac awake with `caffeinate` while it runs. A closed lid still puts the Mac to sleep.
- **Permissions:** sessions run with `--permission-mode auto`. Allow a project's helper scripts by absolute path in its `.claude/settings.local.json`, so sessions can run them without a prompt.

## Tests

```
python3 -I -m unittest discover -s tests
```

A fake `claude` on `PATH` stands in for real sessions, so the tests use no account and no network.
